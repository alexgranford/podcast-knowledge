#!/usr/bin/env python3
"""Restart-safe VAD and windowed-ASR orchestration."""
from __future__ import annotations

import argparse
import collections
import contextlib
import json
import math
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

import settings
from audio_acquisition import probe_audio, sha256_file
from contracts import validate
from model_arbiter import DEFAULT_STATE as DEFAULT_MODEL_ARBITER_STATE, asr_model_session
from podcast_asr import (  # noqa: E402
    _normalize_intervals,
    TemporalCoverageError,
    WindowPolicy,
    materialize_windows,
    plan_vad_windows,
    validate_asr_window,
)
from podcast_state import PodcastStore, StateKernelError, file_sha256, payload_hash, worker_session

ROOT = Path(__file__).resolve().parents[1]
OLD_RUNTIME = Path("/var/lib/podnote/vad-runtime")          # the default before 6.8, kept where it is in use
DEFAULT_RUNTIME = Path(settings.get("PODNOTE_VAD_RUNTIME") or (
    OLD_RUNTIME if OLD_RUNTIME.is_dir() else Path(settings.get("PODNOTE_STATE", "/var/tmp/podnote-state")) / "vad-runtime"))
DEFAULT_VAD_CLI = ROOT / "scripts" / "podcast_vad.py"
DEFAULT_VAD_MODEL = ROOT / "assets" / "silero-vad" / "6.2.1" / "model.onnx"
DEFAULT_WINDOW_POLICY = ROOT / "references" / "current" / "asr-window-policy-v1.json"
DEFAULT_ASR_MODEL = "Qwen3-ASR-1.7B-8bit"
RequestRunner = Callable[[Path, Path, str, str | None], dict[str, Any]]
VADRunner = Callable[[Path, Path, Path, Path], dict[str, Any]]


def runtime_problem(runtime_root: str | Path = DEFAULT_RUNTIME, vad_model: str | Path = DEFAULT_VAD_MODEL,
                    window_policy: str | Path = DEFAULT_WINDOW_POLICY) -> str:
    """'' when the speech-detection runtime's readiness record matches the files it pins (the model, the VAD
    command line, the window policy, the installed requirements); else why not. A deploy that changes one
    of them must rebuild the record (scripts/setup_vad.py) before the next episode."""
    runtime_root = Path(runtime_root)
    ready_path = runtime_root / "READY.json"
    if not ready_path.is_file():
        return f"VAD runtime readiness record is absent: {ready_path}"
    ready = json.loads(ready_path.read_text(encoding="utf-8"))
    checks = {"model_sha256": file_sha256(vad_model), "cli_sha256": file_sha256(DEFAULT_VAD_CLI),
              "policy_sha256": file_sha256(window_policy),
              "requirements_lock_sha256": file_sha256(runtime_root / "requirements.lock")}
    if ready.get("status") != "ready" or any(ready.get(key) != value for key, value in checks.items()):
        return "VAD runtime readiness/hash validation failed"
    return ""


class TranscriptionError(RuntimeError):
    pass


class WindowRequestError(TranscriptionError):
    def __init__(self, failure_class: str, failure_code: str, message: str, retryable: bool):
        super().__init__(message)
        self.failure_class = failure_class
        self.failure_code = failure_code
        self.retryable = retryable


from files import atomic_json  # noqa: E402,F401  (the one atomic writer)


def artifact_descriptor(job_id: str, artifact_id: str, artifact_type: str,
                        path: str | Path) -> dict[str, Any]:
    artifact_path = Path(path)
    return {
        "artifact_id": f"{job_id}:{artifact_id}",
        "artifact_type": artifact_type,
        "path": str(artifact_path),
        "sha256": file_sha256(artifact_path),
        "byte_size": artifact_path.stat().st_size,
    }


def default_vad_runner(audio: Path, model: Path, policy: Path, output: Path,
                       runtime: Path = DEFAULT_RUNTIME) -> dict[str, Any]:
    interpreter = runtime / "venv" / "bin" / "python"
    result = subprocess.run(
        [
            str(interpreter), str(DEFAULT_VAD_CLI), "scan", "--audio", str(audio),
            "--model", str(model), "--policy", str(policy), "--output", str(output),
        ],
        capture_output=True, text=True, timeout=3600, check=False,
    )
    if result.returncode or not output.is_file():
        raise WindowRequestError(
            "unknown_internal", "vad_process_failed",
            (result.stdout + "\n" + result.stderr).strip()[-2000:], True,
        )
    return json.loads(output.read_text(encoding="utf-8"))


def default_request_runner(window_audio: Path, raw_output: Path, model: str,
                           base_url: str | None, prompt: str | None = None, language: str | None = None,
                           word_timestamps: bool = False) -> dict[str, Any]:
    error_output = raw_output.with_suffix(".error.json")
    script = ROOT / "scripts" / "omlx_request.py"
    command = [
        sys.executable, str(script), "--audio", str(window_audio), "--output", str(raw_output),
        "--error-output", str(error_output), "--model", model,
    ]
    if base_url:
        command.extend(["--base-url", base_url])
    if prompt:
        command.extend(["--prompt", prompt])
    if language:
        command.extend(["--language", language])
    if word_timestamps:
        command.append("--word-timestamps")
    result = subprocess.run(command, capture_output=True, text=True, timeout=22000, check=False)
    if result.returncode or not raw_output.is_file():
        detail: Any = None
        if error_output.is_file():
            try:
                detail = json.loads(error_output.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                detail = error_output.read_text(encoding="utf-8", errors="replace")[-2000:]
        status = detail.get("http_status") if isinstance(detail, dict) else None
        retryable = status is None or status == 429 or (isinstance(status, int) and status >= 500)
        raise WindowRequestError(
            "transport_timeout" if status is None else "model_crashed" if retryable else "response_malformed",
            "omlx_window_request_failed", str(detail or result.stderr or result.stdout)[-2000:], retryable,
        )
    return json.loads(raw_output.read_text(encoding="utf-8"))


ECHO_HEAD = 8                          # the context's first words that, read out at the start, mark an echo
ECHO_MIN = 4                           # a shorter context (one name) proves nothing by being said first
ECHO_SLACK = 3                         # words of speech ("um", "so") the echo may come after
LOOP_GRAM = 6                          # words in a passage that may be repeated
LOOP_REPEATS = 5                       # said this often, a passage is a loop, not speech
LOOP_SHARE = 0.10                      # of the answer's words inside such passages
LOOP_CUTS = 6                          # a looping window is cut in two, each half again while it loops: six levels at most
LOOP_MIN_MS = 30000                    # a stretch shorter than twice this is not cut again
SHORT_WORDS = 40                       # words per minute of detected speech below which speech was dropped
SHORT_MIN_SPEECH_MS = 30000            # less detected speech than this proves nothing by its few words
UNSPACED_SCRIPT = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff]")


