#!/usr/bin/env bash
# Removes Linux Reflector and every file it (or an older version of it) ever created for this user:
#
#   the app          Python environment, menu entry, icons, ~/.local/bin/linux-reflector
#   settings & logs  ~/.config/linux-reflector, ~/.local/state/linux-reflector, caches
#   screenshots      the "Linux Reflector" folder in your Pictures folder
#   older versions   folders and files of the earlier "iPhone Mirror" releases, including the
#                    USB-control leftovers (WebDriverAgentRunner.ipa, pymobiledevice3 data, and the
#                    Impactor Flatpak if an older version installed it)
#   this folder      the program folder you are running this script from
#
# System packages installed by install.sh (Python, PortAudio, Qt libraries) stay, because other
# programs use them.
#
#   ./uninstall.sh          shows what will be deleted and asks once
#   ./uninstall.sh --yes    no question
set -uo pipefail

YES=0
for a in "$@"; do
  case "$a" in
    -y|--yes) YES=1 ;;
    -h|--help) sed -n '2,15p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown option: $a (try --help)" >&2; exit 2 ;;
  esac
done

APPDIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}"
STATE="${XDG_STATE_HOME:-$HOME/.local/state}"
CACHE="${XDG_CACHE_HOME:-$HOME/.cache}"
ICONS="$DATA/icons/hicolor"

user_dir() {  # xdg user directory (PICTURES, DOWNLOAD) or a default under $HOME
  local d=""
  command -v xdg-user-dir >/dev/null 2>&1 && d="$(xdg-user-dir "$1" 2>/dev/null || true)"
  [[ -n "$d" && "$d" != "$HOME" ]] || d="$HOME/${2}"
  printf '%s' "$d"
}
PICTURES="$(user_dir PICTURES Pictures)"
DOWNLOADS="$(user_dir DOWNLOAD Downloads)"

APP=("$DATA/linux-reflector" "$DATA/applications/linux-reflector.desktop" "$HOME/.local/bin/linux-reflector")
for s in 512 256 128 64 48 32; do APP+=("$ICONS/${s}x${s}/apps/linux-reflector.png"); done
SETTINGS=("$CONFIG/linux-reflector" "$STATE/linux-reflector" "$CACHE/linux-reflector")
SHOTS=("$PICTURES/Linux Reflector" "$HOME/Pictures/Linux Reflector")
OLD=("$DATA/iphone-mirror" "$CONFIG/iphone-mirror" "$STATE/iphone-mirror" "$DATA/applications/iphone-mirror.desktop"
     "$ICONS/scalable/apps/iphone-mirror.svg" "$PICTURES/iPhone Mirror" "$HOME/Pictures/iPhone Mirror"
     "$DOWNLOADS/WebDriverAgentRunner.ipa" "$HOME/Downloads/WebDriverAgentRunner.ipa"
     "$HOME/.pymobiledevice3" "$CACHE/pymobiledevice3"
     "$DATA/flatpak/overrides/dev.khcrysalis.PlumeImpactor")

uniq() { awk '!seen[$0]++'; }   # the same folder can be listed twice (Pictures)
mapfile -t SHOTS < <(printf '%s\n' "${SHOTS[@]}" | uniq)
mapfile -t OLD < <(printf '%s\n' "${OLD[@]}" | uniq)

HAVE_IMPACTOR=0
if command -v flatpak >/dev/null 2>&1 && flatpak info --user dev.khcrysalis.PlumeImpactor >/dev/null 2>&1; then
  HAVE_IMPACTOR=1
fi

is_ours_dir() { [[ -f "$APPDIR/linux_reflector/__main__.py" && "$APPDIR" != "$HOME" && "$APPDIR" != "/" ]]; }

echo "This will permanently delete:"
FOUND=0
list() {  # list "heading" paths...
  local head="$1"; shift
  local shown=0 p
  for p in "$@"; do
    [[ -e "$p" || -L "$p" ]] || continue
    ((shown)) || { echo "  $head"; shown=1; }
    echo "      $p"
    FOUND=1
  done
}
list "the app:" "${APP[@]}"
list "settings, logs, caches:" "${SETTINGS[@]}"
list "screenshots:" "${SHOTS[@]}"
list "leftovers of older versions:" "${OLD[@]}"
((HAVE_IMPACTOR)) && { echo "  older versions also installed:"; echo "      Impactor (Flatpak dev.khcrysalis.PlumeImpactor) and its data"; FOUND=1; }
is_ours_dir && { echo "  this program folder:"; echo "      $APPDIR"; FOUND=1; }
if ((!FOUND)); then echo "  (nothing found)"; exit 0; fi
echo
echo "System packages are not touched."

if ((!YES)); then
  if [[ ! -t 0 ]]; then echo "Not a terminal: run ./uninstall.sh --yes to confirm." >&2; exit 1; fi
  read -r -p "Delete all of this, including your screenshots? [y/N] " ans
  [[ "$ans" =~ ^[Yy]$ ]] || { echo "Cancelled."; exit 1; }
fi

# stop running copies (current and older names)
pkill -f -- "-m linux_reflector" 2>/dev/null || true
pkill -f -- "-m iphone_mirror" 2>/dev/null || true
sleep 1

safe_rm() {
  local p="$1"
  [[ -n "$p" && "$p" != "/" && "$p" != "$HOME" && "$p" != "$HOME/" ]] || return 0
  rm -rf -- "$p"
}
for p in "${APP[@]}" "${SETTINGS[@]}" "${SHOTS[@]}" "${OLD[@]}"; do safe_rm "$p"; done
((HAVE_IMPACTOR)) && flatpak uninstall --user -y --delete-data dev.khcrysalis.PlumeImpactor >/dev/null 2>&1 || true

command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$DATA/applications" 2>/dev/null || true
command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -q -t "$ICONS" 2>/dev/null || true

echo "Removed."
# last: the program folder itself (the shell has already read this far; leave it first)
if is_ours_dir; then
  cd "$HOME" && safe_rm "$APPDIR"
  echo "Deleted $APPDIR"
fi
exit 0
