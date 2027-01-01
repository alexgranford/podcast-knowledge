"""check_setup names what is missing, and never a key."""
import sys
from unittest import mock

import requests

import asr_profiles
import check_setup
import omlx_text

SPEECH = asr_profiles.load()["profiles"][asr_profiles.load()["defaults"]["global"]]["model"]


def ask(monkeypatch, tmp_path, models=(), status=200, error=None, kind="audio_stt"):
    for name in ("ROOT", "STATE", "CACHE"):
        monkeypatch.setenv(f"PODNOTE_{name}", str(tmp_path / name))
    monkeypatch.setenv("OMLX_BASE_URL", "http://127.0.0.1:8000")
    monkeypatch.setenv("OMLX_SCRIPT_API_KEY", "invented-key")
    answer = mock.Mock(status_code=status, raise_for_status=mock.Mock(side_effect=requests.HTTPError(response=mock.Mock(status_code=status))
                                                                       if status >= 400 else None), json=lambda: {"models": [{"id": name, "model_type": kind} for name in models]})
    with mock.patch.object(requests, "get", side_effect=error, return_value=answer), \
            mock.patch("podcast_transcription.runtime_problem", return_value=""):
        return check_setup.checks()


def test_ready_when_both_models_are_there(monkeypatch, tmp_path):
    found = ask(monkeypatch, tmp_path, [SPEECH, omlx_text.TEXT_MODEL])
    assert [words for state, words in found if state == "MISSING" and words not in ("ffmpeg", "ffprobe") and "YouTube" not in words] == []
    assert not (tmp_path / "STATE").exists()                                     # it only looks
    assert "invented-key" not in str(found)


def test_what_is_missing_is_named(monkeypatch, tmp_path):
    missing = lambda **kw: " ".join(words for state, words in ask(monkeypatch, tmp_path, **kw) if state == "MISSING")  # noqa: E731
    assert f"speech model: {SPEECH} is not on the server" in missing(models=[omlx_text.TEXT_MODEL])
    assert "as a speech model" in missing(models=[SPEECH, omlx_text.TEXT_MODEL], kind="text")
    assert "refused the request" in missing(status=401)
    assert "no usable answer from" in missing(error=requests.ConnectionError("invented-key"))
    (tmp_path / "file").write_text("")
    monkeypatch.setattr(check_setup, "writable", lambda path: False)
    assert "notes folder" in missing(models=[SPEECH])


def test_a_hosted_text_model_needs_no_local_one(monkeypatch, tmp_path):
    monkeypatch.setenv("PODNOTE_BASE_URL", "https://example.org/v1")
    assert not any("text model" in words for state, words in ask(monkeypatch, tmp_path, [SPEECH]) if state == "MISSING")
    monkeypatch.setenv("PODNOTE_BASE_URL", "example")
    assert any("not a web address" in words for state, words in ask(monkeypatch, tmp_path, [SPEECH]) if state == "MISSING")


def test_a_standard_server_is_enough_and_its_models_are_said_to_be_untried(monkeypatch, tmp_path):
    import omlx_client
    monkeypatch.setattr(omlx_client, "_managed", {"http://127.0.0.1:8000": False})
    found = ask(monkeypatch, tmp_path, ["org/" + SPEECH])
    assert ("NOT TRIED", "speech model: mlx-community/" + SPEECH) in found       # not listed under "data": its repository
    assert not any(state == "MISSING" and "model" in words for state, words in found)


def test_the_trial_never_repeats_what_a_server_said_and_an_optional_gap_does_not_stop_it(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(check_setup, "checks", lambda: [("OK", "packages"), ("MISSING", "YouTube: yt-dlp was not found at x. Check PODNOTE_YTDLP")])
    monkeypatch.setattr(sys, "argv", ["check_setup.py", "--try"])
    monkeypatch.setenv("PODNOTE_SERVER_URL", "http://127.0.0.1:1")
    import omlx_client
    monkeypatch.setattr(omlx_client, "managed", mock.Mock(side_effect=requests.HTTPError("bad key invented-key", response=mock.Mock(status_code=401))))
    assert check_setup.main() == 1
    said = capsys.readouterr().out
    assert "the speech model did not answer: HTTP 401" in said and "invented-key" not in said
    monkeypatch.setattr(sys, "argv", ["check_setup.py"])
    assert check_setup.main() == 0
