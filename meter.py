"""USB transport and display decoding for the UNI-T UT61E+ with a CH9329."""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import errno
import fcntl
from pathlib import Path
import re
import select
import time


# Units as displayed by the UT61E+, indexed by the meter's range byte (minus 0x30).
VOLTAGE = ("V",) * 4
MODES = {
    0x00: ("AC voltage", "V", VOLTAGE),
    0x01: ("AC millivolts", "V", ("mV",)),
    0x02: ("DC voltage", "V", VOLTAGE),
    0x03: ("DC millivolts", "V", ("mV",)),
    0x04: ("Frequency", "Hz", ("Hz", "Hz", "kHz", "kHz", "kHz", "MHz", "MHz", "MHz")),
    0x05: ("Duty cycle", "%", ("%",)),
    0x06: ("Resistance", "Ω", ("Ω", "kΩ", "kΩ", "kΩ", "MΩ", "MΩ", "MΩ")),
    0x07: ("Continuity", "Ω", ("Ω",)),
    0x08: ("Diode", "V", ("V",)),
    0x09: ("Capacitance", "F", ("nF", "nF", "µF", "µF", "µF", "mF", "mF", "mF")),
    0x0C: ("DC microamps", "A", ("µA", "µA")),
    0x0D: ("AC microamps", "A", ("µA", "µA")),
    0x0E: ("DC milliamps", "A", ("mA", "mA")),
    0x0F: ("AC milliamps", "A", ("mA", "mA")),
    0x10: ("DC current", "A", ("A", "A")),
    0x11: ("AC current", "A", ("A", "A")),
    0x12: ("Transistor gain (hFE)", "β", ("β",)),
    0x14: ("Non-contact voltage", "", ("",)),
    0x18: ("Low-pass AC voltage", "V", VOLTAGE),
    0x19: ("AC+DC voltage", "V", VOLTAGE),
}
PREFIX_EXPONENTS = {"n": -9, "µ": -6, "m": -3, "k": 3, "M": 6}
HEADER = b"\xab\xcd"
MODEL = b"UT61E+"
CABLE_ID = "HID_ID=0003:00001A86:0000E429"
READ_TIMEOUT = 0.7
NUMERIC_DISPLAY = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)")


class MeterError(Exception):
    pass


@dataclass(frozen=True)
class Reading:
    display: str
    unit: str
    mode: str
    base_value: Decimal | None
    base_unit: str
    status: str
    flags: tuple[str, ...]
    component: str
    mode_code: int
    range_code: int

    @property
    def series(self):
        # Held, relative and stored extrema should never share statistics with live readings.
        modifiers = ("REL", "HOLD", "MIN", "MAX", "P-MIN", "P-MAX")
        return self.mode_code, tuple(flag for flag in self.flags if flag in modifiers)


def decode_reading(data):
    mode, range_code = data[:2]
    display = data[2:9].decode("ascii", errors="replace").replace(" ", "").strip("\x00")
    mode_name, base_unit, units = MODES.get(mode, (f"Mode 0x{mode:02X}", "", ()))
    range_index = range_code - 0x30
    # For a fixed-unit function the unit is independent of range.
    fixed_unit = len(set(units)) == 1
    unit_known = fixed_unit or 0 <= range_index < len(units)
    unit = (units[0] if fixed_unit else units[range_index]) if unit_known else ""
    flags_a, flags_b, flags_c = data[11:14]
    flags = tuple(name for bits, mask, name in (
        (flags_b ^ 4, 4, "AUTO"),
        (flags_a, 2, "HOLD"), (flags_a, 1, "REL"),
        (flags_a, 4, "MIN"), (flags_a, 8, "MAX"),
        (flags_c, 2, "P-MIN"), (flags_c, 4, "P-MAX"),
        (flags_b, 1, "High voltage"), (flags_b, 2, "Low battery"),
    ) if bits & mask)
    component = ("AC" if flags_c & 8 else "DC") if mode == 0x19 else ""
    value = None
    if display.upper().replace(".", "") in {"OL", "-OL", "+OL"}:
        status = "overload"
    elif mode == 0x14:
        status = "ncv"
    elif mode not in MODES:
        status = "unknown_mode"
    elif not unit_known:
        status = "unknown_range"
    else:
        try:
            if not NUMERIC_DISPLAY.fullmatch(display):
                raise InvalidOperation
            value = Decimal(display)
            if unit != base_unit:
                value = value.scaleb(PREFIX_EXPONENTS[unit[0]])
            status = "ok"
        except InvalidOperation:
            value = None
            status = "meter_message"
    return Reading(display, unit, mode_name, value, base_unit, status,
                   flags, component, mode, range_code)


