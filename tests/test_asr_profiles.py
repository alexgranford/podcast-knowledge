"""ASR profiles: which speech model transcribes an episode, chosen per language and show, never silently."""
import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import asr_profiles  # noqa: E402
import languages  # noqa: E402
import podnote  # noqa: E402
import podshows  # noqa: E402
from podcast_transcription import DEFAULT_ASR_MODEL  # noqa: E402

SHIPPED = asr_profiles.load()


def body(**defaults):
    copied = copy.deepcopy(SHIPPED)
    copied["defaults"].update(defaults)
    return copied


# ---- the shipped file

def test_the_shipped_file_is_valid_and_its_default_is_the_model_used_before_profiles():
    assert asr_profiles.check(SHIPPED) == []
    resolved = asr_profiles.resolve("en", None)
    assert (resolved.profile, resolved.model, resolved.wire_language, resolved.hint) == \
        ("qwen", DEFAULT_ASR_MODEL, "English", "names")
    assert resolved.legacy() and not resolved.word_timestamps
    assert asr_profiles.LEGACY_MODEL == DEFAULT_ASR_MODEL


def test_the_default_tells_qwen_exactly_the_languages_it_was_told_before():
    for code in languages.NAMES:
        expected = languages.name(code) if code in languages.ASR_LANGUAGES else ""
        assert asr_profiles.resolve(code, None).wire_language == expected, code


# ---- precedence: show + language, show, language default, default

def test_a_show_wide_setting_beats_the_defaults():
    resolved = asr_profiles.resolve("en", {"folder": "Harbour Talk", "asr": {"*": "cohere"}})
    assert (resolved.profile, resolved.model, resolved.wire_language) == ("cohere", "cohere-transcribe-2.0-8bit", "en")
    assert resolved.hint == "none" and "takes no hint" in resolved.hint_reason
    assert resolved.rule == "Harbour Talk's setting" and not resolved.legacy()


def test_the_shows_setting_for_a_language_beats_its_show_wide_setting():
    show = {"folder": "Harbour Talk", "asr": {"*": "qwen", "en": "cohere"}}
    assert asr_profiles.resolve("en", show).profile == "cohere"
    assert asr_profiles.resolve("de", show).profile == "qwen"
    assert asr_profiles.resolve("en", show).rule == "Harbour Talk's setting for English"


def test_a_language_default_beats_the_global_default():
    configured = body(languages={"en": "cohere"})
    assert asr_profiles.resolve("en", None, configured).profile == "cohere"
    assert asr_profiles.resolve("el", None, configured).profile == "qwen"
    assert asr_profiles.resolve("el", {"folder": "X", "asr": {"el": "cohere"}}, configured).profile == "cohere"


# ---- refusals: never another model instead

def test_a_profile_whose_model_cannot_take_the_language_is_refused():
    with pytest.raises(asr_profiles.ProfileError, match="does not transcribe Swedish"):
        asr_profiles.resolve("sv", {"folder": "Harbour Talk", "asr": {"*": "cohere"}})


def test_an_unknown_profile_is_refused_with_the_known_ones():
    with pytest.raises(asr_profiles.ProfileError, match="does not exist.*cohere, qwen"):
        asr_profiles.resolve("en", {"folder": "Harbour Talk", "asr": {"*": "whisper"}})


def test_a_bad_profiles_file_says_what_is_wrong():
    broken = copy.deepcopy(SHIPPED)
    broken["profiles"]["cohere"]["hint"] = "names"
    broken["profiles"]["qwen"]["word_timestamps"] = True
    broken["profiles"]["ghost"] = {"model": "nobody", "hint": "none"}
    broken["defaults"]["global"] = "missing"
    problems = " | ".join(asr_profiles.check(broken))
    for expected in ("cohere-transcribe-2.0-8bit takes no hint", "gives no word timestamps",
                     "model 'nobody' is not declared", "global profile 'missing'"):
        assert expected in problems


def test_a_profile_file_of_another_schema_is_refused(tmp_path):
    path = tmp_path / "profiles.json"
    path.write_text(json.dumps({**SHIPPED, "schema_version": 2}))
    with pytest.raises(asr_profiles.ProfileError, match="schema_version"):
        asr_profiles.load(path)


