"""Records labelled key presses for one finger: shows a letter, you press it on a real keyboard.

    python collect.py           # record with the glove
    python collect.py --demo    # try the program without a glove; nothing is saved

The ESP32 needs the Phase 0 firmware (firmware/test_apps/phase0_test), the same as tap_test.py.
"""

import argparse
import random
import signal
import sys
import time
from collections import deque

import tap_test as tt
from tap_detector import INDEX, MATCH_US, TYPES

pc = tt.pc

SESSION = "indexkeys"
KEYBOARD = ("qwertyuiop", "asdfghjkl", "zxcvbnm")
USUAL_KEYS = {"right": "yuhjnmb", "left": "rtfgvb"}


def make_order(keys, taps_each, rnd=random):
    """Every key once in a random order, then again in a new order, and so on.

    Random, so the finger arrives at each key from all the others. In rounds, so a session that
    is stopped early still has about the same number of taps of each key.
    """
    order = []
    for _ in range(taps_each):
        order += rnd.sample(keys, len(keys))
    return order


class KeyRecording(tt.Recording):
    """A normal recording plus labels.csv, which has only the taps to learn from.

    keys.csv still has every key that was pressed, including wrong ones and ones taken back.
    """

    def __init__(self, root, user, hand, keys, firmware):
        super().__init__(root, user, hand, SESSION, firmware, surface="keyboard", finger="index", keys="".join(keys))
        self.save_labels([])

    def save_labels(self, labels):
        # Written from scratch every time. It's tiny, and this way a crash never loses the labels.
        lines = ["timestamp_us,key", *(f"{time_us},{key}" for time_us, key in labels)]
        (self.folder / "labels.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")


