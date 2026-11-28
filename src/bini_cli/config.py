"""Credentials file: ~/.config/bini/credentials (JSON, chmod 600)."""
from __future__ import annotations

import json
import os
from pathlib import Path

DEFAULT_API = "https://api.binihost.com"


def config_dir() -> Path:
    base = os.environ.get("BINI_CONFIG_DIR")
    if base:
        return Path(base)
    xdg = os.environ.get("XDG_CONFIG_HOME")
    return (Path(xdg) if xdg else Path.home() / ".config") / "bini"


def credentials_path() -> Path:
    return config_dir() / "credentials"


def api_url() -> str:
    return (os.environ.get("BINI_API_URL") or load().get("api") or DEFAULT_API).rstrip("/")


def load() -> dict:
    p = credentials_path()
    try:
        return json.loads(p.read_text())
    except (FileNotFoundError, ValueError):
        return {}


def save(data: dict) -> None:
    d = config_dir()
    d.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    p = credentials_path()
    tmp = p.with_suffix(".tmp")
    # Create with 600 from the start so the token is never world-readable, even briefly.
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, p)


def clear() -> bool:
    try:
        credentials_path().unlink()
        return True
    except FileNotFoundError:
        return False
