#!/usr/bin/env python3
"""check_setup — what is ready for the first note and what is missing. Changes none of your files; never prints a key.

    python3 scripts/check_setup.py          look: programs, folders, the model server and its models
    python3 scripts/check_setup.py --try    also ask the speech model and the text model for something tiny

Exit 0 when nothing needed is missing, 1 otherwise.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import settings  # noqa: E402


OPTIONAL = ("YouTube", "web search")          # a note is made without them


def writable(path: Path) -> bool:
    """Whether the folder can be written to, or made."""
    while not path.exists() and path != path.parent:
        path = path.parent
    return path.is_dir() and os.access(path, os.W_OK)


def speech_profile() -> tuple[str, dict]:
    import asr_profiles
    body = asr_profiles.load()
    model = body["profiles"][body["defaults"]["global"]]["model"]
    return model, body["models"][model]


def servers() -> list[tuple[str, str]]:
    """The server for speech, the one for text, and the two models."""
    import requests

    import omlx_client
    import omlx_text
    speech, known = speech_profile()
    try:
        config = omlx_client.config()
        managed = omlx_client.managed(config)
        kinds = {model["id"]: model.get("model_type") for model in omlx_text.model_status(config)} if managed else {}
    except omlx_client.OMLXError as error:
        return [("MISSING", f"speech server: {error}")]
    except requests.HTTPError as error:
        refused = error.response is not None and error.response.status_code in (401, 403)
        return [("MISSING", "speech server: it refused the request. Check PODNOTE_SERVER_KEY" if refused
                 else f"speech server: it answered with HTTP {error.response.status_code}")]
    except (requests.RequestException, KeyError, TypeError) as error:
        return [("MISSING", f"speech server: no usable answer from {omlx_client.config()['base_url']} ({type(error).__name__}). Is it running?")]
    if managed:
        found = [("OK", "speech server: oMLX, which loads and unloads the models for the skill")]
        if speech not in kinds:
            found.append(("MISSING", f"speech model: {speech} is not on the server"))
        elif kinds[speech] != "audio_stt":
            found.append(("MISSING", f"speech model: the server does not list {speech} as a speech model"))
        else:
            found.append(("OK", f"speech model: {speech}"))
    else:
        found = [("OK", "speech server: answers"),
                 ("NOT TRIED", f"speech model: {omlx_client.name_there(config, speech, known.get('repository', ''))}")]
    if hosted := settings.get("PODNOTE_BASE_URL"):
        found.append(("NOT TRIED", f"text server and model: {omlx_text.TEXT_MODEL} at PODNOTE_BASE_URL") if re.match(r"https?://[^/\s]+", hosted)
                     else ("MISSING", "text server: PODNOTE_BASE_URL is not a web address"))
    elif managed:
        found.append(("OK", f"text model: {omlx_text.TEXT_MODEL}") if omlx_text.TEXT_MODEL in kinds
                     else ("MISSING", f"text model: {omlx_text.TEXT_MODEL} is not on the server"))
    else:
        found.append(("NOT TRIED", f"text model: {omlx_text.TEXT_MODEL} on the same server"))
    return found


def reason(error: Exception) -> str:
    """The kind of error and its HTTP status; never its text, which can hold what a server said."""
    status = getattr(getattr(error, "response", None), "status_code", None)
    return f"HTTP {status}" if status else type(error).__name__


def tone(path: Path) -> None:
    """Two seconds of sound: enough to see that the server takes it."""
    with wave.open(str(path), "wb") as sound:
        sound.setnchannels(1), sound.setsampwidth(2), sound.setframerate(16000)
        sound.writeframes(b"".join(struct.pack("<h", int(6000 * math.sin(i / 8))) for i in range(32000)))


def tries() -> list[tuple[str, str]]:
    """One tiny request to each model, sent the way an episode's are. The first may load or fetch a model."""
    import model_arbiter
    import omlx_client
    import podnote
    found, speech = [], speech_profile()[0]
    state = podnote.CACHE / "model-arbiter"
    with tempfile.TemporaryDirectory() as folder:
        sound, out, err = (Path(folder) / name for name in ("tone.wav", "out.json", "error.json"))
        tone(sound)
        try:
            with model_arbiter.asr_model_session("check-setup", "check_setup", speech, state_root=state):
                done = subprocess.run([sys.executable, str(Path(__file__).with_name("omlx_request.py")), "--audio", str(sound),
                                       "--output", str(out), "--error-output", str(err), "--model", speech], timeout=1800)
            status = json.loads(err.read_text(encoding="utf-8")).get("http_status") if err.is_file() else None
            why = f"HTTP {status}" if status else "no answer"                    # never the server's own words: they can repeat a key
            found.append(("OK", f"tried the speech model: {speech}") if done.returncode == 0 else ("MISSING", f"the speech model did not answer: {why}"))
        except Exception as error:  # noqa: BLE001 - reported
            found.append(("MISSING", f"the speech model did not answer: {reason(error)}"))
    try:
        with model_arbiter.local_model_session("check-setup", "check_setup", state_root=state, model=podnote.MODEL) as config:
            text, _ = podnote.ask(config["base_url"], omlx_client.headers(config), "Answer with one word: ready.", 60)
        found.append(("OK", f"tried the text model: {podnote.MODEL}") if text else
                     ("MISSING", "the text model returned no text. It may be thinking first: see docs/MANUAL.md, Model servers"))
    except Exception as error:  # noqa: BLE001 - reported
        found.append(("MISSING", f"the text model did not answer: {reason(error)}"))
    return found


