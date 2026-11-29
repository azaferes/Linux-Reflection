<p align="center"><img src="linux_reflector/icons/icon-256.png" width="128" alt="Linux Reflector icon"></p>

# Linux Reflector

**Mirror your iPhone screen on your Linux PC, wirelessly.**

Linux Reflector turns your computer into an AirPlay receiver. Your iPhone sends its screen and sound over Wi-Fi to a floating, iPhone-shaped window on your desktop. There is no cable, and nothing to install on the iPhone.

## Features

- **Wireless.** Uses AirPlay screen mirroring over your Wi-Fi network. No USB cable.
- **Picture and sound.** Smooth video, with the iPhone's audio played on the PC.
- **iPhone-shaped window.** Frameless and rounded, with your model's notch or Dynamic Island. It stays on top, turns when you rotate the phone, and can be resized.
- **Screenshots.** Save the current screen as a PNG.
- **Picture quality.** Ask the iPhone for 1080p, 1440p or 2160p.
- **Works on X11 and Wayland.**

## Requirements

- Linux on x86_64 or aarch64 with glibc: Fedora, Ubuntu, Debian, Arch, openSUSE and distributions based on them
- Python 3.11 or newer (the installer picks a suitable one)
- An iPhone and the PC on the **same Wi-Fi network** (not a guest network)

## Install

Download the project (`git clone` or the ZIP), then:

```bash
cd linux-reflector
./install.sh
```

The installer uses `apt`, `dnf`, `pacman` or `zypper` (and asks for `sudo`) to install the system libraries, then sets up a Python environment and an application menu entry for your user only. It needs an internet connection.

## Use

1. Start **Linux Reflector** from your application menu (or run `./run.sh` in the project folder).
2. On the iPhone, open **Control Center → Screen Mirroring** and choose your PC.

The iPhone screen appears in the window. Stop mirroring on the iPhone to disconnect.

### Using the window

| Action | How |
|---|---|
| Move | Drag the window |
| Resize | `Ctrl` + mouse wheel, or `Ctrl` + `+` / `Ctrl` + `-` |
| Big / normal size | Double-click |
| Mute / unmute | `Ctrl` + `M` |
| Top bar (always on top, minimize, close) | Move the mouse over the window |
| Menu (screenshot, picture quality, rename, quit) | Right-click |

Screenshots are saved in `~/Pictures/Linux Reflector`. The name shown on the iPhone is your computer's device name; change it with **Rename PC…**. Picture quality takes effect the next time you start mirroring.

## Troubleshooting

**The PC does not show up on the iPhone**
- Both devices must be on the same network. Guest Wi-Fi, "client isolation" and VPNs block it.
- Allow AirPlay through your firewall: it uses mDNS (UDP 5353), TCP 7000 and random high TCP/UDP ports. Fedora Workstation allows this by default. Otherwise:
  ```bash
  # firewalld
  sudo firewall-cmd --add-service=mdns --add-port=1025-65535/tcp --add-port=1025-65535/udp
  # ufw (use your own network address)
  sudo ufw allow from 192.168.1.0/24
  ```
- Restart the app. It announces itself again when it starts.

**The window does not open**: run `./install.sh` again to install the missing Qt libraries, and start `./run.sh` in a terminal to see the error.

**No sound**: check that the PC's audio output is correct and that sound is not muted (`Ctrl` + `M`).

**Black screen**: apps that protect their content (Netflix, Apple TV and similar) are not mirrored. The iPhone decides this.

**Wayland**: the app runs through XWayland so that it can stay on top. To use native Wayland, start it with `QT_QPA_PLATFORM=wayland` (the window then cannot stay on top).

The log is `~/.local/state/linux-reflector/linux_reflector.log` (right-click → **Open Log**).

## Uninstall

```bash
./uninstall.sh
```

This removes **everything** Linux Reflector has created: the Python environment, menu entry, icons, settings, logs, screenshots and the program folder itself. It lists what it will delete and asks once; `./uninstall.sh --yes` skips the question. System libraries installed by `install.sh` (Python, PortAudio, Qt libraries) are kept because other programs use them.

## Development

```bash
python3 tests/test_fairplay.py
python3 tests/test_discovery_cutout.py
python3 tests/test_scripts.py
```

To try a full session without an iPhone, run `./run.sh --local` (listens on `127.0.0.1:7100` only and does not announce itself), then start a simulated iPhone in a second terminal with `~/.local/share/linux-reflector/venv/bin/python tools/fake_iphone.py 127.0.0.1 7100`.

Other options of `./run.sh`: `--port N`, `--grab DIR` (save a PNG of the window every 2 s), `--quit-after N`. `python3 tools/make_icon.py` rebuilds the icon.

## How it works

The app announces itself on the network (mDNS) as an AirPlay receiver. The iPhone connects to its RTSP server, pairs, and sends an encrypted H.264 video stream and AAC audio, which are decoded with FFmpeg (PyAV) and drawn in a Qt window.

## Credits

[UxPlay](https://github.com/FDH2/UxPlay), [RPiPlay](https://github.com/FD-/RPiPlay) and [shairplay](https://github.com/juhovh/shairplay) and the authors of the *playfair* code they ship; [PyAV](https://github.com/PyAV-Org/PyAV) and FFmpeg; [PySide6](https://doc.qt.io/qtforpython-6/); [python-zeroconf](https://github.com/python-zeroconf/python-zeroconf). The FairPlay test vectors come from [openairplay/airplay2-receiver](https://github.com/openairplay/airplay2-receiver) and [omarroth/doubletake](https://github.com/omarroth/doubletake).

## License

[GPL-3.0](LICENSE). The `linux_reflector/fairplay/` module is a port of the GPL-3.0 playfair code (see [licenses/playfair-LICENSE.md](licenses/playfair-LICENSE.md)), so the whole application is distributed under the GPL-3.0.

This project is not affiliated with, endorsed by, or sponsored by Apple Inc. AirPlay, iPhone, FairPlay and iOS are trademarks of Apple Inc. Use it only with devices and content you are allowed to mirror.
