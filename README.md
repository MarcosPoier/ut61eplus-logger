# UT61E+ Logger

Linux desktop and command-line logging for the UNI-T UT61E+ with a WCH CH9329 USB cable (USB ID `1a86:e429`, tested with the UT-D09A). The app identifies the meter over USB before reading from it.

## Get started

Clone the repository and run commands from its directory. Python 3.10 or later is required.

```sh
git clone https://github.com/MarcosPoier/ut61eplus-logger.git
cd ut61eplus-logger
./graph_ut61e.py probe
```

See [USB permissions](#usb-permissions) if the probe reports access denied. For the graphical app, install the [desktop dependencies](#install-on-fedora).

## Use the desktop app

Run `./graph_ut61e.py` from the project directory or open **UT61E+ Logger** from the application menu after installing the launcher. Turn on the meter and make sure its USB symbol is visible. If needed, hold the meter's **Hz% / USB** button to enable data transmission.

The app connects automatically. It shows the meter's reading, unit and flags, a rolling chart, and the latest 60 readings. The poll interval is initially one second and can be changed on the chart. Polling faster can capture repeated LCD values. The chart and its min/average/max show the current measurement function for the selected time window in base units. When AC+DC alternates between components, the chart plots them separately and the statistics follow the displayed component.

- Use **Start recording** to choose a new CSV file. **Stop recording** closes it. Each reading is written as it arrives. With **Skip repeats in recordings** selected, consecutive identical readings are saved once.
- The top-right menu can export the recent table as CSV, save the current chart as PNG, open the last recording folder, or clear the on-screen history. Clearing the view leaves existing CSV files intact.
- **Hold**, **Range**, and **Meter controls** send commands to the meter. Available meter functions depend on its physical dial position. Select **Auto range** to leave manual range.
- If the connection drops, the live reading clears and the app tries to reconnect. An open recording resumes when readings return, with the time gap visible in its timestamps. For long captures, hold **SELECT** while turning on the UT61E+ to disable the meter's automatic power-off for that session.

## Automate a recording

Close or disconnect the desktop app to free the cable before using the CLI. The CLI uses the Python standard library and works without a desktop session.

```sh
ut61eplus probe
ut61eplus record --output startup.csv --interval 500 --duration 60
ut61eplus record --output sweep.csv --samples 30
```

Use `./graph_ut61e.py` in this directory if the `ut61eplus` command isn't installed. Omit both limits to capture until Ctrl+C. `--skip-repeats` keeps the first of consecutive identical readings. `--samples` counts meter polls. The CLI reports a meter/USB failure with a nonzero exit status and keeps the partial CSV. Both entry points refuse to overwrite a file.

CSV files use UTF-8, a decimal point, and comma-separated columns. `Timestamp` is local ISO 8601 with an offset. `Elapsed_Seconds` uses the monotonic clock. `Value` and `Unit` reflect the meter display, including text such as `OL`. Use `Base_Value` and `Base_Unit` for calculations across automatic range changes. `Status` identifies non-numeric readings, which have a blank `Base_Value`. `Mode`, `Component`, and `Flags` distinguish measurement functions, alternating AC/DC components, and meter states such as HOLD. Earlier CSV files from this project remain readable in a spreadsheet.

## Install on Fedora

The desktop app uses Python 3, PyGObject, Cairo, GTK 4.10 or newer, and libadwaita 1.4 or newer.

```sh
sudo dnf install python3-gobject python3-cairo gtk4 libadwaita
mkdir -p ~/.local/bin ~/.local/share/applications
ln -s "$(realpath graph_ut61e.py)" ~/.local/bin/ut61eplus
install -m 644 io.github.MarcosPoier.UT61EPlus.desktop ~/.local/share/applications/
```

Run those commands from the project directory. Make sure `~/.local/bin` is on the desktop's PATH or set the launcher's `Exec` to the absolute path of `graph_ut61e.py`.

### USB permissions

Use an active local desktop session. If `ut61eplus probe` says access is denied, a system administrator can install the following line in `/etc/udev/rules.d/70-ut61eplus-uaccess.rules` and then reload the rules with `sudo udevadm control --reload-rules`. Unplug and reconnect the cable.

```udev
SUBSYSTEM=="hidraw", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="e429", TAG+="uaccess"
```

If Linux cannot see the cable while a virtual machine is running, check whether the VM has captured it. This implementation targets the CH9329 cable. The CP2110 USB cable and Bluetooth adapters need different transports.

## References

- [UNI-T UT61E+ Software Instruction V2.02](https://meters.uni-trend.com/download/ut61e-software-instruction-v2-02/)
- [UNI-T UT61+ product page and user manual](https://meters.uni-trend.com/product/ut61plus-series/)
- [UT61E+ protocol notes, including CH9329 framing](https://github.com/antoinecellerier/dmm-tools/blob/main/docs/research/ut61eplus/reverse-engineered-protocol.md)

## License

This project is available under the [MIT License](LICENSE).