class Collector:
    """The window. It shows one of three pages: "setup", "collect" or "done"."""

    SURFACE, INK, INK_2, BLUE, PALE, GREY, BAD = (
        "#ffffff", "#191919", "#666666", "#257de0", "#cce3fd", "#f0f0f0", "#b3261e")
    WIDTH, TILE = 600, 56
    LAST_S = 0.5  # keep recording this long after the last tap, so all of its motion is saved
    JUDGE_S = 0.4  # by now the tap detector has decided about a key press

    def __init__(self, root, open_link, hand="right", demo=None, now=time.perf_counter):
        import tkinter as tk

        self.tk, self.root, self.open_link, self.hand, self.demo, self.now = tk, root, open_link, hand, demo, now
        self.link = None
        self.keys = set(USUAL_KEYS[hand])
        self.name = tk.StringVar(root)
        self.taps_each = tk.StringVar(root, "50")
        self.order, self.labels = [], []
        self._down = set()
        self._closing = False
        self._page = None

        root.title("Sparckey key collection" + (" (pretend glove, nothing is saved)" if demo else ""))
        root.configure(bg=self.SURFACE, padx=24, pady=16)
        root.resizable(False, False)
        root.bind("<KeyPress>", self.key_down)
        root.bind("<KeyRelease>", self.key_up)
        root.bind("<FocusOut>", lambda _event: self._down.clear())
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.show_setup()

    # Building blocks

    def _new_page(self, name):
        if self._page:
            self._page.destroy()
        self.page = name
        self._page = self.tk.Frame(self.root, bg=self.SURFACE)
        self._page.pack()
        self.root.focus_set()  # or the keyboard would still belong to the old page

    def _label(self, size, color=None, text="", parent=None):
        widget = self.tk.Label(parent or self._page, bg=self.SURFACE, fg=color or self.INK, text=text, anchor="w",
                               font=("Segoe UI", size), justify="left", wraplength=self.WIDTH)
        widget.pack(fill="x", pady=2)
        return widget

    def _button(self, text, command):
        # takefocus=0, or pressing space would click it
        self.tk.Button(self._page, text=text, command=command, takefocus=0, font=("Segoe UI", 11), padx=16).pack(
            anchor="w", pady=(12, 0))

    def _keyboard(self):
        canvas = self.tk.Canvas(self._page, width=self.WIDTH, height=3 * self.TILE + 2, bg=self.SURFACE,
                                highlightthickness=0)
        canvas.pack(pady=8)
        self._tiles = {}
        for row, (letters, shift) in enumerate(zip(KEYBOARD, (0, 0.25, 0.75))):
            for column, key in enumerate(letters):
                x, y = 2 + (column + shift) * self.TILE, 2 + row * self.TILE
                size = self.TILE - 6
                box = canvas.create_rectangle(x, y, x + size, y + size, width=2, tags=key)
                letter = canvas.create_text(x + size / 2, y + 18, text=key.upper(), font=("Segoe UI", 13), tags=key)
                count = canvas.create_text(x + size / 2, y + 38, font=("Segoe UI", 9), fill=self.INK_2, tags=key)
                self._tiles[key] = box, letter, count
        self._keys_canvas = canvas

    def _tile(self, key, fill, outline, ink, count=""):
        box, letter, number = self._tiles[key]
        self._keys_canvas.itemconfigure(box, fill=fill, outline=outline)
        self._keys_canvas.itemconfigure(letter, fill=ink)
        self._keys_canvas.itemconfigure(number, text=count)

    # Page 1: who, and which keys

    def show_setup(self):
        self._new_page("setup")
        row = self.tk.Frame(self._page, bg=self.SURFACE)
        row.pack(fill="x")
        for text, variable, width in (("Nickname", self.name, 8), ("Taps per key", self.taps_each, 5)):
            self.tk.Label(row, text=text, bg=self.SURFACE, font=("Segoe UI", 11)).pack(side="left", padx=(0, 8))
            entry = self.tk.Entry(row, textvariable=variable, width=width, font=("Segoe UI", 11))
            entry.pack(side="left", padx=(0, 24))
            if variable is self.name:
                entry.focus_set()

        self._label(12, text=f"Which keys do you normally press with your {self.hand} index finger?").pack(pady=(16, 0))
        self._label(10, self.INK_2, "Click a key to add it or take it away. Leave out any key you'd use another finger for.")
        self._keyboard()
        for key in self._tiles:
            self._keys_canvas.tag_bind(key, "<Button-1>", lambda _event, key=key: self.toggle(key))
        self._draw_choice()
        self.message = self._label(11, self.BAD)
        self._button("Start", self.start)

    def toggle(self, key):
        self.keys ^= {key}
        self._draw_choice()

    def _draw_choice(self):
        for key in self._tiles:
            if key in self.keys:
                self._tile(key, self.BLUE, self.BLUE, self.SURFACE)
            else:
                self._tile(key, self.GREY, self.GREY, self.INK_2)

    def start(self):
        name, taps_each = self.name.get().strip().upper(), self.taps_each.get().strip()
        problem = ""
        if not name.isalnum():
            problem = "Type your nickname first, using only letters and numbers."
        elif not (taps_each.isdecimal() and 1 <= int(taps_each) <= 500):
            problem = "Taps per key must be a number from 1 to 500."
        elif not self.keys:
            problem = "Choose at least one key."
        if problem:
            self.message.configure(text=problem)
            return

        self.each = int(taps_each)
        self.order = make_order(sorted(self.keys), self.each)
        self.labels = []  # (time_us, key) of every good tap so far; the next prompt is order[len(labels)]
        self._pressed_at = []  # the same taps, on the laptop's clock
        self._felt = deque(maxlen=100)  # when the detector last felt the index finger tap
        self._failures = []  # what the self-test complained about
        self._finish_at = None
        self.link = None  # forget the last session's, or the letters would show before the glove is ready
        self.show_collect()
        self.link = self.open_link(name, sorted(self.keys))
        self.link.start()

    # Page 2: press the letters

    def show_collect(self):
        self._new_page("collect")
        self.status = self._label(12, text="Getting ready. Rest your hand flat and keep it still.")
        self._strip = self.tk.Canvas(self._page, width=self.WIDTH, height=120, bg=self.SURFACE, highlightthickness=0)
        self._strip.pack()
        self._letters = [self._strip.create_text(60, 60, font=("Segoe UI", 64, "bold"), fill=self.BLUE)]
        self._letters += [self._strip.create_text(170 + i * 60, 72, font=("Segoe UI", 28), fill=self.INK_2)
                          for i in range(6)]
        self.message = self._label(11)
        self._keyboard()
        self.progress = self._label(11)
        self._label(10, self.INK_2, f"Use only your {self.hand} index finger, at your normal speed. Rest whenever you like.\n"
                                    "Used another finger by mistake? Press Backspace to take that tap back.")
        self._button("Stop early", self.stop_early)
        self._draw_progress()

    @property
    def wanted(self):
        return self.order[len(self.labels)] if len(self.labels) < len(self.order) else None

    @property
    def recording_now(self):
        return self.page == "collect" and self.link is not None and self.link.clock.ready and self._finish_at is None

    def key_down(self, event):
        now = self.now()
        key = event.keysym.lower()
        if key in self._down:  # Windows repeats a key that is held down
            return
        self._down.add(key)
        if not self.recording_now:
            return
        if self.demo and key in self.keys:
            self.demo.tap(INDEX)
        time_us = self.link.clock.from_laptop(now)
        if self.link.recording:
            self.link.recording.add_key(time_us, key, "down")

        if self.link.silence():
            return  # the status line says what's wrong; a tap without all its motion data is no use
        if key == "backspace":
            if self.labels:
                self._pressed_at.pop()
                _, undone = self.labels.pop()
                self._say(f"Took back {undone.upper()}. Press it again.")
        elif key == self.wanted:
            self.labels.append((time_us, key))
            self._pressed_at.append(now)
            self._say("")
        elif len(key) == 1:
            self._say(f"That was {key.upper()}, so it wasn't counted. Press {self.wanted.upper()}.", self.BAD)
            return
        else:
            return  # Shift, arrows and so on
        if self.link.recording:
            self.link.recording.save_labels(self.labels)
        if self.wanted is None:
            self._finish_at = now + self.LAST_S
        self._draw_progress()

    def key_up(self, event):
        now = self.now()
        key = event.keysym.lower()
        if key in self._down and self.recording_now and self.link.recording:
            self.link.recording.add_key(self.link.clock.from_laptop(now), key, "up")
        self._down.discard(key)

    def stop_early(self):
        if self._finish_at is None:
            self._finish_at = self.now() + self.LAST_S

    def _say(self, text, color=None):
        self.message.configure(text=text, fg=color or self.INK_2)

    def _draw_progress(self):
        ready = self.link is not None and self.link.clock.ready
        coming = self.order[len(self.labels):] if ready else []
        for i, item in enumerate(self._letters):
            self._strip.itemconfigure(item, text=coming[i].upper() if i < len(coming) else "")
        done = [key for _, key in self.labels]
        for key in self._tiles:
            if key not in self.keys:
                self._tile(key, self.GREY, self.GREY, self.INK_2)
                continue
            count = done.count(key)
            now = ready and key == self.wanted
            self._tile(key, self.PALE if count == self.each else self.SURFACE, self.BLUE if now else self.PALE,
                       self.INK, f"{count}/{self.each}")
        self.progress.configure(text=f"{len(self.labels)} of {len(self.order)} taps")

    def _glove_feels_little(self):
        """True if the detector felt fewer than half of the last 20 taps."""
        judged = [time_us for (time_us, _), at in zip(self.labels[-20:], self._pressed_at[-20:])
                  if self.now() - at > self.JUDGE_S]
        felt = sum(any(abs(time_us - tap) <= MATCH_US for tap in self._felt) for time_us in judged)
        return len(judged) >= 10 and felt < len(judged) / 2

    def _show_health(self):
        text, color = self.link.silence(), self.BAD
        if text:
            pass
        elif self.root.focus_get() is None:
            text = "Click this window to keep going. It can't see your key presses right now."
        elif self._glove_feels_little():
            text = ("The glove hardly feels your taps. Check that the index sensor is on tight, "
                    "and that you're using your index finger.")
        elif self.link.problems:
            text = f"Recording, but data was lost {self.link.problems} times. Check the cables."
        else:
            text, color = "Press the big letter.", self.INK
        self.status.configure(text=text, fg=color)

    # Page 3: what was saved

    def show_done(self, reason):
        self._new_page("done")
        if reason:
            self._label(12, self.BAD, reason)
            for line in self._failures:
                self._label(10, self.INK_2, line)
        else:
            self._label(20, text="Done" if self.wanted is None else "Stopped early")
        if self.link.recording:
            self._label(12, text=f"{len(self.labels)} taps saved in data/{self.link.recording.folder.name}")
            print(f"Saved {len(self.labels)} taps to {self.link.recording.folder}")
        elif self.demo:
            self._label(12, text=f"{len(self.labels)} taps. This was the pretend glove, so nothing was saved.")
        if self.link.problems:
            self._label(11, self.BAD, f"Data was lost {self.link.problems} times. Check the cables before the next session.")
        if reason:
            self._label(11, text="Fix the problem, close this window, then start the program again.")
        else:
            self._label(11, self.INK_2, "Before another session, take the glove off and put it back on. The sensors never sit "
                                        "in quite the same place twice, and the model has to cope with that.")
            self._button("Another session", self.show_setup)

    # Running

    def update(self):
        """Shows everything that has happened since the last call."""
        if self.page != "collect":
            return
        while True:
            try:
                kind, value = self.link.events.get_nowait()
            except tt.queue.Empty:
                break
            if kind == "stopped":
                self.show_done(value)
                return
            if kind == "ready":
                self._draw_progress()
                self._say("")
            elif kind == "tap" and value.finger == INDEX:
                self._felt.append(value.time_us)
            elif kind == "text":
                if value.startswith("[FAIL]") or "Hint:" in value:
                    self._failures.append(value)
                    print(value)
                self._say(value)
        if self.link.clock.ready:
            self._show_health()
        if self._finish_at is not None and self.now() >= self._finish_at:
            self.link.stop()

    def close(self):
        if not self._closing:
            self._closing = True
            if self.link:
                self.link.stop()
            self.root.withdraw()

    def loop(self):
        self.update()
        if self._closing and not (self.link and self.link.is_alive()):
            self.update()
            self.root.destroy()
        else:
            self.root.after(30, self.loop)


def run_window(port, hand, demo=None):
    import tkinter as tk

    def open_link(name, keys):
        def open_recording(firmware):
            return KeyRecording(tt.DATA, name, hand, keys, firmware)
        return tt.GloveLink(port, open_recording=None if demo else open_recording)

    window = Collector(tk.Tk(), open_link, hand, demo)
    signal.signal(signal.SIGINT, lambda *_: window.close())
    window.loop()
    window.root.mainloop()
    return 0


def main():
    parser = argparse.ArgumentParser(description="Records labelled key presses for the index finger.")
    parser.add_argument("--port", help="serial port, such as COM5 (default: find the ESP32's native USB port)")
    parser.add_argument("--baud", type=int, default=921600, help="only matters on the UART port (default: 921600)")
    parser.add_argument("--hand", choices=TYPES, default="right", help="which hand the glove is on (default: right)")
    parser.add_argument("--demo", action="store_true", help="use a pretend glove; nothing is saved")
    args = parser.parse_args()
    if args.demo:
        from fake_glove import FakeGlove

        glove = FakeGlove()
        return run_window(glove, args.hand, glove)
    return tt.with_port(args, lambda port: run_window(port, args.hand))


if __name__ == "__main__":
    sys.exit(main())
