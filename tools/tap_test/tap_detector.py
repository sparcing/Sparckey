"""Finds finger taps in the data from three IMUs, and scores them against real key presses.

There is no serial port, window or file access in here, so the same code runs live, on old
recordings and in the tests, and is easy to port to the ESP32 later.

How it works:
1. Remove gravity and slow movement from each accelerometer. What is left is a "knock", in g.
2. When a finger's knock passes the threshold, watch all three sensors for 30 ms.
3. The finger that was knocked hardest made the tap. But if the back of the hand or the other
   finger felt nearly as much, the whole hand moved or the table was bumped, so ignore it.
"""

import math
from collections import deque
from dataclasses import dataclass
from statistics import median

# IMU n is plugged into mux channel n.
HAND, THUMB, INDEX = 0, 1, 2
IMU_NAMES = {HAND: "hand", THUMB: "thumb", INDEX: "index"}

# What each finger types, and which real keys it presses in touch typing.
TYPES = {
    "right": {INDEX: "J", THUMB: "space"},
    "left": {INDEX: "F", THUMB: "space"},
}
FINGER_FOR_KEY = {
    "right": {**dict.fromkeys("yuhjnm", INDEX), "space": THUMB},
    "left": {**dict.fromkeys("rtfgvb", INDEX), "space": THUMB},
}

G_PER_LSB = 0.000488
PERIOD_US = 1e6 / 416

FILTER_HZ = 25  # movement slower than this is mostly removed; an impact is much faster
GAP_US = 20_000  # after a gap this long, start the filter again
WATCH_US = 30_000  # an impact peaks within 30 ms, and reaches the other sensors within 20 ms
QUIET_US = 100_000  # no new tap this soon after the last one, so its ringing isn't counted
SETTLE_US = 30_000  # shaking has to stop for this long before the next tap
FINGER_RATIO = 1.2  # how much harder the tapping finger must be knocked than the other finger
MATCH_US = 100_000  # a tap and a key press this close together are the same event


@dataclass(frozen=True)
class Settings:
    # Weakest knock that counts as a tap. The best threshold in a study of ring sensors was 1.08 g
    # (Gu et al., "Accurate and Low-Latency Sensing of Touch Contact on Any Surface"). A knock
    # reads as about 65% of the tap's true strength after the filter below, so that is 0.7 here.
    threshold_g: float = 0.7
    hand_ratio: float = 1.5  # how much harder the finger must be knocked than the hand


@dataclass(frozen=True)
class Tap:
    time_us: int
    finger: int
    peaks: tuple  # hardest knock on each IMU, in g
    ignored: str = ""  # why this was not counted as a tap, or "" if it was


class SampleClock:
    """Works out when each sample of one IMU was taken.

    A packet only says when it was read, and holds 4 or 5 samples. This keeps the samples evenly
    spaced, and follows the IMU's own clock, which runs slightly fast or slow.
    """

    RESYNC_US = 6_000

    def __init__(self):
        self._last = None
        self._period = PERIOD_US

    def times(self, read_at_us, count):
        if not count:
            return []
        if self._last is None:
            self._last = read_at_us - count * self._period
        error = read_at_us - (self._last + count * self._period)
        if error > self.RESYNC_US:  # samples were lost, so skip ahead
            self._last += error
            error = 0
        error = max(error, -5 * count * self._period)  # never step back in time
        newest = self._last + count * self._period + 0.1 * error
        self._period += 0.005 * error / count
        self._period = min(max(self._period, 0.85 * PERIOD_US), 1.15 * PERIOD_US)

        step = (newest - self._last) / count
        times = [round(self._last + step * (i + 1)) for i in range(count)]
        self._last = newest
        return times


class KnockFilter:
    """Two simple high-pass filters in a row on each axis. Returns the size of what is left, in g."""

    KEEP = 1 / (1 + 2 * math.pi * FILTER_HZ * PERIOD_US / 1e6)
    GAIN = ((1 + KEEP) / (2 * KEEP)) ** 2  # undoes how much the filters weaken fast shaking

    def __init__(self):
        self._time = None

    def add(self, time_us, accel):
        if self._time is None or time_us - self._time > GAP_US:
            self._in, self._mid, self._out = list(accel), [0.0] * 3, [0.0] * 3
        self._time = time_us
        total = 0.0
        for i in range(3):
            mid = self.KEEP * (self._mid[i] + accel[i] - self._in[i])
            self._out[i] = self.KEEP * (self._out[i] + mid - self._mid[i])
            self._in[i], self._mid[i] = accel[i], mid
            total += self._out[i] ** 2
        return math.sqrt(total) * G_PER_LSB * self.GAIN


class KnockStream:
    """Turns samples from three IMUs into one list of (time_us, imu, knock_g) in time order."""

    def __init__(self):
        self._filters = [KnockFilter() for _ in IMU_NAMES]
        self._waiting = [deque() for _ in IMU_NAMES]

    def add(self, imu, times_us, samples):
        for time_us, sample in zip(times_us, samples):
            self._waiting[imu].append((time_us, imu, self._filters[imu].add(time_us, sample[:3])))
        ready = []
        while all(self._waiting):
            knock = min(queue[0] for queue in self._waiting)
            self._waiting[knock[1]].popleft()
            ready.append(knock)
        return ready