# ---- the show's setting

def test_set_override_sets_clears_and_refuses_a_language_the_model_cannot_take():
    show = {"folder": "Harbour Talk"}
    asr_profiles.set_override(show, "cohere", "en")
    assert show["asr"] == {"en": "cohere"}
    with pytest.raises(asr_profiles.ProfileError, match="does not transcribe Swedish"):
        asr_profiles.set_override(show, "cohere", "sv")
    with pytest.raises(asr_profiles.ProfileError, match="no ASR profile"):
        asr_profiles.set_override(show, "whisper")
    asr_profiles.set_override(show, None, "en")
    assert "asr" not in show


def test_the_asr_command_sets_a_language_and_shows_the_result(monkeypatch):
    monkeypatch.setattr(podshows, "log_change", lambda show, text: None)
    registry = {"1": {"folder": "Harbour Talk"}}
    answer = podshows.asr_command(registry, "1", "cohere for English", None)
    assert registry["1"]["asr"] == {"en": "cohere"}
    assert "English: cohere: cohere-transcribe-2.0-8bit, told en, no hint" in answer
    assert "Chosen by Harbour Talk's setting for English" in answer
    podshows.asr_command(registry, "1", "default for English", None)
    assert "asr" not in registry["1"]
    with pytest.raises(SystemExit, match="not a language I know"):
        podshows.asr_command(registry, "1", "cohere for Klingon", None)


def test_the_dry_run_lists_a_refused_language_instead_of_failing():
    show = {"folder": "Harbour Talk", "language": "sv", "asr": {"*": "cohere"}}
    lines = podshows.asr_lines(show)
    assert lines.startswith("Harbour Talk:\nSwedish: refused:")


# ---- podnote: a transcription goes on as it began; a new one takes today's setting

@pytest.fixture
def job(tmp_path, monkeypatch):
    shows, said = {}, []
    monkeypatch.setattr(podnote, "show_key", lambda metadata: ("1", "gb"))
    monkeypatch.setattr(podnote.podshows, "show_for", lambda key: shows.get(key))
    monkeypatch.setattr(podnote, "log", said.append)
    return tmp_path, shows, said


def begin(root, accepted=False):
    asr = root / "asr"
    (asr / "accepted").mkdir(parents=True, exist_ok=True)
    if accepted:
        (asr / "accepted" / "asr-x-window-0001.json").write_text("{}")
    else:
        (asr / "window-plan-v1.json").write_text("{}")


def test_a_new_transcription_takes_todays_setting_and_freezes_it_only_when_it_starts(job):
    root, shows, said = job
    shows["1"] = {"folder": "Harbour Talk", "asr": {"en": "cohere"}}
    resolved = podnote.asr_profile(root, {}, "en")
    assert resolved.profile == "cohere" and not (root / "asr" / "asr-profile-v1.json").exists()
    podnote.freeze_profile(root, resolved)
    frozen = json.loads((root / "asr" / "asr-profile-v1.json").read_text())
    assert frozen["model"] == "cohere-transcribe-2.0-8bit" and frozen["wire_language"] == "en"


def test_a_begun_transcription_goes_on_with_its_frozen_profile_when_the_setting_changes(job):
    root, shows, said = job
    podnote.freeze_profile(root, podnote.asr_profile(root, {}, "en"))
    begin(root)
    shows["1"] = {"folder": "Harbour Talk", "asr": {"en": "cohere"}}
    assert podnote.asr_profile(root, {}, "en").profile == "qwen"
    assert "goes on with qwen, as it began; the current setting, cohere" in said[-1]


def test_a_transcription_begun_before_profiles_goes_on_as_it_was_asked_then(job):
    root, shows, said = job
    begin(root, accepted=True)
    shows["1"] = {"folder": "Harbour Talk", "asr": {"*": "cohere"}}
    kept = podnote.asr_profile(root, {}, "en")
    assert kept.legacy() and kept.wire_language == "English"
    assert podnote.asr_profile(root, {}, "sv").legacy()          # even where today's setting is refused


