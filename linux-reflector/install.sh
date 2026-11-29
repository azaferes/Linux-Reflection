#!/usr/bin/env bash
# Linux Reflector installer. Works on x86_64 and aarch64 Linux with glibc.
#
#   ./install.sh              install system libraries, the Python environment and the menu entry
#   ./install.sh --no-deps    only create the menu entry, icons and launcher (no packages, no Python)
#
# Installed for the current user only:
#   ~/.local/share/linux-reflector/venv          Python environment
#   ~/.local/share/applications/linux-reflector.desktop   application menu entry
#   ~/.local/share/icons/hicolor/*/apps/linux-reflector.png
#   ~/.local/bin/linux-reflector                 command that starts the app
# Remove everything again with ./uninstall.sh
set -euo pipefail

APPDIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
VENV="$DATA/linux-reflector/venv"
DESKTOP_DIR="$DATA/applications"
ICON_BASE="$DATA/icons/hicolor"
BIN_DIR="$HOME/.local/bin"
DEPS=1
[[ "${1:-}" == "--no-deps" ]] && DEPS=0

say()  { printf '%s\n' "$*"; }
warn() { printf 'Warning: %s\n' "$*" >&2; }
die()  { printf 'Error: %s\n' "$*" >&2; exit 1; }

[[ "$(uname -s)" == "Linux" ]] || die "Linux Reflector runs on Linux only."

