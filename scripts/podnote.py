#!/usr/bin/env python3
"""podnote — one podcast episode (an Apple Podcasts or YouTube link) -> one Markdown note. One process, run by hand.

    podnote.py <episode-url>                full run: resolve, download, ASR, note
    podnote.py --job-dir <dir>              note only, from an existing job directory
                                            (needs asr/transcript-v1.json + source/resolved-episode-v1.json)
    podnote.py --job-dir <dir> --model X    same, on a different text model. Model output is cached per job
                                            and per model under podnote/<model>/, so a rerun on the same
                                            model makes no model calls; delete that directory to redo it.
    add --force to overwrite an existing note for the same episode (or, when the note is another
    source's copy of the episode, to make this source's note beside it).
    add --language L to say the language the episode is spoken in (English name or ISO code): otherwise the
    show's confirmed language, else English; an episode whose title, description or source says
    another language is stopped before download until it is given. The speech model is told the
    language (told the wrong one it translates), and the note is written in it.

Design rules (do not relax):
  * This run has no scheduler, no queue, no state machine, no retries. It runs once and exits
    0 or 1; anything that feeds it episodes lives outside it. The one exception: an answer that
    came back in another language than the note's is asked for again (LANGUAGE_RETRIES), since
    the model slips at random and a second ask nearly always holds.
  * The model reads at most ~1,800 words of transcript at a time (the last part up to ~2,250).
  * The note is built by two short calls over those part notes - themes, then the summary -
    each cached on disk. If the themes call fails the part notes go in as they stand, so a
    bad call never costs the episode.
  * No validators that judge meaning. Only: did the model stop naturally, is there text, is it in
    the note's language.
  * References are grouped by Python from the parts' tagged works and quotes, never by a
    model. They are raw: titles and quotes come from automatic transcription and need the
    external QA pass before they can be trusted.
  * No scores and no truth judgements: checking claims needs an external source and is a
    separate, future pass.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import html
import json
import os
import re
import sys
import time
import urllib.parse
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import settings  # noqa: E402,F401  (importing it loads the project .env)
from files import atomic_write  # noqa: E402
import podshows  # noqa: E402  (the show registry: hosts, fixes, advertisers, folders)
import results  # noqa: E402  (the lines the queue reads)
from notes import read_front, utc, utc_now  # noqa: E402,F401  (reading notes: shared with the registry)
from podshows import show_key  # noqa: E402,F401  (an episode's registry key)
import notecheck  # noqa: E402  (the basic note check, for a notes folder without a standard of its own)
import sources  # noqa: E402  (where an episode link comes from: Apple Podcasts, YouTube)
import languages  # noqa: E402  (the language each episode is transcribed and written in)

CACHE = Path(settings.get("PODNOTE_CACHE", "/var/tmp/podnote"))            # job working directory
STATE = Path(settings.get("PODNOTE_STATE", "/var/tmp/podnote-state"))     # lock + ASR database
ROOT = Path(settings.get("PODNOTE_ROOT", str(Path.home() / "Notes")))      # notes go under it (an Obsidian vault works)
EPISODES = Path(settings.get("PODNOTE_NOTES_DIR", "Podcasts"))   # relative to ROOT
MODEL = settings.get("PODNOTE_MODEL", "gemma-4-26B-A4B-it-qat-4bit")


def skill_version() -> str:
    """The skill's version from SKILL.md (its single source), stamped on every note as skill_version."""
    path = HERE.parent / "SKILL.md"
    found = re.search(r"(?m)^version:\s*(\S+)", path.read_text(encoding="utf-8")) if path.is_file() else None
    return found.group(1) if found else "unknown"


SKILL_VERSION = skill_version()
# The tag the notes folder gives notes written by scripts rather than models (empty: none)
SCRIPT_TAG = settings.get("PODNOTE_SCRIPT_TAG", "").strip()
# The notes folder's own metadata standard, if it has one (each part optional), relative to ROOT
RULES = {"validator": "_meta/tools/metadata_contract.py", "models": "_meta/model-catalogue.json",
               "tags": "_meta/tag-vocabulary.json", "profile": "_meta/podcast-metadata-profile.json"}
# "wrong => Right", "!phrase", "@show => hosts" (see names.example.txt): yours, so kept with the state, outside
# the skill folder (which a deploy replaces and which is read-only)
NAMES_FILE = STATE / "names.txt"

SECTION_WORDS = int(settings.get("PODNOTE_SECTION_WORDS", "1800"))   # transcript words per part
SECTION_MAX_TOKENS = int(SECTION_WORDS * 1.0) + 200                       # a cap, not a target: notes grow with the part
THEMES_MAX_TOKENS = 3200
SUMMARY_MAX_TOKENS = 700
LANGUAGE_RETRIES = 2                   # asks again for an answer that slipped out of the note's language
OTHER_LANGUAGE_TOKENS = 1.7            # output caps for a note not in English: its words take more tokens

from note_prompts import SECTION_PROMPT, THEMES_PROMPT, SUMMARY_PROMPT, TAGS_PROMPT  # noqa: E402  (the model prompts, word for word)


class Stop(Exception):
    """An expected, explainable failure: report it in one line and exit 1, with no traceback. retry: a
    later try may work; podnote then prints "RETRY: later", which is what the queue retries on."""

    def __init__(self, message: str, retry: bool = False):
        super().__init__(message)
        self.retry = retry


class Twin(Exception):
    """The episode already has a note from another source (its path is the message): nothing to do."""


def log(message: str) -> None:
    print(f"[podnote {time.strftime('%H:%M:%S')}] {message}", flush=True)


# ---------------------------------------------------------------- front half (existing, proven code)

def asr_blocked(state_job: str) -> bool:
    """Has the transcription ledger given up on this record (it then refuses to go on)?"""
    from podcast_state import NotFound, PodcastStore
    if not (STATE / "asr-state.sqlite3").is_file():
        return False
    store = PodcastStore(STATE / "asr-state.sqlite3")
    try:
        return store.get_job(state_job)["stage"] == "blocked_needs_human"
    except NotFound:
        return False
    finally:
        store.close()


ASR_RECORD: tuple[str, Path] | None = None          # (transcription record, job folder) of this run, once known


def given_up() -> bool:
    """Has this run's transcription record given up with windows already kept? A later try would then only
    transcribe the whole episode again, so the failure is final."""
    if not ASR_RECORD:
        return False
    try:
        return any((ASR_RECORD[1] / "asr" / "accepted").glob("*.json")) and asr_blocked(ASR_RECORD[0])
    except Exception:
        return False


def verdict(retry: bool) -> None:
    """The RETRY line: "no" (final, honoured by the queue before its own retry rules) once the record gave up
    with work kept, else "later" when a later try may work."""
    if given_up():
        results.emit("RETRY", "no")
    elif retry:
        results.emit("RETRY", "later")


def asr_known(state_job: str) -> bool:
    """Does the transcription ledger already hold this record?"""
    from podcast_state import NotFound, PodcastStore
    if not (STATE / "asr-state.sqlite3").is_file():
        return False
    store = PodcastStore(STATE / "asr-state.sqlite3")
    try:
        store.get_job(state_job)
        return True
    except NotFound:
        return False
    finally:
        store.close()


def drop_audio(root: Path) -> int:
    """Delete an episode's audio once its transcript is complete: the download and the cut windows
    (also those of earlier runs set aside in previous-*/). Returns the bytes freed. The transcript and
    everything made from it stay; transcribing again downloads the audio again."""
    if not (root / "asr" / "transcript-v1.json").is_file():
        return 0
    freed = 0
    for path in [root / "source" / "episode-audio", *root.glob("asr/windows/*.wav"), *root.glob("previous-*/asr/windows/*.wav")]:
        try:
            freed += path.stat().st_size
            path.unlink()
        except FileNotFoundError:
            pass
    return freed


def episode_language(metadata: dict, said: str | None = None, source: str = "user") -> tuple[str, str]:
    """(language code, how it was chosen). said with source: the queue's decision (user, show, detected,
    default), taken as it is, so the episode is made in the language the user was told. Otherwise: the
    show's confirmed language, else the one already on the episode's record, else one detected with
    confidence (languages.judge), else English. Stop when none of those settles it and the episode's
    source, title or description may say another language."""
    if said and source in ("show", "detected", "default") and languages.code(said):
        return str(languages.code(said)), source
    if said:
        code = languages.code(said)
        if not code:
            raise Stop(f"{said!r} is not a language I know (give its English name or its ISO code)")
        return code, "user"
    earlier = (str(metadata.get("language") or ""), str(metadata.get("language_source") or "")) \
        if metadata.get("language_source") in ("user", "user-episode", "show", "detected") else None
    decided = languages.decide(None, podshows.language_of(show_key(metadata)[0]), earlier,
                               str(metadata.get("language_hint") or ""), str(metadata.get("episode") or ""),
                               str(metadata.get("episode_description") or ""))
    if decided.code is None:
        raise Stop(f"this episode looks {languages.name(decided.looks)} (from {decided.basis}) and no language is "
                   f"confirmed for it: give it with --language (or set the show's: podshows.py language)")
    return decided.code, decided.how


