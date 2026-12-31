"""Types a letter when you tap a finger, using a glove with three IMUs.

    python tap_test.py                  # try the glove
    python tap_test.py --demo           # try the program without a glove
    python tap_test.py --save userA     # also save the run in data/, for --tune
    python tap_test.py --tune           # find the settings that make the fewest mistakes on saved runs

The ESP32 needs the Phase 0 firmware (firmware/test_apps/phase0_test). Nothing new to flash.
"""

import argparse
import csv
import json
import math
import queue
import signal
import sys
import threading
import time
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools" / "phase0_bench"))

import phase0_check as pc
from tap_detector import (FINGER_FOR_KEY, HAND, IMU_NAMES, INDEX, THUMB, TYPES, KnockStream, SampleClock,
                          Settings, TapFinder, find_taps, score_taps, tune)

DATA = REPO / "data"
SESSIONS = {
    "keyboard": "typing on a real keyboard, so every tap can be checked",
    "idle": "moving around without tapping, so every tap found is a mistake",
    "table": "tapping a table; saved, but --tune can't use it because nothing says which taps were real",
}


class BoardClock:
    """Converts laptop time to ESP32 time, so key presses and taps can be compared."""

    DRIFT = 1e-4  # the two clocks drift apart by less than this

    def __init__(self):
        self._time_us = None
        self._delay_us = None  # smallest (arrival time - ESP32 time) seen lately
        self._arrived_us = None

    @property
    def ready(self):
        return self._time_us is not None

    def packet(self, raw_time_us, arrived_s):
        """Returns the packet's ESP32 time, without the jump back to 0 every 71 minutes."""
        if self._time_us is None:
            self._time_us = raw_time_us
        else:
            self._time_us += (raw_time_us - self._time_us) & 0xFFFFFFFF

        # Packets can arrive late but never early, so the smallest delay is the truest one.
        arrived_us = arrived_s * 1e6
        delay = arrived_us - self._time_us
        if self._delay_us is not None:
            delay = min(delay, self._delay_us + self.DRIFT * (arrived_us - self._arrived_us))
        self._delay_us, self._arrived_us = delay, arrived_us
        return self._time_us

    def from_laptop(self, seconds):
        return round(seconds * 1e6 - self._delay_us)


class Recording:
    """One folder in data/, in the format from section 12 of the master spec."""

    def __init__(self, root, user, hand, session, firmware, **more_meta):
        start = f"{date.today()}_{user}_{session}_"
        number = 1
        while (root / f"{start}{number:02}").exists():
            number += 1
        self.folder = root / f"{start}{number:02}"
        self.folder.mkdir(parents=True)
        (self.folder / "meta.json").write_text(json.dumps({
            "user": user, "hand": hand, "surface": session, "firmware_version": firmware,
            "glove_version": "3 IMUs: hand, thumb, index", "notes": "", **more_meta,
        }, indent=2) + "\n", encoding="utf-8")

        self._imu_file = open(self.folder / "imu.csv", "w", newline="", encoding="utf-8")
        self._imu = csv.writer(self._imu_file)
        self._imu.writerow(["timestamp_us", "sensor_id", "ax", "ay", "az", "gx", "gy", "gz"])
        self._keys_file = open(self.folder / "keys.csv", "w", newline="", encoding="utf-8")
        self._keys = csv.writer(self._keys_file)
        self._keys.writerow(["timestamp_us", "key", "event"])

    def add_samples(self, imu, times_us, samples):
        self._imu.writerows((time_us, imu, *sample) for time_us, sample in zip(times_us, samples))

    def add_key(self, time_us, key, event):
        self._keys.writerow([time_us, key, event])

    def close(self):
        self._imu_file.close()
        self._keys_file.close()


def load_recording(folder):
    """Returns (knocks, key presses, meta)."""
    stream, knocks = KnockStream(), []
    with open(folder / "imu.csv", newline="", encoding="utf-8") as file:
        rows = csv.reader(file)
        next(rows)
        for time_us, imu, *sample in rows:
            knocks += stream.add(int(imu), [int(time_us)], [[int(v) for v in sample]])
    with open(folder / "keys.csv", newline="", encoding="utf-8") as file:
        presses = [(int(r["timestamp_us"]), r["key"]) for r in csv.DictReader(file) if r["event"] == "down"]
    return knocks, presses, json.loads((folder / "meta.json").read_text(encoding="utf-8"))