def test_retranscribing_under_a_new_profile_is_not_mistaken_for_a_begun_transcription(job):
    root, shows, said = job
    (root / "asr").mkdir()
    (root / "asr" / "state-job-id").write_text("job-asr-20261221\n")   # what front_half writes first
    (root / "asr" / "asr-profile-v1.json").write_text(json.dumps(asr_profiles.resolve("en", None).record()))
    shows["1"] = {"folder": "Harbour Talk", "asr": {"*": "cohere"}}
    assert podnote.asr_profile(root, {}, "en").profile == "cohere"


def test_a_refused_profile_stops_a_new_transcription_before_anything_is_written(job):
    root, shows, said = job
    shows["1"] = {"folder": "Harbour Talk", "asr": {"*": "cohere"}}
    with pytest.raises(podnote.Stop, match="ASR profile: .*does not transcribe Swedish"):
        podnote.asr_profile(root, {}, "sv")
    assert not (root / "asr").exists()


def test_an_unreadable_frozen_profile_stops_with_the_way_out(job):
    root, shows, said = job
    begin(root)
    (root / "asr" / "asr-profile-v1.json").write_text("{")
    with pytest.raises(podnote.Stop, match="add --retranscribe"):
        podnote.asr_profile(root, {}, "en")


# ---- review fixes

def test_only_the_default_profile_asked_the_old_way_is_legacy():
    renamed = copy.deepcopy(SHIPPED)
    renamed["profiles"]["qwen-copy"] = dict(renamed["profiles"]["qwen"])
    assert not asr_profiles.resolve("en", {"folder": "X", "asr": {"*": "qwen-copy"}}, renamed).legacy()
    coded = copy.deepcopy(SHIPPED)
    coded["models"]["Qwen3-ASR-1.7B-8bit"]["language_wire"] = "code"
    assert not asr_profiles.resolve("en", None, coded).legacy()


@pytest.mark.parametrize("value", ["false", "true", 0, 1, None])
def test_true_or_false_settings_must_be_booleans(value):
    broken = copy.deepcopy(SHIPPED)
    broken["models"]["cohere-transcribe-2.0-8bit"]["takes_hint"] = value
    broken["profiles"]["cohere"]["word_timestamps"] = value
    problems = " | ".join(asr_profiles.check(broken))
    assert "takes_hint must be true or false" in problems
    if value is not None:
        assert "profile cohere: word_timestamps must be true or false" in problems


def test_a_show_wide_setting_that_would_refuse_the_shows_own_language_is_not_saved(monkeypatch):
    logged = []
    monkeypatch.setattr(podshows, "log_change", lambda show, text: logged.append(text))
    registry = {"1": {"folder": "Harbour Talk", "language": "sv"}}
    with pytest.raises(SystemExit, match="does not transcribe Swedish"):
        podshows.asr_command(registry, "1", "cohere", None)
    assert "asr" not in registry["1"] and logged == []
    podshows.asr_command(registry, "1", "qwen for Swedish", None)
    podshows.asr_command(registry, "1", "cohere", None)          # Swedish keeps its own setting
    assert registry["1"]["asr"] == {"sv": "qwen", "*": "cohere"}


def test_the_dry_run_shows_the_show_wide_setting_too():
    show = {"folder": "Harbour Talk", "language": "en", "asr": {"*": "cohere", "en": "qwen"}}
    assert "Other languages: cohere (the show's setting" in podshows.asr_lines(show)
    assert "Other languages: the defaults" in podshows.asr_lines({"folder": "Harbour Talk"})


def test_the_dry_run_takes_a_trailing_equals_sign(monkeypatch):
    monkeypatch.setattr(podshows, "load", lambda: {"1": {"folder": "Harbour Talk"}})
    assert podshows.show_asr("Harbour Talk =", None).startswith("Harbour Talk:\nEnglish: qwen")


def test_a_missing_or_broken_profiles_file_is_a_profile_error(tmp_path):
    with pytest.raises(asr_profiles.ProfileError, match="cannot be read"):
        asr_profiles.load(tmp_path / "absent.json")
    (tmp_path / "broken.json").write_text("{")
    with pytest.raises(asr_profiles.ProfileError, match="cannot be read"):
        asr_profiles.load(tmp_path / "broken.json")


# ---- review round 2