class TapFinder:
    """Steps 2 and 3 from the top of this file. Feed it the knocks in time order."""

    def __init__(self, settings=Settings()):
        self.settings = settings
        self._recent = deque(maxlen=12)  # about 10 ms of all three sensors
        self._start = None  # when the knock being watched began
        self._peaks = None
        self._quiet_until = 0

    def add(self, time_us, imu, knock_g):
        """Returns a Tap once one has been watched for long enough, otherwise None."""
        tap = None
        if self._start is not None and time_us > self._start + WATCH_US:
            tap = self._decide()

        if self._start is not None:
            self._peaks[imu] = max(self._peaks[imu], knock_g)
        elif imu != HAND and knock_g >= self.settings.threshold_g:
            if time_us < self._quiet_until:
                self._quiet_until = max(self._quiet_until, time_us + SETTLE_US)
            else:
                self._start = time_us
                self._peaks = [0.0] * len(IMU_NAMES)
                for _, i, g in (*self._recent, (time_us, imu, knock_g)):
                    self._peaks[i] = max(self._peaks[i], g)
        self._recent.append((time_us, imu, knock_g))
        return tap

    def _decide(self):
        peaks = tuple(self._peaks)
        finger, other = (INDEX, THUMB) if peaks[INDEX] >= peaks[THUMB] else (THUMB, INDEX)
        ignored = ""
        if peaks[finger] < self.settings.hand_ratio * peaks[HAND]:
            ignored = "the whole hand moved"
        elif peaks[finger] < FINGER_RATIO * peaks[other]:
            ignored = "both fingers felt it"
        tap = Tap(self._start, finger, peaks, ignored)
        self._quiet_until = self._start + QUIET_US
        self._start = None
        return tap


@dataclass
class Score:
    presses: int = 0  # key presses by a finger that has a sensor
    right: int = 0
    wrong_finger: int = 0
    other_finger: int = 0  # taps caused by a finger that has no sensor
    extra: int = 0  # taps with no key press at all
    offset_ms: float = 0.0  # typical key press time minus tap time

    @property
    def missed(self):
        return self.presses - self.right - self.wrong_finger

    @property
    def mistakes(self):
        return self.missed + self.wrong_finger + self.other_finger + self.extra


def score_taps(taps, presses, hand="right"):
    """Compares taps with real key presses, given as (time_us, key). Each is used at most once."""
    taps = [tap for tap in taps if not tap.ignored]
    fingers = [FINGER_FOR_KEY[hand].get(key) for _, key in presses]
    score = Score(presses=sum(finger is not None for finger in fingers))

    pairs = []
    first = 0
    for p, (pressed_at, _) in enumerate(presses):
        while first < len(taps) and taps[first].time_us < pressed_at - MATCH_US:
            first += 1
        for t in range(first, len(taps)):
            offset = pressed_at - taps[t].time_us
            if offset < -MATCH_US:
                break
            pairs.append((abs(offset), offset, p, t))

    used_presses, used_taps, offsets = set(), set(), []
    for _, offset, p, t in sorted(pairs):
        if p in used_presses or t in used_taps:
            continue
        used_presses.add(p)
        used_taps.add(t)
        if fingers[p] is None:
            score.other_finger += 1
        elif fingers[p] == taps[t].finger:
            score.right += 1
            offsets.append(offset / 1000)
        else:
            score.wrong_finger += 1
    score.extra = len(taps) - len(used_taps)
    score.offset_ms = median(offsets) if offsets else 0.0
    return score


def find_taps(knocks, settings=Settings()):
    finder = TapFinder(settings)
    return [tap for tap in (finder.add(*knock) for knock in knocks) if tap]


def tune(recordings):
    """Tries many settings on [(knocks, presses, hand), ...]. Returns (best settings, mistakes)."""
    mistakes = {}
    for hand_ratio in (1.0, 1.25, 1.5, 2.0, 2.5, 3.0):
        for tenths in (3, 4, 5, 6, 7, 8, 9, 10, 12, 14, 17, 20, 25, 30):
            settings = Settings(tenths / 10, hand_ratio)
            mistakes[settings] = sum(
                score_taps(find_taps(knocks, settings), presses, hand).mistakes
                for knocks, presses, hand in recordings
            )
    fewest = min(mistakes.values())
    best = [settings for settings, count in mistakes.items() if count == fewest]
    # Many settings often tie. A threshold in the middle of them is the safest choice, because the
    # next session's taps can be a bit harder or softer without causing mistakes.
    ratios = {s.hand_ratio for s in best}
    ratio = max(sorted(ratios, key=lambda r: abs(r - Settings().hand_ratio)),
                key=lambda r: sum(s.hand_ratio == r for s in best))
    thresholds = sorted(s.threshold_g for s in best if s.hand_ratio == ratio)
    return Settings(thresholds[(len(thresholds) - 1) // 2], ratio), fewest
