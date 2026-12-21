#!/usr/bin/env python3
"""Which speech (ASR) model transcribes an episode, and how it is asked.

references/current/asr-profiles-v1.json declares the models (what each can do), the profiles (a model and
how to ask it: hint, word timestamps) and the defaults. A show can override them in the registry
(shows.json "asr": {"*": profile, "<language code>": profile}). The first that applies wins:

    the show, for this language  →  the show, for every language  →  the default for this language  →  the default

A profile whose model cannot take the language is refused with a message saying what to change: the
episode is never sent to another model instead. resolve() is the one place both podnote and podqueue
(through podnote) ask, and podshows.py asr <show> shows its answer without transcribing anything."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

import languages

ROOT = Path(__file__).resolve().parents[1]
PROFILES_PATH = ROOT / "references" / "current" / "asr-profiles-v1.json"
LEGACY_PROFILE = "qwen"                 # what every episode was transcribed with before profiles
LEGACY_MODEL = "Qwen3-ASR-1.7B-8bit"
EVERY_LANGUAGE = "*"


class ProfileError(ValueError):
    pass


@dataclass(frozen=True)
class Resolved:
    """The profile an episode gets, why, and exactly how the model is asked."""
    profile: str
    model: str
    language: str             # the episode's language (code)
    wire_language: str        # what the model is told: "English", "en", or "" (not told)
    hint: str                 # "names" or "none"
    hint_reason: str          # why no hint is sent, when hint is "none"
    word_timestamps: bool
    rule: str                 # which rule chose it, in words

    def fingerprint(self) -> dict:
        """What decides the model's answer, for a job's frozen record and its windows' identity."""
        return {"profile": self.profile, "model": self.model, "wire_language": self.wire_language,
                "hint": self.hint, "word_timestamps": self.word_timestamps}

    def record(self) -> dict:
        return {"schema_version": 1, **asdict(self)}

    def legacy(self) -> bool:
        """Asked exactly as before profiles existed, so earlier windows and plans stay valid: the default
        profile, the same model, the same names hint, told the language as it was told then."""
        return (self.profile == LEGACY_PROFILE and self.model == LEGACY_MODEL and self.hint == "names"
                and not self.word_timestamps and self.wire_language == legacy_wire(self.language))

    @classmethod
    def from_record(cls, record: dict) -> "Resolved":
        """A frozen record read back (asr/asr-profile-v1.json)."""
        if not isinstance(record, dict) or record.get("schema_version") != 1:
            raise ProfileError("frozen ASR profile: not a version 1 record")
        fields = {name: record.get(name) for name in cls.__dataclass_fields__}
        wrong = [name for name in ("profile", "model", "language") if not _named(fields[name])]
        wrong += [name for name in ("wire_language", "hint_reason", "rule") if not isinstance(fields[name], str)]
        wrong += ["hint"] if fields["hint"] not in ("names", "none") else []
        wrong += ["word_timestamps"] if not isinstance(fields["word_timestamps"], bool) else []
        if wrong:
            raise ProfileError(f"frozen ASR profile: missing or invalid {', '.join(wrong)}")
        return cls(**fields)

    def describe(self) -> str:
        told = f"told {self.wire_language}" if self.wire_language else "not told the language"
        hint = "names hint" if self.hint == "names" else f"no hint ({self.hint_reason})"
        stamps = ", word timestamps" if self.word_timestamps else ""
        return f"{self.profile}: {self.model}, {told}, {hint}{stamps}. Chosen by {self.rule}."