class GloveLink(threading.Thread):
    """Reads the glove in the background and puts what happens in `events`:

    ("text", line)        a line from the self-test
    ("ready", None)       the first data has arrived
    ("knocks", [g, g, g]) the hardest knock on each IMU since the last one of these
    ("tap", Tap)          a tap, or a knock that was ignored
    ("stopped", reason)   nothing more will come; reason is "" if we asked it to stop
    """

    SILENT_S = 1.0

    def __init__(self, port, settings=Settings(), open_recording=None, now=time.perf_counter, seconds=math.inf):
        super().__init__(daemon=True)
        self.events = queue.SimpleQueue()
        self.finder = TapFinder(settings)
        self.clock = BoardClock()
        self.checker = pc.StreamChecker(IMU_NAMES)
        self.reader = pc.PacketReader()
        self.recording = None
        self.heard = {}  # when each IMU last sent a sample, on the laptop's clock
        self._port, self._open_recording, self._now, self._seconds = port, open_recording, now, seconds
        self._firmware = "unknown"
        self._samples = {imu: SampleClock() for imu in IMU_NAMES}
        self._stream = KnockStream()
        self._stop_asked = threading.Event()

    def stop(self):
        self._stop_asked.set()

    @property
    def problems(self):
        c = self.checker
        return c.missing + c.overruns + c.bus_errors + c.corrupt + c.unexpected + self.reader.damaged

    def silence(self):
        """Says which IMUs have stopped sending, or "" if they all still are."""
        silent = [imu for imu, at in self.heard.items() if self._now() - at > self.SILENT_S]
        if not silent:
            return ""
        names = " and ".join(f"{IMU_NAMES[imu]} (mux channel {imu})" for imu in silent)
        return f"No data from the {names} IMU. Check its cable, then start again."

    def run(self):
        reason = ""
        try:
            if not pc.run_self_test(self._port, self._self_test_line):
                reason = "The self-test failed. Fix the problem below, then start again."
            elif not self._stop_asked.is_set():
                if self._open_recording:
                    self.recording = self._open_recording(self._firmware)
                pc.record(self._port, self.checker, self.reader, self._seconds, self._packet, self._stop_asked)
                if not self._stop_asked.is_set():
                    reason = "The glove stopped sending data. Check the USB cable, then start again."
        except Exception as error:  # shown in the window, because nobody sees a thread's errors
            reason = f"Lost the glove: {error}"
        finally:
            if self.recording:
                self.recording.close()
            self.events.put(("stopped", reason))

    def _self_test_line(self, line):
        if ", firmware " in line:
            self._firmware = line.split(", firmware ", 1)[1]
        self.events.put(("text", line))

    def _packet(self, packet):
        if packet.type != pc.TYPE_SAMPLES or packet.imu not in IMU_NAMES:
            return
        now = self._now()
        first = not self.clock.ready
        time_us = self.clock.packet(packet.time_us, now)
        if first:
            self.heard = dict.fromkeys(IMU_NAMES, now)
            self.events.put(("ready", None))
        if packet.samples:
            self.heard[packet.imu] = now

        times = self._samples[packet.imu].times(time_us, len(packet.samples))
        if self.recording:
            self.recording.add_samples(packet.imu, times, packet.samples)
        hardest = [0.0] * len(IMU_NAMES)
        for knock in self._stream.add(packet.imu, times, packet.samples):
            hardest[knock[1]] = max(hardest[knock[1]], knock[2])
            tap = self.finder.add(*knock)
            if tap:
                self.events.put(("tap", tap))
        self.events.put(("knocks", hardest))


def describe(score):
    if not score.presses and not score.other_finger:
        return "Type on a real keyboard with the glove on, and this will show a score."
    return (f"{score.presses} real key presses:  {score.right} right,  {score.missed} missed,  "
            f"{score.wrong_finger} wrong finger.  Extra taps: {score.extra + score.other_finger}")


