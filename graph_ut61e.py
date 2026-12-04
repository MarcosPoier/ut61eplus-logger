#!/usr/bin/python3
"""Launch UT61E+ Logger or record timestamped readings from a script."""

import argparse
import math
import sys
import time

from meter import Meter, MeterError
from recording import CsvRecording, Sample


def interval_ms(value):
    try:
        interval = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("Enter an integer interval in milliseconds.") from error
    if interval < 250:
        raise argparse.ArgumentTypeError("The shortest polling interval is 250 ms.")
    return interval


def positive_seconds(value):
    try:
        duration = float(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("Enter a positive duration in seconds.") from error
    if not math.isfinite(duration) or duration <= 0:
        raise argparse.ArgumentTypeError("Enter a positive duration in seconds.")
    return duration


def positive_samples(value):
    result = int(value)
    if result < 1:
        raise argparse.ArgumentTypeError("Enter at least one sample.")
    return result


def record(args):
    with Meter.connect() as meter, CsvRecording(args.output) as log:
        deadline = log.start + args.duration if args.duration is not None else None
        polls = 0
        last = None
        try:
            while deadline is None or time.monotonic() < deadline:
                started = time.monotonic()
                sample = Sample.now(meter.read())
                if deadline is not None and sample.time > deadline:
                    break
                polls += 1
                if not args.skip_repeats or sample.reading != last:
                    log.append(sample)
                    last = sample.reading
                if args.samples is not None and polls >= args.samples:
                    break
                next_poll = started + args.interval / 1000
                if deadline is not None and next_poll >= deadline:
                    time.sleep(max(0, deadline - time.monotonic()))
                    break
                time.sleep(max(0, next_poll - time.monotonic()))
        except KeyboardInterrupt:
            pass
        finally:
            print(f"Saved {log.count} readings to {log.path}", file=sys.stderr)
        return 0 if log.count else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("gui", help="Open the desktop app (default).")
    commands.add_parser("probe", help="Identify the connected UT61E+ and fetch one reading.")
    recorder = commands.add_parser("record", help="Record to a new CSV file.")
    recorder.add_argument("--output", "-o", required=True, help="Path to a new CSV file.")
    recorder.add_argument("--interval", type=interval_ms, default=1000, metavar="MS",
                          help="Polling interval in milliseconds (default 1000, minimum 250).")
    stop = recorder.add_mutually_exclusive_group()
    stop.add_argument("--samples", type=positive_samples, help="Stop after this many meter polls.")
    stop.add_argument("--duration", type=positive_seconds, metavar="SECONDS",
                      help="Stop after this many seconds. With neither limit, use Ctrl+C.")
    recorder.add_argument("--skip-repeats", action="store_true",
                          help="Keep only the first of consecutive identical readings.")
    args = parser.parse_args()

    try:
        if args.command == "probe":
            with Meter.connect() as meter:
                reading = meter.read()
                detail = " ".join(filter(None, (
                    reading.display, reading.unit, reading.mode, reading.component,
                )))
                print(f"UT61E+  •  {detail}  •  {reading.status}")
            return 0
        if args.command == "record":
            return record(args)
        from desktop import run
        return run()
    except (MeterError, OSError) as error:
        print(f"UT61E+: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