class FrameBuffer:
    def __init__(self):
        self.pending = bytearray()

    def feed(self, data):
        self.pending.extend(data)
        while self.pending:
            start = self.pending.find(HEADER)
            if start < 0:
                self.pending[:] = self.pending[-1:] if self.pending[-1] == HEADER[0] else b""
                return
            del self.pending[:start]
            if len(self.pending) < 3:
                return
            length = self.pending[2]
            if not 3 <= length <= 64:
                del self.pending[0]
                continue
            end = 3 + length
            if len(self.pending) < end:
                return
            frame = self.pending[:end]
            if sum(frame[:-2]) != int.from_bytes(frame[-2:], "big"):
                del self.pending[0]
                continue
            del self.pending[:end]
            yield bytes(frame[3:-2])


def cable_paths():
    for device in sorted(Path("/sys/class/hidraw").glob("hidraw*")):
        try:
            properties = (device / "device/uevent").read_text().splitlines()
        except (FileNotFoundError, PermissionError):
            continue
        if CABLE_ID in properties:
            yield Path("/dev") / device.name


class Meter:
    def __init__(self, device):
        self.device = device
        self.buffer = FrameBuffer()
        self.poller = select.poll()
        self.poller.register(device, select.POLLIN)

    @classmethod
    def connect(cls):
        paths = list(cable_paths())
        if not paths:
            raise MeterError("Connect the UT61E+ USB cable.")
        if len(paths) > 1:
            raise MeterError("More than one CH9329 cable is visible. Leave only the UT61E+ cable connected.")
        try:
            device = paths[0].open("r+b", buffering=0)
        except PermissionError as error:
            raise MeterError("USB access denied. See USB permissions in the README.") from error
        try:
            try:
                fcntl.flock(device, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise MeterError("The meter cable is in use. Close the other logger first.") from error
            meter = cls(device)
            name = meter.request(0x5F, lambda payload: payload[0] != 0xFF and len(payload) != 14)
            if name.rstrip(b"\x00 ") != MODEL:
                raise MeterError(f"Expected a UT61E+, received {name.decode('ascii', errors='replace')!r}.")
            return meter
        except BaseException:
            device.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.device.close()

    def request(self, command, accept):
        payload = HEADER + bytes((3, command))
        payload += sum(payload).to_bytes(2, "big")
        report = bytes((0, len(payload))) + payload.ljust(63, b"\0")
        try:
            if self.device.write(report) != len(report):
                raise MeterError("Incomplete write to the USB cable.")
            deadline = time.monotonic() + READ_TIMEOUT
            while time.monotonic() < deadline:
                remaining_ms = max(1, round((deadline - time.monotonic()) * 1000))
                events = self.poller.poll(remaining_ms)
                if not events:
                    break
                if events[0][1] & (select.POLLERR | select.POLLHUP | select.POLLNVAL):
                    raise MeterError("The meter cable disconnected.")
                incoming = self.device.read(64)
                if not incoming:
                    raise MeterError("The meter cable disconnected.")
                length = incoming[0]
                if not 1 <= length <= len(incoming) - 1:
                    continue
                accepted = None
                for reply in self.buffer.feed(incoming[1:1 + length]):
                    if accept(reply):
                        accepted = reply
                if accepted is not None:
                    return accepted
        except OSError as error:
            if error.errno in {errno.ENODEV, errno.ENXIO, errno.EIO, errno.EPIPE}:
                raise MeterError("The meter cable disconnected.") from error
            raise
        if command in {0x5E, 0x5F}:
            raise MeterError("The meter did not reply. Turn it on and check the USB symbol on its display.")
        raise MeterError("The meter did not acknowledge the control. Check its display before trying again.")

    def read(self):
        return decode_reading(self.request(0x5E, lambda payload: len(payload) == 14))

    def press(self, command):
        self.request(command, lambda payload: payload == b"\xff\x00")
