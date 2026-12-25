"""Phase 0 bench test, laptop side.

Asks the ESP32 to run its self-test, records a stream from the IMUs, checks that nothing
was lost, and prints PASS or FAIL. Exit code: 0 = pass, 1 = fail, 2 = could not run.

    python phase0_check.py                    # the full 10-minute gate test
    python phase0_check.py --seconds 30       # quick check
    python phase0_check.py --imus 0           # one IMU only (bring-up step 4)
    python phase0_check.py --plot             # with a live graph
"""

import argparse
import binascii
import struct
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field

# Must match firmware/components/stream/include/stream_packet.h
SYNC = b"\xa5\x5a"
HEADER = struct.Struct("<2sBBIIHBB")
SAMPLE_BYTES = 12
CRC_BYTES = 2
MAX_SAMPLES = 32
TYPE_SAMPLES, TYPE_END = 1, 2
FLAG_OVERRUN, FLAG_BUS_ERROR, FLAG_CORRUPT = 0x01, 0x02, 0x04
G_PER_LSB = 0.000488

GATE_SECONDS = 600
NOMINAL_HZ = 416.0
RATE_TOLERANCE = 0.10  # catches wrong settings; each chip's own clock is a little off
READ_PERIOD_US = 10_000
STALL_SECONDS = 2.0
ESPRESSIF_USB_VID = 0x303A


@dataclass
class Packet:
    type: int
    imu: int
    seq: int
    time_us: int
    read_us: int
    flags: int
    samples: list  # of (ax, ay, az, gx, gy, gz), raw sensor units


class PacketReader:
    """Finds packets in a stream of bytes and rejects damaged ones."""

    def __init__(self):
        self._buf = bytearray()
        self._started = False
        self.damaged = 0

    def feed(self, data):
        self._buf += data
        packets = []
        while True:
            start = self._buf.find(SYNC)
            if start < 0:
                # Keep the last byte: it may be the first half of a sync.
                del self._buf[:-1]
                return packets
            del self._buf[:start]
            if len(self._buf) < HEADER.size:
                return packets

            _, kind, imu, seq, time_us, read_us, flags, count = HEADER.unpack_from(self._buf)
            size = HEADER.size + count * SAMPLE_BYTES + CRC_BYTES
            if kind not in (TYPE_SAMPLES, TYPE_END) or count > MAX_SAMPLES:
                self._reject()
                continue
            if len(self._buf) < size:
                return packets
            (crc,) = struct.unpack_from("<H", self._buf, size - CRC_BYTES)
            if binascii.crc_hqx(bytes(self._buf[2 : size - CRC_BYTES]), 0xFFFF) != crc:
                self._reject()
                continue

            body = bytes(self._buf[HEADER.size : size - CRC_BYTES])
            packets.append(
                Packet(kind, imu, seq, time_us, read_us, flags, list(struct.iter_unpack("<6h", body)))
            )
            self._started = True
            del self._buf[:size]

    def _reject(self):
        # Before the first good packet this is just leftover text, not damage.
        if self._started:
            self.damaged += 1
        del self._buf[:1]


@dataclass
class ImuStats:
    samples: int = 0  # not counting the first packet, which only marks the start time
    packets: int = 0
    elapsed_us: int = 0
    last_time_us: int = 0
    read_us_total: int = 0
    read_us_max: int = 0
    lowest: list = field(default_factory=lambda: [32767] * 6)
    highest: list = field(default_factory=lambda: [-32768] * 6)

    @property
    def rate_hz(self):
        return self.samples / (self.elapsed_us / 1e6) if self.elapsed_us else 0.0

    @property
    def frozen(self):
        """Real sensors always show a little noise, so a constant value means bad data."""
        return self.lowest == self.highest


