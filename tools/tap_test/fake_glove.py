"""A pretend glove. It acts like a serial port with the Phase 0 firmware and three IMUs behind it.

Used by the tests and by `tap_test.py --demo`. The motion is made up: a tap is a 90 Hz shake that
fades within about 30 ms, and the other two sensors feel a weaker copy of it. So this can show that
the program works, but not that the settings suit a real hand.
"""

import binascii
import math
import random
import struct
import time

import phase0_check as pc
from tap_detector import G_PER_LSB, HAND, IMU_NAMES, INDEX, PERIOD_US, THUMB

READ_US = 1_400  # how long the firmware takes to read one IMU
SHAKE_HZ = 90
FADE_S = 0.008


class FakeGlove:
    def __init__(self, now=time.perf_counter, sleep=time.sleep, seed=1, start_us=0,
                 chip_speed=(1.03, 0.97, 1.0), self_test_ok=True):
        self.now, self.sleep = now, sleep
        self.start_us = start_us  # what the ESP32's clock said when this was created
        self.chip_speed = chip_speed  # each IMU's own clock runs a little fast or slow
        self.self_test_ok = self_test_ok
        self.waving_g = 0.0  # how hard the whole hand is being waved
        self.unplugged = set()  # IMUs that have stopped sending
        self.lose_packets = 0  # how many of the next packets to lose
        self._random = random.Random(seed)
        self._born = now()
        self._knocks = []  # (time_s, direction, strength in g on each IMU)
        self._out = bytearray()
        self._imus = None
        self._seq = 0

    # Things the hand does. `at` is on the same clock as `now`.

    def tap(self, finger, strength_g=3.0, at=None):
        other = THUMB if finger == INDEX else INDEX
        self._knock({finger: 1.0, other: self._random.uniform(0.1, 0.3),
                     HAND: self._random.uniform(0.15, 0.35)}, strength_g, at)

    def bump(self, strength_g=3.0, at=None):
        """The table is bumped, so all three sensors feel about the same."""
        self._knock({imu: self._random.uniform(0.8, 1.0) for imu in IMU_NAMES}, strength_g, at)

    def _knock(self, shares, strength_g, at):
        direction = [self._random.gauss(0, 0.3), self._random.gauss(0, 0.3), 1.0]
        length = math.hypot(*direction)
        strengths = [shares[imu] * strength_g for imu in IMU_NAMES]
        now = self.now()
        self._knocks = [k for k in self._knocks if k[0] > now - 1]  # forget the ones that have faded
        self._knocks.append((now if at is None else at, [d / length for d in direction], strengths))

    # The parts of a serial port that the program uses.

    @property
    def in_waiting(self):
        return len(self._out)

    def write(self, data):
        for line in data.decode().split("\n"):
            if line == "TEST":
                result = "PASS" if self.self_test_ok else "FAIL"
                self._out += (f"\r\nSELFTEST BEGIN\r\nPretend board, firmware demo\r\n"
                              f"[{result}] Step 3: IMU 1 identifies itself as 0x6C\r\nSELFTEST {result}\r\n").encode()
            elif line.startswith("START"):
                self._out += b"STREAMING\r\n"
                self._imus = [int(c) for c in line[5:].strip()]
                self._seq = 0
                self._next_read = self.now()
                self._sampled = {n: self._next_read for n in self._imus}
            elif line == "STOP":
                if self._imus:
                    self._send(pc.TYPE_END, 0, self.now(), [])
                self._imus = None
                self._out += b"\r\nSTOPPED\r\n"

    def read(self, size):
        if not self._out:
            self.sleep(0.005)
        while self._imus and self._next_read <= self.now():
            for n in self._imus:
                self._read_imu(n, self._next_read + (n + 1) * READ_US / 1e6)
            self._next_read += 0.01
        data, self._out = bytes(self._out[:size]), self._out[size:]
        return data

    def _read_imu(self, imu, read_at):
        samples = []
        period = PERIOD_US / 1e6 / self.chip_speed[imu]
        while self._sampled[imu] + period <= read_at:
            self._sampled[imu] += period
            samples.append(self._sample(imu, self._sampled[imu]))
        self._send(pc.TYPE_SAMPLES, imu, read_at, [] if imu in self.unplugged else samples)

    def _send(self, kind, imu, at, samples):
        time_us = (self.start_us + round((at - self._born) * 1e6)) & 0xFFFFFFFF
        packet = pc.HEADER.pack(pc.SYNC, kind, imu, self._seq, time_us, READ_US, 0, len(samples))
        packet += b"".join(struct.pack("<6h", *sample) for sample in samples)
        self._seq += 1
        if self.lose_packets:
            self.lose_packets -= 1
            return
        self._out += packet + struct.pack("<H", binascii.crc_hqx(packet[2:], 0xFFFF))

    def _sample(self, imu, at):
        # Gravity, turning slowly as the hand tilts, plus waving and a little sensor noise.
        tilt = 0.5 * math.sin(2 * math.pi * 0.4 * at + imu)
        wave = self.waving_g * math.sin(2 * math.pi * 3 * at)
        accel = [math.sin(tilt) + wave, 0.5 * wave, math.cos(tilt)]
        accel = [a + self._random.gauss(0, 0.01) for a in accel]
        for started, direction, strengths in self._knocks:
            # The shake takes a moment to travel to the weaker sensors.
            age = at - started - (0 if strengths[imu] == max(strengths) else 0.003)
            if 0 <= age < 0.1:
                # 1.3 makes up for the fading, so the hardest moment is about `strength`.
                shake = 1.3 * strengths[imu] * math.exp(-age / FADE_S) * math.sin(2 * math.pi * SHAKE_HZ * age)
                accel = [a + shake * d for a, d in zip(accel, direction)]
        raw = [max(-32768, min(32767, round(a / G_PER_LSB))) for a in accel]
        return (*raw, *(round(self._random.gauss(0, 5)) for _ in range(3)))