class Window:
    SURFACE, INK, INK_2, BAR, TRACK, BAD = "#ffffff", "#191919", "#666666", "#257de0", "#cce3fd", "#b3261e"
    ROWS = (INDEX, THUMB, HAND)
    BAR_LEFT, BAR_WIDTH, FULL_G = 80, 460, 8.0

    def __init__(self, root, link, hand="right", demo=None, now=time.perf_counter):
        import tkinter as tk

        self.root, self.link, self.hand, self.demo, self.now = root, link, hand, demo, now
        self.taps, self.presses = [], []
        self.score = score_taps([], [])
        self.stopped = None  # why the glove stopped, once it has
        self._closing = False
        self._failures = []  # what the self-test complained about
        self._down = set()
        self._changed_at = None  # when a tap or key press last happened, until it has been scored
        self._bars = dict.fromkeys(IMU_NAMES, 0.0)
        self._held = {imu: (0.0, 0.0) for imu in IMU_NAMES}  # (g, when) of the latest hard knock

        root.title("Sparckey tap test" + (" (pretend glove)" if demo else ""))
        root.configure(bg=self.SURFACE, padx=24, pady=16)
        root.resizable(False, False)

        def label(size, color=self.INK, **options):
            widget = tk.Label(root, bg=self.SURFACE, fg=color, font=("Segoe UI", size), anchor="w",
                              justify="left", wraplength=600, **options)
            widget.pack(fill="x", pady=2)
            return widget

        self.status = label(12, text="Getting ready. Rest your hand flat and keep it still.")
        self.typed = label(36, text="")
        self.last = label(11, self.INK_2, text="Your taps show up here.")

        self.canvas = tk.Canvas(root, width=600, height=132, bg=self.SURFACE, highlightthickness=0)
        self.canvas.pack(pady=(12, 0))
        self._bar_items, self._g_items = {}, {}
        for row, imu in enumerate(self.ROWS):
            y = 20 + row * 36
            self.canvas.create_text(0, y, text=IMU_NAMES[imu].capitalize(), anchor="w", fill=self.INK,
                                    font=("Segoe UI", 11))
            self.canvas.create_rectangle(self.BAR_LEFT, y - 6, self.BAR_LEFT + self.BAR_WIDTH, y + 6,
                                         fill=self.TRACK, width=0)
            self._bar_items[imu] = self.canvas.create_rectangle(0, 0, 0, 0, fill=self.BAR, width=0)
            self._g_items[imu] = self.canvas.create_text(600, y, anchor="e", fill=self.INK_2, font=("Segoe UI", 11))
        self._line = self.canvas.create_line(0, 0, 0, 0, fill=self.INK, width=2)
        self._line_text = self.canvas.create_text(0, 122, fill=self.INK_2, font=("Segoe UI", 9))

        # Nothing here may take the keyboard, or pressing space would click it.
        # The handle is 30 wide, so this lines its middle up with the threshold on the bars.
        self.slider = tk.Scale(root, from_=0, to=self.FULL_G, resolution=0.1, orient="horizontal", showvalue=False,
                               length=self.BAR_WIDTH + 30, sliderlength=30, bg=self.SURFACE, highlightthickness=0,
                               borderwidth=0, takefocus=0, command=self._set_threshold)
        self.slider.pack(anchor="w", padx=(self.BAR_LEFT - 15, 0), pady=(4, 0))
        label(10, self.INK_2, text="Drag left if soft taps are missed, right if things that aren't taps get through.")

        self.score_label = label(11, text=describe(self.score))
        tk.Button(root, text="Clear", command=self.clear, takefocus=0, font=("Segoe UI", 10), padx=12).pack(
            anchor="w", pady=(8, 0))
        if demo:
            keys = "J or space" if hand == "right" else "F or space"
            label(10, self.INK_2, text=f"Pretend glove: press {keys} to tap that finger, or Enter to bump the table.")

        self.slider.set(link.finder.settings.threshold_g)
        self._set_threshold(link.finder.settings.threshold_g)
        root.bind("<KeyPress>", self.key_down)
        root.bind("<KeyRelease>", self.key_up)
        root.bind("<FocusOut>", lambda _event: self._down.clear())
        root.protocol("WM_DELETE_WINDOW", self.close)

    def _x(self, g):
        return self.BAR_LEFT + self.BAR_WIDTH * min(g / self.FULL_G, 1.0)

    def _set_threshold(self, value):
        threshold = max(0.2, float(value))  # lower than this, sensor noise counts as taps
        self.link.finder.settings = Settings(threshold, self.link.finder.settings.hand_ratio)
        x = self._x(threshold)
        self.canvas.coords(self._line, x, 6, x, 108)
        self.canvas.coords(self._line_text, x, 118)
        self.canvas.itemconfigure(self._line_text, text=f"a tap must pass {threshold:.1f} g")

    def clear(self):
        self.taps, self.presses = [], []
        self._changed_at = None
        self.score = score_taps([], [])
        self.typed.configure(text="")
        self.last.configure(text="Your taps show up here.")
        self.score_label.configure(text=describe(self.score))

    def key_down(self, event):
        now = self.now()
        key = event.keysym.lower()
        if key in self._down:  # Windows repeats a key that is held down
            return
        self._down.add(key)
        if not self.link.clock.ready or self.stopped is not None:
            return
        if self.demo:
            if key == "return":
                self.demo.bump()
                return
            if key in FINGER_FOR_KEY[self.hand]:
                self.demo.tap(FINGER_FOR_KEY[self.hand][key])
        self._add_key(now, key, "down")
        self.presses.append((self.link.clock.from_laptop(now), key))
        self._changed_at = now

    def key_up(self, event):
        now = self.now()
        key = event.keysym.lower()
        if key in self._down and self.link.clock.ready and self.stopped is None:
            self._add_key(now, key, "up")
        self._down.discard(key)

    def _add_key(self, now, key, event):
        if self.link.recording:
            self.link.recording.add_key(self.link.clock.from_laptop(now), key, event)

    def update(self):
        """Shows everything that has happened since the last call."""
        while True:
            try:
                kind, value = self.link.events.get_nowait()
            except queue.Empty:
                break
            getattr(self, "_on_" + kind)(value)
        self._draw_bars()
        if self._changed_at is not None and self.now() - self._changed_at > 0.4:
            self._changed_at = None  # wait for a pause, so a tap still being worked out isn't "missed"
            self._update_score()
        if self.stopped is None and self.link.clock.ready:
            self._show_health()

    def _on_text(self, line):
        if line.startswith("[FAIL]") or "Hint:" in line:
            self._failures.append(line)
            print(line)
        self.last.configure(text="\n".join(self._failures) or line)

    def _on_ready(self, _value):
        self.last.configure(text="Your taps show up here.")

    def _on_knocks(self, hardest):
        for imu, g in enumerate(hardest):
            self._bars[imu] = max(self._bars[imu], g)
            if g >= self._held[imu][0]:
                self._held[imu] = (g, self.now())

    def _on_tap(self, tap):
        self.taps.append(tap)
        felt = ", ".join(f"{IMU_NAMES[imu]} {tap.peaks[imu]:.1f} g" for imu in self.ROWS)
        if tap.ignored:
            self.last.configure(text=f"Ignored a knock because {tap.ignored}: {felt}")
            return
        letter = {"space": "\u2423"}.get(TYPES[self.hand][tap.finger], TYPES[self.hand][tap.finger])
        self.typed.configure(text=(self.typed.cget("text") + letter)[-20:])
        self.last.configure(text=f"{IMU_NAMES[tap.finger].capitalize()} tap: {felt}")
        self._changed_at = self.now()

    def _on_stopped(self, reason):
        self.stopped = reason
        if reason:
            self.status.configure(text=reason, fg=self.BAD)
            print(reason)

    def _update_score(self):
        self.score = score_taps(self.taps, self.presses, self.hand)
        self.score_label.configure(text=describe(self.score))

    def _show_health(self):
        silence = self.link.silence()
        if silence:
            text, color = silence, self.BAD
        elif self.link.problems:
            text, color = f"Ready, but data was lost {self.link.problems} times. Check the cables.", self.BAD
        else:
            text, color = "Ready. Tap with your index finger or your thumb.", self.INK
        self.status.configure(text=text, fg=color)

    def _draw_bars(self):
        now = self.now()
        for row, imu in enumerate(self.ROWS):
            y = 20 + row * 36
            self.canvas.coords(self._bar_items[imu], self.BAR_LEFT, y - 6, self._x(self._bars[imu]), y + 6)
            self._bars[imu] *= 0.85  # fall slowly, because the knock itself is too short to see
            if now - self._held[imu][1] > 1.5:
                self._held[imu] = (self._bars[imu], now)
            self.canvas.itemconfigure(self._g_items[imu], text=f"{self._held[imu][0]:.1f} g")

    def close(self):
        if not self._closing:
            self._closing = True
            self.link.stop()
            self.root.withdraw()

    def loop(self):
        self.update()
        if self._closing and not self.link.is_alive():
            self.update()
            self._update_score()
            self.root.destroy()
        else:
            self.root.after(30, self.loop)