class StreamChecker:
    """Counts everything that could mean data was lost."""

    def __init__(self, imus):
        self.imus = {n: ImuStats() for n in imus}
        self.next_seq = 0
        self.missing = 0
        self.overruns = 0
        self.bus_errors = 0
        self.corrupt = 0
        self.unexpected = 0
        self.ended = False

    def add(self, p):
        # Packet numbers only go up, so a lower one means the ESP32 restarted.
        if p.seq < self.next_seq:
            self.unexpected += 1
        else:
            self.missing += p.seq - self.next_seq
        self.next_seq = p.seq + 1

        if p.type == TYPE_END:
            self.ended = True
            return
        if p.imu not in self.imus:
            self.unexpected += 1
            return

        self.overruns += bool(p.flags & FLAG_OVERRUN)
        self.bus_errors += bool(p.flags & FLAG_BUS_ERROR)
        self.corrupt += bool(p.flags & FLAG_CORRUPT)

        s = self.imus[p.imu]
        if s.packets:
            s.elapsed_us += (p.time_us - s.last_time_us) & 0xFFFFFFFF  # the clock wraps at 32 bits
            s.samples += len(p.samples)
        s.packets += 1
        s.last_time_us = p.time_us
        s.read_us_total += p.read_us
        s.read_us_max = max(s.read_us_max, p.read_us)
        for sample in p.samples:
            s.lowest = [min(a, b) for a, b in zip(s.lowest, sample)]
            s.highest = [max(a, b) for a, b in zip(s.highest, sample)]

    @property
    def bus_busy(self):
        """Share of the time the I2C bus was in use."""
        elapsed = max((s.elapsed_us for s in self.imus.values()), default=0)
        return sum(s.read_us_total for s in self.imus.values()) / elapsed if elapsed else 0.0

    def results(self, seconds, damaged):
        """Returns a list of (passed, description)."""
        checks = [
            (self.missing == 0, f"No missing packet numbers ({self.missing} missing of {self.next_seq})"),
            (damaged == 0, f"No packets damaged on the way ({damaged})"),
            (self.overruns == 0, f"No IMU overflow flags ({self.overruns})"),
            (self.bus_errors == 0, f"No failed I2C reads ({self.bus_errors})"),
            (self.corrupt == 0, f"No damaged or skipped IMU readings ({self.corrupt})"),
            (self.unexpected == 0, f"No restarts or unknown IMUs ({self.unexpected})"),
            (self.ended, "The ESP32 confirmed the end of the run"),
        ]
        low, high = NOMINAL_HZ * (1 - RATE_TOLERANCE), NOMINAL_HZ * (1 + RATE_TOLERANCE)
        for n, s in self.imus.items():
            got = s.elapsed_us / 1e6
            checks.append((got >= seconds * 0.99, f"IMU {n} streamed for the whole run ({got:.1f} of {seconds:g} s)"))
            checks.append((low <= s.rate_hz <= high, f"IMU {n} runs at about 416 Hz ({s.rate_hz:.1f} Hz)"))
            checks.append((s.packets > 0 and not s.frozen, f"IMU {n} readings change like a real sensor's"))
        return checks


class BenchError(Exception):
    """The test could not be run."""


def find_port():
    from serial.tools import list_ports

    ports = list(list_ports.comports())
    native = [p.device for p in ports if p.vid == ESPRESSIF_USB_VID]
    if len(native) == 1:
        return native[0]
    listing = "\n".join(f"  {p.device}: {p.description}" for p in ports) or "  (none)"
    raise BenchError(f"Could not tell which port is the ESP32. Pick one with --port.\nPorts found:\n{listing}")


def open_port(name, baud):
    import serial

    port = serial.Serial()
    port.port, port.baudrate, port.timeout = name, baud, 0.05
    port.dtr = port.rts = False  # don't reset the board when connecting
    port.open()
    return port


def send(port, command):
    port.write(command.encode() + b"\n")


def read_text(port, seconds, stop_at=()):
    """Yields text lines until one starts with something in `stop_at`, or time runs out."""
    buf = b""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        buf += port.read(max(1, port.in_waiting))
        while b"\n" in buf:
            raw, buf = buf.split(b"\n", 1)
            line = raw.decode("ascii", "replace").strip()
            yield line
            if line.startswith(tuple(stop_at)):
                return


def run_self_test(port, show=print):
    # Stop any earlier run and let its leftover packets drain.
    send(port, "")
    send(port, "STOP")
    for _ in read_text(port, 2.0, ["STOPPED"]):
        pass

    for _attempt in range(3):
        send(port, "TEST")
        begun = False
        for line in read_text(port, 5.0, ["SELFTEST PASS", "SELFTEST FAIL"]):
            begun = begun or line == "SELFTEST BEGIN"
            if begun and line and not line.startswith("SELFTEST"):
                show(line)
            if begun and line.startswith("SELFTEST P"):
                return True
            if begun and line.startswith("SELFTEST F"):
                return False
    raise BenchError("The ESP32 did not answer. Is phase0_bench flashed, and is this the right port?")


def record(port, checker, reader, seconds, on_packet=None, stop=None):
    send(port, "START " + "".join(str(n) for n in checker.imus))
    begin = last_data = last_report = time.monotonic()

    def pump():
        nonlocal last_data
        for packet in reader.feed(port.read(max(1, port.in_waiting))):
            last_data = time.monotonic()
            checker.add(packet)
            if on_packet:
                on_packet(packet)

    # Time the run on the ESP32's clock, so a slow start doesn't cut it short.
    while min(s.elapsed_us for s in checker.imus.values()) < seconds * 1e6:
        pump()
        now = time.monotonic()
        if stop is not None and stop.is_set():
            break
        if now - last_data > STALL_SECONDS or now - begin > seconds * 1.1 + 10:
            print("The data stopped arriving.")
            break
        if now - last_report >= 5:
            last_report = now
            rates = "  ".join(f"IMU {n}: {s.rate_hz:.1f} Hz" for n, s in checker.imus.items())
            print(f"{now - begin:5.0f} s  {rates}  missing: {checker.missing}  overflows: {checker.overruns}")

    send(port, "STOP")
    deadline = time.monotonic() + 3
    while not checker.ended and time.monotonic() < deadline:
        pump()


