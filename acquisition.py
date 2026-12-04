"""Run USB I/O outside the GTK event loop."""

from queue import Empty, Queue
from threading import Event, Thread
import time

from meter import Meter, MeterError
from recording import Sample


class Acquisition:
    def __init__(self, interval):
        self.interval = interval
        self.events = Queue()
        self.commands = Queue(maxsize=1)
        self.stop = Event()
        self.wake = Event()
        self.thread = Thread(target=self.run, name="UT61E+ USB", daemon=True)

    def run(self):
        try:
            while not self.stop.is_set():
                try:
                    with Meter.connect() as meter:
                        self.poll(meter)
                except (MeterError, OSError) as error:
                    self.events.put(("waiting", str(error)))
                    self.stop.wait(1.5)
        finally:
            self.events.put(("stopped", None))

    def poll(self, meter):
        connection = object()
        while not self.stop.is_set():
            self.wake.clear()
            started = time.monotonic()
            sample = Sample.now(meter.read())
            self.events.put(("reading", (connection, sample)))
            try:
                target, command = self.commands.get_nowait()
            except Empty:
                pass
            else:
                if target is connection and not self.stop.is_set():
                    self.send(meter, command)
                    # Mode changes may temporarily blank the LCD while the meter settles.
                    self.stop.wait(0.45)
            if not self.stop.is_set():
                self.wake.wait(max(0, started + self.interval - time.monotonic()))

    def send(self, meter, command):
        message = None
        try:
            meter.press(command)
        except (MeterError, OSError) as error:
            message = str(error)
        finally:
            self.events.put(("command", message))