def run_window(port, args, demo=None):
    import tkinter as tk

    def open_recording(firmware):
        return Recording(DATA, args.save, args.hand, args.session, firmware)

    settings = Settings(args.threshold, args.hand_ratio)
    link = GloveLink(port, settings, open_recording if args.save else None)
    window = Window(tk.Tk(), link, args.hand, demo)
    signal.signal(signal.SIGINT, lambda *_: window.close())
    link.start()
    window.loop()
    window.root.mainloop()

    print()
    if window.presses:
        print(describe(window.score))
        if window.score.right:
            print(f"The keyboard reported each press {window.score.offset_ms:+.0f} ms from its tap (normally within 50).")
    if link.recording:
        print(f"Saved to {link.recording.folder}")
    threshold = link.finder.settings.threshold_g
    if threshold != args.threshold:
        print(f"To start with the same threshold next time, add --threshold {threshold:g}")
    return 1 if window.stopped else 0


def run_tune(folders):
    recordings = []
    for folder in folders or sorted(path.parent for path in DATA.glob("*/meta.json")):
        knocks, presses, meta = load_recording(folder)
        if "finger" in meta:
            print(f"{folder.name}: skipped, because collect.py made it to tell keys apart, not to find taps")
            continue
        if meta["surface"] == "table" or (meta["surface"] == "keyboard" and not presses):
            print(f"{folder.name}: skipped, because it has no key presses to check against")
            continue
        recordings.append((knocks, presses, meta["hand"]))
        score = score_taps(find_taps(knocks), presses, meta["hand"])
        print(f"{folder.name}: {score.mistakes} mistakes with the normal settings ({score.presses} key presses)")
    if not recordings:
        print("No recordings to learn from. Make one with: python tap_test.py --save YOUR_NAME", file=sys.stderr)
        return 2
    print("Trying other settings. This can take a minute...")
    best, mistakes = tune(recordings)
    print(f"\nBest settings: {mistakes} mistakes on these recordings. To use them:\n"
          f"  python tap_test.py --threshold {best.threshold_g:g} --hand-ratio {best.hand_ratio:g}")
    return 0


