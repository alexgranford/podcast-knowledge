#!/usr/bin/env python3
"""The skill's settings: the environment first, then one file: PODNOTE_ENV_FILE, else .env in the skill's
folder, else ~/.podcast-knowledge/settings.env, which an installer that replaces the folder leaves alone.

Every PODNOTE_* and OMLX_* setting is read with get(). The file's values stay in this module and are not
put into the environment, so the programs the skill starts (ffmpeg, yt-dlp, pip) do not inherit its keys
from the file. A variable already set wins over the file, so the shell still decides.
"""
from __future__ import annotations

import os
import re
from pathlib import Path



def env_file(skill: Path, home: Path) -> Path:
    """The settings file, when PODNOTE_ENV_FILE does not name one."""
    beside = skill / ".env"
    return beside if beside.is_file() else home / ".podcast-knowledge" / "settings.env"


ENV_FILE = Path(os.environ.get("PODNOTE_ENV_FILE") or env_file(Path(__file__).resolve().parents[1], Path.home()))
FILE: dict[str, str] = {}          # what the file says


def parse(text: str) -> dict[str, str]:
    """NAME=value lines as a dict: blank lines and # lines skipped; a quoted value is taken as quoted;
    an unquoted one ends at a # after a space (an inline comment), as in .env.example."""
    found = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = re.sub(r"\Aexport\s+", "", name.strip())
        value = value.strip()
        if value[:1] in ("'", '"') and value[0] in value[1:]:
            value = value[1:value.index(value[0], 1)]
        else:
            value = "" if value.startswith("#") else re.split(r"\s+#", value, maxsplit=1)[0].strip()
        found[name.strip()] = value
    return found


def load(path: Path = ENV_FILE) -> None:
    if not path.is_file():
        return
    for name, value in parse(path.read_text(encoding="utf-8", errors="replace")).items():
        FILE.setdefault(name, value)           # one answer for the whole run, also when the file changes meanwhile


def get(name: str, default: str = "") -> str:
    """One setting, by name."""
    return os.environ.get(name, FILE.get(name, default))


load()
