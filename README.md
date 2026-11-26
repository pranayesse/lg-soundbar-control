# LG Soundbar Control

Control an LG Wi-Fi soundbar from your computer, over your local network. No LG app or cloud account needed.

Tested on an **LG SC9S**. Other LG soundbars that work with the LG Sound Bar / "Wi-Fi Speaker" app (S-series, SN/SP/SC models) use the same protocol and should work too.

- **Window:** volume, mute, input, sound mode, subwoofer level, night mode, auto volume, DRC
- **Command line:** `status`, `vol +5`, `input HDMI`, `mode Cinema` and more, for scripts and keyboard shortcuts
- **Tray app:** quick menu and an always-HDMI watchdog. It also has fixes for soundbars that lose the PC's HDMI audio (see [The HDMI dropout problem](#the-hdmi-dropout-problem)). On Windows, **Ctrl+Alt+H** switches to HDMI from anywhere.

## How it works

LG Wi-Fi soundbars listen on **TCP port 9741** for JSON commands encrypted with a fixed AES key. The [`temescal`](https://pypi.org/project/temescal/) library implements that protocol (Home Assistant's LG Soundbar integration uses it too). This project is a GUI, CLI and tray app on top of it.

Your computer and the soundbar must be on the same network.

## Install

You need **Python 3.9+** with Tk.

```bash
git clone https://github.com/pranayesse/lg-soundbar-control.git
cd lg-soundbar-control
python -m pip install -r requirements.txt
```

| OS | Notes |
|---|---|
| Windows | The python.org or Microsoft Store Python includes Tk. Use `py` or `python`. |
| macOS | Use the python.org installer or `brew install python python-tk`. Use `python3`. |
| Linux | `sudo apt install python3-tk` (Debian/Ubuntu), `sudo dnf install python3-tkinter` (Fedora). For the tray icon on GNOME, also install `gir1.2-ayatanaappindicator3-0.1` and the AppIndicator extension. |

## Quick start

```bash
python lg_soundbar.py find      # scan your network for the soundbar
python lg_soundbar.py status    # show volume, input, mode...
python lg_soundbar.py           # open the control window
python lg_soundbar.py tray      # run as a tray icon
```

The first run scans your network and saves the soundbar's address to `settings.json`. To set it yourself, use `--ip 192.168.1.50` or the `LG_SOUNDBAR_IP` environment variable. A DHCP reservation in your router keeps the address from changing.

## Command line

```bash
python lg_soundbar.py status
python lg_soundbar.py vol 30          # absolute
python lg_soundbar.py vol +5          # relative
python lg_soundbar.py mute | unmute | togglemute
python lg_soundbar.py input HDMI      # or Bluetooth, Wi-Fi, "Optical/HDMI ARC"...
python lg_soundbar.py mode Cinema     # or Music, Game, "AI Sound Pro"...
python lg_soundbar.py night on|off
python lg_soundbar.py woofer 3
python lg_soundbar.py raw             # dump everything the soundbar reports
```

Input and mode names match case-insensitively, and partial names work (`input blue`). `status` lists the inputs and modes your soundbar supports.

## Tray app

```bash
python lg_soundbar.py tray            # use pythonw on Windows to hide the console
```

Click the icon to open the controls window. Right-click it for:

- **HDMI In**, an **Input** list, **Volume ±5** and **Mute**
- **Keep HDMI awake (silent signal):** loops a −90 dB sound you can't hear, so the PC never stops its HDMI audio stream
- **Keep PC & screens awake while soundbar is on:** see below
- **Keep on HDMI:** switches the soundbar back to HDMI if it wanders to another input. Choosing another input from this app turns it off so your choice sticks.
- **Open event log:** a record of power, input and signal changes in `soundbar.log`

Settings are saved in `settings.json` next to the script. Set `LG_SOUNDBAR_HOME` to keep them somewhere else.

### Start at login

**Windows:** press Win+R, type `shell:startup` and create a shortcut there with:

```
Target:   C:\path\to\pythonw.exe "C:\path\to\lg_soundbar.py" tray
Start in: C:\path\to\lg-soundbar-control
```

**macOS:** copy [`autostart/com.lgsoundbar.tray.plist`](autostart/com.lgsoundbar.tray.plist) to `~/Library/LaunchAgents/`, edit the two paths, then:

```bash
launchctl load ~/Library/LaunchAgents/com.lgsoundbar.tray.plist
```

**Linux:** copy [`autostart/lg-soundbar.desktop`](autostart/lg-soundbar.desktop) to `~/.config/autostart/` and edit the path.

### Keyboard shortcut for HDMI

- **Windows:** **Ctrl+Alt+H** is built into the tray app.
- **macOS:** create a Shortcuts.app shortcut that runs `python3 /path/to/lg_soundbar.py input HDMI`, then assign it a key.
- **Linux:** add a custom shortcut in your desktop's keyboard settings with the same command.

## The HDMI dropout problem

When a PC is plugged into the soundbar's **HDMI in**, the soundbar is a display as far as the graphics card is concerned. Two things then cut the sound:

1. **Idle audio.** When nothing is playing, the OS stops the HDMI audio stream. The soundbar sees "NO SIGNAL" and may not pick the audio back up until you reselect HDMI. *Keep HDMI awake* fixes this.
2. **Screen-off and sleep.** When the OS turns the screens off, the GPU stops sending to every HDMI output, the soundbar included. *Keep PC & screens awake while soundbar is on* blocks screen-off and sleep, but only while the soundbar is on. Turn the soundbar off and normal power saving comes back. It uses `SetThreadExecutionState` on Windows, `caffeinate` on macOS and `systemd-inhibit` on Linux.

**Still no sound?** Check the output format. On Windows, go to Sound settings → the soundbar device (often called **BD-HTS**) → Properties → Advanced, and pick **24 bit, 48000 Hz**. Some drivers choose 8-channel 192 kHz, which the soundbar may reject.

## Platform support

| Feature | Windows | macOS | Linux |
|---|---|---|---|
| CLI and window | ✅ | ✅ | ✅ |
| Tray icon | ✅ | ⚠️ experimental | ✅ (X11 / AppIndicator) |
| Ctrl+Alt+H hotkey | ✅ | use Shortcuts.app | use desktop shortcuts |
| Keep HDMI awake | ✅ `winsound` | ✅ `afplay` | ✅ `paplay` / `pw-play` / `aplay` |
| Keep screens awake | ✅ | ✅ `caffeinate` | ✅ `systemd-inhibit` |

Development and testing have been on Windows 11. macOS and Linux support is best-effort, and issues and PRs are welcome.

## Limitations

- **No power on or off.** The network protocol has no power command. Use the remote, HDMI-CEC or your TV.
- **Unnamed sound modes.** Some newer modes have no names in `temescal` and show up as "Mode 23" and so on.
- **IPv4 /24 only.** `find` only scans IPv4 /24 networks. Use `--ip` otherwise.

## License

MIT. See [LICENSE](LICENSE). Not affiliated with LG Electronics.
