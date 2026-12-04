"""Timestamped CSV shared by the desktop app and command-line recorder."""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import csv
import os
import time

from meter import Reading

COLUMNS = (
    "Timestamp", "Elapsed_Seconds", "Value", "Unit", "Mode", "Component",
    "Base_Value", "Base_Unit", "Status", "Flags", "Mode_Code", "Range_Code",
)


@dataclass(frozen=True)
class Sample:
    time: float
    timestamp: datetime
    reading: Reading

    @classmethod
    def now(cls, reading):
        return cls(time.monotonic(), datetime.now().astimezone(), reading)


class CsvRecording:
    def __init__(self, path, *, start=None):
        self.path = Path(path)
        self.start = time.monotonic() if start is None else start
        self.count = 0
        self.file = self.path.open("x", newline="", encoding="utf-8")
        try:
            self.writer = csv.writer(self.file)
            self.writer.writerow(COLUMNS)
            self.file.flush()
        except BaseException:
            self.file.close()
            raise

    def append(self, sample):
        measurement = sample.reading
        value = "" if measurement.base_value is None else format(measurement.base_value, "f")
        self.writer.writerow((
            sample.timestamp.isoformat(timespec="milliseconds"),
            f"{sample.time - self.start:.3f}", measurement.display, measurement.unit,
            measurement.mode, measurement.component, value, measurement.base_unit,
            measurement.status, "|".join(measurement.flags), f"0x{measurement.mode_code:02X}",
            f"0x{measurement.range_code:02X}",
        ))
        self.file.flush()
        self.count += 1

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.file.close()


def suggested_path():
    documents = Path(os.environ.get("XDG_DOCUMENTS_DIR", Path.home() / "Documents"))
    name = datetime.now().strftime("UT61E+_%Y-%m-%d_%H-%M-%S.csv")
    return (documents if documents.is_dir() else Path.home()) / name
