#!/usr/bin/env python3
"""One blocking transcription request, isolated so the wrapper can cancel it.

Servers differ in small ways, and all of that is settled here: what the model is called, the largest upload, and an
answer without times."""

from __future__ import annotations

import argparse
import json
import subprocess
import wave
from pathlib import Path

import requests

import asr_profiles
import omlx_client


from files import atomic_json  # noqa: E402,F401  (the one atomic writer)


def send(settings: dict, audio: Path, fields: dict) -> requests.Response:
    with audio.open("rb") as stream:
        return requests.post(settings["base_url"] + "/v1/audio/transcriptions", headers=omlx_client.headers(settings),
                             files={"file": (audio.name, stream, "application/octet-stream")}, data=fields, timeout=(15, 21600))


def smaller(audio: Path) -> Path:
    """The same sound as FLAC, about half the size: some servers take at most 25 MB, and a window is about 29 MB."""
    flac = audio.with_suffix(".flac")
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-i", str(audio), str(flac)], check=True, timeout=600)
    return flac


def seconds(audio: Path) -> float:
    with wave.open(str(audio)) as sound:
        return sound.getnframes() / sound.getframerate()


def timed(body: dict, asked: str, model: str, length: float) -> dict:
    """A standard server's answer in the form the checks read: our name for the model, and a text without times as one
    segment over the whole window (what Qwen3-ASR gives anyway; the word count still catches a short answer)."""
    if body.get("model") == asked:
        body["model"] = model
    segments = [part for part in body.get("segments") or [] if isinstance(part, dict)
                and isinstance(part.get("start"), (int, float)) and isinstance(part.get("end"), (int, float)) and part["end"] > part["start"]]
    text = str(body.get("text") or "").strip() or " ".join(str(part.get("text") or "").strip() for part in segments).strip()
    return {**body, "text": text, "segments": segments or ([{"start": 0.0, "end": length, "text": text}] if text else [])}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--audio", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--error-output", required=True)
    parser.add_argument("--base-url")
    parser.add_argument("--model")
    parser.add_argument("--prompt", help="context for the ASR model (names, topic); Qwen3-ASR biases spellings with it")
    parser.add_argument("--language", help="the spoken language, in the form the model takes (asr_profiles: "
                                           "Qwen3-ASR its English name, Cohere its code); told the wrong one, Qwen3-ASR translates")
    parser.add_argument("--word-timestamps", action="store_true", help="ask for word times (models that give them)")
    args = parser.parse_args()
    settings = omlx_client.config(args.base_url, args.model)
    audio = Path(args.audio)
    fields = {"model": settings["model"], "response_format": "verbose_json",
              **({"prompt": args.prompt} if args.prompt else {}),
              **({"language": args.language} if args.language else {}),
              **({"word_timestamps": "true"} if args.word_timestamps else {})}
    try:
        managed = omlx_client.managed(settings)
        if not managed:
            known = asr_profiles.load()["models"].get(settings["model"], {})
            fields["model"] = omlx_client.name_there(settings, settings["model"], known.get("repository", ""))
            if args.prompt:
                fields["context"] = args.prompt              # Rapid-MLX's name for the hint; others ignore it
        response = send(settings, audio, fields)
        if response.status_code == 413 and not managed:
            try:
                flac = smaller(audio)
            except (OSError, subprocess.SubprocessError):
                flac = None
            if flac:
                try:
                    response = send(settings, flac, fields)
                finally:
                    flac.unlink(missing_ok=True)
        try:
            body = response.json()
        except ValueError:
            body = {"raw_text": response.text[:2000]}
        if response.status_code != 200:
            atomic_json(Path(args.error_output), {"http_status": response.status_code, "response": body})
            return 2
        if not isinstance(body, dict):
            atomic_json(Path(args.error_output), {"http_status": 200, "response": body, "error": "non-object response"})
            return 3
        if not managed:
            body = timed(body, fields["model"], settings["model"], seconds(audio))
        atomic_json(Path(args.output), body)
        return 0
    except requests.RequestException as error:
        atomic_json(Path(args.error_output), {"http_status": None, "error": type(error).__name__, "message": str(error)})
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