if ((DEPS)); then
  [[ $EUID -ne 0 ]] || die "run install.sh as your normal user (it asks for sudo only to install packages)."
  case "$(uname -m)" in
    x86_64|aarch64) ;;
    *) warn "untested CPU type $(uname -m); the Python packages need prebuilt wheels (x86_64 or aarch64)." ;;
  esac
  if command -v ldd >/dev/null 2>&1 && ldd --version 2>&1 | grep -qi musl; then
    die "this system uses musl libc (for example Alpine). The Python packages need glibc."
  fi

  # ---- system libraries ----------------------------------------------------
  # PortAudio = sound; xcb / xkbcommon / EGL libraries = Qt's windowing; Python with venv + pip.
  PM="${LINUX_REFLECTOR_PM:-}"   # apt-get | dnf | pacman | zypper; detected when empty
  if [[ -z "$PM" ]]; then
    for c in apt-get dnf pacman zypper; do command -v "$c" >/dev/null 2>&1 && { PM="$c"; break; }; done
  fi
  case "$PM" in
    dnf)
      PKGS=(python3 python3-pip portaudio xcb-util-cursor xcb-util-image xcb-util-keysyms
            xcb-util-renderutil xcb-util-wm libxkbcommon-x11 mesa-libEGL mesa-libGL fontconfig dbus-libs)
      is_installed() { rpm -q --quiet "$1"; }
      install_pkgs() { sudo dnf install -y "$@"; } ;;
    apt-get)
      PKGS=(python3 python3-venv python3-pip libportaudio2 libxcb-cursor0 libxcb-icccm4 libxcb-image0
            libxcb-keysyms1 libxcb-render-util0 libxcb-xinerama0 libxkbcommon-x11-0 libegl1 libgl1
            libfontconfig1 libdbus-1-3)
      is_installed() { dpkg -s "$1" >/dev/null 2>&1; }
      install_pkgs() { sudo apt-get update && sudo apt-get install -y "$@"; } ;;
    pacman)
      PKGS=(python python-pip portaudio xcb-util-cursor xcb-util-image xcb-util-keysyms
            xcb-util-renderutil xcb-util-wm libxkbcommon-x11 mesa fontconfig dbus)
      is_installed() { pacman -Qi "$1" >/dev/null 2>&1; }
      install_pkgs() { sudo pacman -S --needed --noconfirm "$@"; } ;;
    zypper)
      PKGS=(python3 python3-pip libportaudio2 libxcb-cursor0 libxcb-icccm4 libxcb-image0
            libxcb-keysyms1 libxcb-render-util0 libxcb-xinerama0 libxkbcommon-x11-0 libEGL1
            Mesa-libGL1 libfontconfig1)
      is_installed() { rpm -q --quiet "$1"; }
      install_pkgs() { sudo zypper --non-interactive install "$@"; } ;;
    *)
      warn "no supported package manager found (apt, dnf, pacman, zypper)."
      say "Install these yourself: Python 3.11+ with venv and pip, PortAudio, and the xcb-util"
      say "(cursor, image, keysyms, renderutil, wm), libxkbcommon-x11 and EGL/GL libraries." ;;
  esac

  if [[ -n "$PM" ]]; then
    if [[ -e /run/ostree-booted ]]; then
      warn "immutable system (rpm-ostree): skipping package installation."
      say "If the window does not start, or there is no sound, layer the missing libraries"
      say "(for example: rpm-ostree install portaudio xcb-util-cursor) and reboot."
    else
      MISSING=()
      for p in "${PKGS[@]}"; do is_installed "$p" || MISSING+=("$p"); done
      if ((${#MISSING[@]})); then
        say "Installing system packages: ${MISSING[*]}"
        command -v sudo >/dev/null 2>&1 || die "sudo is not available. Install these as root: ${MISSING[*]}"
        install_pkgs "${MISSING[@]}" || warn "some packages could not be installed; continuing. If the app does not start, install the missing libraries."
      fi
    fi
  fi

  # ---- Python (3.11 or newer; the tested versions come first) --------------
  PY=""
  for c in "${PYTHON:-}" python3.13 python3.12 python3.11 python3.14 python3 python3.15; do
    [[ -n "$c" ]] && command -v "$c" >/dev/null 2>&1 || continue
    if "$c" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then PY="$c"; break; fi
  done
  [[ -n "$PY" ]] || die "Python 3.11 or newer is required. Install python3 (or python3.12) with your package manager."
  say "Using $("$PY" --version) ($(command -v "$PY"))"

  if [[ ! -x "$VENV/bin/python" ]]; then
    say "Creating the Python environment in $VENV ..."
    mkdir -p "$(dirname "$VENV")"
    "$PY" -m venv "$VENV" || die "could not create a virtual environment. On Debian/Ubuntu install python3-venv."
  fi
  say "Installing the Python packages (a few minutes) ..."
  "$VENV/bin/python" -m pip install -q --upgrade pip || true   # optional
  "$VENV/bin/python" -m pip install -q --prefer-binary -r "$APPDIR/requirements.txt" || die \
    "the Python packages could not be installed. They need Python 3.11-3.13 on Linux (x86_64 or aarch64, glibc 2.28+). Try: PYTHON=python3.12 ./install.sh"
fi

# ---- menu entry, icons, launcher -------------------------------------------
mkdir -p "$DESKTOP_DIR" "$BIN_DIR"
for size in 512 256 128 64 48 32; do
  mkdir -p "$ICON_BASE/${size}x${size}/apps"
  cp "$APPDIR/linux_reflector/icons/icon-$size.png" "$ICON_BASE/${size}x${size}/apps/linux-reflector.png"
done
cat > "$DESKTOP_DIR/linux-reflector.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Linux Reflector
GenericName=iPhone screen mirroring
Comment=Mirror your iPhone screen to this PC over Wi-Fi with AirPlay
Exec=$APPDIR/run.sh
Path=$APPDIR
Icon=linux-reflector
Terminal=false
Categories=Utility;AudioVideo;
Keywords=iPhone;AirPlay;mirror;screen;reflector;
StartupWMClass=linux-reflector
DESKTOP
printf '#!/usr/bin/env bash\nexec "%s/run.sh" "$@"\n' "$APPDIR" > "$BIN_DIR/linux-reflector"
chmod +x "$APPDIR/run.sh" "$APPDIR/uninstall.sh" "$BIN_DIR/linux-reflector"
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$DESKTOP_DIR" 2>/dev/null || true
command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -q -t "$ICON_BASE" 2>/dev/null || true

say
say "Done. Start Linux Reflector from the application menu, or run: ./run.sh"
say "On your iPhone: Control Center > Screen Mirroring > pick this PC (same Wi-Fi network)."
