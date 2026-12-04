"""GTK dashboard for the UT61E+."""

from collections import deque
from pathlib import Path
from queue import Empty, Full

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

from acquisition import Acquisition
import chart
from recording import CsvRecording, suggested_path

APP_ID = "io.github.MarcosPoier.UT61EPlus"
INTERVALS = (0.25, 0.5, 1, 2, 5)
WINDOWS = (30, 120, 300)
CONTROLS = (
    ("hold", "Hold", 0x4A), ("range", "Range", 0x46), ("auto", "Auto range", 0x47),
    ("select", "Select", 0x4C), ("hz", "Hz / %", 0x49), ("rel", "Relative", 0x48),
    ("light", "Backlight", 0x4B), ("minmax", "Max / Min", 0x41),
    ("exit-minmax", "Exit Max / Min", 0x42), ("peak", "Peak Max / Min", 0x4D),
    ("exit-peak", "Exit Peak Max / Min", 0x4E),
)

CSS = b"""
.workspace { padding: 18px 22px 16px; }
.readout { padding: 14px 20px; background-color: alpha(@accent_color, 0.07); }
.reading { font-family: monospace; font-size: 52px; font-weight: 700; }
.unit { font-size: 25px; font-weight: 600; }
.live { color: @success_color; font-weight: 700; }
.recording { color: @error_color; font-weight: 700; }
.toolbar { padding: 12px 13px 9px; }
.numbers { padding: 9px 14px 11px; }
.table-row { padding: 6px 13px; }
.table-head { padding: 7px 13px; font-weight: 600; }
.stat { font-family: monospace; font-size: 14px; font-weight: 700; }
"""


def box(vertical=False, spacing=0, *children):
    orientation = Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL
    widget = Gtk.Box(orientation=orientation, spacing=spacing)
    for child in children:
        widget.append(child)
    return widget


def label(title="", *classes, align=0):
    widget = Gtk.Label(label=title, xalign=align)
    for name in classes:
        widget.add_css_class(name)
    return widget


def button(title, callback, style=None):
    widget = Gtk.Button(label=title)
    widget.connect("clicked", callback)
    if style:
        widget.add_css_class(style)
    return widget


class LoggerWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="UT61E+ Logger", default_width=1050,
                         default_height=690)
        self.graph_sample = None
        self.history = deque()
        self.recent = deque()
        self.acquisition = None
        self.recording = None
        self.last_folder = suggested_path().parent
        self.last_recorded = None
        self.connected = False
        self.connection = None
        self.command_pending = False
        self.path_dialog = None
        self.seconds = WINDOWS[0]
        self.traces = {}
        self.dark = Adw.StyleManager.get_default()

        for name, _, command in CONTROLS:
            self.add_window_action(name, lambda action, param, code=command: self.press(code))
        self.add_window_action("clear", lambda *_: self.clear())
        self.add_window_action("snapshot", lambda *_: self.export_csv())
        self.add_window_action("chart", lambda *_: self.export_chart())
        self.add_window_action("folder", lambda *_: self.open_folder())

        self.overlay = Adw.ToastOverlay()
        self.set_content(self.overlay)
        view = Adw.ToolbarView()
        self.overlay.set_child(view)
        view.add_top_bar(self.header())

        work = box(True, 14)
        work.add_css_class("workspace")
        view.set_content(work)
        work.append(self.readout())
        panels = box(False, 14, self.chart_panel(), self.history_panel())
        panels.set_vexpand(True)
        work.append(panels)

        self.footer = label("", "dim-label")
        self.footer.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        work.append(self.footer)
        self.refresh_actions()
        self.start_usb()
        app.set_accels_for_action("win.hold", ["<Control>h"])
        self.source = GLib.timeout_add(70, self.receive)
        self.connect("close-request", self.on_close)

    def add_window_action(self, name, callback):
        action = Gio.SimpleAction.new(name, None)
        action.connect("activate", callback)
        self.add_action(action)

    def menu(self, title, entries, icon=None):
        model = Gio.Menu()
        for section in entries:
            items = Gio.Menu()
            for name, action in section:
                items.append(name, f"win.{action}")
            model.append_section(None, items)
        widget = Gtk.MenuButton(menu_model=model, tooltip_text=title)
        if icon:
            widget.set_icon_name(icon)
        else:
            widget.set_label(title)
        return widget

    def header(self):
        bar = Adw.HeaderBar()
        bar.set_title_widget(Adw.WindowTitle(title="UT61E+ Logger"))
        self.connection_button = button("Connect", self.toggle_connection)
        bar.pack_start(self.connection_button)
        self.record_button = button("Start recording", self.toggle_recording, "suggested-action")
        bar.pack_end(self.menu("More options", (
            (("Export recent readings…", "snapshot"), ("Save chart as PNG…", "chart"),
             ("Open recording folder", "folder")),
            (("Clear chart and recent readings", "clear"),),
        ), icon="open-menu-symbolic"))
        bar.pack_end(self.record_button)
        return bar

    def readout(self):
        panel = box(False, 20)
        panel.add_css_class("card")
        panel.add_css_class("readout")

        self.mode = label("Waiting for meter", "title-4")
        self.display = label("—", "reading")
        self.unit = label("", "unit")
        reading_line = box(False, 12, self.display, self.unit)
        self.unit.set_valign(Gtk.Align.CENTER)
        self.flags = label("", "dim-label")
        self.flags.set_wrap(True)
        lhs = box(True, 0, self.mode, reading_line, self.flags)
        lhs.set_hexpand(True)
        panel.append(lhs)

        self.status = label("Connecting…", align=1)
        self.details = label("", "dim-label", align=1)
        self.details.set_wrap(True)
        self.details.set_max_width_chars(43)
        self.details.set_justify(Gtk.Justification.RIGHT)
        self.hold = Gtk.Button(label="Hold", action_name="win.hold")
        self.range = Gtk.Button(label="Range", action_name="win.range")
        rest = [[(title, name) for name, title, _ in CONTROLS[2:7]],
                [(title, name) for name, title, _ in CONTROLS[7:]]]
        self.meter_menu = self.menu("Meter controls", rest)
        meter_actions = box(False, 6, self.hold, self.range, self.meter_menu)
        meter_actions.set_halign(Gtk.Align.END)
        rhs = box(True, 7, self.status, self.details, meter_actions)
        rhs.set_valign(Gtk.Align.CENTER)
        panel.append(rhs)
        return panel

    def chart_panel(self):
        panel = box(True, 0)
        panel.add_css_class("card")
        panel.set_hexpand(True)

        title = label("Live chart", "title-4")
        title.set_hexpand(True)
        self.window_choice = Gtk.DropDown.new_from_strings(["30 seconds", "2 minutes", "5 minutes"])
        self.window_choice.set_tooltip_text("Chart time window")
        self.window_choice.connect("notify::selected", self.on_window)
        self.interval_choice = Gtk.DropDown.new_from_strings(["250 ms", "500 ms", "1 s", "2 s", "5 s"])
        self.interval_choice.set_selected(2)
        self.interval_choice.set_tooltip_text("Polling interval")
        self.interval_choice.connect("notify::selected", self.on_interval)
        controls = box(False, 8, title, label("Poll every", "dim-label"), self.interval_choice,
                       self.window_choice)
        controls.add_css_class("toolbar")
        panel.append(controls)

        self.canvas = Gtk.DrawingArea(content_width=460, content_height=210, vexpand=True)
        self.canvas.set_draw_func(self.draw_chart)
        panel.append(self.canvas)
        panel.append(Gtk.Separator())
        self.stat_labels = []
        summary = Gtk.Box(homogeneous=True)
        summary.add_css_class("numbers")
        for title in ("Minimum", "Average", "Maximum"):
            value = label("—", "stat")
            self.stat_labels.append(value)
            summary.append(box(True, 3, label(title, "dim-label"), value))
        panel.append(summary)
        return panel

    def history_panel(self):
        panel = box(True)
        panel.add_css_class("card")
        panel.set_size_request(272, -1)
        title = label("Recent readings", "title-4")
        title.set_hexpand(True)
        head = box(False, 6, title)
        head.add_css_class("toolbar")
        panel.append(head)

        header = self.table_row("Time", "Reading", "table-head")
        panel.append(header)
        panel.append(Gtk.Separator())
        self.empty_row = label("No readings yet", "dim-label", "table-row")
        panel.append(self.empty_row)
        self.rows = box(True)
        scroller = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroller.set_child(self.rows)
        panel.append(scroller)
        self.skip = Gtk.CheckButton(label="Skip repeats in recordings")
        self.skip.set_tooltip_text("Keep the first of consecutive identical readings in the CSV")
        self.skip.set_margin_start(10)
        self.skip.set_margin_bottom(7)
        panel.append(Gtk.Separator())
        panel.append(self.skip)
        return panel

    def table_row(self, first, second, style):
        lhs = label(first)
        lhs.set_hexpand(True)
        rhs = label(second, align=1)
        row = box(False, 8, lhs, rhs)
        row.add_css_class(style)
        return row

    def start_usb(self):
        self.acquisition = Acquisition(INTERVALS[self.interval_choice.get_selected()])
        self.acquisition.thread.start()
        self.connection_button.set_label("Disconnect")
        self.status.set_text("Connecting…")
        self.details.set_text("")
        if self.history and self.history[-1] is not None:
            self.history.append(None)

    def toggle_connection(self, _button):
        if self.acquisition is None:
            self.start_usb()
        else:
            self.connection_button.set_sensitive(False)
            self.acquisition.stop.set()
            self.acquisition.wake.set()
            self.pause_readout("Disconnected", "Select Connect to resume.")
        self.refresh_actions()

    def pause_readout(self, status, detail):
        self.connected = False
        self.command_pending = False
        self.last_recorded = None
        self.status.remove_css_class("live")
        self.status.set_text(status)
        self.details.set_text(detail)
        self.mode.set_text("Meter offline")
        self.display.set_text("—")
        self.unit.set_text("")
        self.flags.set_text("")
        if self.history and self.history[-1] is not None:
            self.history.append(None)
        self.refresh_actions()

    def on_interval(self, *_args):
        if self.acquisition:
            self.acquisition.interval = INTERVALS[self.interval_choice.get_selected()]
            self.acquisition.wake.set()

    def on_window(self, *_args):
        self.seconds = WINDOWS[self.window_choice.get_selected()]
        self.update_chart()

    def press(self, code):
        if self.acquisition and self.connected and not self.command_pending:
            try:
                self.acquisition.commands.put_nowait((self.connection, code))
            except Full:
                return
            self.command_pending = True
            self.acquisition.wake.set()
            self.refresh_actions()

    def receive(self):
        if self.acquisition is None:
            return GLib.SOURCE_CONTINUE
        try:
            while True:
                kind, data = self.acquisition.events.get_nowait()
                if kind == "stopped":
                    self.acquisition = None
                    self.connection_button.set_sensitive(True)
                    self.connection_button.set_label("Connect")
                    break
                if self.acquisition.stop.is_set():
                    continue
                if kind == "waiting":
                    self.pause_readout("Waiting for meter", data)
                elif kind == "command":
                    self.command_pending = False
                    if data:
                        self.toast(data)
                elif kind == "reading":
                    self.connection, sample = data
                    self.update_readout(sample)
        except Empty:
            pass
        self.refresh_actions()
        return GLib.SOURCE_CONTINUE

    def update_readout(self, sample):
        self.connected = True
        self.graph_sample = sample
        reading = sample.reading
        mode = reading.mode + (f" · {reading.component} component" if reading.component else "")
        self.mode.set_text(mode)
        self.display.set_text(reading.display or "—")
        self.unit.set_text(reading.unit)
        self.status.set_text("●  Live over USB")
        self.status.add_css_class("live")
        self.details.set_text("")
        flags = list(reading.flags)
        if reading.status == "overload":
            flags.insert(0, "Over range")
        elif reading.status == "unknown_range":
            flags.insert(0, "Unrecognized range")
        elif reading.status == "unknown_mode":
            flags.insert(0, "Unrecognized mode")
        self.flags.set_text("  ·  ".join(flags))
        self.hold.set_label("Release hold" if "HOLD" in flags else "Hold")

        # Keep only enough data for the largest chart window.
        self.history.append(sample)
        while self.history[0] is None or self.history[0].time < sample.time - max(WINDOWS):
            self.history.popleft()
        self.empty_row.set_visible(False)
        stamp = sample.timestamp.strftime("%H:%M:%S.%f")[:-3]
        displayed = " ".join(filter(None, (reading.display, reading.unit)))
        row = self.table_row(stamp, displayed or "—", "table-row")
        row.set_tooltip_text(mode)
        if len(self.recent) >= 60:
            self.rows.remove(self.rows.get_last_child())
            self.recent.popleft()
        self.rows.prepend(row)
        self.recent.append(sample)
        self.update_chart()

        if self.recording and sample.time >= self.recording.start:
            if not self.skip.get_active() or reading != self.last_recorded:
                try:
                    self.recording.append(sample)
                    self.last_recorded = reading
                except OSError as error:
                    self.finish_recording(error)
        self.update_footer()

    def update_chart(self):
        self.traces = chart.traces(self.history, self.graph_sample, self.seconds) if self.graph_sample else {}
        stats = None
        if self.graph_sample:
            reading = self.graph_sample.reading
            stats = chart.summarize(self.traces[reading.component])
            suffix = f" {reading.base_unit}" if reading.base_unit else ""
        for index, widget in enumerate(self.stat_labels):
            widget.set_text(chart.number(stats[index]) + suffix if stats else "—")
        self.canvas.queue_draw()

    def draw_chart(self, _canvas, ctx, width, height):
        chart.draw(ctx, width, height, self.graph_sample, self.traces, self.seconds, self.dark.get_dark())

    def clear(self):
        self.history.clear()
        self.recent.clear()
        while row := self.rows.get_first_child():
            self.rows.remove(row)
        self.empty_row.set_visible(True)
        self.graph_sample = None
        self.update_chart()
        self.refresh_actions()

    def refresh_actions(self):
        for name, _, _ in CONTROLS:
            self.lookup_action(name).set_enabled(self.connected and not self.command_pending)
        self.meter_menu.set_sensitive(self.connected and not self.command_pending)
        self.lookup_action("snapshot").set_enabled(bool(self.recent))
        self.lookup_action("clear").set_enabled(bool(self.recent))
        self.lookup_action("chart").set_enabled(any(point for points in self.traces.values() for point in points))
        self.record_button.set_sensitive(self.recording is not None or self.connected)

    def choose_path(self, title, proposed, callback):
        if self.path_dialog:
            return
        dialog = Gtk.FileDialog(title=title, initial_name=proposed.name,
                                initial_folder=Gio.File.new_for_path(str(proposed.parent)))
        self.path_dialog = dialog

        def chosen(source, result):
            self.path_dialog = None
            try:
                location = source.save_finish(result)
            except GLib.Error as error:
                if not error.matches(Gtk.DialogError.quark(), Gtk.DialogError.DISMISSED):
                    self.toast(error.message)
                return
            path = location.get_path()
            if path is None:
                self.toast("Choose a local file.")
                return
            try:
                callback(Path(path))
            except (OSError, cairo.Error) as error:
                self.toast(str(error))

        dialog.save(self, None, chosen)

    def toggle_recording(self, _button):
        if self.recording:
            self.finish_recording()
        else:
            self.choose_path("Record readings to CSV", suggested_path(), self.start_recording)

    def start_recording(self, path):
        self.recording = CsvRecording(path)
        self.last_folder = path.parent
        self.last_recorded = None
        self.record_button.set_label("Stop recording")
        self.record_button.remove_css_class("suggested-action")
        self.record_button.add_css_class("destructive-action")
        self.footer.add_css_class("recording")
        self.update_footer()
        self.refresh_actions()

    def finish_recording(self, error=None):
        log = self.recording
        self.recording = None
        try:
            log.file.close()
        except OSError as close_error:
            error = error or close_error
        self.record_button.set_label("Start recording")
        self.record_button.remove_css_class("destructive-action")
        self.record_button.add_css_class("suggested-action")
        self.footer.remove_css_class("recording")
        self.update_footer()
        self.refresh_actions()
        if error:
            self.toast(f"Recording stopped: {error}")
        else:
            self.toast(f"Saved {log.count} readings to {log.path.name}")

    def update_footer(self):
        if self.recording:
            log = self.recording
            self.footer.set_text(f"●  Recording   {log.count:,} rows  ·  {log.path}")
        else:
            self.footer.set_text("CSV recording off")

    def export_csv(self):
        samples = tuple(self.recent)
        target = suggested_path()
        target = target.with_stem(target.stem + "_recent")

        def save(path):
            with CsvRecording(path, start=samples[0].time) as output:
                for sample in samples:
                    output.append(sample)
            self.toast(f"Exported {len(samples)} readings to {path.name}")

        self.choose_path("Export recent readings", target, save)

    def export_chart(self):
        latest, points, seconds = self.graph_sample, self.traces, self.seconds

        def save(path):
            with cairo.ImageSurface(cairo.FORMAT_RGB24, 1100, 520) as surface:
                ctx = cairo.Context(surface)
                ctx.set_source_rgb(1, 1, 1)
                ctx.paint()
                ctx.translate(12, 29)
                chart.draw(ctx, 1076, 479, latest, points, seconds)
                ctx.set_source_rgb(0.18, 0.23, 0.29)
                ctx.set_font_size(16)
                stamp = latest.timestamp.strftime("%Y-%m-%d %H:%M:%S %Z")
                chart.text(ctx, f"UT61E+  ·  {latest.reading.mode}  ·  {stamp}", 14, -4)
                with path.open("xb") as stream:
                    surface.write_to_png(stream)
            self.toast(f"Saved chart to {path.name}")

        self.choose_path("Save chart as PNG", suggested_path().with_suffix(".png"), save)

    def open_folder(self):
        launcher = Gtk.FileLauncher(file=Gio.File.new_for_path(str(self.last_folder)))

        def opened(source, result):
            try:
                source.launch_finish(result)
            except GLib.Error as error:
                self.toast(error.message)

        launcher.launch(self, None, opened)

    def toast(self, message):
        self.overlay.add_toast(Adw.Toast(title=GLib.markup_escape_text(message)))

    def on_close(self, *_args):
        GLib.source_remove(self.source)
        if self.acquisition:
            self.acquisition.stop.set()
            self.acquisition.wake.set()
            self.acquisition.thread.join(timeout=1.6)
        if self.recording:
            self.finish_recording()
        return False


class LoggerApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID)

    def do_activate(self):
        if self.props.active_window:
            self.props.active_window.present()
            return
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )
        window = LoggerWindow(self)
        window.update_footer()
        window.present()


def run():
    return LoggerApp().run([])