def print_report(checker, damaged, seconds):
    print("\nTiming")
    for n, s in checker.imus.items():
        average = s.read_us_total / s.packets / 1000 if s.packets else 0
        print(f"  IMU {n}: {average:.2f} ms per read on average, {s.read_us_max / 1000:.2f} ms at worst")
    print(f"  The I2C bus was busy {checker.bus_busy:.0%} of the time")

    print("\nChecks")
    checks = checker.results(seconds, damaged)
    for ok, text in checks:
        print(f"  [{'PASS' if ok else 'FAIL'}] {text}")

    passed = all(ok for ok, _ in checks)
    full_gate = seconds >= GATE_SECONDS and len(checker.imus) == 3
    print()
    if passed and full_gate:
        print("PASS: Phase 0 data gate met.")
    elif passed:
        print("PASS, but this was a short or partial run. The gate needs all 3 IMUs for 10 minutes.")
    else:
        print("FAIL")
    return passed


class LivePlot:
    """Acceleration of each IMU over the last few seconds."""

    SECONDS = 5

    def __init__(self, imus):
        size = int(self.SECONDS * NOMINAL_HZ)
        self.data = {n: deque(maxlen=size) for n in imus}
        self.lock = threading.Lock()

    def on_packet(self, packet):
        if packet.imu in self.data:
            with self.lock:
                self.data[packet.imu].extend(packet.samples)

    def show_until(self, finished, closed):
        import matplotlib.pyplot as plt

        fig, axes = plt.subplots(len(self.data), 1, sharex=True, squeeze=False, figsize=(10, 7))
        fig.canvas.mpl_connect("close_event", lambda _event: closed.set())
        lines = {}
        for ax, n in zip(axes[:, 0], self.data):
            lines[n] = [ax.plot([], [], label=axis)[0] for axis in "xyz"]
            ax.set_ylabel(f"IMU {n} (g)")
            ax.set_xlim(-self.SECONDS, 0)
            ax.set_ylim(-4, 4)
            ax.grid(alpha=0.3)
        axes[0, 0].legend(loc="upper left", ncols=3)
        axes[0, 0].set_title("Tap or wiggle one IMU: only its graph should move")
        axes[-1, 0].set_xlabel("Seconds ago")

        while not finished.is_set() and not closed.is_set():
            for n, trio in lines.items():
                with self.lock:
                    samples = list(self.data[n])
                ages = [(i + 1 - len(samples)) / NOMINAL_HZ for i in range(len(samples))]
                for axis, line in enumerate(trio):
                    line.set_data(ages, [s[axis] * G_PER_LSB for s in samples])
            plt.pause(0.05)
        plt.close(fig)


def record_with_plot(port, checker, reader, seconds):
    plot = LivePlot(checker.imus)
    finished, closed = threading.Event(), threading.Event()
    errors = []

    def work():
        try:
            record(port, checker, reader, seconds, plot.on_packet, closed)
        except Exception as error:  # handed to the main thread below
            errors.append(error)
        finally:
            finished.set()

    thread = threading.Thread(target=work)
    thread.start()
    try:
        plot.show_until(finished, closed)
    finally:
        closed.set()
        thread.join()
    if errors:
        raise errors[0]


def parse_imus(text):
    imus = sorted({int(c) for c in text if c in "012"})
    if not imus or any(c not in "012," for c in text):
        raise argparse.ArgumentTypeError("use digits 0 to 2, for example 0 or 012")
    return imus


def main():
    parser = argparse.ArgumentParser(description="Phase 0 bench test: checks that no IMU data is lost.")
    parser.add_argument("--port", help="serial port, such as COM5 (default: find the ESP32's native USB port)")
    parser.add_argument("--baud", type=int, default=921600, help="only matters on the UART port (default: 921600)")
    parser.add_argument("--seconds", type=float, default=GATE_SECONDS, help="length of the run (default: 600)")
    parser.add_argument("--imus", type=parse_imus, default=[0, 1, 2], help="which IMUs to stream (default: 012)")
    parser.add_argument("--plot", action="store_true", help="show a live graph; closing it ends the run early")
    args = parser.parse_args()

    try:
        import serial
    except ImportError:
        print("pyserial is missing. Run: pip install -r requirements.txt", file=sys.stderr)
        return 2

    try:
        with open_port(args.port or find_port(), args.baud) as port:
            if not run_self_test(port):
                print("\nFAIL: fix the self-test before streaming.")
                return 1
            print(f"\nStreaming for {args.seconds:g} s. Press Ctrl+C to give up.")
            checker, reader = StreamChecker(args.imus), PacketReader()
            run = record_with_plot if args.plot else record
            run(port, checker, reader, args.seconds)
            return 0 if print_report(checker, reader.damaged, args.seconds) else 1
    except (BenchError, serial.SerialException) as error:
        print(f"Could not run the test: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nStopped early, so there is no result.")
        return 2


if __name__ == "__main__":
    sys.exit(main())