def checks() -> list[tuple[str, str]]:
    found = [("OK" if sys.version_info >= (3, 11) else "MISSING", f"Python {sys.version_info.major}.{sys.version_info.minor} (3.11 or newer)")]
    lacking = [name for name, module in (("requests", "requests"), ("jsonschema", "jsonschema"), ("PyYAML", "yaml"))
               if importlib.util.find_spec(module) is None]
    found.append(("MISSING", f"packages: {', '.join(lacking)} (pip install -r requirements.txt)") if lacking else ("OK", "packages"))
    found += [("OK" if shutil.which(name) else "MISSING", name) for name in ("ffmpeg", "ffprobe")]
    for name, default, what in (("PODNOTE_ROOT", str(Path.home() / "Notes"), "notes folder"),
                                ("PODNOTE_STATE", "/var/tmp/podnote-state", "state folder"),
                                ("PODNOTE_CACHE", "/var/tmp/podnote", "cache folder")):
        path = Path(settings.get(name, default))
        found.append(("OK", f"{what}: {path}") if writable(path) else ("MISSING", f"{what}: {path} cannot be written to ({name})"))
    if not lacking:
        from podcast_transcription import DEFAULT_RUNTIME, runtime_problem
        problem = runtime_problem(DEFAULT_RUNTIME)
        found.append(("MISSING", "speech detection: run scripts/setup_vad.py") if problem else ("OK", "speech detection"))
        found += servers()
    ytdlp = settings.get("PODNOTE_YTDLP").strip()
    found.append(("OK", "YouTube: yt-dlp") if ytdlp and Path(ytdlp).is_file() and os.access(ytdlp, os.X_OK) else
                 ("MISSING", f"YouTube: yt-dlp was not found at {ytdlp}. Check PODNOTE_YTDLP") if ytdlp else ("OFF", "YouTube: PODNOTE_YTDLP is not set"))
    found.append(("NOT TRIED", "web search: the key in PODNOTE_BRAVE_API_KEY") if settings.get("PODNOTE_BRAVE_API_KEY").strip() else
                 ("OFF", "web search: PODNOTE_BRAVE_API_KEY is not set, so there is less evidence for the checks"))
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--try", action="store_true", dest="asking", help="also send each model a short request")
    args = parser.parse_args()
    found = checks()
    needed = lambda: [words for state, words in found if state == "MISSING" and not words.startswith(OPTIONAL)]  # noqa: E731
    missing = needed()
    if args.asking and not missing:
        found += tries()
        missing = needed()
    for title, wanted in (("Needed", False), ("Optional", True)):
        print(title)
        for state, words in found:
            if words.startswith(OPTIONAL) == wanted:
                print(f"  {state:10}{words}")
    if missing:
        print(f"\n{len(missing)} missing. docs/MANUAL.md, Installation, explains how to add what is missing.")
        return 1
    print("\nReady for the first note." if args.asking else "\nNothing needed is missing. Next, test the models: check_setup.py --try")
    return 0


if __name__ == "__main__":
    sys.exit(main())
