#!/usr/bin/env python3
"""Where the model server is and how it is asked.

Any server that answers /v1/audio/transcriptions (speech) and /v1/chat/completions (text) will do. oMLX also says
which models are loaded and loads and unloads them on request (managed()); every other server loads a model when it
is asked for it, and decides itself when to drop it.
"""

from __future__ import annotations

import ipaddress
import os
import re
import socket
import urllib.parse
from pathlib import Path

import requests


DEFAULT_OMLX_BASE = "http://127.0.0.1:8000"
DEFAULT_OMLX_MODEL = "Qwen3-ASR-1.7B-8bit"


class OMLXError(RuntimeError):
    pass


def setting(name: str) -> str:
    """A setting from the environment, else from the .env file, if there is one."""
    import settings

    settings.load()
    return settings.get(name)


def root(url: str) -> str:
    """A server's address without the /v1 many are written with: every request adds its own."""
    return re.sub(r"/v1$", "", url.strip().rstrip("/"))


def checked(base: str) -> str:
    """The address, when it is one a transcript and a key may be sent to: https, or http close by."""
    parsed = urllib.parse.urlparse(base)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise OMLXError("Invalid model server address")
    if parsed.scheme == "http":
        try:
            addresses = socket.getaddrinfo(parsed.hostname, parsed.port or 80, type=socket.SOCK_STREAM)
        except socket.gaierror as error:
            raise OMLXError(f"model server DNS lookup failed: {parsed.hostname}") from error
        if not addresses or any(ipaddress.ip_address(item[4][0].split("%", 1)[0]).is_global for item in addresses):
            raise OMLXError("Plain HTTP is allowed only for a model server on this machine or the local network")
    return base


# The server's address and its key, which belong together: a key is never sent to the other name's server.
NAMES = (("PODNOTE_SERVER_URL", "PODNOTE_SERVER_KEY"), ("OMLX_BASE_URL", "OMLX_SCRIPT_API_KEY"))   # the second: before 6.8


def server_names() -> tuple[str, str]:
    """The pair in use: the one set in the environment before the one in .env, the new names before the old."""
    setting("")                                # reads .env
    import settings
    new, old = NAMES
    if os.environ.get(new[0]):
        return new
    if os.environ.get(old[0]):
        return old
    return new if settings.FILE.get(new[0]) else old


def config(base_url: str | None = None, model: str | None = None) -> dict:
    """The server for speech, and for text too unless PODNOTE_BASE_URL names another: PODNOTE_SERVER_URL and
    PODNOTE_SERVER_KEY, or the names from before 6.8, OMLX_BASE_URL and OMLX_SCRIPT_API_KEY."""
    url_name, key_name = server_names()
    base = checked(root(base_url or setting(url_name) or DEFAULT_OMLX_BASE))
    # Under Hermes, OMLX_API_KEY is Hermes's key for its own speech and vision settings; it is never read here.
    key = setting(key_name)
    if not key and url_name == NAMES[1][0]:    # a server named the new way may need none, and answers 401 if it does
        raise OMLXError("PODNOTE_SERVER_URL is not set (or, from before 6.8, OMLX_SCRIPT_API_KEY; OMLX_API_KEY is not read)")
    return {"base_url": base, "model": model or setting("OMLX_ASR_MODEL") or DEFAULT_OMLX_MODEL, "api_key": key}


def headers(settings: dict) -> dict:
    return {"Authorization": f"Bearer {settings['api_key']}"} if settings.get("api_key") else {}


def text_server() -> dict | None:
    """The separate service that writes the notes (PODNOTE_BASE_URL), or None: then the server above does."""
    url = setting("PODNOTE_BASE_URL").strip()
    return {"base_url": checked(root(url)), "api_key": setting("PODNOTE_API_KEY")} if url else None


def local(base_url: str) -> bool:
    """On this machine or the local network: every address its name stands for."""
    host = urllib.parse.urlparse(base_url).hostname or ""
    try:
        found = {item[4][0].split("%", 1)[0] for item in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)} if host else set()
    except (OSError, UnicodeError):
        return False
    return bool(found) and not any(ipaddress.ip_address(address).is_global for address in found)


_managed: dict[str, bool] = {}


def managed(config: dict, timeout: int = 15) -> bool:
    """Whether the server reports and changes what is loaded, as oMLX does. Asked once per run and server."""
    base = config["base_url"]
    if base not in _managed:
        response = requests.get(base + "/v1/models/status", headers=headers(config), timeout=timeout)
        if response.status_code in (400, 404, 405, 501):
            _managed[base] = False
        else:
            response.raise_for_status()
            try:
                body = response.json()
            except ValueError:
                body = None
            _managed[base] = isinstance(body, dict) and isinstance(body.get("models"), list)
    return _managed[base]


def listed(config: dict, timeout: int = 15) -> list[str]:
    """The model names a standard server gives; [] when it does not say."""
    try:
        response = requests.get(config["base_url"] + "/v1/models", headers=headers(config), timeout=timeout)
        return [str(item["id"]) for item in response.json()["data"]] if response.status_code == 200 else []
    except (requests.RequestException, ValueError, KeyError, TypeError):
        return []


def name_there(config: dict, model: str, repository: str = "") -> str:
    """What a standard server calls this model: the listed name that ends in it, else the model's repository, which
    such a server fetches or finds in its own store."""
    return next((name for name in listed(config) if name.split("/")[-1] == model), repository or model)


def no_thinking(base_url: str, head: dict) -> dict:
    """How a local server other than oMLX is told not to think first. Ollama reads only this name."""
    try:
        plain = local(base_url) and not managed({"base_url": base_url, "api_key": head.get("Authorization", "")[7:]})
    except requests.RequestException:
        return {}
    return {"reasoning_effort": "none"} if plain else {}