def split_point(window: dict[str, Any], start_ms: int, end_ms: int) -> int:
    """Where to cut the stretch start_ms..end_ms of a window (times from the window's start): the middle of
    the pause nearest the middle, so no word is cut, provided it lies in the middle half; else the middle."""
    middle, span = (start_ms + end_ms) // 2, end_ms - start_ms
    speech = sorted((int(a), int(b)) for a, b in window.get("speech_segments_ms") or [] if int(b) > start_ms and int(a) < end_ms)
    pauses = [(a_end + b_start) // 2 for (_, a_end), (b_start, _) in zip(speech, speech[1:])
              if b_start - a_end >= 200 and start_ms + span // 4 <= (a_end + b_start) // 2 <= end_ms - span // 4]
    return min(pauses, key=lambda point: abs(point - middle)) if pauses else middle


def cut_audio(source: Path, start_ms: int, end_ms: int, target: Path) -> None:
    """The part of a window's audio from start_ms to end_ms, as the windows themselves are written."""
    import shutil
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise WindowRequestError("response_malformed", "asr_window_looped", "ffmpeg is needed to cut a window in pieces", False)
    done = subprocess.run([ffmpeg, "-nostdin", "-y", "-i", str(source), "-ss", f"{start_ms / 1000:.3f}", "-t",
                           f"{(end_ms - start_ms) / 1000:.3f}", "-map_metadata", "-1", "-vn", "-ac", "1", "-ar", "16000",
                           "-c:a", "pcm_s16le", str(target)], capture_output=True, timeout=600)
    if done.returncode or not target.is_file() or target.stat().st_size == 0:
        raise WindowRequestError("response_malformed", "asr_window_looped",
                                 "cutting a window in pieces failed: " + done.stderr.decode("utf-8", "replace")[-300:], False)


def merge_pieces(pieces: list[tuple[int, dict[str, Any]]], duration_ms: int) -> dict[str, Any]:
    """The answers for the pieces of a window as one answer for the window: the texts in order, the
    segments moved to where each piece began."""
    segments, texts = [], []
    for index, (start, raw) in enumerate(pieces):
        end = pieces[index + 1][0] if index + 1 < len(pieces) else duration_ms
        text = str(raw.get("text") or "").strip() or " ".join(str(s.get("text") or "").strip() for s in raw.get("segments") or []).strip()
        texts.append(text)
        for segment in raw.get("segments") or []:
            try:
                begun, ended = start / 1000 + float(segment["start"]), start / 1000 + float(segment["end"])
            except (KeyError, TypeError, ValueError):
                begun, ended = start / 1000, end / 1000
            segments.append({**segment, "start": begun, "end": min(ended, end / 1000)})
    merged = {"text": " ".join(texts), "segments": segments}
    for key in ("language", "model"):
        if value := next((raw[key] for _, raw in pieces if raw.get(key)), None):
            merged[key] = value
    return merged


def loop_failure(raw: dict[str, Any]) -> str:
    """Why an answer, with or without a context, is a repetition loop ("" when it is not). Qwen3-ASR can
    get stuck and write one word or one paragraph over and over (a 15-minute window came back as 8,000
    words of "no no no"; others looped a paragraph from the middle on). Such an answer spans the whole
    window, so the coverage check accepts it. The measure is the share of the answer's words inside
    six-word passages that occur five or more times. Over 845 saved windows, 11 looped ones measured 62% to
    100% and no other window more than 2%, so 10% leaves a wide margin on both sides; spoken repeats
    ("no, no, no, no", a chorus) stay far below it."""
    text = str(raw.get("text") or "") or " ".join(str(s.get("text") or "") for s in raw.get("segments") or [])
    words = re.findall(r"\w+", text.lower())
    if len(words) < LOOP_GRAM:
        return ""
    grams = [tuple(words[i:i + LOOP_GRAM]) for i in range(len(words) - LOOP_GRAM + 1)]
    counts = collections.Counter(grams)
    covered = bytearray(len(words))
    for i, gram in enumerate(grams):
        if counts[gram] >= LOOP_REPEATS:
            covered[i:i + LOOP_GRAM] = b"\x01" * LOOP_GRAM
    share = sum(covered) / len(words)
    return f"the transcript loops ({share:.0%} of it is repeated)" if share >= LOOP_SHARE else ""


def speech_within(window: dict[str, Any], start_ms: int, end_ms: int) -> int:
    """How much speech VAD found between start_ms and end_ms of a window (times from its start), in ms."""
    speech = _normalize_intervals(window.get("speech_segments_ms") or [], window["duration_ms"])
    return sum(max(0, min(b, end_ms) - max(a, start_ms)) for a, b in speech)


def word_count(raw: dict[str, Any]) -> float:
    """An answer's words: its text (else its segments'), marks not counted, one word per two characters
    in scripts written without spaces (Chinese, Japanese, Thai...)."""
    text = str(raw.get("text") or "").strip() or " ".join(str(s.get("text") or "") for s in raw.get("segments") or [])
    return (sum(1 for token in UNSPACED_SCRIPT.sub(" ", text).split() if re.search(r"\w", token))
            + len(UNSPACED_SCRIPT.findall(text)) / 2)


def short_failure(raw: dict[str, Any], window: dict[str, Any], start_ms: int = 0, end_ms: int | None = None) -> str:
    """Why an answer has too few words for the speech in its audio ("" when it has enough): a speech
    model can return a sentence for a quarter of an hour of talk (Qwen3-ASR answered a 14-minute window
    with 14 words), and the coverage check does not see it when one segment spans the window. Counted per
    minute of the speech VAD found, not of audio, so music and silence never count against an answer.
    Over 950 saved windows the slowest measured 91 words per minute of speech and most 150-220, so 40
    leaves a wide margin; less than half a minute of speech is never judged. Words in scripts written
    without spaces (Chinese, Japanese, Thai...) are counted as one per two characters."""
    if raw.get("finish_reason") == "no_speech":
        return ""
    end_ms = window["duration_ms"] if end_ms is None else end_ms
    spoken = speech_within(window, start_ms, end_ms) if "speech_segments_ms" in window else end_ms - start_ms
    if spoken < SHORT_MIN_SPEECH_MS:
        return ""
    count = word_count(raw)
    minutes = spoken / 60000
    if count >= SHORT_WORDS * minutes:
        return ""
    shown = math.floor(count)
    return f"{shown} word{'' if shown == 1 else 's'} for {minutes:.1f} minutes of speech"


def hint_failure(raw: dict[str, Any], window: dict[str, Any], hint: str) -> str:
    """Why a window transcribed with a context cannot be kept ("" when it can). The context is the
    episode's names ("Maya Lindqvist Daniel Okafor Ruth Calder"); a window failing here is transcribed
    again without it.
    - Read out first: Qwen3-ASR can open its answer with the context word for word and then the speech
      (with the earlier labelled context it did so in about a quarter of windows). Speech that names the
      same people in its own words ("I'm Maya Lindqvist, and with me is Daniel Okafor") does not match.
    - Too few words for the speech (short_failure): it can answer with the context and drop the speech
      (a 14-minute window came back as 14 words).
    - Mostly the context: an answer that loops over the context's words.
    A names list read out in the middle of the speech, or a list of one name, cannot be told from speech
    that names those people, and is kept."""
    text = str(raw.get("text") or "") or " ".join(str(s.get("text") or "") for s in raw.get("segments") or [])
    head = re.findall(r"\w+", hint.lower())[:ECHO_HEAD]
    tokens = re.findall(r"\w+", text.lower())
    if len(head) >= ECHO_MIN and any(tokens[i:i + len(head)] == head for i in range(min(ECHO_SLACK, len(tokens)) + 1)):
        return "the transcript reads the hint out"
    if problem := short_failure(raw, window):
        return problem
    grams = lambda value: {" ".join(g) for g in zip(*[re.findall(r"\w+", value.lower())[i:] for i in range(6)])}
    spoken, hinted = grams(text), grams(hint)
    if spoken and len(spoken & hinted) / len(spoken) > 0.3:
        return "the transcript repeats the hint"
    return ""


def prompts_path(raw_path: Path) -> Path:
    """Where an attempt records, before each request, the context the answer about to be written is asked
    with ([] for none; a pieced answer is asked without), so a crash leaves the record that matches (6.7)."""
    return raw_path.with_name(raw_path.stem + ".prompts.json")


def recovered_failure(raw_path: Path, window: dict[str, Any]) -> str:
    """Why an answer found on disk after an interrupted attempt cannot be kept ("" when it can): the loop
    check, and the read-back checks for the context that answer was asked with. An attempt that
    recorded none (begun before 6.7), or an unreadable answer, is asked for again: what produced it is
    not known."""
    try:
        raw = json.loads(raw_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        return f"unreadable: {error}"
    if not isinstance(raw, dict):
        return "not an answer"
    if raw.get("finish_reason") == "no_speech":
        return ""
    try:
        record = json.loads(prompts_path(raw_path).read_text(encoding="utf-8"))
        prompts = record["prompts"]
    except (OSError, ValueError, KeyError, TypeError):
        return "the contexts the attempt sent were not recorded"
    settled = record.get("pieced") is True              # already cut for being short: kept as it is
    return (loop_failure(raw) or (short_failure(raw, window) if not prompts and not settled else "")
            or next((p for p in (hint_failure(raw, window, str(prompt)) for prompt in prompts) if p), ""))


class TranscriptionRunner:
    def __init__(self, store: PodcastStore, job_id: str, audio_path: str | Path,
                 job_root: str | Path, *, window_policy_path: str | Path = DEFAULT_WINDOW_POLICY,
                 vad_model_path: str | Path = DEFAULT_VAD_MODEL, runtime_root: str | Path = DEFAULT_RUNTIME,
                 asr_model: str = DEFAULT_ASR_MODEL, omlx_base_url: str | None = None,
                 model_arbiter_root: str | Path = DEFAULT_MODEL_ARBITER_STATE,
                 vad_runner: VADRunner | None = None, request_runner: RequestRunner | None = None,
                 asr_prompt: str | list[str] = "", language: str = "", language_name: str = "",
                 hint_note: str = "", word_timestamps: bool = False, asr_options: dict[str, Any] | None = None):
        self.store = store
        self.job_id = job_id
        self.audio_path = Path(audio_path)
        self.job_root = Path(job_root)
        self.asr_root = self.job_root / "asr"
        self.window_policy_path = Path(window_policy_path)
        self.vad_model_path = Path(vad_model_path)
        self.runtime_root = Path(runtime_root)
        self.asr_model = asr_model
        self.omlx_base_url = omlx_base_url
        self.model_arbiter_root = Path(model_arbiter_root)
        self.vad_runner = vad_runner or (
            lambda audio, model, policy, output: default_vad_runner(audio, model, policy, output, self.runtime_root)
        )
        self.use_model_arbiter = request_runner is None
        self.request_runner = request_runner or default_request_runner
        # contexts for every window, tried in order, then none. The transcription step sends one: the
        # episode's names (podnote.asr_names), or none at all
        prompts = [asr_prompt] if isinstance(asr_prompt, str) else list(asr_prompt)
        self.asr_prompts = [p.strip() for p in prompts if p and p.strip()]
        # the episode's language (code), and the name the speech model is told ("English"; "" = not told):
        # told nothing it guesses, told the wrong one it translates
        self.language = language
        self.asr_language = {"language": language_name} if language_name else {}
        # why no context is sent, when the ASR profile sends none ("cohere-… takes no hint"): recorded per
        # window instead of "none", which means no reliable name was found
        self.hint_note = hint_note
        self.asr_extra = {"word_timestamps": True} if word_timestamps else {}
        # how the model is asked (asr_profiles.Resolved.fingerprint), part of the plan's and every window's
        # identity; None for the profile every job had before profiles, so those jobs resume unchanged
        self.asr_options = asr_options

    def _registered(self, artifact_id: str) -> dict[str, Any] | None:
        full_id = f"{self.job_id}:{artifact_id}"
        for artifact in self.store.list_artifacts(self.job_id):
            if artifact["artifact_id"] == full_id:
                path = Path(artifact["path"])
                if not path.is_file() or file_sha256(path) != artifact["sha256"] or path.stat().st_size != artifact["byte_size"]:
                    raise TranscriptionError(f"Registered artifact failed read-back: {full_id}")
                return artifact
        return None

    def _packet_id(self, sequence: int) -> str:
        # packets.packet_id is globally keyed in schema v1; namespace it by the
        # full job hash without exposing user-controlled text in filenames.
        return f"asr-{payload_hash(self.job_id)}-window-{sequence:04d}"

    def validate_runtime(self) -> dict[str, Any]:
        problem = runtime_problem(self.runtime_root, self.vad_model_path, self.window_policy_path)
        if problem:
            raise TranscriptionError(problem)
        ready = json.loads((self.runtime_root / "READY.json").read_text(encoding="utf-8"))
        if not (self.runtime_root / "venv" / "bin" / "python").is_file():
            raise TranscriptionError("VAD runtime interpreter is absent")
        return ready

    def _validate_vad_artifact(self, path: Path) -> dict[str, Any]:
        body = json.loads(path.read_text(encoding="utf-8"))
        if body.get("schema_version") != 1:
            raise TranscriptionError("Unsupported VAD artifact schema")
        if body.get("source", {}).get("sha256") != sha256_file(self.audio_path):
            raise TranscriptionError("VAD artifact source hash mismatch")
        if body.get("model", {}).get("sha256") != file_sha256(self.vad_model_path):
            raise TranscriptionError("VAD artifact model hash mismatch")
        duration_ms = int(body["source"]["decoded_duration_ms"])
        intervals: list[tuple[int, int]] = []
        cursor = -1
        for item in body.get("speech_intervals_ms", []):
            start, end = int(item["start_ms"]), int(item["end_ms"])
            if start < 0 or end <= start or end > duration_ms or start < cursor:
                raise TranscriptionError("VAD artifact contains invalid or unordered speech intervals")
            intervals.append((start, end))
            cursor = end
        return body

    @staticmethod
    def _validate_materialized_window(path: Path, window: dict[str, Any]) -> dict[str, Any]:
        probe = probe_audio(path)
        expected = int(window["duration_ms"])
        actual = int(round(float(probe["duration_seconds"]) * 1000))
        tolerance = max(50, int(expected * 0.001))
        if abs(actual - expected) > tolerance:
            raise TranscriptionError(
                f"Recovered window duration mismatch: expected {expected} ms, received {actual} ms"
            )
        return probe

    def _finalize_open_attempt(self, operation: str, artifact_path: Path,
                               descriptor: Callable[[], dict[str, Any]], validator: Callable[[Path], Any]) -> bool:
        open_attempts = [
            attempt for attempt in self.store.list_open_attempts(self.job_id)
            if attempt["operation"] == operation
        ]
        if not open_attempts:
            return False
        if len(open_attempts) != 1:
            raise TranscriptionError(f"Multiple open attempts for {operation}")
        attempt = open_attempts[0]
        if artifact_path.is_file():
            validator(artifact_path)
            self.store.succeed_attempt(
                attempt["attempt_id"], expected_revision=self.store.get_job(self.job_id)["revision"],
                artifacts=[descriptor()], finish_reason="recovered_persisted_output",
            )
            return True
        self.store.fail_attempt(
            attempt["attempt_id"], failure_class="unknown_internal", failure_code="interrupted_without_output",
            diagnostic=f"Open {operation} attempt had no durable output", retryable=True,
            expected_revision=self.store.get_job(self.job_id)["revision"],
        )
        return False

    def prepare(self) -> dict[str, Any]:
        job = self.store.get_job(self.job_id)
        if job["stage"] != "transcribing":
            raise TranscriptionError(f"Transcription preparation requires transcribing, received {job['stage']}")
        if not self.audio_path.is_file():
            raise TranscriptionError(f"Source audio is absent: {self.audio_path}")
        self.validate_runtime()
        self.asr_root.mkdir(parents=True, exist_ok=True)
        source_sha256 = sha256_file(self.audio_path)
        source_duration_ms = int(round(probe_audio(self.audio_path)["duration_seconds"] * 1000))
        policy = WindowPolicy.load(self.window_policy_path)

        vad_path = self.asr_root / "vad-speech-v1.json"
        vad_descriptor = lambda: artifact_descriptor(self.job_id, "vad-speech-v1", "vad-speech", vad_path)
        if self._registered("vad-speech-v1"):
            vad = self._validate_vad_artifact(vad_path)
        else:
            if vad_path.is_file() and not any(
                attempt["operation"] == "vad_scan" for attempt in self.store.list_open_attempts(self.job_id)
            ):
                vad_path.unlink()
            if self._finalize_open_attempt("vad_scan", vad_path, vad_descriptor, self._validate_vad_artifact):
                vad = self._validate_vad_artifact(vad_path)
            else:
                request_identity = payload_hash({
                    "source_sha256": source_sha256,
                    "policy_sha256": file_sha256(self.window_policy_path),
                    "model_sha256": file_sha256(self.vad_model_path),
                })
                attempt = self.store.start_attempt(
                    self.job_id, stage="transcribing", operation="vad_scan", operation_class="vad_scan",
                    payload_sha256=request_identity, deterministic=False, generation_started=False,
                    model="silero-vad-6.2.1-onnx", expected_revision=self.store.get_job(self.job_id)["revision"],
                )
                started = time.monotonic()
                try:
                    self.vad_runner(self.audio_path, self.vad_model_path, self.window_policy_path, vad_path)
                    vad = self._validate_vad_artifact(vad_path)
                except WindowRequestError as error:
                    self.store.fail_attempt(
                        attempt["attempt_id"], failure_class=error.failure_class,
                        failure_code=error.failure_code, diagnostic=str(error), retryable=error.retryable,
                        expected_revision=self.store.get_job(self.job_id)["revision"],
                        elapsed_ms=int((time.monotonic() - started) * 1000),
                    )
                    raise
                self.store.succeed_attempt(
                    attempt["attempt_id"], expected_revision=self.store.get_job(self.job_id)["revision"],
                    elapsed_ms=int((time.monotonic() - started) * 1000), artifacts=[vad_descriptor()],
                )

        vad_duration_ms = int(vad["source"]["decoded_duration_ms"])
        if abs(vad_duration_ms - source_duration_ms) > max(1000, int(source_duration_ms * 0.002)):
            raise TranscriptionError("VAD/source duration mismatch")
        speech = [(int(item["start_ms"]), int(item["end_ms"])) for item in vad["speech_intervals_ms"]]
        windows = plan_vad_windows(vad_duration_ms, speech, policy)
        plan_path = self.asr_root / "window-plan-v1.json"
        plan_body = {
            "schema_version": 1,
            "job_id": self.job_id,
            "source_sha256": source_sha256,
            "source_duration_ms": vad_duration_ms,
            "policy_sha256": file_sha256(self.window_policy_path),
            "vad_artifact_sha256": file_sha256(vad_path),
            "asr_model": self.asr_model,
            **({"asr_options": self.asr_options} if self.asr_options is not None else {}),
            "windows": windows,
        }
        if self._registered("window-plan-v1"):
            persisted = json.loads(plan_path.read_text(encoding="utf-8"))
            if payload_hash(persisted) != payload_hash(plan_body):
                raise TranscriptionError("Registered window plan differs from deterministic reconstruction")
        else:
            atomic_json(plan_path, plan_body)
            self.store.record_decision(
                self.job_id, operation="vad_window_plan", expected_revision=self.store.get_job(self.job_id)["revision"],
                payload={"window_count": len(windows)},
                artifacts=[artifact_descriptor(self.job_id, "window-plan-v1", "asr-window-plan", plan_path)],
            )

        packets = []
        for window in windows:
            packet_id = self._packet_id(int(window["sequence"]))
            packet_payload = {
                "source_sha256": source_sha256,
                "policy_sha256": plan_body["policy_sha256"],
                "asr_model": self.asr_model,
                **({"asr_options": self.asr_options} if self.asr_options is not None else {}),
                "window": window,
            }
            packets.append({
                "packet_id": packet_id,
                "packet_version": 1,
                "stage": "transcribing",
                "source_range": {
                    "start_ms": window["start_ms"], "end_ms": window["end_ms"],
                    "duration_ms": window["duration_ms"], "sequence": window["sequence"],
                },
                "overlap_units": 0,
                "payload_sha256": payload_hash(packet_payload),
            })
        self.store.record_packets(
            self.job_id, packets, expected_revision=self.store.get_job(self.job_id)["revision"]
        )

        window_dir = self.asr_root / "windows"
        manifests = []
        for window in windows:
            sequence = int(window["sequence"])
            packet_id = self._packet_id(sequence)
            artifact_id = f"asr-window-input-{sequence:04d}"
            target = window_dir / f"window-{sequence:04d}.wav"
            if self._registered(artifact_id):
                manifests.append({**window, "path": str(target), "window_sha256": file_sha256(target)})
                continue
            operation = f"materialize_{packet_id}"
            descriptor = lambda: artifact_descriptor(
                self.job_id, artifact_id, "asr-window-input", target
            )
            if target.is_file() and not any(
                attempt["operation"] == operation for attempt in self.store.list_open_attempts(self.job_id)
            ):
                target.unlink()
            if self._finalize_open_attempt(
                operation, target, descriptor,
                lambda path, expected=window: self._validate_materialized_window(path, expected),
            ):
                manifests.append({**window, "path": str(target), "window_sha256": file_sha256(target)})
                continue
            attempt = self.store.start_attempt(
                self.job_id, stage="transcribing", operation=operation, operation_class="audio_window",
                payload_sha256=self.store.get_packet(self.job_id, packet_id)["payload_sha256"],
                packet_id=packet_id, packet_version=1, deterministic=False, generation_started=False,
                expected_revision=self.store.get_job(self.job_id)["revision"],
            )
            started = time.monotonic()
            try:
                manifest = materialize_windows(self.audio_path, [window], window_dir)[0]
            except Exception as error:
                self.store.fail_attempt(
                    attempt["attempt_id"], failure_class="unknown_internal", failure_code="window_materialization_failed",
                    diagnostic=f"{type(error).__name__}: {error}", retryable=True,
                    expected_revision=self.store.get_job(self.job_id)["revision"],
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )
                raise
            self.store.succeed_attempt(
                attempt["attempt_id"], expected_revision=self.store.get_job(self.job_id)["revision"],
                elapsed_ms=int((time.monotonic() - started) * 1000), artifacts=[descriptor()],
            )
            manifests.append(manifest)
        return {"vad": vad, "plan": plan_body, "window_manifests": manifests}

    def _window_for_packet(self, packet_id: str) -> dict[str, Any]:
        plan = json.loads((self.asr_root / "window-plan-v1.json").read_text(encoding="utf-8"))
        sequence = int(packet_id.rsplit("-", 1)[1])
        return next(window for window in plan["windows"] if int(window["sequence"]) == sequence)

    def _request_with_hint(self, window_audio: Path, raw_path: Path, window: dict[str, Any],
                           base_url: str | None) -> tuple[dict[str, Any], str]:
        """One window with each context in turn (the transcription step gives one: the episode's names),
        then without one: an answer that fails loop_failure() or hint_failure() is asked for again with the
        next. A loop is the same on the same audio, so a window that loops even without a context is cut in
        two at a pause and each half asked for alone (see _in_pieces). Returns (raw response, status):
        "sent" (the first context or a later one), "used"/"used (shorter hint)" (earlier versions' words;
        kept so old records read),
        "dropped: <why>", "none" when there was no context, or "not sent: <why>" when the ASR profile sends
        none; "; looped: cut into N pieces" is added when
        the window had to be cut. "used" in older records meant the same as "sent": the request carried the
        context and its answer passed the checks, which does not prove the model acted on it."""
        problems = []
        for index, prompt in enumerate(self.asr_prompts):
            atomic_json(prompts_path(raw_path), {"prompts": [prompt]})       # what the answer on disk was asked with
            raw = self.request_runner(window_audio, raw_path, self.asr_model, base_url, prompt=prompt,
                                      **self.asr_language, **self.asr_extra)
            problem = loop_failure(raw) or hint_failure(raw, window, prompt)
            if not problem:
                return raw, "sent"
            problems.append(problem)
            raw_path.unlink(missing_ok=True)
        status = (f"dropped: {'; '.join(problems)}" if problems else
                  f"not sent: {self.hint_note}" if self.hint_note else "none")
        atomic_json(prompts_path(raw_path), {"prompts": []})                 # from here on, answers without one
        raw = self.request_runner(window_audio, raw_path, self.asr_model, base_url, **self.asr_language, **self.asr_extra)
        looped, short = loop_failure(raw), short_failure(raw, window)
        if not looped and not short:
            return raw, status
        if looped:
            raw_path.unlink(missing_ok=True)              # a looped answer must not be taken up again after a crash
            pieces = self._in_pieces(window, window_audio, raw_path, base_url, 0, window["duration_ms"], 1)
        else:
            # A short answer stays on disk while the pieces are asked for (a crash re-checks it and asks again),
            # and is kept whenever the pieces are no better: cutting must never cost an answer or an episode.
            whole = raw

            def kept(why: str) -> tuple[dict[str, Any], str]:
                atomic_json(prompts_path(raw_path), {"prompts": [], "pieced": True})   # settled: not cut again
                print(f"ASR window {window['sequence']}: {short}; {why}, kept whole", file=sys.stderr)
                return whole, f"{status}; short ({short}): {why}, kept whole"

            if window["duration_ms"] < 2 * LOOP_MIN_MS:
                return kept("too short to cut")
            try:
                pieces = self._in_pieces(window, window_audio, raw_path, base_url, 0, window["duration_ms"], 1)
            except WindowRequestError as error:
                return kept(f"pieces failed ({error.failure_code})")
            merged = merge_pieces(pieces, window["duration_ms"])
            if word_count(merged) < word_count(whole):
                return kept("pieces had fewer words")
            if loop_failure(merged):
                return kept("pieces loop together")
            try:
                validate_asr_window(merged, window, expected_model=self.asr_model)
            except TemporalCoverageError:
                return kept("pieces miss speech")
        raw = merge_pieces(pieces, window["duration_ms"])
        atomic_json(raw_path, raw)
        if not looped:
            atomic_json(prompts_path(raw_path), {"prompts": [], "pieced": True})   # settled: not cut again after a crash
        why = "looped" if looped else f"short ({short})"
        ends = [start for start, _ in pieces[1:]] + [window["duration_ms"]]
        left = sum(1 for (start, piece), end in zip(pieces, ends) if short_failure(piece, window, start, end))
        if left:
            print(f"ASR window {window['sequence']}: {left} of {len(pieces)} pieces still have too few words for "
                  f"their speech; kept as answered", file=sys.stderr)
        return raw, f"{status}; {why}: cut into {len(pieces)} pieces" + (f"; {left} still short" if left else "")

    def _in_pieces(self, window: dict[str, Any], window_audio: Path, raw_path: Path, base_url: str | None,
                   start_ms: int, end_ms: int, depth: int) -> list[tuple[int, dict[str, Any]]]:
        """The part of the window from start_ms to end_ms in two halves, each asked for without a context; a
        half that loops, or has too few words for its speech (short_failure), is cut again, and so on while a
        stretch is still at least a minute long. A loop that survives the cuts fails the window; a short
        piece that cannot be cut again is kept as answered (the caller counts it). Returns (start_ms, raw
        response) per piece."""
        middle = split_point(window, start_ms, end_ms)
        pieces: list[tuple[int, dict[str, Any]]] = []
        for start, end in ((start_ms, middle), (middle, end_ms)):
            if not speech_within(window, start, end) and "speech_segments_ms" in window:
                pieces.append((start, {"model": self.asr_model, "text": "", "segments": []}))   # no speech: not asked
                continue
            part = raw_path.with_name(f"{raw_path.stem}.part-{start}.wav")
            part_raw = part.with_suffix(".json")
            try:
                cut_audio(window_audio, start, end, part)
                raw = self.request_runner(part, part_raw, self.asr_model, base_url, **self.asr_language, **self.asr_extra)
            finally:
                part.unlink(missing_ok=True)
                part_raw.unlink(missing_ok=True)
            looped = loop_failure(raw)
            if not looped and (not short_failure(raw, window, start, end)
                               or depth >= LOOP_CUTS or end - start < 2 * LOOP_MIN_MS):
                pieces.append((start, raw))
            elif looped and (depth >= LOOP_CUTS or end - start < 2 * LOOP_MIN_MS):
                raise WindowRequestError(
                    "response_malformed", "asr_window_looped",
                    f"the speech model keeps looping on {(end - start) / 1000:.0f} seconds of audio, "
                    f"at {start / 1000:.0f} s in the window, even cut into pieces", False)
            else:
                pieces += self._in_pieces(window, window_audio, raw_path, base_url, start, end, depth + 1)
        return pieces

    def transcribe_next(self) -> dict[str, Any]:
        job = self.store.get_job(self.job_id)
        if job["stage"] != "transcribing":
            raise TranscriptionError(f"Window transcription requires transcribing, received {job['stage']}")
        packets = self.store.list_packets(self.job_id, "transcribing")
        if not packets:
            raise TranscriptionError("No ASR window packets are prepared")
        accepted_ids = {artifact["artifact_id"] for artifact in self.store.list_artifacts(self.job_id, "asr-window-accepted")}
        packet = next((item for item in packets if f"{self.job_id}:{item['packet_id']}-accepted" not in accepted_ids), None)
        if packet is None:
            return self.assemble()
        packet_id = packet["packet_id"]
        window = self._window_for_packet(packet_id)
        window_audio = self.asr_root / "windows" / f"window-{window['sequence']:04d}.wav"
        if not window_audio.is_file():
            raise TranscriptionError(f"Prepared window audio is absent: {window_audio}")
        open_attempts = [
            item for item in self.store.list_open_attempts(self.job_id)
            if item["operation"] == "transcribe_window" and item["packet_id"] == packet_id
        ]
        if len(open_attempts) > 1:
            raise TranscriptionError(f"Multiple open ASR attempts for {packet_id}")
        reused = None
        if open_attempts:
            attempt = open_attempts[0]
            raw_path = self.asr_root / "raw" / f"{packet_id}-{attempt['attempt_id']}.json"
            if not raw_path.is_file():
                self.store.fail_attempt(
                    attempt["attempt_id"], failure_class="unknown_internal", failure_code="interrupted_without_output",
                    diagnostic=f"Open ASR attempt for {packet_id} had no durable output", retryable=True,
                    expected_revision=self.store.get_job(self.job_id)["revision"],
                )
                open_attempts = []
            elif problem := recovered_failure(raw_path, window):
                # The request writes its answer before the loop and read-back checks run, so an answer left by
                # a crash may never have been checked: it is checked now, and one that fails is asked for again
                # within the same attempt (it is no failed attempt: it never counts towards the ceiling).
                print(f"answer left by an interrupted attempt for {packet_id} fails the checks ({problem}); asking again",
                      file=sys.stderr)
                raw_path.unlink(missing_ok=True)
                reused = attempt
                open_attempts = []
        # A window in which VAD found no speech (an outro, silence) is never sent to the speech model: its answer
        # over music could only loop or fail, and would be dropped anyway.
        silent = not _normalize_intervals(window.get("speech_segments_ms") or [], window["duration_ms"])
        if not open_attempts:
            # The model slot is taken first: a busy slot is waiting, not a failed attempt, so it never
            # counts towards the ledger's attempt ceiling (and never blocks the episode).
            slot = contextlib.nullcontext({"base_url": self.omlx_base_url}) if silent else asr_model_session(
                self.job_id, owner="podcast-transcription", model=self.asr_model,
                state_root=self.model_arbiter_root, base_url=self.omlx_base_url,
                operation=f"transcribe:{packet_id}",
            ) if self.use_model_arbiter else contextlib.nullcontext({"base_url": self.omlx_base_url})
            with slot as settings:
                attempt = reused or self.store.start_attempt(
                    self.job_id, stage="transcribing", operation="transcribe_window", operation_class="asr_window",
                    payload_sha256=packet["payload_sha256"], packet_id=packet_id, packet_version=packet["packet_version"],
                    deterministic=False, generation_started=False, model=self.asr_model,
                    expected_revision=self.store.get_job(self.job_id)["revision"],
                )
                raw_path = self.asr_root / "raw" / f"{packet_id}-{attempt['attempt_id']}.json"
                raw_path.parent.mkdir(parents=True, exist_ok=True)
                atomic_json(prompts_path(raw_path), {"prompts": self.asr_prompts[:1]})   # updated before each request
                started = time.monotonic()
                try:
                    if silent:
                        raw, hint_status = {"model": self.asr_model, "text": "", "segments": [],
                                            "finish_reason": "no_speech"}, "no speech: the model was not asked"
                        atomic_json(raw_path, raw)
                    else:
                        raw, hint_status = self._request_with_hint(window_audio, raw_path, window, settings["base_url"])
                    if not raw_path.is_file():
                        atomic_json(raw_path, raw)
                except Exception as caught:
                    error = caught if isinstance(caught, WindowRequestError) else WindowRequestError(
                        "model_crashed", "model_arbitration_or_request_failed",
                        f"{type(caught).__name__}: {caught}", True,
                    )
                    self.store.fail_attempt(
                        attempt["attempt_id"], failure_class=error.failure_class,
                        failure_code=error.failure_code, diagnostic=str(error), retryable=error.retryable,
                        expected_revision=self.store.get_job(self.job_id)["revision"],
                        elapsed_ms=int((time.monotonic() - started) * 1000),
                    )
                    if self.store.get_job(self.job_id)["stage"] == "blocked_needs_human":
                        error.retryable = False     # the record has given up: a later try could only start afresh
                    raise
        else:
            started = time.monotonic()
            raw = json.loads(raw_path.read_text(encoding="utf-8"))
            hint_status = "recovered output"

        raw_descriptor = artifact_descriptor(
            self.job_id, f"{packet_id}-raw-{attempt['attempt_id']}", "asr-window-raw", raw_path
        )
        try:
            coverage = validate_asr_window(raw, window, expected_model=self.asr_model)
        except TemporalCoverageError as error:
            self.store.fail_attempt(
                attempt["attempt_id"], failure_class="coverage_incomplete", failure_code="window_coverage_incomplete",
                diagnostic=str(error), retryable=False,
                expected_revision=self.store.get_job(self.job_id)["revision"],
                elapsed_ms=int((time.monotonic() - started) * 1000), artifacts=[raw_descriptor],
            )
            raise
        text = "" if coverage.get("no_speech") else (str(raw.get("text") or "").strip() or " ".join(
            str(segment.get("text") or "").strip() for segment in raw.get("segments") or []
        ).strip())
        accepted_path = self.asr_root / "accepted" / f"{packet_id}.json"
        accepted_body = {
            "schema_version": 1,
            "packet_id": packet_id,
            "packet_version": packet["packet_version"],
            "window": window,
            "model": self.asr_model,
            "raw_artifact_path": str(raw_path),
            "raw_artifact_sha256": file_sha256(raw_path),
            "text": text,
            "language": raw.get("language"),
            "coverage": coverage,
            "asr_hint": hint_status,
        }
        atomic_json(accepted_path, accepted_body)
        accepted_descriptor = artifact_descriptor(
            self.job_id, f"{packet_id}-accepted", "asr-window-accepted", accepted_path
        )
        self.store.succeed_attempt(
            attempt["attempt_id"], expected_revision=self.store.get_job(self.job_id)["revision"],
            elapsed_ms=int((time.monotonic() - started) * 1000), finish_reason=str(raw.get("finish_reason") or "accepted"),
            artifacts=[raw_descriptor, accepted_descriptor],
        )
        return {
            "status": "window_accepted", "packet_id": packet_id,
            "accepted": len(self.store.list_artifacts(self.job_id, "asr-window-accepted")),
            "total": len(packets),
        }

    def assemble(self) -> dict[str, Any]:
        packets = self.store.list_packets(self.job_id, "transcribing")
        accepted = self.store.list_artifacts(self.job_id, "asr-window-accepted")
        if len(accepted) != len(packets):
            return {"status": "windows_pending", "accepted": len(accepted), "total": len(packets)}
        transcript_path = self.asr_root / "transcript-v1.json"
        if not self._registered("transcript-v1"):
            bodies = [json.loads(Path(item["path"]).read_text(encoding="utf-8")) for item in accepted]
            bodies.sort(key=lambda body: body["window"]["sequence"])
            languages = [body.get("language") for body in bodies if body.get("language")]
            source = json.loads((self.asr_root / "window-plan-v1.json").read_text(encoding="utf-8"))
            transcript = {
                "schema_version": 1,
                "job_id": self.job_id,
                "status": "complete",
                "source": "omlx_asr",
                "model": self.asr_model,
                "language": self.language or (languages[0] if languages and all(item == languages[0] for item in languages) else "en"),
                "duration_seconds": int(round(source["source_duration_ms"] / 1000)),
                "audio_sha256": source["source_sha256"],
                "chunks": [
                    {
                        "id": body["window"]["sequence"],
                        "speaker": None,
                        "text": body["text"],
                        "confidence": None,
                    }
                    for body in bodies
                    if body["text"]                     # a window with no speech (an outro) adds nothing
                ],
            }
            if not transcript["chunks"]:
                raise TranscriptionError("no speech was found anywhere in the episode")
            # Per-window timing/coverage remains in immutable accepted-window
            # artifacts. The stage-boundary transcript uses the canonical
            # ordered-transcript contract consumed by post-ASR processing.
            validate("ordered_transcript", transcript)
            atomic_json(transcript_path, transcript)
            self.store.record_decision(
                self.job_id, operation="assemble_windowed_transcript",
                expected_revision=self.store.get_job(self.job_id)["revision"],
                payload={"window_count": len(bodies)},
                artifacts=[artifact_descriptor(self.job_id, "transcript-v1", "ordered-transcript", transcript_path)],
            )
        job = self.store.get_job(self.job_id)
        if job["stage"] == "transcribing":
            self.store.transition_job(
                self.job_id, "validating_transcript", expected_revision=job["revision"],
                reason="all ASR windows accepted and transcript assembled",
            )
        return {
            "status": "transcript_assembled",
            "path": str(transcript_path),
            "sha256": file_sha256(transcript_path),
            "window_count": len(packets),
            "job_stage": self.store.get_job(self.job_id)["stage"],
        }

    def run_all(self) -> dict[str, Any]:
        self.prepare()
        while self.store.get_job(self.job_id)["stage"] == "transcribing":
            result = self.transcribe_next()
            if result.get("status") == "transcript_assembled":
                return result
        raise TranscriptionError(f"Transcription stopped in {self.store.get_job(self.job_id)['stage']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run one isolated podcast transcription job")
    parser.add_argument("action", choices=("prepare", "tick", "run-all"))
    parser.add_argument("--state-root", required=True)
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--audio", required=True)
    parser.add_argument("--job-root", required=True)
    parser.add_argument("--window-policy", default=str(DEFAULT_WINDOW_POLICY))
    parser.add_argument("--vad-model", default=str(DEFAULT_VAD_MODEL))
    parser.add_argument("--runtime-root", default=str(DEFAULT_RUNTIME))
    parser.add_argument("--asr-model", default=DEFAULT_ASR_MODEL)
    parser.add_argument("--omlx-base-url")
    parser.add_argument("--model-arbiter-root", default=str(DEFAULT_MODEL_ARBITER_STATE))
    arguments = parser.parse_args(argv)
    with worker_session(arguments.state_root) as store:
        runner = TranscriptionRunner(
            store, arguments.job_id, arguments.audio, arguments.job_root,
            window_policy_path=arguments.window_policy,
            vad_model_path=arguments.vad_model,
            runtime_root=arguments.runtime_root,
            asr_model=arguments.asr_model,
            omlx_base_url=arguments.omlx_base_url,
            model_arbiter_root=arguments.model_arbiter_root,
        )
        if arguments.action == "prepare":
            prepared = runner.prepare()
            result = {
                "status": "prepared",
                "job_id": arguments.job_id,
                "window_count": len(prepared["plan"]["windows"]),
                "job_stage": store.get_job(arguments.job_id)["stage"],
            }
        elif arguments.action == "tick":
            result = runner.transcribe_next()
        else:
            result = runner.run_all()
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
