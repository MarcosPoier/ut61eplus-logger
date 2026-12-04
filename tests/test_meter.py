import csv
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from meter import FrameBuffer, decode_reading
from recording import CsvRecording, Sample


def packet(payload):
    frame = b"\xab\xcd" + bytes((len(payload) + 2,)) + payload
    return frame + sum(frame).to_bytes(2, "big")


def measurement(mode, range_code, display, flags=b"000"):
    return bytes((mode, range_code)) + display.rjust(7).encode("ascii") + b"\x00\x00" + flags


class MeterTests(unittest.TestCase):
    def test_fragmented_packets_recover_after_a_bad_checksum(self):
        buffer = FrameBuffer()
        ack = packet(b"\xff\x00")
        bad = ack[:-1] + b"\x00"
        name = packet(b"UT61E+")
        self.assertEqual(list(buffer.feed(b"noise" + bad + ack[:1])), [])
        self.assertEqual(list(buffer.feed(ack[1:] + name[:8])), [b"\xff\x00"])
        self.assertEqual(list(buffer.feed(name[8:])), [b"UT61E+"])

    def test_scales_by_function_and_range(self):
        for mode, range_code, displayed, unit, base in (
            (0x00, 0x30, "0.1839", "V", "0.1839"),
            (0x03, 0x30, "-21.24", "mV", "-0.02124"),
            (0x06, 0x31, "1.0200", "kΩ", "1020.0"),
            (0x06, 0x34, "1.0200", "MΩ", "1020000"),
            (0x09, 0x30, "22.00", "nF", "0.00000002200"),
            (0x0C, 0x31, "2200.0", "µA", "0.0022000"),
            (0x04, 0x36, "10.2", "MHz", "10200000"),
            (0x05, 0x30, "50.0", "%", "50.0"),
        ):
            with self.subTest(mode=mode, range_code=range_code):
                reading = decode_reading(measurement(mode, range_code, displayed))
                self.assertEqual(reading.unit, unit)
                self.assertEqual(reading.base_value, Decimal(base))

    def test_special_displays_and_flags(self):
        for mode, range_code, display, status in (
            (0x06, 0x30, "O.L", "overload"),
            (0x06, 0x3A, "5.0", "unknown_range"),
            (0x14, 0x30, "---", "ncv"),
            (0x00, 0x30, "CUT", "meter_message"),
            (0x03, 0x30, "1e655", "meter_message"),
            (0xFF, 0x30, "10.1", "unknown_mode"),
        ):
            with self.subTest(display=display):
                reading = decode_reading(measurement(mode, range_code, display))
                self.assertEqual(reading.status, status)
                self.assertIsNone(reading.base_value)
        reading = decode_reading(measurement(0x19, 0x30, "0", b"3" + b"7" + b"8"))
        self.assertEqual(reading.component, "AC")
        self.assertEqual(reading.flags, ("HOLD", "REL", "High voltage", "Low battery"))

    def test_csv_preserves_overload_time_and_existing_files(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "capture.csv"
            stamp = datetime.now().astimezone()
            original = decode_reading(measurement(0x06, 0x30, "O.L"))
            with CsvRecording(path, start=2.5) as recording:
                recording.append(Sample(3.25, stamp, original))
                with path.open(newline="", encoding="utf-8") as source:
                    row = next(csv.DictReader(source))
                self.assertEqual(row["Elapsed_Seconds"], "0.750")
                self.assertEqual(row["Timestamp"], stamp.isoformat(timespec="milliseconds"))
                self.assertEqual(row["Value"], "O.L")
                self.assertEqual(row["Base_Value"], "")
                self.assertEqual(row["Status"], "overload")
            with self.assertRaises(FileExistsError):
                CsvRecording(path)


if __name__ == "__main__":
    unittest.main()
