"""Failed web searches are recorded and shown (6.5.2)."""
import io
import json
import urllib.error
from unittest import mock

import podnote
import podstatus
import podverify


def test_failures_are_recorded_and_shown(tmp_path, monkeypatch):
    monkeypatch.setattr(podnote, "STATE", tmp_path)
    monkeypatch.setenv("PODNOTE_BRAVE_API_KEY", "k")
    monkeypatch.setattr(podverify.time, "sleep", lambda s: None)
    assert podstatus.web_part() == ("Web search: no failures in the last 24 h.", [])
    capped = urllib.error.HTTPError("u", 402, "Payment Required", {}, io.BytesIO(b""))
    with mock.patch.object(podverify.urllib.request, "urlopen", side_effect=capped):
        assert podverify.web("q") == []
    with mock.patch.object(podverify.urllib.request, "urlopen", side_effect=urllib.error.URLError("down")):
        assert podverify.web("q") == []
    assert [kind for _, kind in podverify.web_failures()] == ["402", "network"]
    summary, problems = podstatus.web_part()
    assert summary == "Web search: 2 failed in the last 24 h."
    assert "Brave Search unreachable" in problems[0] and "2 times" in problems[0]


def test_old_failures_and_success_are_not_counted(tmp_path, monkeypatch):
    monkeypatch.setattr(podnote, "STATE", tmp_path)
    monkeypatch.setenv("PODNOTE_BRAVE_API_KEY", "k")
    (tmp_path / podverify.WEB_LOG).write_text("2020-01-01T00:00:00Z\t402\n")
    body = io.BytesIO(json.dumps({"web": {"results": [{"title": "T", "url": "https://x", "description": "d"}]}}).encode())
    response = mock.MagicMock(); response.__enter__.return_value = body
    with mock.patch.object(podverify.urllib.request, "urlopen", return_value=response):
        assert podverify.web("q")[0]["url"] == "https://x"
    assert podverify.web_failures() == []


def test_no_key_is_reported_as_off(monkeypatch):
    monkeypatch.delenv("PODNOTE_BRAVE_API_KEY", raising=False)
    assert podstatus.web_part()[0].startswith("Web search: off")
