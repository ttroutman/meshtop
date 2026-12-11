"""Strict local configuration. No implicit discovery of credentials."""
from dataclasses import dataclass
import os
from pathlib import Path
import re
import tomllib


@dataclass(frozen=True, slots=True)
class Config:
    station: str = "My station"
    stats: str = "standard"
    port: int = 8000
    token_file: Path | None = None
    archive: Path | None = Path("/var/lib/openhop_repeater/repeater.db")
    messages: Path = Path.home() / ".meshcore-gui/archive/_run_g3-companion_serial_messages.json"
    channels: tuple[str, ...] = ()
    host: bool = True
    mqtt_observer_id: str = ""


def user_config() -> Path | None:
    """Prefer the operator's selected profile. Never search the working directory."""
    base = Path(os.environ.get("XDG_CONFIG_HOME", ""))
    if not base.is_absolute():
        base = Path.home() / ".config"
    for path in (base / "meshtop/config.toml", Path.home() / ".config/mesh-tui/config.toml"):
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        return path
    return None


def load(path: Path | None) -> Config:
    if path is None:
        return Config()
    path = path.expanduser()
    with path.open("rb") as f:
        data = tomllib.load(f)
    if data.keys() - Config.__dataclass_fields__.keys():
        raise ValueError("unknown setting (see config.example.toml)")
    station = data.get("station", "My station")
    if not isinstance(station, str) or not station.isprintable() or not 1 <= len(station) <= 32:
        raise ValueError("expected printable station name of 1-32 characters")
    if data.get("stats", "standard") not in ("standard", "pilot", "helper", "off"):
        raise ValueError("stats must be standard, pilot, helper or off")
    if data.get("stats") == "pilot" and "token_file" not in data:
        raise ValueError("pilot stats require a token_file")
    if type(data.get("host", True)) is not bool:
        raise ValueError("host must be a boolean")
    observer = data.get("mqtt_observer_id", "")
    if not isinstance(observer, str) or (observer and not re.fullmatch("[0-9a-fA-F]{64}", observer)):
        raise ValueError("mqtt_observer_id must be a public 64-digit hexadecimal observer ID")
    port = data.get("port", 8000)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("invalid port")
    for key in ("token_file", "messages", "archive"):
        if key not in data:
            continue
        value = data[key]
        if key == "archive" and value == "":
            data[key] = None
        elif isinstance(value, str) and value and value.isprintable():
            data[key] = path.parent / Path(value).expanduser()
        else:
            raise ValueError(f"invalid {key} path")
    names = data.get("channels", [])
    if not isinstance(names, list) or len(names) > 40 or any(
        not isinstance(name, str) or not re.fullmatch(r"Public|#[A-Za-z0-9_-]{1,31}", name)
        for name in names
    ):
        raise ValueError("channels must be an array of Public or #names (up to 40)")
    data["channels"] = tuple(dict.fromkeys(names))
    return Config(**data)