def _named(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def legacy_wire(language: str) -> str:
    """How the language was told before profiles: its English name, for the languages Qwen3-ASR lists."""
    return languages.name(language) if language in languages.ASR_LANGUAGES else ""


def legacy(language: str) -> Resolved:
    """What a transcription begun before profiles was asked with, whatever the settings are now."""
    return Resolved(profile=LEGACY_PROFILE, model=LEGACY_MODEL, language=language,
                    wire_language=legacy_wire(language), hint="names", hint_reason="", word_timestamps=False,
                    rule="the default before ASR profiles (this transcription began then)")


def load(path: str | Path = PROFILES_PATH) -> dict:
    try:
        body = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ProfileError(f"{Path(path).name} cannot be read: {error}") from error
    if not isinstance(body, dict):
        raise ProfileError(f"{Path(path).name}: not a JSON object")
    if body.get("schema_version") != 1:
        raise ProfileError(f"{Path(path).name}: unsupported schema_version {body.get('schema_version')!r}")
    problems = check(body)
    if problems:
        raise ProfileError(f"{Path(path).name}: " + "; ".join(problems))
    return body


def check(body: dict) -> list[str]:
    """What is wrong with a profiles file: every profile's model declared, every default a profile, no
    hint for a model that takes none, no timestamps from a model that gives none."""
    shapes = [f"{key} must be an object" for key in ("models", "profiles", "defaults")
              if not isinstance(body.get(key), dict)]
    if shapes:
        return shapes
    models, profiles, defaults = body["models"], body["profiles"], body["defaults"]
    problems = [f"model {name!r}: must be an object with a non-empty name" for name, model in models.items()
                if not _named(name) or not isinstance(model, dict)]
    problems += [f"profile {name!r}: must be an object with a non-empty name" for name, profile in profiles.items()
                 if not _named(name) or not isinstance(profile, dict)]
    if not isinstance(defaults.get("languages", {}), dict):
        problems.append("defaults: languages must be an object")
    if problems:
        return problems
    for name, model in models.items():
        for flag in ("takes_hint", "word_timestamps"):
            if not isinstance(model.get(flag), bool):
                problems.append(f"model {name}: {flag} must be true or false")
        if model.get("language_wire") not in ("name", "code"):
            problems.append(f"model {name}: language_wire must be name or code")
        if model.get("languages") != "any" and not isinstance(model.get("languages"), list):
            problems.append(f"model {name}: languages must be \"any\" or a list of codes")
    for name, profile in profiles.items():
        model = models.get(profile.get("model")) if _named(profile.get("model")) else None
        if model is None:
            problems.append(f"profile {name}: model {profile.get('model')!r} is not declared")
            continue
        if not isinstance(profile.get("word_timestamps", False), bool):
            problems.append(f"profile {name}: word_timestamps must be true or false")
        if profile.get("hint") not in ("names", "none"):
            problems.append(f"profile {name}: hint must be names or none")
        if profile.get("hint") == "names" and not model.get("takes_hint"):
            problems.append(f"profile {name}: {profile['model']} takes no hint")
        if profile.get("word_timestamps") and not model.get("word_timestamps"):
            problems.append(f"profile {name}: {profile['model']} gives no word timestamps")
    if not _named(defaults.get("global")) or defaults["global"] not in profiles:
        problems.append(f"defaults: global profile {defaults.get('global')!r} is not a profile")
    for code, name in (defaults.get("languages") or {}).items():
        if not _named(name) or name not in profiles:
            problems.append(f"defaults: profile {name!r} for {code} is not a profile")
    return problems


def show_overrides(show: dict | None) -> dict:
    overrides = (show or {}).get("asr") or {}
    return overrides if isinstance(overrides, dict) else {}


def resolve(language: str, show: dict | None = None, body: dict | None = None) -> Resolved:
    """The profile for an episode in language (a code) of show (its registry entry, or None)."""
    body = body or load()
    profiles, defaults = body["profiles"], body["defaults"]
    overrides, folder = show_overrides(show), str((show or {}).get("folder") or "the show")
    lang_name = languages.name(language)
    if language in overrides:
        name, rule = overrides[language], f"{folder}'s setting for {lang_name}"
    elif EVERY_LANGUAGE in overrides:
        name, rule = overrides[EVERY_LANGUAGE], f"{folder}'s setting"
    elif language in (defaults.get("languages") or {}):
        name, rule = defaults["languages"][language], f"the default for {lang_name}"
    else:
        name, rule = defaults["global"], "the default"
    if name not in profiles:
        raise ProfileError(f"{rule} names ASR profile {name!r}, which does not exist "
                           f"(profiles: {', '.join(sorted(profiles))}); change it with podshows.py asr")
    profile = profiles[name]
    model = body["models"][profile["model"]]
    supported = model["languages"]
    if supported != "any" and language not in supported:
        raise ProfileError(f"{rule} picks ASR profile {name} ({profile['model']}), which does not transcribe "
                           f"{lang_name}: set the show's profile for {lang_name} "
                           f"(podshows.py asr {folder} = qwen for {lang_name})")
    if model["language_wire"] == "code":
        wire = language
    else:   # the English name, for the languages the model is known to take by name; else it is not told
        wire = legacy_wire(language)
    if not wire and model["language_wire"] == "code":
        raise ProfileError(f"ASR profile {name} must be told the language, and there is none")
    hint = profile.get("hint", "none")
    reason = "" if hint == "names" else (f"{profile['model']} takes no hint" if not model.get("takes_hint")
                                         else f"profile {name} sends none")
    return Resolved(profile=name, model=profile["model"], language=language, wire_language=wire, hint=hint,
                    hint_reason=reason, word_timestamps=profile.get("word_timestamps", False) is True, rule=rule)


def set_override(show: dict, profile: str | None, language: str = EVERY_LANGUAGE, body: dict | None = None) -> None:
    """Set (or, with profile None, clear) a show's profile for one language or for all of them. A profile
    is checked against the languages it is set for, and the show's own language must still resolve
    afterwards: a setting that would refuse the show's episodes is not saved."""
    body = body or load()
    before = dict(show_overrides(show))
    overrides = dict(before)
    if profile is None:
        overrides.pop(language, None)
    else:
        if profile not in body["profiles"]:
            raise ProfileError(f"no ASR profile {profile!r} (profiles: {', '.join(sorted(body['profiles']))})")
        if language != EVERY_LANGUAGE:
            supported = body["models"][body["profiles"][profile]["model"]]["languages"]
            if supported != "any" and language not in supported:
                raise ProfileError(f"ASR profile {profile} does not transcribe {languages.name(language)}")
        overrides[language] = profile
    candidate = {**show, "asr": overrides}
    resolve(show.get("language") or "en", candidate, body)       # raises, leaving the show as it was
    if overrides:
        show["asr"] = overrides
    else:
        show.pop("asr", None)
