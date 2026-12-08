"""The fleet list: loads user config from $FLEET_LIST, ~/.config/fleet/fleet.toml, or an
optional plugin-local fleet.toml into Machine records, and identifies this machine by hostname.
Standard library only, nothing Linux-only.

load(path=None) -> Fleet;  Fleet.here(hostname=None) -> Machine | None
FLEET_LIST and FLEET_HOSTNAME replace the list and the hostname (overrides / tests).
"""
import os
import socket
from dataclasses import dataclass, field, fields
from pathlib import Path

import tomlish

LIST = Path(__file__).resolve().parents[1] / "fleet.toml"
EXAMPLE = Path(__file__).resolve().parents[1] / "fleet.toml.example"


class NotConfiguredError(FileNotFoundError):
    """Raised when no fleet config exists in FLEET_LIST, XDG config, or the plugin folder."""

    def __init__(self, expected_path: Path, example_path: Path = EXAMPLE):
        self.expected_path = expected_path
        self.example_path = example_path
        super().__init__(
            f"fleet is not configured (expected {expected_path}; copy {example_path} or set FLEET_LIST)"
        )


@dataclass
class Way:
    ssh: str
    files: bool = False
    via: str = ""
    login: bool = True

    @property
    def alias(self) -> str:
        return self.ssh.rsplit("@", 1)[-1]


@dataclass
class Service:
    """A server on the machine. `request` is the timed one ("GET /health", or a POST with
    `body`, a JSON file here); the model is the reply's `model_key`, or the `loading <model>`
    line of its `log` there; `local`: it listens on 127.0.0.1 there only."""
    name: str
    port: int
    about: str = ""
    request: str = "GET /"
    body: str = ""
    model_key: str = ""
    log: str = ""
    local: bool = False

    def __str__(self) -> str:
        where = f"127.0.0.1:{self.port} there" if self.local else f"port {self.port}"
        return f"{self.name} on {where}" + (f" ({self.about})" if self.about else "")


@dataclass
class Machine:
    name: str
    os: str = "linux"
    hostnames: list = field(default_factory=list)
    about: str = ""
    gpus: str = ""
    ram: str = ""
    disk: str = ""
    owner: str = ""
    role: str = ""  # `for` in fleet.toml
    prefer: str = ""
    serves: list = field(default_factory=list)
    rules: list = field(default_factory=list)
    lan_only: bool = False
    host_key: str = ""  # its ssh host key: found by it on any address of its LAN (lan.py)
    addresses: list = field(default_factory=list)  # where it has been seen: tried first
    ways: list = field(default_factory=list)


@dataclass
class Fleet:
    path: Path
    machines: list
    house_rules: list

    def here(self, hostname: str = "") -> "Machine | None":
        me = short(hostname or this_hostname())
        return next((m for m in self.machines if me in {short(h) for h in m.hostnames}), None)


def short(hostname: str) -> str:
    return hostname.split(".")[0].lower()


def this_hostname() -> str:
    return os.environ.get("FLEET_HOSTNAME") or socket.gethostname()


def default_user_config() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return base / "fleet" / "fleet.toml"


def resolve_path(path=None) -> "Path | None":
    if path:
        return Path(path).expanduser()
    env_list = os.environ.get("FLEET_LIST", "").strip()
    if env_list:
        return Path(env_list).expanduser()
    user_cfg = default_user_config()
    if user_cfg.is_file():
        return user_cfg
    if LIST.is_file():
        return LIST
    return None


def load(path=None) -> Fleet:
    resolved = resolve_path(path)
    if resolved is None:
        raise NotConfiguredError(default_user_config(), EXAMPLE)
    data = tomlish.loads(resolved.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{resolved}: expected top-level table")
    raw_machines = data.get("machines", {})
    if not isinstance(raw_machines, dict):
        raise ValueError(f"{resolved}: 'machines' must be a table")
    raw_rules = data.get("house_rules", [])
    if not isinstance(raw_rules, list):
        raise ValueError(f"{resolved}: 'house_rules' must be a list")
    known = {f.name for f in fields(Machine)} - {"name", "role"} | {"for"}
    machines = []
    for name, entry in raw_machines.items():
        if not isinstance(entry, dict):
            raise ValueError(f"{resolved}: machines.{name} must be a table")
        unknown = set(entry) - known
        if unknown:
            raise ValueError(f"{resolved}: machines.{name} has unknown keys {sorted(unknown)}")
        entry = dict(entry)
        entry["role"] = entry.pop("for", "")
        raw_ways = entry.get("ways", [])
        raw_serves = entry.get("serves", [])
        if not isinstance(raw_ways, list) or not isinstance(raw_serves, list):
            raise ValueError(f"{resolved}: machines.{name}: ways and serves must be lists")
        try:
            entry["ways"] = [Way(**w) for w in raw_ways]
            entry["serves"] = [Service(**s) for s in raw_serves]
            machines.append(Machine(name=name, **entry))
        except TypeError as e:  # a missing or misspelt key in a machine, way, or service
            raise ValueError(f"{resolved}: machines.{name}: {e}") from None
    return Fleet(resolved, machines, raw_rules)
