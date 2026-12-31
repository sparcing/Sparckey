"""Tests for the key collection program. No ESP32 or glove needed.

    python -m unittest discover tools/tap_test
"""

import contextlib
import csv
import io
import json
import random
import tempfile
import time
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import collect
import tap_test as tt
from fake_glove import FakeGlove
from tap_detector import HAND, INDEX, THUMB, Tap


def rows(path):
    with open(path, newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


class Order(unittest.TestCase):
    def test_every_round_has_each_key_once(self):
        order = collect.make_order(list("jun"), 20, random.Random(1))
        self.assertEqual(len(order), 60)
        for i in range(0, 60, 3):
            self.assertEqual(sorted(order[i:i + 3]), list("jnu"))
        self.assertGreater(len({tuple(order[i:i + 3]) for i in range(0, 60, 3)}), 1)


class WindowTest(unittest.TestCase):
    """The window stays hidden, so it can't get in your way."""

    def setUp(self):
        import tkinter as tk
        try:
            self.root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"no screen: {error}")
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def key(self, name):
        self.window.key_down(SimpleNamespace(keysym=name))
        self.window.key_up(SimpleNamespace(keysym=name))

    def fill_in(self, name="userA", taps="3", keys="jun"):
        self.window.name.set(name)
        self.window.taps_each.set(taps)
        self.window.keys = set(keys)


class Prompts(WindowTest):
    """Uses a link that never starts, and a clock that the test moves."""

    def setUp(self):
        super().setUp()
        self.time = 50.0
        self.window = collect.Collector(self.root, self.open_link, now=lambda: self.time)

    def open_link(self, name, keys):
        link = tt.GloveLink(None, now=lambda: self.time)
        link.start = lambda: None
        link.recording = collect.KeyRecording(self.folder, name, "right", keys, "1")
        self.addCleanup(link.recording.close)
        return link

    def begin(self, **choices):
        self.fill_in(**choices)
        self.window.start()
        self.window.link.clock.packet(0, self.time)
        self.hear()
        self.window.link.events.put(("ready", None))
        self.window.update()

    def hear(self, imus=(HAND, THUMB, INDEX)):
        self.window.link.heard.update(dict.fromkeys(imus, self.time))

    def press_wanted(self, felt=True):
        self.time += 1
        self.hear()
        key = self.window.wanted
        self.key(key)
        if felt:
            time_us = self.window.link.clock.from_laptop(self.time)
            self.window.link.events.put(("tap", Tap(time_us, INDEX, (0.5, 0.4, 3.0))))
        self.window.update()
        return key

    def saved(self):
        return [row["key"] for row in rows(self.window.link.recording.folder / "labels.csv")]

    def test_setup_problems_are_explained(self):
        for choices, words in ((dict(name=""), "name"), (dict(name="../x"), "name"), (dict(taps="0"), "Taps per key"),
                               (dict(taps="lots"), "Taps per key"), (dict(keys=""), "at least one key")):
            with self.subTest(choices=choices):
                self.fill_in(**choices)
                self.window.start()
                self.assertEqual(self.window.page, "setup")
                self.assertIn(words, self.window.message.cget("text"))

    def test_nicknames_are_saved_in_capitals(self):
        """Or JC and jc would look like two people."""
        self.begin(name=" jc ")
        self.assertIn("_JC_", self.window.link.recording.folder.name)

    def test_keys_can_be_chosen(self):
        self.assertEqual(self.window.keys, set("yuhjnmb"))
        self.window.toggle("b")
        self.window.toggle("t")
        self.assertEqual(self.window.keys, set("yuhjnmt"))

    def test_nothing_counts_before_the_glove_is_ready(self):
        self.fill_in()
        self.window.start()
        self.key(self.window.wanted)
        self.assertEqual(self.window.labels, [])

    def test_only_the_right_key_is_labelled(self):
        self.begin()
        first = self.press_wanted()
        wrong = next(key for key in "jun" if key != self.window.wanted)
        self.key(wrong)
        self.assertIn(f"That was {wrong.upper()}", self.window.message.cget("text"))
        self.key("shift_l")
        self.key("backspace")  # takes back the last good tap, not the wrong one
        self.assertEqual((self.saved(), self.window.wanted), ([], first))
        self.press_wanted()
        self.assertEqual(self.saved(), [first])

    def test_capital_letters_count(self):
        self.begin()
        self.key(self.window.wanted.upper())
        self.assertEqual(len(self.window.labels), 1)

    def test_holding_a_key_counts_once(self):
        self.begin(keys="j")
        for _ in range(5):
            self.window.key_down(SimpleNamespace(keysym="j"))
        self.assertEqual(len(self.window.labels), 1)

    def test_backspace_with_nothing_to_take_back(self):
        self.begin()
        self.key("backspace")
        self.assertEqual(self.window.labels, [])

    def test_taps_do_not_count_while_a_sensor_is_silent(self):
        self.begin()
        self.time += 2
        self.hear((HAND, THUMB))
        self.key(self.window.wanted)
        self.window.update()
        self.assertEqual(self.window.labels, [])
        self.assertIn("index (mux channel 2)", self.window.status.cget("text"))

    def test_warns_when_the_glove_feels_little(self):
        for felt in (True, False):
            with self.subTest(felt=felt), mock.patch.object(self.root, "focus_get", return_value=self.root):
                self.begin(taps="10")
                for _ in range(15):
                    self.press_wanted(felt)
                self.assertEqual("hardly feels" in self.window.status.cget("text"), not felt)

    def test_cable_pulled_out_keeps_the_labels(self):
        self.begin()
        self.press_wanted()
        self.window.link.events.put(("stopped", "Lost the glove: device gone"))
        with contextlib.redirect_stdout(io.StringIO()):
            self.window.update()
        self.assertEqual((self.window.page, len(self.saved())), ("done", 1))

    def test_a_second_session_waits_for_the_glove_again(self):
        self.begin()
        self.press_wanted()
        self.window.link.events.put(("stopped", ""))
        with contextlib.redirect_stdout(io.StringIO()):
            self.window.update()
        self.window.show_setup()
        self.assertEqual(self.window.name.get(), "userA")
        self.window.start()
        self.assertEqual(self.window._strip.itemcget(self.window._letters[0], "text"), "")
        self.assertEqual(self.window.labels, [])