def front_half(url: str, retranscribe: bool = False, twin_check: bool = False, language: str | None = None,
               language_source: str = "user") -> Path:
    """Resolve, download and transcribe with the existing modules, the episode's source (sources/) doing
    the resolving and the download. Skips whatever is already on disk, unless retranscribe: then the
    earlier transcript and model output are set aside in previous-<time>/ and the episode is transcribed
    again (with today's names context) under a fresh ASR state record, whose id is kept in asr/state-job-id
    so an interrupted run resumes it. twin_check: stop (Twin) before any download when the show already
    has a note for this episode from another source. language: what the user says it is spoken in
    (episode_language decides, before anything is downloaded)."""
    from podcast_state import NotFound, PodcastStore
    from podcast_transcription import TranscriptionRunner, artifact_descriptor

    try:
        ref = sources.episode_ref(url)
        record, credits = ref.connector.resolve(ref, CACHE / "resolver")
    except sources.SourceError as error:
        raise Stop(str(error), retry=error.retry) from error
    except ValueError as error:
        raise Stop(str(error)) from error
    job_id = ref.job_id
    root = CACHE / "jobs" / job_id
    metadata_path = root / "source" / "resolved-episode-v1.json"
    if not metadata_path.is_file():
        atomic_write(metadata_path, json.dumps(record, ensure_ascii=False, indent=2))
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    if any(metadata.get(key) != value for key, value in credits.items()):   # who makes the show, from the feed
        metadata.update(credits)
        atomic_write(metadata_path, json.dumps(metadata, ensure_ascii=False, indent=2))
    if twin_check and (twin := twin_of(metadata)):
        raise Twin(str(twin))
    spoken, how = episode_language(metadata, language, language_source)
    transcript = root / "asr" / "transcript-v1.json"
    begun = transcript.is_file() or any((root / "asr" / "accepted").glob("*.json"))   # windows already kept
    if metadata.get("language", spoken) != spoken and begun and not retranscribe:
        raise Stop(f"the transcript was made in {languages.name(str(metadata['language']))}, not "
                   f"{languages.name(spoken)}: add --retranscribe to transcribe it again in {languages.name(spoken)}")
    if (metadata.get("language"), metadata.get("language_source")) != (spoken, how):
        metadata.update(language=spoken, language_source=how)
        atomic_write(metadata_path, json.dumps(metadata, ensure_ascii=False, indent=2))
    log(f"language: {languages.name(spoken)} ({ {'user': 'as given', 'user-episode': 'as given for this episode', 'show': 'the show', 'detected': 'detected', 'default': 'default'}[how] })")

    state_marker = root / "asr" / "state-job-id"
    if not (root / "asr").exists() and asr_known(job_id):   # its folder was cleaned away: the old record points at nothing
        atomic_write(state_marker, f"{job_id}-asr-{time.strftime('%Y%m%d-%H%M%S')}\n")
    if not transcript.is_file() and asr_blocked(state_marker.read_text(encoding="utf-8").strip()
                                                if state_marker.is_file() else job_id):
        retranscribe = True                        # a blocked transcription record is not retried: start afresh
    if retranscribe:                               # a refused setting stops it before the transcript is set aside
        refused_setting(metadata, spoken)
    if retranscribe and (transcript.is_file() or (root / "asr").exists()):
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup = root / f"previous-{stamp}"
        backup.mkdir()
        for name in ("asr", "podnote"):
            if (root / name).exists():
                os.replace(root / name, backup / name)
        atomic_write(state_marker, f"{job_id}-asr-{stamp}\n")
        log(f"earlier transcript and model output set aside in {backup.name}; transcribing again")
    elif transcript.is_file():
        log("transcript already on disk; skipping download and ASR")
        if not (root / "asr" / "vocab-check-v1.json").is_file():
            vocabulary_check(root, metadata, spoken)
        return root
    profile = asr_profile(root, metadata, spoken)
    state_job = state_marker.read_text(encoding="utf-8").strip() if state_marker.is_file() else job_id
    global ASR_RECORD
    ASR_RECORD = (state_job, root)
    identity = f"{ref.source}:{ref.episode}" + (state_job[len(job_id):].replace("-asr-", "#asr-", 1) if state_job != job_id else "")
    audio = root / "source" / "episode-audio"
    if not audio.is_file():
        log("downloading audio")
        import audio_acquisition
        try:
            ref.connector.fetch_audio(ref, metadata, metadata_path, audio, log, CACHE / "resolver")
        except sources.SourceError as error:
            raise Stop(str(error), retry=error.retry) from error
        except audio_acquisition.AudioTransientError as error:     # a server error, a cut connection, a stall
            raise Stop(f"audio download: {error}; try again later", retry=True) from error
    log("transcribing (local ASR)")
    store = PodcastStore(STATE / "asr-state.sqlite3")
    try:
        try:
            store.get_job(state_job)
        except NotFound:
            store.create_job(state_job, identity)
            for stage in ("resolving", "acquiring_audio"):
                store.transition_job(state_job, stage, expected_revision=store.get_job(state_job)["revision"], reason="podnote")
            store.record_decision(state_job, operation="audio_acquired", expected_revision=store.get_job(state_job)["revision"],
                                  artifacts=[artifact_descriptor(state_job, "source-audio-v1", "source-audio", audio)])
            store.transition_job(state_job, "transcribing", expected_revision=store.get_job(state_job)["revision"], reason="podnote")
        freeze_profile(root, profile)
        TranscriptionRunner(store, state_job, audio, root, model_arbiter_root=CACHE / "model-arbiter",
                            asr_model=profile.model,
                            asr_prompt=[asr_names(metadata)] if profile.hint == "names" else [],
                            hint_note=profile.hint_reason, language=spoken, language_name=profile.wire_language,
                            word_timestamps=profile.word_timestamps,
                            asr_options=None if profile.legacy() else profile.fingerprint()).run_all()
        artifacts = store.list_artifacts(state_job, "ordered-transcript") or store.list_artifacts(state_job, "validated-transcript")
        produced = Path(artifacts[-1]["path"])
    finally:
        store.close()
    if produced.resolve() != transcript.resolve():
        atomic_write(transcript, produced.read_text(encoding="utf-8"))
    if freed := drop_audio(root):
        log(f"transcript complete; audio deleted ({freed / 1e6:.0f} MB)")
    vocabulary_check(root, metadata, spoken)
    return root