@pytest.mark.parametrize("change", [
    lambda b: b["defaults"].update(languages=["en"]),
    lambda b: b.update(models=[]),
    lambda b: b["profiles"].update(qwen="Qwen3-ASR-1.7B-8bit"),
    lambda b: b["models"].update({"": b["models"]["cohere-transcribe-2.0-8bit"]}),
    lambda b: b["profiles"]["cohere"].update(model=""),
    lambda b: b["profiles"]["cohere"].update(model="  "),
])
def test_a_malformed_profiles_file_is_a_profile_error_not_a_crash(tmp_path, change):
    broken = copy.deepcopy(SHIPPED)
    change(broken)
    path = tmp_path / "profiles.json"
    path.write_text(json.dumps(broken))
    with pytest.raises(asr_profiles.ProfileError):
        asr_profiles.load(path)


def test_a_begun_transcription_goes_on_when_todays_profiles_file_is_malformed(job, monkeypatch):
    root, shows, said = job
    shows["1"] = {"folder": "Harbour Talk", "asr": {"en": "cohere"}}
    podnote.freeze_profile(root, podnote.asr_profile(root, {}, "en"))
    begin(root)
    def broken(path=None):
        raise asr_profiles.ProfileError("defaults: languages must be an object")
    monkeypatch.setattr(asr_profiles, "load", broken)
    assert podnote.asr_profile(root, {}, "en").profile == "cohere"
    assert "refused (defaults: languages must be an object)" in said[-1]
    with pytest.raises(podnote.Stop, match="ASR profile: defaults"):
        podnote.asr_profile(root / "new", {}, "en")


def test_a_begun_transcription_in_another_language_must_be_retranscribed(job):
    root, shows, said = job
    podnote.freeze_profile(root, podnote.asr_profile(root, {}, "en"))
    begin(root)
    with pytest.raises(podnote.Stop, match="began in English, not Swedish: add --retranscribe"):
        podnote.asr_profile(root, {}, "sv")


@pytest.mark.parametrize("record", [[], None, {"schema_version": 1, "model": "cohere-transcribe-2.0-8bit",
                                                "word_timestamps": False}])
def test_a_damaged_frozen_record_stops_with_the_way_out(job, record):
    root, shows, said = job
    begin(root)
    (root / "asr" / "asr-profile-v1.json").write_text(json.dumps(record))
    with pytest.raises(podnote.Stop, match="cannot be read .*add --retranscribe"):
        podnote.asr_profile(root, {}, "en")


def test_a_refused_setting_is_caught_before_a_retranscription_sets_anything_aside(job):
    root, shows, said = job
    shows["1"] = {"folder": "Harbour Talk", "asr": {"*": "cohere"}}
    podnote.refused_setting({}, "en")
    with pytest.raises(podnote.Stop, match="does not transcribe Swedish"):
        podnote.refused_setting({}, "sv")


# ---- the request: the form carries what the profile decided, nothing more

@pytest.mark.parametrize("extra, expected", [
    (["--language", "en", "--word-timestamps"], {"language": "en", "word_timestamps": "true"}),
    (["--language", "English", "--prompt", "Rowan Mae Ellis"], {"language": "English", "prompt": "Rowan Mae Ellis"}),
])
def test_the_request_form(tmp_path, monkeypatch, extra, expected):
    import omlx_request

    sent = {}

    class Answer:
        status_code = 200

        @staticmethod
        def json():
            return {"text": "ok", "segments": []}

    def post(url, headers, files, data, timeout):
        sent.update(data)
        return Answer()

    audio = tmp_path / "window.wav"
    audio.write_bytes(b"RIFF")
    monkeypatch.setattr(omlx_request.omlx_client, "managed", lambda config: True)
    monkeypatch.setattr(omlx_request.omlx_client, "config", lambda base, model: {
        "base_url": "http://127.0.0.1:8000", "model": model, "api_key": "k"})
    monkeypatch.setattr(omlx_request.requests, "post", post)
    monkeypatch.setattr(sys, "argv", ["omlx_request.py", "--audio", str(audio), "--output", str(tmp_path / "out.json"),
                                      "--error-output", str(tmp_path / "err.json"), "--model", "m", *extra])
    assert omlx_request.main() == 0
    assert sent == {"model": "m", "response_format": "verbose_json", **expected}