def a_name(text):
    if not text.isalnum():
        raise argparse.ArgumentTypeError("use only letters and numbers")
    return text


def with_port(args, run):
    """Opens the glove's serial port and calls run(port), or says why it can't."""
    try:
        import serial
    except ImportError:
        print("pyserial is missing. Run: pip install -r requirements.txt", file=sys.stderr)
        return 2
    try:
        with pc.open_port(args.port or pc.find_port(), args.baud) as port:
            return run(port)
    except (pc.BenchError, serial.SerialException) as error:
        print(f"Could not start: {error}", file=sys.stderr)
        return 2


def main():
    normal = Settings()
    parser = argparse.ArgumentParser(description="Types a letter when you tap a finger.")
    parser.add_argument("--port", help="serial port, such as COM5 (default: find the ESP32's native USB port)")
    parser.add_argument("--baud", type=int, default=921600, help="only matters on the UART port (default: 921600)")
    parser.add_argument("--hand", choices=TYPES, default="right", help="which hand the glove is on (default: right)")
    parser.add_argument("--threshold", type=float, default=normal.threshold_g, metavar="G",
                        help=f"weakest knock that counts as a tap (default: {normal.threshold_g:g})")
    parser.add_argument("--hand-ratio", type=float, default=normal.hand_ratio, metavar="X",
                        help=f"how much harder a finger must be knocked than the hand (default: {normal.hand_ratio:g})")
    parser.add_argument("--save", type=a_name, metavar="NAME", help="save this run in data/ under this person's name")
    parser.add_argument("--session", choices=SESSIONS, default="keyboard",
                        help="what you'll do in a saved run. " +
                             ". ".join(f"{name}: {what}" for name, what in SESSIONS.items()))
    parser.add_argument("--demo", action="store_true", help="use a pretend glove")
    parser.add_argument("--tune", nargs="*", type=Path, metavar="FOLDER",
                        help="find the best settings for these recordings (default: everything in data/)")
    args = parser.parse_args()
    if args.demo and args.save:
        parser.error("--demo data is made up, so it can't be saved")

    if args.tune is not None:
        return run_tune(args.tune)
    if args.demo:
        from fake_glove import FakeGlove

        glove = FakeGlove()
        return run_window(glove, args, glove)

    return with_port(args, lambda port: run_window(port, args))


if __name__ == "__main__":
    sys.exit(main())