def vocabulary_check(root: Path, metadata: dict, language: str) -> dict | None:
    """The vocabulary check (vocab_check.py) of the finished transcript: written to asr/vocab-check-v1.json
    and summarised in the log. Run after transcription and again before the note (synthesise), so the
    glossary is the registry's and names.txt's of the day; the note applies its fixes to its own copy.
    It never stops the episode: a skip or failure is logged, removes an older report (which would describe
    another check) and returns None, and the note is written from the transcript as it is."""
    report_path = root / "asr" / "vocab-check-v1.json"
    try:
        import vocab_check
        transcript = json.loads((root / "asr" / "transcript-v1.json").read_text(encoding="utf-8"))
        entry = podshows.show_for(show_key(metadata)[0])
        if language in UNSPACED:
            forget(report_path)
            log(f"vocabulary check skipped: {language} is written without spaces between words")
            return None
        names = vocabulary_names(metadata)
        show = str(metadata.get("show") or "")
        people = {n for n, source in names if source in ("show notes", "notes, once") and podshows.looks_like_person(n, show)}
        terms = vocab_check.glossary_terms(names, name_rules(language), (entry or {}).get("fixes"), people)
        report = vocab_check.check(transcript.get("chunks") or [], terms, vocab_check.places_for(root),
                                   str(transcript.get("model") or ""), language)
        atomic_write(report_path, json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        log(vocab_check.report_lines(report)[0])
        return report
    except Exception as error:                     # the check must never cost the episode
        forget(report_path)
        log(f"vocabulary check skipped: {type(error).__name__}: {error}")
        return None


def forget(path: Path) -> None:
    """Remove a file if it can be removed; never raises."""
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def corrected(transcript: dict, report: dict | None) -> dict:
    """The transcript with the vocabulary check's fixes made (vocab_check.fixed_chunks), marked with the
    raw transcript it came from; the transcript as it is when there is nothing to fix."""
    if not report or not report.get("fixes"):
        return transcript
    import vocab_check
    return {**transcript, "chunks": vocab_check.fixed_chunks(transcript.get("chunks") or [], report["fixes"]),
            "vocabulary_fixes": len(report["fixes"])}


def stage_note_transcript(root: Path, transcript: dict) -> str:
    """Before a note is written: keep the transcript it was written from when names were fixed in it
    (vocab_check.note_copy, named by its fingerprint, so an older note's copy stays until the new note's
    record names the new one), and return the fingerprint for the note's record: the copy's, else the
    transcript's own."""
    if not transcript.get("vocabulary_fixes"):
        return hashlib.sha256((root / "asr" / "transcript-v1.json").read_bytes()).hexdigest()
    import vocab_check
    data = (json.dumps(transcript, ensure_ascii=False, indent=2) + "\n").encode()
    fingerprint = hashlib.sha256(data).hexdigest()
    copy = vocab_check.note_copy(root, fingerprint)
    if not (copy.is_file() and hashlib.sha256(copy.read_bytes()).hexdigest() == fingerprint):
        atomic_write(copy, data.decode())
    return fingerprint


def prune_note_transcripts(root: Path, fingerprint: str | None) -> None:
    """After the note's record names its transcript: remove the copies kept for earlier notes."""
    for path in (root / "asr").glob("transcript-note-*.json"):
        if not fingerprint or path.name != f"transcript-note-{fingerprint[:16]}.json":
            forget(path)


def asr_profile(root: Path, metadata: dict, spoken: str):
    """The speech model and how it is asked for this episode (asr_profiles.resolve: the show's setting for
    its language, the show's, the language's default, the default). A transcription that has begun (its
    window plan or an accepted window exists) goes on as it began, whatever the settings are now: with the
    profile frozen in asr/asr-profile-v1.json, or, begun before 6.6, as every episode was asked then. A
    changed setting applies to the next episode, or to this one with --retranscribe; two models' windows
    never meet in one transcript. Not begun: today's setting, or a Stop when it cannot take the language
    (before anything is downloaded). freeze_profile() writes the record once the audio is here."""
    import asr_profiles
    asr = root / "asr"
    begun = (asr / "window-plan-v1.json").is_file() or any((asr / "accepted").glob("*.json"))
    try:
        current, problem = asr_profiles.resolve(spoken, podshows.show_for(show_key(metadata)[0])), ""
    except asr_profiles.ProfileError as error:
        current, problem = None, str(error)
    if not begun:
        if current is None:
            raise Stop(f"ASR profile: {problem}")
        log(f"ASR: {current.describe()}")
        return current
    frozen_path = asr / "asr-profile-v1.json"
    try:
        kept = (asr_profiles.Resolved.from_record(json.loads(frozen_path.read_text(encoding="utf-8")))
                if frozen_path.is_file() else asr_profiles.legacy(spoken))
    except (ValueError, OSError) as error:          # ProfileError is a ValueError
        raise Stop(f"ASR profile: {frozen_path.name} cannot be read ({error}): add --retranscribe to start "
                   f"this episode's transcription again") from error
    if kept.language != spoken:                    # the model was told another language for the windows so far
        raise Stop(f"this episode's transcription began in {languages.name(kept.language)}, not "
                   f"{languages.name(spoken)}: add --retranscribe to transcribe it again in {languages.name(spoken)}")
    if current is None or current.fingerprint() != kept.fingerprint():
        now = current.profile if current else f"refused ({problem})"
        log(f"ASR: this transcription goes on with {kept.profile}, as it began; the current setting, {now}, "
            f"applies to the next episode, or to this one with --retranscribe")
    else:
        log(f"ASR: {kept.describe()}")
    return kept


def refused_setting(metadata: dict, spoken: str) -> None:
    """Stop when today's ASR setting cannot transcribe the episode (a fresh transcription would take it)."""
    import asr_profiles
    try:
        asr_profiles.resolve(spoken, podshows.show_for(show_key(metadata)[0]))
    except asr_profiles.ProfileError as error:
        raise Stop(f"ASR profile: {error}") from error


def freeze_profile(root: Path, profile) -> None:
    """Record the profile a transcription runs with, as it starts (see asr_profile)."""
    atomic_write(root / "asr" / "asr-profile-v1.json", json.dumps(profile.record(), ensure_ascii=False, indent=2))


# ---------------------------------------------------------------- back half (new, deliberately small)

def note_transcript(root: Path) -> Path:
    """The transcript the published note was written from (vocab_check.note_transcript), else the
    transcript as it is."""
    try:
        import vocab_check
        return vocab_check.note_transcript(root)
    except Exception:                               # the check's module must never cost the note
        return root / "asr" / "transcript-v1.json"


def read_note_transcript(root: Path) -> dict:
    """The transcript the published note was written from, read once (vocab_check.read_note_transcript),
    else the transcript as it is ({} when there is none)."""
    try:
        import vocab_check
        return vocab_check.read_note_transcript(root)
    except Exception:                               # the check's module must never cost the reader
        try:
            return json.loads((root / "asr" / "transcript-v1.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}


def misheard(part: str, suggestions: list[dict], names: list[str] | None = None) -> str:
    """The section prompt's line on names the speech model may have misheard in this part ("" for none)."""
    if not suggestions:
        return ""
    import vocab_check
    found = vocab_check.suggestions_for(part, suggestions, names)
    if not found:
        return ""
    return ("Words the speech model may have misheard in this part, each with the name it may be (as the "
            "episode's names and spelling rules spell it): " + "; ".join(f"\"{s.get('form') or s['text']}\" may be {' or '.join(s['may_be'])}"
                                                                   for s in found)
            + ". Write the name only where the passage is about it; otherwise keep the word as it is.\n\n")


def sections(transcript: dict) -> list[str]:
    text = " ".join(str(chunk.get("text") or "") for chunk in transcript["chunks"])
    sentences = re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", text).strip())
    chunks: list[str] = []
    for sentence in sentences:                    # ASR sometimes emits thousands of words unpunctuated
        words = sentence.split()
        while len(words) > SECTION_WORDS:
            chunks.append(" ".join(words[:SECTION_WORDS]))
            words = words[SECTION_WORDS:]
        if words:
            chunks.append(" ".join(words))
    parts, current, count = [], [], 0
    for sentence in chunks:
        words = len(sentence.split())
        if current and count + words > SECTION_WORDS:
            parts.append(" ".join(current))
            current, count = [], 0
        current.append(sentence)
        count += words
    if current:
        if parts and count < SECTION_WORDS // 4:
            parts[-1] += " " + " ".join(current)
        else:
            parts.append(" ".join(current))
    return parts


def ask(base_url: str, headers: dict, prompt: str, max_tokens: int, system: str = "") -> tuple[str, str]:
    """One model call. Returns (text, finish_reason). Never retries. system: a system message (the
    language of a note not in English)."""
    import omlx_client
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    response = requests.post(base_url + "/v1/chat/completions", headers=headers, timeout=(15, 900), json={
        "model": MODEL, "messages": messages, "stream": False,
        "max_tokens": max_tokens,
        # Gemma's own sampling defaults. No presence_penalty: it penalises tokens already written, so
        # a name or year repeated in the notes comes out mangled ("Hugging Face" -> "Hugio Face");
        # dropping it halved such corruptions on a 6-episode test. Low temperature (0.3) did worse
        # and repeated bullets; greedy decoding loops on list output. Thinking cost 5x the time
        # for no clear gain, so it stays off.
        "temperature": 1.0, "top_p": 0.95, "top_k": 64,
        "chat_template_kwargs": {"enable_thinking": False}, **omlx_client.no_thinking(base_url, headers),
    })
    response.raise_for_status()
    answer = response.json()
    if not answer.get("choices"):                     # a server can report a failure in an answer marked as good
        raise RuntimeError(f"the model server gave no answer: {answer.get('error') or answer}"[:300])
    choice = answer["choices"][0]
    text = (choice["message"].get("content") or "").strip()
    text = re.sub(r"^```(?:markdown)?\s*|\s*```$", "", text).strip()
    return text, str(choice.get("finish_reason"))


# promotion only: a bullet about advertising or sponsorship as a subject stays
BUILTIN_DROPS = ["sponsored by", "brought to you by", "discount code", "promo code", "use code", "per rules",
                 "http", ".com", "www."]


RULE_LANGUAGES = re.compile(r"^\[\s*([a-z]{2,3}(?:\s*,\s*[a-z]{2,3})*)\s*\]\s*", re.I)   # "[de] " or "[de, fr] "


def name_rules(language: str | None = None) -> list[str]:
    """names.txt lines with blank lines, comment lines and trailing '   # comments' removed. A line
    may start with language codes ("[de] Mueller => Müller"): it then applies only to notes in one of
    those languages, and the codes are taken off. language None: every rule, whatever its languages."""
    if not NAMES_FILE.is_file():
        return []
    lines = (re.sub(r"\s#.*$", "", line).strip() for line in NAMES_FILE.read_text(encoding="utf-8").splitlines())
    rules = []
    for line in lines:
        if not line or line.startswith("#"):
            continue
        tagged = RULE_LANGUAGES.match(line)
        if tagged:
            codes = {code.strip().lower() for code in tagged.group(1).split(",")}
            if language is not None and language.lower() not in codes:
                continue
            line = line[tagged.end():].strip()
        if line:
            rules.append(line)
    return rules


def hosts_for(show: str, metadata: dict | None = None) -> str:
    """Who the regular hosts are: a names.txt line '@show name fragment => Host One, Host Two' first;
    otherwise the feed: podcast:person tags with role host, then a full name in the show title after
    "with" or "|", then the show's author when it is a person's name (The Tech Morning Brief: "Nadia Whitcombe", where the speech says "NW"). The feed
    owner counts only when there is no author (owners are often producers), and an episode's own
    author field never does (it lists contributors)."""
    for line in name_rules():
        if line.startswith("@") and "=>" in line:
            fragment, hosts = (part.strip() for part in line[1:].split("=>", 1))
            if fragment and fragment.lower() in show.lower():
                return hosts
    metadata = metadata or {}
    people = [p.get("name", "").strip() for p in (metadata.get("episode_people") or []) + (metadata.get("show_people") or [])
              if p.get("role", "host") == "host"]
    if not people:                                    # "Signals with Omar Haddad", "Outliers | Martin Grey"
        named = re.search(r"(?:\bwith|\|)\s+(.+)$", show)
        people = re.split(r"\s*(?:,|&|;|\band\b)\s*", named.group(1)) if named else []
    if not any(podshows.looks_like_person(p, show) for p in people):
        credit = metadata.get("show_author") or metadata.get("show_owner") or ""
        people = re.split(r"\s*(?:,|&|;|\band\b)\s*", credit)
    found = list(dict.fromkeys(p for p in people if podshows.looks_like_person(p, show)))
    return ", ".join(found) if found else "not known - refer to them as 'the host' and never guess a surname"


def apply_names(text: str, fixes: dict | None = None, language: str | None = None) -> str:
    """names.txt (global spellings and drops; a rule tagged with languages only for a note in one of
    them) and the show's own name fixes from the registry. "Stem* => Right*" fixes every word that
    starts with Stem and keeps its ending, for languages whose names change ending with grammar;
    "Stem* => Right" replaces the whole word."""
    rules = name_rules(language) + [f"{wrong} => {right}" for wrong, right in (fixes or {}).items()]
    drops = [line[1:].strip().lower() for line in rules if line.startswith("!") and line[1:].strip()]
    drops += BUILTIN_DROPS
    text = "\n".join(line for line in text.splitlines()
                     if not (line.lstrip().startswith(("- ", "* ")) and any(d in line.lower() for d in drops)))
    for line in rules:
        if "=>" in line and not line.startswith(("@", "!")):
            wrong, right = (part.strip() for part in line.split("=>", 1))
            if wrong.endswith("*") and wrong[:-1].strip():
                keep = right.endswith("*")
                stem, right = wrong[:-1].strip(), right[:-1].strip() if keep else right
                text = re.sub(rf"\b{re.escape(stem)}(\w*)", lambda m, r=right, k=keep: r + (m.group(1) if k else ""),
                              text, flags=re.IGNORECASE)
            elif wrong:
                text = re.sub(rf"\b{re.escape(wrong)}\b", lambda _, r=right: r, text, flags=re.IGNORECASE)
    return text + "\n"


# The "**References:**" label line; anything after its colon is the first entry.
REFS_SPLIT = re.compile(r"(?im)^[ \t*_#>-]*references[ \t*_]*(?::[ \t*_]*|$)")
TAG = re.compile(r"^\[(work|idea|quote)\]\s*", re.I)
LABEL = re.compile(r"\[((?i:work|idea|quote)|book|film|series|song|paper|article|report|law)\]\s*")     # never "[Law] Review"
LABELS = re.compile(rf"^(?:\*?{LABEL.pattern})+")


def split_references(notes: str) -> tuple[str, list[str]]:
    """Separate a part's points from its References bullets."""
    pieces = REFS_SPLIT.split(notes, maxsplit=1)
    if len(pieces) < 2:
        return notes.strip(), []
    entries = [re.sub(r"^[-*\s]+", "", line).strip() for line in pieces[1].splitlines()]
    return pieces[0].strip(), [e for e in entries if e and not e.lower().strip('".').startswith("none")]


# A reference whose note says it came from an advert ("a podcast described in an advertisement")
ADVERT_REFERENCE = re.compile(r"\b(advert(isement)?s?|advertised|sponsor(ed|s|ship)?|ad read|promo(tion|tional)?)\b", re.I)


QUOTE_OPEN, QUOTE_CLOSE = '"“„«»「『‘‹', '"”“»«」』’›'    # quotation marks of the note languages


def split_entry(text: str) -> list[str]:
    """[what, about] of a reference entry: split at its first spaced dash, but a quotation's own dashes are
    kept (the speaker follows the closing quotation mark); a quotation with no speaker is one piece."""
    if re.match(f"\\s*[{QUOTE_OPEN}]", text):
        said = re.match(f"\\s*([{QUOTE_OPEN}].+[{QUOTE_CLOSE}])(?:\\s+-\\s+|\\s*[–—]\\s*)(.*)\\Z", text)
        if said:
            return [said.group(1), said.group(2)]
        if re.fullmatch(f"\\s*[{QUOTE_OPEN}].*[{QUOTE_CLOSE}][\\s.]*", text):
            return [text.strip()]
    return re.split(r"\s[-\u2013\u2014]\s", text, maxsplit=1)


def unlabelled(text: str) -> str:
    """A reference entry without the working labels the model repeats inside it ("Third Rome [idea] Philotheus
    wrote…"): a label between the name and what is said about it becomes the dash it stands for."""
    words = lambda part: set(re.findall(r"\w+", part.lower()))
    said = re.search(f"\\s*\\[quote\\]\\s*([{QUOTE_OPEN}][^–—]*?)(?=\\s[-–—]\\s)", text, re.I)
    if said and text[:said.start()].strip():
        name = text[:said.start()]                              # the name once more in quotation marks goes; other words stay
        text = name + ("" if words(said[1]) - {"the", "a", "an"} <= words(name) else f" — {said[1]}") + text[said.end():]
    label = LABEL.search(text)
    if label and text[:label.start()].strip() and text[label.end():].strip() and len(split_entry(LABEL.sub("", text))) < 2:
        text = f"{text[:label.start()].strip()} \u2014 {text[label.end():].strip()}"
    return re.sub(r"\s{2,}", " ", LABEL.sub("", text)).strip()


def references_section(entries: list[str]) -> str:
    """## References from the parts' tagged works, ideas and quotes, in episode order, without asking a
    model. Untagged bullets are dropped, and so is anything the part note says came from an advert.
    The same title or quote cited in two parts appears once; a "quote" of fewer than four words is a
    term, not a line, and is left out."""
    works, ideas, quotes, seen = [], [], [], set()
    for entry in entries:
        tag = TAG.match(entry)
        if not tag:
            continue
        labels = LABELS.match(entry).group(0)                # "[work] [quote] …": the last one is meant
        kind = re.findall(r"\[(work|idea|quote)\]", labels.lower())[-1]
        text = entry[len(labels):].strip()
        text = unlabelled(text[1:] if text.count("*") == 1 and text.startswith("*") else text)
        about = split_entry(text)
        if len(about) == 2 and ADVERT_REFERENCE.search(about[1]):
            continue                                       # an advert read out in the episode, not a citation
        key = re.sub(r"\W+", "", about[0].lower())
        if not key or key in seen:
            continue
        seen.add(key)
        if kind == "work":
            works.append(text)
        elif kind == "idea":
            ideas.append(text)
        elif len(about[0].split()) >= 4:
            quotes.append(text)
    blocks = [f"### {title}\n" + "\n".join(f"- {item}" for item in items)
              for title, items in (("Works", works), ("Ideas", ideas), ("Quotes", quotes)) if items]
    return "## References\n\n" + "\n\n".join(blocks) if blocks else ""


def summary_callout(summary: str) -> str:
    """The summary in an abstract callout: participants line, the quick summary, the paragraph."""
    lines = no_highlights(summary.strip()).splitlines()
    return "\n".join(["> [!abstract] Summary"] + [f"> {line}".rstrip() if line.strip() else ">" for line in lines])


def no_highlights(text: str) -> str:
    """Notes carry no ==highlights==: the model's choice of phrase to highlight is close to random,
    so it is not asked for, and any it adds anyway is unwrapped."""
    return re.sub(r"==([^=\n]+?)==", r"\1", text)


def render_themes(themes: str) -> str:
    """Theme titles become ### headings (outline, links); the essence paragraph under each title
    becomes a quote block; bullets stay as they are."""
    out, in_essence = [], False
    for line in no_highlights(themes.strip()).splitlines():
        title = re.match(r"^\*\*([^*\n]+)\*\*\s*$", line)
        if title:
            out += ["", f"### {title.group(1).strip()}"] if out else [f"### {title.group(1).strip()}"]
            in_essence = True
            continue
        if in_essence and line.strip() and not line.lstrip().startswith(("- ", "* ")):
            out.append(f"> {line.strip()}")
            continue
        if in_essence and line.lstrip().startswith(("- ", "* ")):
            out.append("")
            in_essence = False
        if line.strip() or (out and out[-1] != ""):
            out.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def listening_time(seconds: float) -> str:
    """'1h 17m' or '29 min' for the note's header line; '' when unknown."""
    minutes = round(seconds / 60)
    if minutes <= 0:
        return ""
    return f"{minutes // 60}h {minutes % 60:02d}m" if minutes >= 60 else f"{minutes} min"


def stamp(seconds: float) -> str:
    seconds = int(seconds)
    return f"{seconds // 3600}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


# the same in other common languages, each with the same stems: advert, promo code, discount, sponsor,
# subscribe, support (us), donate, Patreon (or its local equivalent), merch, Telegram, crypto
PROMO_WORDS = {"de": r"werbung|gutschein|rabatt|gesponsert|sponsor|abonnier|unterstütz|\bspende|patreon|fanartikel|merch|"
                     r"telegram|kryptowährung",
               "nl": r"reclame|kortingscode|korting|gesponsord|sponsor|abonneer|steun ons|doneer|donatie|patreon|merch|"
                     r"telegram|crypto",
               "pl": r"reklam|kod rabatowy|zniżk|sponsor|subskryb|wesprzyj|wspier|wpłat|patronite|patreon|gadżet|"
                     r"telegram|kryptowalut",
               "uk": r"реклам|промокод|знижк|спонсор|підпис|підтрима|донат|патреон|мерч|телеграм|криптовалют",
               "ru": r"реклам|промокод|скидк|спонсор|подпис|поддерж|донат|патреон|мерч|телеграм|криптовалют",
               "fr": r"publicité|code promo|réduction|sponsoris|abonnez|soutenez|faire un don|patreon|produits dérivés|"
                     r"telegram|cryptomonnaie",
               "es": r"publicidad|código|descuento|patrocin|suscríb|apóyanos|donaci|patreon|merchandising|telegram|"
                     r"criptomoneda",
               "it": r"pubblicità|codice sconto|sconto|sponsorizzat|iscriviti|sostienici|donazion|patreon|merchandising|"
                     r"telegram|criptovalut",
               "pt": r"publicidade|cupom|desconto|patrocin|inscreva|apoie|doaç|patreon|loja oficial|telegram|criptomoed"}
PROMO = re.compile(r"sponsor|% off|save \d+%|promo|discount|\bcode\b|patreon|substack|buy me a coffee|merch|"
                   r"subscribe|follow (us|the|on)|check us out|ad choices|privacy information|advertis|sign up|"
                   r"free trial|buy one get|independently supported|proudly independent|head to|try it|"
                   r"thanks? (you )?to .{0,40} for (making|supporting|dedicating)|\bcredit\b|status/\d|"
                   + "|".join(PROMO_WORDS.values()), re.I)
CALL_TO_ACTION = re.compile(r"(?:Follow|Subscribe|Join|Support|Shop|Try|Visit|Download|Learn more|Go to|Sign up|Get)\b")
# A link ends where a glued-on sentence starts ("…/offerIn this episode"), so no re.I here.
URL = re.compile(r"[Hh][Tt][Tt][Pp][Ss]?://[^\s]*?(?=[A-Z][a-z]|\s|$)|[Ww]{3}\.\S+|\S+@\S+\.\w+|"
                 r"(?i:\b[\w-]+(?:\.[\w-]+)*\.(?:com|co\.uk|fm|org|net|io)\b(?:/\S*)?)")


SPONSOR_HEADER = re.compile(r"brought to you by|sponsored by|\bsponsors?\s*:|thanks to (?:our|the) (?:sponsors?|partners?)(?:\s+below)?|our sponsors? (?:today|this week)|"
                            r"today'?s sponsors?|this (?:episode|show|podcast) is (?:brought to you|sponsored|supported) by", re.I)
BRAND = r"[A-Z0-9][\w&'’.+-]*(?:\s+(?:&\s+)?[A-Z0-9][\w&'’.+-]*){0,3}"
SPONSOR_LINK = re.compile(r"(?i)https?://\S+|www\.\S+|\b[\w-]+(?:\.[\w-]+)*\.(?:com|co\.uk|ai|io|fm|org|net|tv)\b\S*")
NOT_A_BRAND = re.compile(r"(?i)^(?:ai|roi|the|our|and|you|your|this|today|learn|more|new|jewish|professor|dr|mr|ms|"
                         r"episode|show|podcast|https?|www|newsletter|website|youtube|twitter|x|linkedin|instagram|"
                         r"tiktok|facebook|spotify|apple podcasts|patreon|substack|merch|shop|store|contact|email)$|"
                         r"^(?:professor|dr|sir|mr|ms|mrs)\b|\d{2,}$")


def sponsors_in(raw: str) -> list[str]:
    """Advertisers the show notes name after an explicit sponsor phrase ("Brought to you by:",
    "Sponsored by", "Thanks to our sponsors"): each "Brand – pitch – link" there, or the names in
    "sponsored by X and Y". Only after such a phrase: elsewhere, a capitalised name before a dash is
    as likely a chapter title or a guest. Their reads in the episode are adverts; the part-note prompt
    names them, and they stay out of the ASR hint and the description given to the model."""
    return list(dict.fromkeys(brand for brand, _ in sponsor_items(raw)))


def sponsor_items(raw: str) -> list[tuple[str, str]]:
    """(brand, pitch) for each advertiser in the show notes; the pitch is the brand's own blurb before
    its link ("Research from Northwind and the University of Exampleton shows…"), "" when the notes
    only name the brand."""
    text = re.sub(r"[\u200b-\u200f\u2060\ufeff]", "", html.unescape(re.sub(r"<[^>]+>", " ", raw)))
    found: list[tuple[str, str]] = []
    for header in SPONSOR_HEADER.finditer(text):
        scope = text[header.end():header.end() + 1500]
        following = SPONSOR_HEADER.search(scope)
        scope = re.sub(r"^[\s:–—-]*(?:by\s+)?", "", scope[:following.start()] if following else scope)
        sentence = re.split(r"(?<=[.!?])\s", scope, maxsplit=1)[0]
        if not SPONSOR_LINK.search(sentence) and not re.match(rf"\s*{BRAND}\s*(?:[–—:|]|\s-\s|-\s)", scope):
            found += [(name, "") for name in re.findall(rf"(?:^|,|\band\b|&)\s*({BRAND})", sentence)[:6]]
            continue                                     # "sponsored by X and Y."
        for item in re.finditer(rf"(?:^|(?<=[\s.!?]))({BRAND})\s*(?:[–—:|]|\s-\s|-\s)", scope):
            link = SPONSOR_LINK.search(scope[item.end():item.end() + 250])
            if not link:
                continue                                 # a list item is "Brand – pitch – link"
            words = item.group(1).split()
            while len(words) > 1 and words[0].isupper() and not words[1].isupper():
                words = words[1:]                        # a promo code before the brand: "SHOW Voxa"
            found.append((" ".join(words), scope[item.end():item.end() + link.start()].strip()))
        found += linked_bullets(scope)
    found = [(n.strip().rstrip(".,;:!"), pitch) for n, pitch in found]
    return [(n, pitch) for n, pitch in found if 2 <= len(n) <= 40 and not NOT_A_BRAND.search(n)]


def linked_bullets(scope: str) -> list[tuple[str, str]]:
    """(brand, pitch) for each bulleted "pitch … link" line under a sponsor phrase ("- Take Lakeside
    College's online courses for free at https://lakeside.edu/harbour"): the brand is the capitalised
    name in the line that holds the link's site name ("Lakeside College"), else that site name itself."""
    found = []
    for line in re.findall(r"(?m)^[ \t]*[-•*][ \t]+(.+)$", scope):
        link = SPONSOR_LINK.search(line)
        if not link:
            continue
        host = urllib.parse.urlparse(link.group(0) if "//" in link.group(0) else "https://" + link.group(0)).hostname or ""
        labels = [label for label in host.lower().split(".") if label != "www"]
        site = labels[-3] if len(labels) >= 3 and ".".join(labels[-2:]) in {"co.uk", "com.au", "co.nz"} else labels[-2] if len(labels) >= 2 else ""
        if len(site) < 3:
            continue
        pitch = line[:link.start()].strip()
        names = [m.group(0) for m in re.finditer(BRAND, pitch) if site in m.group(0).lower()]
        words = names[0].split() if names else []
        while words and site not in words[0].lower():
            words = words[1:]                              # "Take Lakeside College's" -> "Lakeside College's"
        brand = re.sub(r"['’]s$", "", " ".join(words)).strip() or site.capitalize()
        found.append((brand, pitch))
    return found


def drop_native_ads(text: str, items: list[tuple[str, str]]) -> str:
    """Remove bullets that are advertising read as content: a bullet naming an advertiser and
    repeating at least two distinctive words of that advertiser's own pitch ("A Northwind and University
    of Exampleton study found…" against "Research from Northwind and the University of Exampleton
    shows…"). A bullet merely mentioning the brand stays."""
    return "\n".join(line for line in text.splitlines()          # bullets and the themes' essence lines
                     if not (line.lstrip().startswith(("- ", "* ", "> ")) and native_ad(line, items)))


def native_ad(text: str, items: list[tuple[str, str]]) -> bool:
    """A line naming an advertiser and repeating two distinctive words of its own pitch."""
    words = lambda value: {w for w in re.findall(r"[a-z][a-z'-]{3,}", value.lower()) if w not in COMMON_WORDS}
    return any(pitch and re.search(rf"\b{re.escape(brand)}\b", text, re.I)
               and len((words(text) & words(pitch)) - words(brand)) >= 2 for brand, pitch in items)


COMMON_WORDS = {"that", "this", "with", "from", "your", "have", "more", "about", "their", "they", "them", "what",
                "which", "when", "will", "would", "could", "should", "into", "than", "then", "there", "these",
                "those", "been", "were", "also", "just", "like", "learn", "visit", "free", "best", "help", "make"}


def clean_description(raw: str, limit: int = 1500, drop: list[str] | tuple = ()) -> str:
    """The episode description minus links and promotion, chapter list kept. Links are removed on
    their own rather than taking their sentence with them: show notes often glue the guest
    introduction to a sponsor link, and run sentences together without a space."""
    text = re.sub(r"<[^>]+>", " ", raw)
    text = URL.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip()
    pieces = re.split(r"(?<=[.!?):])\s*(?=[A-Z(\"“])|\s+-{1,2}\s+|\s(?=\(?\d{1,2}:\d{2}(?::\d{2})?\)?\s)|"
                      r"\s(?=(?:Follow|Subscribe|Join|Support|Shop|Try|Visit|Download|Learn more|Go to|Sign up)\b)",
                      text)
    pieces = [p.strip(" -|:,(") for p in pieces]
    kept = [p for p in pieces if len(p.split()) >= 3 and not PROMO.search(p) and not CALL_TO_ACTION.match(p)
            and not any(p.startswith(brand) for brand in drop)]
    return " ".join(kept)[:limit]


NOT_NAMES = {"The", "In", "This", "On", "And", "But", "We", "Our", "Join", "Subscribe", "Follow", "Listen", "Get",
             "Support", "Watch", "Today", "For", "With", "What", "Why", "How", "Who", "When", "A", "An", "It", "If",
             "To", "Is", "Are", "Was", "They", "He", "She", "You", "I", "I'm", "My", "His", "Her", "Their", "Its",
             "So", "Not", "No", "All", "As", "At", "By", "From", "Or", "Here", "There"}


UPPER = "[A-ZÀ-ÖØ-ÞΑ-ΩА-ЯЁ]"          # a capital in the Latin, Greek or Cyrillic script


def name_runs(text: str) -> list[str]:
    """Every run of two to four capitalised words ("Arthur Conan Doyle", "Ottoman Empire"), in any of the
    Latin, Greek or Cyrillic scripts, as often as the text has it."""
    runs = []
    for run in re.findall(rf"{UPPER}[\w'’-]+(?:[ \t]+(?:{UPPER}[\w'’-]+|of|de|bin|al|ibn))+", text):
        words = run.split()
        while words and words[0] in NOT_NAMES:
            words = words[1:]
        if 2 <= len(words) <= 4 and not any(w in NOT_NAMES for w in words):
            runs.append(" ".join(words))
    return runs


def registry_hosts(metadata: dict) -> tuple[list[str], list[str], dict | None]:
    """(regular hosts, recurring co-hosts, registry entry) for this episode's show and date; the
    registry's hosts, else the names.txt rule and the feed (hosts_for)."""
    entry = podshows.show_for(show_key(metadata)[0])
    regular, cohosts = podshows.hosts_on(entry, metadata.get("published") or "")
    if not regular and not cohosts:
        found = hosts_for(str(metadata.get("show", "")), metadata)
        regular = [] if found.startswith("not known") else [h.strip() for h in found.split(",") if h.strip()]
    return regular, cohosts, entry


GREETING = r"(?:hi|hello|hey|welcome|good (?:morning|afternoon|evening))\b[^.?!]{0,60}?"
LEAD_OUT = r"(?:thanks? (?:you )?for listening|this has been [^.?!]{1,40}|that'?s (?:all|it) for [^.?!]{1,30})[.!]?\s+"
SIGN_OFF = r"(?:,|\.)?\s+(?:and\s+)?(?:this is|welcome|you(?:'re| are) listening|joined|with me|(?:we|i)(?:'ll| will) see you|see you|thanks?|thank you|bye|goodbye)\b"
NAME = r"([A-Z][\w'’-]+(?:\s+[A-Z][\w'’-]+){1,2})"
SELF_INTRO = re.compile(
    rf"(?i:{GREETING})(?:I'm|I am|my name is)\s+{NAME}"                       # "Hi, I'm Iris Fleming"
    rf"|(?i:{LEAD_OUT})(?:I'm|I am)\s+{NAME}"                                  # "Thanks for listening. I'm Iris Fleming"
    rf"|\b(?:I'm|I am|my name is)\s+{NAME}(?={SIGN_OFF}|[.!]?\s*$)"           # "I am Lucas Berg, and we'll see you"
    rf"|(?i:\bwith me,?\s+|\bco-?hosts?,?\s+){NAME}")                         # "with me, Tomas Brandt"


def self_introductions(transcript: dict, show: str) -> list[str]:
    """Who introduces themselves at the start or signs off at the end ("Hi, I'm Iris Fleming", "I am
    Lucas Berg, and we'll see you next week"): evidence of who hosts an episode, kept with the
    episode's metadata for the show registry. Greeting or sign-off wording is required, so banter
    ("I'm Team Newton on this one") is not taken for a name."""
    words = " ".join(str(chunk.get("text") or "") for chunk in transcript.get("chunks", [])).split()
    ends = " ".join(words[:900]) + " … " + " ".join(words[-400:])
    found = [next(group for group in match if group) for match in SELF_INTRO.findall(ends)]
    return list(dict.fromkeys(name for name in found
                              if podshows.looks_like_person(name, show) and name.lower() not in show.lower()))


# Characters a name never needs: zero-width spaces, direction marks and invisible operators (show notes carry
# them from web pages). ZWNJ and ZWJ (U+200C, U+200D) stay: some scripts spell names with them.
INVISIBLE = re.compile(r"[\u200b\u200e\u200f\u202a-\u202e\u2060-\u2064\ufeff]")
CHAPTER = re.compile(r"\(?\b\d{1,2}:\d{2}(?::\d{2})?\)?\s*[^0-9.!?\n]{0,100}")   # a chapter's time and heading
PARTICLES = {"de", "of", "al", "bin", "ibn", "van", "von", "der", "la", "le", "da", "di", "del"}


def tidy_name(name: str) -> str:
    """One name as the ASR model is given it: Unicode NFC, invisible marks removed, whitespace collapsed,
    no surrounding quotes, brackets or trailing particle ("University of"); "" when it carries a link,
    a handle, a number or markup."""
    import unicodedata
    name = " ".join(INVISIBLE.sub("", unicodedata.normalize("NFC", str(name or ""))).split())
    name = name.strip(" \t\"'“”‘’«»()[]{},;:|")
    words = name.split()
    while words and words[-1].lower() in PARTICLES:
        words.pop()
    name = " ".join(words)
    return "" if not name or re.search(r"[\d@#/\\<>*_`=|~]|https?:|www\.", name) else name


def guest_like(name: str, ordinary: set[str], show: str) -> bool:
    """Whether a capitalised run in the show notes can stand as a name: not shouting ("LIVE SPECIAL"),
    not a possessive heading ("Rowan’s Opening Statement"), no word the same notes also use as an ordinary
    lower-case word ("Learn More", "Building One of"), and not the show's own name."""
    words = name.split()
    return (not all(w.isupper() and len(w) > 1 for w in words)
            and not any(re.search(r"['’]s$", w) for w in words)
            and not any(w.lower() in ordinary for w in words if w.lower() not in PARTICLES)
            and name.lower() not in show.lower() and show.lower() not in name.lower())


def episode_names(metadata: dict) -> list[tuple[str, str]]:
    """The names this episode is likely to say, each with where it came from (host, credit, show notes,
    show), in the order the ASR context gives them: the context for the ASR model, so it spells this
    episode's people right ("Maya", not "Maia"), and the glossary of the vocabulary check.
    - Hosts: the registry's (else names.txt or the feed), when they look like people: a feed author that is
      the show or its publisher is not a host.
    - People the episode's own credits name.
    - Guests and organisations the show notes name, when the title names them too or the notes do twice;
      a capitalised phrase named once is as likely a chapter title, and is left out.
    - Last, the show's own short name (short_show_name), after the people so the echo check still looks
      at names first.
    Empty when no name is reliable and the show has no short name: then the window is sent without context.
    Qwen3-ASR read the earlier context (show, hosts, title and description) back into the transcript in
    a quarter of windows."""
    import unicodedata
    plain = lambda text: INVISIBLE.sub("", unicodedata.normalize("NFC", str(text or "")))   # one spelling of each name
    show, title, raw = plain(metadata.get("show")), plain(metadata.get("episode")), plain(metadata.get("episode_description"))
    regular, cohosts, entry = registry_hosts(metadata)
    sponsors = sponsors_in(raw) + podshows.active_advertisers(entry, metadata.get("published") or "")
    notes = clean_description(raw, limit=1500, drop=sponsors)
    ordinary = {w.lower() for w in re.findall(r"\w+", f"{title} {notes}") if w.islower()}
    hosts = [n for n in (tidy_name(h) for h in regular + cohosts)          # "Acme's Weekly": a publisher
             if podshows.looks_like_person(n, show) and not re.search(r"['’]s\b", n)]
    credited = [tidy_name(p.get("name", "")) for p in metadata.get("episode_people") or [] if isinstance(p, dict)]
    tidy_title = " ".join(title.split())
    own = notes.replace(tidy_title, " ") if tidy_title else notes    # notes often open with the title: not a second source
    own = CHAPTER.sub(" ", own)                                     # "00:00 The Long Night": headings, not names
    said = lambda name, text: len(re.findall(rf"(?<!\w){re.escape(name)}(?!\w)", text))   # whole words, any run
    candidates = list(dict.fromkeys(name_runs(own)))
    named = [n for n in candidates if said(n, tidy_title)]                    # the title's guests first
    guests = [tidy_name(n) for n in named + [n for n in candidates if n not in named and said(n, own) >= 2]
              if guest_like(n, ordinary, show)]
    found: dict[str, tuple[str, str]] = {}
    for name, source in [(h, "host") for h in hosts] + [(c, "credit") for c in credited] + [(g, "show notes") for g in guests]:
        if name and name.casefold() not in found and not any(brand.lower() in name.lower() for brand in sponsors):
            found[name.casefold()] = (name, source)
    short = short_show_name(show)            # last, and never taken for its own sponsor (a registry learns the
    if short:                                # show's name as an advertiser from its self-promotion reads)
        found.pop(short.casefold(), None)
        found[short.casefold()] = (short, "show")
    return list(found.values())


def vocabulary_names(metadata: dict) -> list[tuple[str, str]]:
    """The vocabulary check's glossary: the ASR context's names (episode_names), and the weaker candidates
    the context leaves out because a wrong one would steer the model, which costs nothing in a report:
    names the show notes give only once ("notes, once"), and the title's own capitalised words
    ("Malacca" in "Is the US Malacca strategy working?"), not its first word, not short, and not a word
    the title or notes also use in lower case."""
    import unicodedata
    plain = lambda text: INVISIBLE.sub("", unicodedata.normalize("NFC", str(text or "")))
    show, title, raw = plain(metadata.get("show")), plain(metadata.get("episode")), plain(metadata.get("episode_description"))
    entry = podshows.show_for(show_key(metadata)[0])
    sponsors = sponsors_in(raw) + podshows.active_advertisers(entry, metadata.get("published") or "")
    notes = CHAPTER.sub(" ", clean_description(raw, limit=1500, drop=sponsors))
    ordinary = {w.lower() for w in re.findall(r"\w+", f"{title} {notes}") if w.islower()}
    names = episode_names(metadata)
    known = {n.casefold() for n, _ in names}
    role = lambda run: " ".join(run.split()[1:]) if re.match(r"\S+-[a-z]+-", run) else run   # "Editor-in-chief Ann Lee"
    extra = [(tidy_name(role(n)), "notes, once") for n in dict.fromkeys(name_runs(notes)) if guest_like(n, ordinary, show)]
    title_words = re.findall(r"[\w’'-]+", title)
    long_words = [w for w in title_words[1:] if len(w) >= 4]
    lower = sum(w[:1].islower() for w in long_words)
    sentence_case = lower >= 1 and lower >= len(long_words) - lower        # "What happened in Malacca?", not
                                                                           # "The Psychological Trick That Explains"
    in_notes = {w for w in re.findall(r"(?<=[\w,;] )[^\W\d_][\w’'-]*", notes) if w[:1].isupper()}  # mid-sentence
    extra += [(w, "title") for w in title_words[1:]
              if len(w) >= 4 and w[:1].isupper() and not w.isupper() and w.lower() not in ordinary
              and w.lower() not in show.lower() and (sentence_case or w in in_notes)
              and str(metadata.get("language") or "en") not in NOUNS_CAPITALISED]
    for name, source in extra:
        if name and name.casefold() not in known and not any(brand.lower() in name.lower() for brand in sponsors) \
                and not any(name.casefold() in k for k in known):
            known.add(name.casefold())
            names.append((name, source))
    return names


def asr_names(metadata: dict) -> str:
    """The ASR context (see episode_names): the episode's names, separated by spaces, and nothing else
    ("Maya Lindqvist Daniel Okafor Ruth Calder Starlight")."""
    return " ".join(name for name, _ in episode_names(metadata))


SHOW_TAGLINE = re.compile(r"\s*(?::|\||\s[-–—]\s|\(|：|｜|（|—|--)")       # "Starlight: Two Astronomers", "X | Y", "X - Y", "X (Podcast)"
SHOW_NAME_WORDS = 3
UNSPACED = {"ja", "zh", "yue", "th", "lo", "km", "my"}   # no spaces between words: the vocabulary check's word
                                                        # matching does not apply
NOUNS_CAPITALISED = {"de", "lb"}                        # every noun capitalised: a title's capitals are not names


def short_show_name(show: str) -> str:
    """The show's own name for the ASR context, so a coined name is spelled as the show spells it
    ("PODnomics", not "economics"): the title before any tagline, and only when it is at most
    three words. A longer name is ordinary words the model already spells, and is the kind a host says
    first ("Welcome to The Harbour Is Busy"), which the echo check would take for the context read out.
    "" when there is no usable name."""
    import unicodedata
    name = " ".join(INVISIBLE.sub("", unicodedata.normalize("NFC", str(show or ""))).split())
    if re.match(r"(?i)\s*(?:https?:|www\.)", name):
        return ""
    name = SHOW_TAGLINE.split(name, 1)[0].strip(" \t\"'“”‘’«»[]{},;.")
    if (not name or len(name.split()) > SHOW_NAME_WORDS or max(len(w) for w in name.split()) > 24   # unspaced
            or re.search(r"(?i)https?:|www\.", name)
            or re.search(r"[@#/\\<>*_`=|~]", name)):
        return ""
    return name


def work_dir(root: Path) -> Path:
    """Cached model output for this job, one directory per model, so a --model rerun never reuses
    another model's text under its own synthesis_model label."""
    return root / "podnote" / re.sub(r"[^\w.-]", "_", MODEL)


def fresh_work_dir(root: Path, context: str = "") -> Path:
    """The model-output cache, keyed to what it was made from: the transcript, the prompts and what
    fills them (hosts, advertisers, description — the registry learns these over time). Cached
    part notes are numbered by section, so after a new transcript they would describe the old one, and
    after a prompt change they would keep the old rules. A cache made from other inputs, or without a
    record of its inputs, is set aside (kept beside it as <model>-stale-<time>)."""
    work = work_dir(root)
    inputs = ((root / "asr" / "transcript-v1.json").read_bytes()
              + (SECTION_PROMPT + THEMES_PROMPT + SUMMARY_PROMPT + context).encode()
              + f"parts of {SECTION_WORDS} words, at most {SECTION_MAX_TOKENS} tokens".encode())   # how it is cut
    digest = hashlib.sha256(inputs).hexdigest()
    stamp_file = work / "inputs.sha256"
    stamped = stamp_file.read_text(encoding="utf-8").strip() if stamp_file.is_file() else ""
    if work.is_dir() and any(work.iterdir()) and stamped != digest:
        os.replace(work, work.with_name(f"{work.name}-stale-{time.strftime('%Y%m%d-%H%M%S')}"))
        log("model output cache came from another transcript or prompt; set aside")
    work.mkdir(parents=True, exist_ok=True)
    if not stamp_file.is_file():
        atomic_write(stamp_file, digest + "\n")
    return work


def synthesise(root: Path, base_url: str, headers: dict, origin: dict | None = None,
               used: list | None = None) -> tuple[str, list[str]]:
    """The note for a job. used, when given, receives the transcript the note was written from (names
    fixed) and then the record fields describing how the note was made, for run() to keep and record
    only once the note is written (a failed re-make must not describe itself in the published note's
    record); without it the fields are recorded at once."""
    metadata = json.loads((root / "source" / "resolved-episode-v1.json").read_text(encoding="utf-8"))
    spoken = str(metadata.get("language") or episode_language(metadata)[0])
    raw = json.loads((root / "asr" / "transcript-v1.json").read_text(encoding="utf-8"))
    vocabulary = vocabulary_check(root, metadata, spoken) or {}
    transcript = corrected(raw, vocabulary)          # names fixed; the transcript on disk never changes
    if used is not None:
        used.append(transcript)
    language = languages.name(spoken)
    scale = 1.0 if spoken == languages.DEFAULT else OTHER_LANGUAGE_TOKENS
    # A note not in English: the language is said in a system message and again after the text, and
    # an answer that slipped into another language anyway (Gemma wrote 6 of 43 sections of two such
    # episodes in English; re-tested, 3 of 12 plain answers slipped and 0 of 12 reinforced ones) is asked for again.
    system, remind = ("", "") if spoken == languages.DEFAULT else (
        f"Write your whole answer in {language}; only the fixed English markers and headings the instructions "
        f"name stay in English.", f"\n\nReminder: write in {language}; only the markers stay in English.")

    slips: list[str] = []                         # for the job record: which answers slipped, and how it ended

    def slipped(text: str) -> str | None:
        if spoken == languages.DEFAULT or text.strip().upper().startswith("SKIP"):
            return None
        return languages.drifted(text, spoken)
    parts = sections(transcript)
    total_words = sum(len(part.split()) for part in parts) or 1
    duration = float(transcript.get("duration_seconds") or metadata.get("duration_seconds") or 0)
    regular, cohosts, entry = registry_hosts(metadata)
    sponsors = list(dict.fromkeys(sponsors_in(str(metadata.get("episode_description") or ""))
                                  + podshows.active_advertisers(entry, metadata.get("published") or "")))
    description = clean_description(str(metadata.get("episode_description") or ""), drop=sponsors)
    introduced = self_introductions(raw, str(metadata.get("show", "")))   # what was heard, not what was fixed
    if metadata.get("self_introductions") != introduced:       # evidence of who hosts, for the registry
        metadata["self_introductions"] = introduced
        atomic_write(root / "source" / "resolved-episode-v1.json", json.dumps(metadata, ensure_ascii=False, indent=2))
    advertisers = (f" This episode's advertisers, named in its show notes, are {', '.join(sponsors)}: a passage "
                   "promoting any of them is an advert, so skip it." if sponsors else "")
    suggestions = vocabulary.get("suggestions") or []
    listed = [t["name"] for t in vocabulary.get("terms") or []]
    lines = [misheard(part, suggestions, listed) for part in parts]
    sent = hashlib.sha256(json.dumps([c.get("text") for c in transcript.get("chunks") or []], ensure_ascii=False).encode()).hexdigest()
    work = fresh_work_dir(root, json.dumps([regular, cohosts, sponsors, description, spoken, sent, lines,
                                            metadata.get("show", ""), metadata.get("episode", "")], ensure_ascii=False))
    hosts = (", ".join(regular) + (f" (and, on some episodes, co-host {', '.join(cohosts)})" if cohosts else "")
             if regular or cohosts else "not known - refer to them as 'the host' and never guess a surname")
    problems: list[str] = []
    blocks: list[str] = []
    references: list[str] = []
    seen = 0
    for index, part in enumerate(parts, 1):
        start = stamp(duration * seen / total_words)
        seen += len(part.split())
        saved = work / f"section-{index:02d}.md"
        if saved.is_file() and (other := slipped(saved.read_text(encoding="utf-8"))):
            log(f"section {index} was written in {languages.name(other)}; asking again")
            slips.append(f"section {index}: cached in {other}, asked again")
            saved.unlink()
        if saved.is_file():                       # resume after a crash without redoing finished sections
            notes = saved.read_text(encoding="utf-8")
        else:
            log(f"section {index}/{len(parts)}")
            for attempt in range(1 + LANGUAGE_RETRIES):
                try:
                    notes, finish = ask(base_url, headers, SECTION_PROMPT.format(
                        n=index, total=len(parts), show=metadata.get("show", ""), hosts=hosts, episode=metadata.get("episode", ""),
                        description=description, advertisers=advertisers, language=language, text=part,
                        misheard=lines[index - 1]) + remind,
                        round(SECTION_MAX_TOKENS * scale), system)
                except requests.exceptions.RequestException as error:
                    # The server is down or unreachable: stop now rather than write a note of error
                    # messages. Sections already finished stay on disk, so a rerun resumes from here.
                    raise Stop(f"model server unreachable at section {index}: {error}", retry=True) from error
                except Exception as error:            # one bad section must not cost the episode
                    notes, finish = "", f"error: {error}"
                other = slipped(notes) if finish == "stop" and notes else None
                if not other:
                    break
                log(f"section {index} came back in {languages.name(other)}"
                    + ("; asking again" if attempt < LANGUAGE_RETRIES else "; kept as it is"))
                slips.append(f"section {index}: {other}" + (", asked again" if attempt < LANGUAGE_RETRIES else ", kept"))
            if finish != "stop" or not notes:          # a failed part is not cached: a re-run asks again
                problems.append(f"section {index} ({start}): {finish}")
                notes = notes or "_No notes produced for this part._"
            else:
                atomic_write(saved, notes)
        if notes.strip().upper().startswith("SKIP"):
            continue
        points, part_refs = split_references(notes)
        references += part_refs
        blocks.append(f"### Part {index} (from ~{start})\n{points}")
    reading_notes = "\n\n".join(blocks)

    def call(label: str, prompt: str, limit: int, content: bool = True) -> str:
        """One cached model call. A failure returns empty, never a retry; a failed content call (themes,
        summary) makes the note incomplete, a failed metadata call (tags) only leaves the note without it."""
        saved = work / f"{label}.md"
        if saved.is_file() and content and (other := slipped(saved.read_text(encoding="utf-8"))):
            log(f"{label} was written in {languages.name(other)}; asking again")
            slips.append(f"{label}: cached in {other}, asked again")
            saved.unlink()
        if saved.is_file():
            return saved.read_text(encoding="utf-8")
        log(label)
        for attempt in range(1 + (LANGUAGE_RETRIES if content else 0)):
            try:
                text, finish = ask(base_url, headers, prompt + (remind if content else ""), limit,
                                   system if content else "")
            except requests.exceptions.RequestException as error:
                raise Stop(f"model server unreachable during {label}: {error}", retry=True) from error
            except Exception as error:
                text, finish = "", f"error: {error}"
            other = slipped(text) if content and finish == "stop" and text else None
            if not other:
                break
            log(f"{label} came back in {languages.name(other)}"
                + ("; asking again" if attempt < LANGUAGE_RETRIES else "; kept as it is"))
            slips.append(f"{label}: {other}" + (", asked again" if attempt < LANGUAGE_RETRIES else ", kept"))
        if finish != "stop" or not text:
            if content:
                problems.append(f"{label}: {finish}")
            else:
                log(f"{label} not produced ({finish}); the note goes without it")
            return ""
        if not problems:                                # made from complete parts: a retry after a failed part asks again
            atomic_write(saved, text)
        return text

    minutes = round(duration / 60)
    themes = call("themes", THEMES_PROMPT.format(
        show=metadata.get("show", ""), hosts=hosts, episode=metadata.get("episode", ""),
        minutes=minutes, parts=len(blocks), target=max(3, min(8, round(minutes / 12))), language=language,
        notes=reading_notes), round(THEMES_MAX_TOKENS * scale))
    if themes and not themes.lstrip().startswith("## "):
        themes = "## Key themes\n\n" + themes

    themes = drop_native_ads(themes, sponsor_items(str(metadata.get("episode_description") or "")))
    # a regular host away this week must not be listed: keep the hosts the notes name, or all of them
    # when the notes name none (hosts are often never addressed by name)
    host_list = regular + cohosts
    present = [h for h in host_list if re.search(rf"\b{re.escape(h.split()[-1])}\b", reading_notes + themes)]
    summary = call("summary", SUMMARY_PROMPT.format(
        show=metadata.get("show", ""),
        hosts=", ".join(present) if present else (f"not named in the notes (the show's hosts: {', '.join(host_list)})"
                                                    if host_list else NO_HOSTS),
        episode=metadata.get("episode", ""), description=description, language=language, themes=themes),
        round(SUMMARY_MAX_TOKENS * scale))
    first = summary.lstrip().split("\n", 1)[0]
    if summary and first.startswith("**") and not first.startswith("**Participants:**"):
        summary = "**Participants:** " + summary.lstrip()       # the model dropped the label, kept the names

    summary = registry_roles(only_people(summary), regular + cohosts)
    # hosts and guests as properties, so the Properties panel and the Podcasts base can use them
    people = re.findall(r"\*\*([^*]+)\*\*\s*\(([^)]*)\)", summary.lstrip().split("\n", 1)[0])
    host_names = [name.strip() for name, role in people if "host" in role.lower()]
    guest_names = [name.strip() for name, role in people if "host" not in role.lower()]

    tags, missing = [], []
    known, aliases = tag_registry()
    if known and summary:
        fingerprint = hashlib.sha256((", ".join(known) + TAGS_PROMPT).encode()).hexdigest()[:8]  # new registry or prompt: new answer
        answer = call(f"tags-{fingerprint}", TAGS_PROMPT.format(vocabulary=", ".join(known), episode=metadata.get("episode", ""),
                                                 summary=summary, themes=themes[:6000]), 600, content=False)
        try:
            parsed = json.loads(re.search(r"\{.*\}", answer, re.S).group(0)) if answer else {}
        except (AttributeError, json.JSONDecodeError):
            parsed = {}
        named = [aliases.get(str(t).lower(), str(t)) for t in parsed.get("tags", [])]
        tags = list(dict.fromkeys(t for t in named if t in known))[:5]
        missing = [str(t) for t in parsed.get("missing", []) if str(t) not in known][:3]

    # provenance kept from the existing note, documented podcast fields, no processing state
    written = utc_now()
    origin = dict(origin or {"new": True})
    if origin.get("new") or not origin.get("created"):  # a new note, or a start never recorded: now
        origin["created"] = written
    publisher = str((entry or {}).get("publisher") or metadata.get("show_author") or "").strip()
    published = metadata.get("published_utc") or origin.get("published") or ""
    if published == origin.get("created"):             # only a different instant is worth the field
        published = ""
    front = "\n".join([line for line in [
        "---", "origin: agent", f"model: {MODEL}",                          # the model that wrote this text
        f'created: "{origin["created"]}"' if origin.get("created") else "", f'updated: "{written}"',
        f"tags: [{', '.join(tags)}]" if tags else "",
        f"show: {json.dumps(metadata.get('show', ''), ensure_ascii=False)}",
        f"episode: {json.dumps(metadata.get('episode', ''), ensure_ascii=False)}",
        f'published: "{published}"' if published else "",
        f"hosts: {json.dumps(host_names, ensure_ascii=False)}" if host_names else "",
        f"guests: {json.dumps(guest_names, ensure_ascii=False)}" if guest_names else "",
        f"publisher: {json.dumps(publisher, ensure_ascii=False)}" if publisher else "",
        f"source_url: {metadata.get('source_url', '')}",
        *(f"{field}: '{metadata[field]}'" for field in sources.id_fields() if metadata.get(field)),
        f"language: {spoken}",
        f"duration: {round(duration)}" if duration else "",               # seconds
        "---", ""] if line != ""] + [""])
    made = dict(composed_by=MODEL, tags=tags, tag_suggestions=missing, language=spoken, language_slips=slips)
    if used is not None:                           # recorded by run() with the note, once it is written
        used.append(made)
    else:
        write_record(root, **made)
    strip = [part for part in (f"**{metadata['show']}**" if metadata.get("show") else "",
                               metadata.get("published") or "",
                               f"⏱ {listening_time(duration)}" if listening_time(duration) else "",
                               source_link(metadata))
             if part]
    body = [f"# {metadata.get('episode', '') or metadata.get('show', '')}", ""]
    if strip:
        body += [" · ".join(strip), ""]
    if summary:
        body += [summary_callout(summary), ""]
    body += [render_themes(themes)]
    adverts = sponsor_items(str(metadata.get("episode_description") or ""))
    refs = no_highlights(references_section([entry for entry in references if not native_ad(entry, adverts)]))
    if refs:
        body += ["", refs]
    body = name_the_host("\n".join(body) + "\n", host_names)
    return front + apply_names(body, (entry or {}).get("fixes"), str(metadata.get("language") or languages.DEFAULT)), problems


def source_link(metadata: dict) -> str:
    """The header's link to the episode where it was published: "🎧 [Apple Podcasts](…)", "▶️ [YouTube](…)"."""
    if not metadata.get("source_url"):
        return ""
    ref = sources.metadata_ref(metadata)
    connector = ref.connector if ref else sources.CONNECTORS["apple"]
    return f"{connector.ICON} [{connector.LABEL}]({metadata['source_url']})"


THE_HOST = re.compile(r"\b([Tt])he host('s)?\b(?!\s+(?:country|countries|nation|city|team|government|family|"
                      r"club|venue|site|server|body|cell|population|state))")


NO_HOSTS = "no name is known for them, so leave them out of the line; with no guests either, leave the line out"
NOT_A_NAME = re.compile(r"(?:the |an? )?(?:name )?(?:not (?:known|named|given|stated|identified)|unknown|unnamed|unidentified|"
                        r"anonymous|n/a|none|hosts?|co-?hosts?|guests?|speakers?|presenters?|narrators?)"
                        r"(?: (?:hosts?|co-?hosts?|guests?|speakers?|presenters?|\d+))?|"
                        r"unbekannt|inconnue?|desconocid[oa]|sconosciut[oa]|desconhecid[oa]|onbekend|nieznan[ya]|"
                        r"неизвест\w+|невідом\w+", re.I)


def only_people(summary: str) -> str:
    """The Participants line without the placeholders a model writes when it was given no host's name
    ("**Not known** (host)"); they would become the note's hosts. With nobody left, the line goes."""
    first, _, rest = summary.lstrip().partition("\n")
    if not first.startswith("**Participants:**"):
        return summary
    line = re.sub(r"\*\*([^*]+)\*\*(?:\s*\([^)]*\))?,?\s*",
                  lambda m: "" if NOT_A_NAME.fullmatch(m[1].strip()) else m[0], first.removeprefix("**Participants:**"))
    if line == first.removeprefix("**Participants:**"):
        return summary
    line = line.strip().rstrip(",")
    return f"**Participants:** {line}\n{rest}" if re.search(r"\w", line) else rest.lstrip()


def registry_roles(summary: str, hosts: list[str]) -> str:
    """The Participants line labels everyone the show registry knows as a host "host", whatever the
    model wrote (it once called a show's own presenter a guest)."""
    if not summary or not hosts:
        return summary
    first, _, rest = summary.lstrip().partition("\n")
    known = {h.lower() for h in hosts}

    def label(match):
        name, role = match.group(1), match.group(2)
        if name.strip().lower() in known and "host" not in role.lower():
            role = "host"
        return f"**{name}** ({role})"
    return re.sub(r"\*\*([^*]+)\*\*\s*\(([^)]*)\)", label, first) + ("\n" + rest if rest else "")


def name_the_host(text: str, hosts: list[str]) -> str:
    """With exactly one host, "the host" in the note's prose is that person (quotes are left alone)."""
    if len(hosts) != 1:
        return text
    name = hosts[0]
    lines = []
    for line in text.split("\n"):
        if line.lstrip("> ").startswith(('"', "“")):
            lines.append(line)
            continue
        lines.append(THE_HOST.sub(lambda m: name + (m.group(2) or ""), line))
    return "\n".join(lines)


def tag_registry() -> tuple[list[str], dict[str, str]]:
    """The notes folder's tag list and the other spellings it maps to them ("AI" -> "ai"). The script marker
    (PODNOTE_SCRIPT_TAG) is not a subject and is never offered."""
    path = ROOT / RULES["tags"]
    if not path.is_file():
        return [], {}
    registry = json.loads(path.read_text(encoding="utf-8"))
    aliases = registry.get("proposed_aliases") or {}
    return ([t for t in registry.get("canonical_tags", []) if t != SCRIPT_TAG],
            {str(k).lower(): str(v) for k, v in aliases.items()} if isinstance(aliases, dict) else {})


_CHECKER = {}


def note_checker():
    """The notes folder's own metadata module when it has one (loaded once), else the basic check."""
    path = ROOT / RULES["validator"]
    if not path.is_file():
        return notecheck
    if path not in _CHECKER:
        import importlib.util
        spec = importlib.util.spec_from_file_location("metadata_contract", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _CHECKER[path] = module
    return _CHECKER[path]


def validate(note: str, episode: bool = True) -> list[str]:
    """The check on a note about to be written; anything it reports blocks the write. The notes folder's
    own standard when it has one (validator, model catalogue, tag list, podcast profile), else the basic
    check (notecheck.py); a missing catalogue or tag list allows any."""
    def read(key, default):
        path = ROOT / RULES[key]
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else default
    found = note_checker().validate_note(note, set(read("models", {}).get("verified_models", [])),
                                         set(read("tags", {}).get("canonical_tags", [])),
                                         profile=read("profile", notecheck.EPISODE_PROFILE) if episode else None)
    return [f"{i['code']}{':' + i['field'] if i.get('field') else ''}" for i in found]


def episode_notes(episode: str, field: str = "apple_episode_id") -> list[Path]:
    """Every note in the podcasts folder for this episode id (field: the source's id property)."""
    folder = ROOT / EPISODES
    if not episode or not folder.is_dir():
        return []
    return [p for p in sorted(folder.rglob("*.md"))
            if str(read_front(p.read_text(encoding="utf-8", errors="replace")).get(field, "")) == episode]


def twin_of(metadata: dict) -> Path | None:
    """Another source's note for this episode in its show's folder (one episode, two sources)."""
    ref = sources.metadata_ref(metadata)
    if ref is None:
        return None
    key = show_key(metadata)[0]
    entry = podshows.show_for(key)
    folder = ROOT / EPISODES / ((entry or {}).get("folder") or podshows.folder_name(str(metadata.get("show", ""))))
    record = sources.episode(key or "this show", ref.source, str(metadata.get("episode") or ""),
                             str(metadata.get("published_utc") or metadata.get("published") or ""),
                             metadata.get("duration_seconds") or 0, id=ref.episode)
    return sources.twin_note(folder, record, str(metadata.get("show") or ""), other_than=ref.id_field)


def provenance(root: Path) -> dict:
    """When the note was first made, from the episode's existing note(s): `created`, and `published` if
    the feed no longer gives it. An unknown or unreadable start becomes the time of this write (a job
    never fails over a date). `model` is always the model of the latest pass, so it is not carried over."""
    meta = json.loads((root / "source" / "resolved-episode-v1.json").read_text(encoding="utf-8"))
    ref = sources.metadata_ref(meta)
    copies = episode_notes(ref.episode, ref.id_field) if ref else []
    if not copies:
        return {"new": True, "copies": []}
    fronts = [read_front(p.read_text(encoding="utf-8")) for p in copies]
    first = lambda key: next((str(f[key]) for f in fronts if f.get(key)), "")
    return {"created": min((utc(str(f.get("created", ""))) for f in fronts if utc(str(f.get("created", "")))), default=""),
            "published": utc(first("published")), "copies": [str(p) for p in copies]}


def write_record(root: Path, **fields) -> None:
    """The episode's processing record, outside the notes folder: what made the note and when."""
    path = root / "note-record.json"
    record = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    record.update(fields)
    atomic_write(path, json.dumps(record, ensure_ascii=False, indent=2))


def note_path(root: Path) -> Path:
    """<podcasts folder>/<show folder>/<date> - <episode title>.md; the folder name comes from the show registry."""
    metadata = json.loads((root / "source" / "resolved-episode-v1.json").read_text(encoding="utf-8"))
    entry = podshows.show_for(show_key(metadata)[0])
    folder = (entry or {}).get("folder") or podshows.folder_name(str(metadata.get("show", "")))
    title = re.sub(r'[\\/:*?"<>|#^\[\]]', "", f"{metadata.get('published') or 'undated'} - {metadata.get('episode', '')}")
    return ROOT / EPISODES / folder / (re.sub(r"\s+", " ", title).strip()[:150] + ".md")


def register(root: Path, note: Path | None = None) -> None:
    """Enter the show in the registry (before the note: it fixes the folder), and after the note let
    the registry learn from it. A registry problem never costs the note."""
    try:
        metadata = json.loads((root / "source" / "resolved-episode-v1.json").read_text(encoding="utf-8"))
        show_id, country = show_key(metadata)
        if not show_id:
            return
        if note is None:
            with podshows.editing() as registry:
                podshows.ensure_show(registry, show_id, str(metadata.get("show", "")), country, metadata)
            return
        podshows.record_episode(show_id, str(metadata.get("show", "")), country, metadata,
                                sponsors_in(str(metadata.get("episode_description") or "")))
        podshows.render()
    except Exception as error:                            # the note is what matters; report and go on
        log(f"show registry not updated: {type(error).__name__}: {error}")


def main() -> int:
    global MODEL
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("url", nargs="?", help="an Apple Podcasts or YouTube episode link")
    parser.add_argument("--job-dir")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--retranscribe", action="store_true",
                        help="with a URL: set the earlier transcript and model output aside and transcribe again")
    parser.add_argument("--model", default=MODEL, help=f"text model for this run (default {MODEL})")
    parser.add_argument("--language", help="the language the episode is spoken in (its English name or ISO 639-1 code)")
    parser.add_argument("--language-source", default="user", choices=["user", "show", "detected", "default"],
                        help="with --language: who decided it (the queue passes its own decision); only 'user' may "
                             "become a new show's language")
    args = parser.parse_args()
    MODEL = args.model
    if bool(args.url) == bool(args.job_dir):
        parser.error("give either an episode link (Apple Podcasts or YouTube) or --job-dir")
    import users
    refused = users.admin_only("make or re-make a note directly; queue the link instead")
    if refused:                                     # a chat member: the queue checks limits and blocks
        results.emit("STOPPED", f"{refused}")
        return 1

    try:
        return run(args)
    except Stop as error:
        results.emit("STOPPED", f"{error}")
        verdict(error.retry)
        return 1
    except RuntimeError as error:          # transcription, state kernel and model-server errors
        results.emit("STOPPED", f"{error}")
        # the model server failed or was busy: a later try may work (not a speech-detection crash: reported at once)
        verdict(getattr(error, "retryable", False) and getattr(error, "failure_code", "") != "vad_process_failed")
        return 1
    except KeyboardInterrupt:
        results.emit("STOPPED", "interrupted")
        return 1
    except requests.exceptions.RequestException as error:
        results.emit("STOPPED", f"model server or network unreachable: {error}")
        verdict(True)
        return 1
    except OSError as error:
        results.emit("STOPPED", f"{error}")
        verdict(isinstance(error, (ConnectionError, TimeoutError)))   # the network, not the disk
        return 1
    except Exception as error:                      # anything else (a corrupt record): still one result line
        results.emit("STOPPED", f"{type(error).__name__}: {error}"[:300])
        verdict(False)
        return 1


def run(args: argparse.Namespace) -> int:
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "podnote.lock").open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            results.emit("STOPPED", "another podnote run is active")
            return 1
        try:
            root = Path(args.job_dir) if args.job_dir else front_half(args.url, retranscribe=args.retranscribe,
                                                                      twin_check=not args.force, language=getattr(args, "language", None),
                                                                      language_source=args.language_source)
        except Twin as twin:
            print(f"note already exists from another source (use --force to make this one too): {twin}")
            results.emit("EXISTS", f"{twin}")
            return 0
        language = getattr(args, "language", None)
        if args.job_dir and language:                     # a re-make in another language than the record's:
            record_path = root / "source" / "resolved-episode-v1.json"     # this episode's, never the show's
            record = json.loads(record_path.read_text(encoding="utf-8"))
            record["language"] = episode_language(record, language)[0]
            record["language_source"] = "user-episode"
            atomic_write(record_path, json.dumps(record, ensure_ascii=False, indent=2))
        register(root)
        target = note_path(root)
        origin = provenance(root)
        if target.is_file() and str(target) not in origin["copies"]:  # another episode under the same name
            target = target.with_name(f"{target.stem} ({sources.metadata_ref(json.loads((root / 'source' / 'resolved-episode-v1.json').read_text(encoding='utf-8'))).episode}).md")
        if target.exists() and not args.force:
            print(f"note already exists (use --force to overwrite): {target}")
            results.emit("EXISTS", f"{target}")
            return 0
        used: list = []                            # the transcript the note is written from (names fixed)
        import omlx_client
        from model_arbiter import local_model_session
        with local_model_session(root.name, "podnote", state_root=CACHE / "model-arbiter",
                                 model=MODEL, operation="podnote") as config:
            note, problems = synthesise(root, config["base_url"], omlx_client.headers(config), origin, used)

        if problems:                               # any failed part fails the note; the old one stays
            write_record(root, failed=problems)
            results.emit("STOPPED", "note incomplete: " + "; ".join(problems))
            return 1
        issues = validate(note)
        if issues:                                 # the check decides; nothing invalid is written
            write_record(root, failed=issues)
            results.emit("STOPPED", "note fails the metadata check: " + ", ".join(issues))
            return 1
        try:                                       # its transcript is kept before the note is written
            transcript_sha = stage_note_transcript(root, used[0]) if used else None
        except Exception as error:
            write_record(root, failed=[f"could not keep the note's transcript: {error}"])
            results.emit("STOPPED", f"could not keep the note's transcript: {error}")
            return 1
        unchanged = lambda text: re.sub(r'(?m)^updated: .*$', "", text)
        if not (target.is_file() and unchanged(target.read_text(encoding="utf-8")) == unchanged(note)):
            atomic_write(target, note)             # a re-make that changes nothing leaves the note alone
            if target.read_text(encoding="utf-8") != note:
                results.emit("STOPPED", "read-back mismatch after write")
                return 1
        for earlier in (Path(p) for p in origin["copies"] if Path(p) != target and Path(p).is_file()):
            (STATE / "superseded-notes").mkdir(parents=True, exist_ok=True)   # one note per episode
            os.replace(earlier, STATE / "superseded-notes" / f"{earlier.stem} {time.strftime('%Y%m%d-%H%M%S')}.md")
            print(f"SUPERSEDED: {earlier.name}")
        write_record(root, **(used[1] if len(used) > 1 else {}),
                     skill_version=SKILL_VERSION, written=utc_now(), note=str(target), failed=[],
                     note_sha256=hashlib.sha256(target.read_text(encoding="utf-8").encode()).hexdigest(),
                     transcript_sha256=transcript_sha)
        prune_note_transcripts(root, transcript_sha)
        register(root, target)
        results.emit("NOTE", f"{target}")
        results.emit("STATUS", "complete")
        return 0


if __name__ == "__main__":
    sys.exit(main())
