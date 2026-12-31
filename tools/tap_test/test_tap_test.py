"""Tests for the tap test. No ESP32 or glove needed: they use the pretend glove in fake_glove.py.

    python -m unittest discover tools/tap_test
"""

import contextlib
import io
import json
import random
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import tap_test as tt
from fake_glove import FakeGlove
from tap_detector import (HAND, INDEX, PERIOD_US, THUMB, SampleClock, Settings, Tap, find_taps, score_taps, tune)


class FastTime:
    """A clock that only moves when something sleeps, so a minute of data takes a second to test."""

    def __init__(self):
        self.time = 1000.0
        self._plans = []

    def __call__(self):
        return self.time

    def at(self, time, action):
        self._plans.append((time, action))
        self._plans.sort(key=lambda plan: plan[0])

    def sleep(self, seconds):
        end = self.time + seconds
        while self._plans and self._plans[0][0] <= end:
            self.time, action = self._plans.pop(0)
            action()
        self.time = end


class Run:
    """Plays a script on the pretend glove through the real program, apart from the window."""

    def __init__(self, settings=Settings(), seconds=30, folder=None, session="keyboard", **glove_options):
        self.clock, self.seconds = FastTime(), seconds
        self.glove = FakeGlove(self.clock, self.clock.sleep, **glove_options)
        self.presses = []
        save = (lambda firmware: tt.Recording(Path(folder), "test", "right", session, firmware)) if folder else None
        self.link = tt.GloveLink(self.glove, settings, save, self.clock, seconds)
        self.start = self.clock() + 1

    def tap(self, second, finger, strength_g=3.0):
        self.glove.tap(finger, strength_g, self.start + second)

    def bump(self, second, strength_g=3.0):
        self.glove.bump(strength_g, self.start + second)

    def press(self, second, key):
        def action():
            time_us = self.link.clock.from_laptop(self.clock())
            self.presses.append((time_us, key))
            if self.link.recording:
                self.link.recording.add_key(time_us, key, "down")
        self.clock.at(self.start + second, action)

    def type(self, count=40, gap=0.5, seed=5, strengths=(1.8, 6.0), key_delay=(-0.01, 0.03)):
        """Types j and space at random. The key press lands a little before or after the knock."""
        rnd = random.Random(seed)
        for i in range(count):
            second = 0.5 + i * gap + rnd.uniform(-0.05, 0.05)
            finger, key = rnd.choice([(INDEX, "j"), (THUMB, "space")])
            self.tap(second, finger, rnd.uniform(*strengths))
            self.press(second + rnd.uniform(*key_delay), key)

    def go(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.link.run()  # not start(): on the fast clock it has to run right here
        self.events = []
        while not self.link.events.empty():
            self.events.append(self.link.events.get())
        self.taps = [value for kind, value in self.events if kind == "tap"]
        self.good = [tap for tap in self.taps if not tap.ignored]
        self.fingers = [tap.finger for tap in self.good]
        self.score = score_taps(self.taps, self.presses)
        return self


class WholeProgram(unittest.TestCase):
    def test_each_finger_types_its_own_letter(self):
        run = Run(seconds=6)
        script = [INDEX, INDEX, THUMB, INDEX, THUMB]
        for i, finger in enumerate(script):
            run.tap(0.5 + i, finger)
        self.assertEqual(run.go().fingers, script)

    def test_typing_on_a_keyboard_is_scored(self):
        run = Run()
        run.type()
        score = run.go().score
        self.assertEqual((score.presses, score.right, score.mistakes), (40, 40, 0))
        self.assertLess(abs(score.offset_ms), 30)

    def test_table_bumps_are_ignored(self):
        run = Run(seconds=22)
        for i in range(20):
            run.bump(0.5 + i, 1.5 + i * 0.3)
        run.go()
        self.assertEqual(run.good, [])
        self.assertGreaterEqual(len(run.taps), 18)  # felt, but turned down

    def test_waving_and_tilting_types_nothing(self):
        run = Run()
        run.glove.waving_g = 3.0
        self.assertEqual(run.go().good, [])

    def test_taps_still_work_while_the_hand_moves(self):
        run = Run()
        run.glove.waving_g = 0.5
        run.type()
        self.assertEqual(run.go().score.mistakes, 0)

    def test_fast_typing(self):
        run = Run(seconds=15)
        run.type(count=40, gap=0.3)
        self.assertEqual(run.go().score.mistakes, 0)

    def test_every_imu_clock_the_phase_0_check_allows(self):
        for speeds in ((1.1, 0.9, 1.0), (0.9, 1.0, 1.1), (1.0, 1.1, 0.9)):
            with self.subTest(speeds=speeds):
                run = Run(chip_speed=speeds)
                run.type()
                self.assertEqual(run.go().score.mistakes, 0)

    def test_esp32_clock_wrapping(self):
        run = Run(start_us=2**32 - 10_000_000)
        run.type()
        self.assertEqual(run.go().score.mistakes, 0)

    def test_lost_packets_are_counted_and_taps_keep_working(self):
        run = Run()
        run.type()
        run.clock.at(run.start + 10.25, lambda: setattr(run.glove, "lose_packets", 7))
        run.go()
        self.assertEqual(run.link.problems, 7)
        self.assertLessEqual(run.score.mistakes, 1)

    def test_unplugged_imu_is_noticed(self):
        run = Run(seconds=5)
        run.clock.at(run.start + 2, lambda: run.glove.unplugged.add(THUMB))
        with mock.patch.object(tt.pc, "STALL_SECONDS", 0.5):
            run.go()
        silence = {imu: run.clock() - at for imu, at in run.link.heard.items()}
        self.assertGreater(silence[THUMB], tt.GloveLink.SILENT_S)
        self.assertLess(silence[INDEX], 0.1)

    def test_failed_self_test_says_so(self):
        run = Run(self_test_ok=False).go()
        self.assertIn("self-test failed", run.events[-1][1])
        self.assertTrue(any(kind == "text" and "[FAIL]" in value for kind, value in run.events))

    def test_usb_cable_pulled_out(self):
        run = Run()
        real_read = run.glove.read

        def read(size):
            if run.clock() > run.start + 3:
                raise OSError("device gone")
            return real_read(size)

        run.glove.read = read
        self.assertEqual(run.go().events[-1], ("stopped", "Lost the glove: device gone"))


class Recordings(unittest.TestCase):
    def test_replay_finds_exactly_the_same_taps(self):
        with tempfile.TemporaryDirectory() as folder:
            run = Run(folder=folder)
            run.type()
            run.bump(25)
            run.go()
            saved = run.link.recording.folder
            knocks, presses, meta = tt.load_recording(saved)
            self.assertEqual(find_taps(knocks), run.taps)
            self.assertEqual(presses, run.presses)
            self.assertEqual((meta["firmware_version"], meta["hand"]), ("demo", "right"))
            header = (saved / "imu.csv").read_text().splitlines()[0]
            self.assertEqual(header, "timestamp_us,sensor_id,ax,ay,az,gx,gy,gz")

    def test_each_run_gets_its_own_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            names = []
            for _ in range(2):
                recording = tt.Recording(Path(folder), "test", "right", "keyboard", "1")
                recording.close()
                names.append(recording.folder.name[-3:])
            self.assertEqual(names, ["_01", "_02"])

    def test_tuning_fixes_soft_taps(self):
        """Soft taps are missed at first. The tuned settings find them, in a new session too."""
        with tempfile.TemporaryDirectory() as folder:
            soft = dict(strengths=(0.6, 1.6))
            run = Run(folder=folder)
            run.type(**soft)
            self.assertGreater(run.go().score.missed, 5)
            idle = Run(folder=folder, session="idle")
            idle.glove.waving_g = 2.0
            idle.bump(5, 2.0)
            idle.go()

            text = io.StringIO()
            with mock.patch.object(tt, "DATA", Path(folder)), contextlib.redirect_stdout(text):
                self.assertEqual(tt.run_tune([]), 0)
            self.assertIn("Best settings: 0 mistakes", text.getvalue())
            words = text.getvalue().split()
            settings = Settings(float(words[words.index("--threshold") + 1]), float(words[words.index("--hand-ratio") + 1]))

            fresh = Run(settings, seed=9)
            fresh.type(seed=77, **soft)
            self.assertLessEqual(fresh.go().score.mistakes, 1)

    def test_runs_without_labels_are_not_tuned_on(self):
        with tempfile.TemporaryDirectory() as folder:
            Run(folder=folder, session="table", seconds=2).go()
            Run(folder=folder, session="keyboard", seconds=2).go()
            with mock.patch.object(tt, "DATA", Path(folder)), \
                    contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(tt.run_tune([]), 2)
            self.assertEqual(out.getvalue().count("skipped"), 2)


class Pieces(unittest.TestCase):
    def test_sample_times_stay_close_to_the_truth(self):
        for speed in (0.9, 0.97, 1.0, 1.03, 1.1):
            with self.subTest(speed=speed):
                clock, period = SampleClock(), PERIOD_US / speed
                taken, worst, last = 0, 0, -1
                for read_at in range(10_000, 20_000_000, 10_000):
                    count = int(read_at / period) - taken
                    times = clock.times(read_at, count)
                    truth = [(taken + i + 1) * period for i in range(count)]
                    taken += count
                    self.assertTrue(all(a < b for a, b in zip([last, *times], times)))
                    last = times[-1]
                    if read_at > 2_000_000:
                        worst = max(worst, *(abs(a - b) for a, b in zip(times, truth)))
                self.assertLess(worst, 4_000)

    def test_board_clock_ignores_late_packets_and_follows_drift(self):
        clock, rnd = tt.BoardClock(), random.Random(3)
        for i in range(60_000):  # 10 minutes, with the laptop's clock running 50 millionths fast
            true_us = 5_000_000 + i * 10_000
            late = rnd.uniform(0.001, 0.004) + (0.2 if i % 500 < 5 else 0)
            clock.packet(true_us & 0xFFFFFFFF, true_us / 1e6 * 1.00005 + late)
        self.assertLess(abs(clock.from_laptop(true_us / 1e6 * 1.00005 + 0.001) - true_us), 2_000)

    def tap(self, ms, finger=INDEX, ignored=""):
        return Tap(ms * 1000, finger, (0, 0, 0), ignored)

    def test_scoring(self):
        taps = [self.tap(1000), self.tap(2000, THUMB), self.tap(3000), self.tap(4000), self.tap(5000, ignored="x")]
        presses = [(1_010_000, "j"), (2_010_000, "j"), (3_010_000, "k"), (5_010_000, "space"), (6_000_000, "a")]
        score = score_taps(taps, presses)
        self.assertEqual((score.presses, score.right, score.wrong_finger, score.missed, score.other_finger, score.extra),
                         (3, 1, 1, 1, 1, 1))

    def test_left_hand_uses_the_left_keys(self):
        self.assertEqual(score_taps([self.tap(1000)], [(1_000_000, "f")], "left").right, 1)
        self.assertEqual(score_taps([self.tap(1000)], [(1_000_000, "f")], "right").right, 0)

    def test_tune_with_nothing_wrong_keeps_a_middle_setting(self):
        run = Run()
        run.type(strengths=(4.0, 6.0))
        run.go()
        with tempfile.TemporaryDirectory() as folder:
            run = Run(folder=folder)
            run.type(strengths=(4.0, 6.0))
            run.go()
            knocks, presses, _ = tt.load_recording(run.link.recording.folder)
        best, mistakes = tune([(knocks, presses, "right")])
        self.assertEqual((mistakes, best.hand_ratio), (0, 1.5))
        self.assertTrue(0.5 <= best.threshold_g <= 2.0, best)


class WindowLogic(unittest.TestCase):
    """Drives the window by calling its functions. It stays hidden, so it can't get in your way."""

    def setUp(self):
        import tkinter as tk
        try:
            self.root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"no screen: {error}")
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.time = 50.0
        self.link = tt.GloveLink(None, now=lambda: self.time)
        self.window = tt.Window(self.root, self.link, now=lambda: self.time)

    def ready(self):
        self.link.clock.packet(0, self.time)
        self.link.heard = dict.fromkeys((HAND, THUMB, INDEX), self.time)
        self.link.events.put(("ready", None))
        self.window.update()

    def key(self, name, down=True):
        (self.window.key_down if down else self.window.key_up)(SimpleNamespace(keysym=name))

    def tap(self, finger, ignored=""):
        self.link.events.put(("tap", Tap(self.link.clock.from_laptop(self.time), finger, (0.5, 0.4, 3.0), ignored)))
        self.window.update()

    def test_letters_and_score(self):
        self.ready()
        for finger, key in ((INDEX, "J"), (THUMB, "space"), (INDEX, "j")):
            self.key(key)
            self.tap(finger)
            self.key(key, down=False)
            self.time += 0.5
        self.tap(INDEX, ignored="whole hand moved")
        self.assertEqual(self.window.typed.cget("text"), "J\u2423J")
        self.assertIn("whole hand moved", self.window.last.cget("text"))
        self.assertIn("3 real key presses:  3 right,  0 missed", self.window.score_label.cget("text"))
        self.window.clear()
        self.assertEqual((self.window.typed.cget("text"), self.window.presses), ("", []))

    def test_holding_a_key_counts_once(self):
        self.ready()
        for _ in range(5):
            self.key("j")
        self.assertEqual(len(self.window.presses), 1)

    def test_keys_before_the_glove_is_ready_are_ignored(self):
        self.key("j")
        self.assertEqual(self.window.presses, [])

    def test_slider_changes_the_detector(self):
        self.window._set_threshold("2.4")
        self.assertEqual(self.link.finder.settings, Settings(2.4, 1.5))
        self.window._set_threshold("0")
        self.assertEqual(self.link.finder.settings.threshold_g, 0.2)

    def test_quiet_sensor_is_named(self):
        self.ready()
        self.time += 2
        self.link.heard[HAND] = self.link.heard[INDEX] = self.time
        self.window.update()
        self.assertIn("thumb (mux channel 1)", self.window.status.cget("text"))

    def test_self_test_problem_stays_on_screen(self):
        for line in ("[FAIL] Step 3: IMU 1 identifies itself as 0x6C", "Hint: nothing answered", "[PASS] something else"):
            self.link.events.put(("text", line))
        self.link.events.put(("stopped", "The self-test failed."))
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            self.window.update()
        self.assertIn("nothing answered", printed.getvalue())
        self.assertIn("IMU 1", self.window.last.cget("text"))
        self.assertIn("self-test failed", self.window.status.cget("text"))


if __name__ == "__main__":
    unittest.main()