class WholeProgram(WindowTest):
    def test_two_sessions_with_the_pretend_glove(self):
        """In real time, with the real reader thread, twice on the same port."""
        glove = FakeGlove()

        def open_link(name, keys):
            return tt.GloveLink(glove, open_recording=lambda firmware: collect.KeyRecording(
                self.folder, name, "right", keys, firmware))

        self.window = collect.Collector(self.root, open_link)
        folders = []
        with contextlib.redirect_stdout(io.StringIO()):
            for _ in range(2):
                self.fill_in(taps="2")
                self.window.start()
                self.run_until(lambda: self.window.link.clock.ready)
                self.wait(0.3)  # nobody reacts to the first letter faster than this
                while self.window.wanted:
                    glove.tap(INDEX)
                    self.key(self.window.wanted)
                    self.wait(0.3)
                self.run_until(lambda: self.window.page == "done")
                self.window.link.join(5)
                folders.append(self.window.link.recording.folder)
                self.window.show_setup()

        self.assertEqual([folder.name[-13:] for folder in folders], ["_indexkeys_01", "_indexkeys_02"])
        for folder in folders:
            labels = rows(folder / "labels.csv")
            self.assertEqual(Counter(row["key"] for row in labels), dict(j=2, u=2, n=2))
            meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
            self.assertEqual((meta["surface"], meta["finger"], meta["keys"]), ("keyboard", "index", "jnu"))

            # Every tap, the last one too, has its knock and the motion around it in the file.
            index = [row for row in rows(folder / "imu.csv") if row["sensor_id"] == str(INDEX)]
            for label in labels:
                at = int(label["timestamp_us"])
                near = [row for row in index if at - 100_000 < int(row["timestamp_us"]) < at + 200_000]
                self.assertGreater(len(near), 110)
                self.assertGreater(max(abs(int(row["az"])) for row in near), 3000)

        with mock.patch.object(tt, "DATA", self.folder), contextlib.redirect_stdout(io.StringIO()) as out, \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(tt.run_tune([]), 2)
        self.assertEqual(out.getvalue().count("skipped"), 2)

    def wait(self, seconds):
        end = time.perf_counter() + seconds
        self.run_until(lambda: time.perf_counter() > end)

    def run_until(self, done, seconds=15):
        end = time.perf_counter() + seconds
        while not done():
            self.assertLess(time.perf_counter(), end, "took too long")
            self.root.update()
            self.window.update()
            time.sleep(0.01)


if __name__ == "__main__":
    unittest.main()
