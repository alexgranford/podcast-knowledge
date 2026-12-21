#!/usr/bin/env python3
"""One blocking oMLX request, isolated so the wrapper can cancel it."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import requests

import omlx_client


from files import atomic_json  # noqa: E402,F401  (the one atomic writer)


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
    try:
        with audio.open("rb") as stream:
            response = requests.post(
                settings["base_url"] + "/v1/audio/transcriptions",
                headers=omlx_client.headers(settings),
                files={"file": (audio.name, stream, "application/octet-stream")},
                data={"model": settings["model"], "response_format": "verbose_json",
                      **({"prompt": args.prompt} if args.prompt else {}),
                      **({"language": args.language} if args.language else {}),
                      **({"word_timestamps": "true"} if args.word_timestamps else {})},
                timeout=(15, 21600),
            )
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
        atomic_json(Path(args.output), body)
        return 0
    except requests.RequestException as error:
        atomic_json(Path(args.error_output), {"http_status": None, "error": type(error).__name__, "message": str(error)})
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
