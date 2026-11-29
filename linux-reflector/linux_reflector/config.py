"""Persistent settings and identity (name, MAC, Ed25519 key) of the receiver."""
import json
import logging
import getpass
import os
import re
import secrets
import shlex
import socket
from pathlib import Path

log = logging.getLogger(__name__)

# XDG base directories: settings in ~/.config, logs in ~/.local/state
APP_DIR = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "linux-reflector"
LOG_DIR = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "linux-reflector"
SETTINGS_FILE = APP_DIR / "settings.json"
LOG_FILE = LOG_DIR / "linux_reflector.log"

DEFAULTS = {
    # name shown on the iPhone in Control Center -> Screen Mirroring
    "name": "",
    # resolution requested from the iPhone; the height controls the stream size
    "width": 1920,
    "height": 1080,
    "fps": 60,
    "audio": True,
    "always_on_top": True,
    # window geometry (logical pixels); 0 = automatic
    "x": None,
    "y": None,
    "phone_height": 0,
    # identity, generated on first start
    "last_model": "",  # AirPlay model id of the last iPhone that connected, e.g. iPhone14,7
    "mac": "",
    "ed25519_seed": "",
}


GENERIC_HOSTNAMES = {"localhost", "localhost-live", "localhost.localdomain", "fedora", "linux", "pc"}


def pretty_hostname() -> str:
    """The device name the user chose, e.g. in GNOME Settings > About > Device Name.

    It is stored as PRETTY_HOSTNAME in /etc/machine-info (what `hostnamectl --pretty` prints).
    """
    try:
        for line in Path("/etc/machine-info").read_text(encoding="utf-8").splitlines():
            if line.startswith("PRETTY_HOSTNAME="):
                parts = shlex.split(line.split("=", 1)[1])
                return parts[0].strip() if parts else ""
    except (OSError, ValueError):
        pass
    return ""


def looks_generated(label: str) -> bool:
    """True for host names a router or installer made up, such as 'syn-2603-8003-2e40-27fc-...'."""
    if label.lower() in GENERIC_HOSTNAMES or len(label) > 24:
        return True
    return sum(bool(re.fullmatch(r"[0-9a-fA-F]{2,4}", t)) for t in label.split("-")) >= 3


def default_pc_name() -> str:
    """Name shown on the iPhone under Screen Mirroring, when the user has not picked one.

    The device name if there is one, else a readable host name, else "<User>'s Linux PC".
    """
    pretty = pretty_hostname()
    if pretty:
        return pretty[:63]
    label = (socket.gethostname() or "").split(".")[0]
    if label and not looks_generated(label):
        return label
    user = ""
    try:
        user = getpass.getuser()
    except Exception:
        pass
    return f"{user.capitalize()}'s Linux PC" if user and user.lower() != "root" else "Linux PC"


class Settings:
    def __init__(self, path: Path = SETTINGS_FILE, default_name: str = ""):
        self.path = path
        self.data = dict(DEFAULTS, name=default_name)
        APP_DIR.mkdir(parents=True, exist_ok=True)
        if path.exists():
            try:
                self.data.update(json.loads(path.read_text(encoding="utf-8")))
            except Exception as e:  # corrupt file: keep defaults, rewrite
                log.warning("settings.json unreadable (%s), using defaults", e)
        changed = False
        host = socket.gethostname()
        # a name that earlier versions took from the host name was never chosen by the user:
        # replace it with the better default (a name the user typed is left alone)
        if self.data.get("name") in (host, host.split(".")[0]) and self.data["name"] != default_pc_name():
            self.data["name"] = ""
        if not self.data.get("name"):
            self.data["name"] = default_pc_name()
            changed = True
        if not self.data.get("mac"):
            mac = bytearray(secrets.token_bytes(6))
            mac[0] = (mac[0] | 0x02) & 0xFE  # locally administered, unicast
            self.data["mac"] = mac.hex()
            changed = True
        if not self.data.get("ed25519_seed"):
            self.data["ed25519_seed"] = secrets.token_hex(32)
            changed = True
        if changed:
            self.save()

    def __getitem__(self, k):
        return self.data[k]

    def __setitem__(self, k, v):
        self.data[k] = v

    def get(self, k, default=None):
        return self.data.get(k, default)

    def save(self):
        try:
            self.path.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")
            os.chmod(self.path, 0o600)  # holds the receiver's private key seed
        except Exception as e:
            log.warning("could not save settings: %s", e)

    @property
    def mac_bytes(self) -> bytes:
        return bytes.fromhex(self.data["mac"])

    @property
    def device_id(self) -> str:  # aa:bb:cc:dd:ee:ff
        return ":".join(f"{b:02x}" for b in self.mac_bytes)

    @property
    def raop_prefix(self) -> str:  # AABBCCDDEEFF
        return self.mac_bytes.hex().upper()
