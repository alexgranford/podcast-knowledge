"""The servers the skill works with, each answering as its own code does (read in January 2027): what differs between
them is the model's name, the largest upload, the times, the hint and how thinking is switched off."""
import json
import re
import sys
import threading
import wave
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import model_arbiter
import omlx_client
import omlx_request
import podnote

QWEN, REPOSITORY = "Qwen3-ASR-1.7B-8bit", "mlx-community/Qwen3-ASR-1.7B-8bit"


class Server:
    """A server of one kind, on this machine; `seen` is every request it got."""

    def __init__(self, kind):
        self.kind, self.seen, self.loaded = kind, [], []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self.reply(*outer.get(self.path, self.headers))

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                self.reply(*outer.post(self.path, self.headers, body))

        self.http = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def get(self, path, headers):
        if path == "/v1/models/status":
            if self.kind == "omlx":
                return 200, {"models": [{"id": name, "model_type": "audio_stt", "loaded": name in self.loaded} for name in (QWEN, "text")]}
            return (200, {"object": "list", "data": []}) if self.kind == "mlx-lm" else (404, {"detail": "Not Found"})
        names = {"mlx-audio": [], "mlx-serve": [QWEN], "rapid-mlx": ["some/other-model"]}.get(self.kind, [QWEN])
        return 200, {"object": "list", "data": [{"id": name} for name in names]}

    def post(self, path, headers, body):
        if path.endswith(("/load", "/unload")):
            name = path.split("/")[3]
            self.loaded = [*self.loaded, name] if path.endswith("/load") else [n for n in self.loaded if n != name]
            return 200, {}
        if path == "/v1/chat/completions":
            self.seen.append(json.loads(body))
            return 200, {"choices": [{"message": {"content": "Written."}, "finish_reason": "stop"}]}
        fields = {name.decode(): value.decode() for name, value in
                  re.findall(rb'name="([a-z_]+)"\r\n\r\n(.*?)\r\n--', body, re.S)}
        fields["file"] = re.search(rb'filename="([^"]+)"', body)[1].decode()
        fields["key"] = headers.get("Authorization", "")
        self.seen.append(fields)
        if self.kind == "rapid-mlx" and fields["file"].endswith(".wav"):
            return 413, {"error": "Audio upload too large"}
        if self.kind == "rapid-mlx" and "/" not in fields["model"]:
            return 404, {"error": "unknown model"}
        answer = {"text": "Hello there."}
        if self.kind == "mlx-serve":
            answer |= {"duration": 2.0, "segments": [{"id": 0, "start": 0.0, "end": 2.0, "text": "Hello there."}]}
        if self.kind == "rapid-mlx":
            answer |= {"model": fields["model"], "segments": [{"start": None, "end": None, "text": "Hello there."}]}
        if self.kind == "omlx":
            answer |= {"segments": [{"start": 0.0, "end": 2.0, "text": "Hello there."}]}
        return 200, answer


@pytest.fixture
def serve(monkeypatch):
    made = []

    def start(kind, key=""):
        server = Server(kind)
        made.append(server)
        monkeypatch.setenv("PODNOTE_SERVER_URL", server.url + "/v1")        # as many write it
        monkeypatch.setenv("PODNOTE_SERVER_KEY", key)
        return server
    yield start
    for server in made:
        server.http.shutdown()


def transcribe(tmp_path, monkeypatch):
    audio, out = tmp_path / "window.wav", tmp_path / "out.json"
    with wave.open(str(audio), "wb") as sound:
        sound.setnchannels(1), sound.setsampwidth(2), sound.setframerate(16000)
        sound.writeframes(b"\0\0" * 32000)
    monkeypatch.setattr(omlx_request, "smaller", lambda path: path.with_suffix(".flac") if path.with_suffix(".flac").write_bytes(b"flac") else None)
    monkeypatch.setattr(sys, "argv", ["x", "--audio", str(audio), "--output", str(out), "--error-output", str(tmp_path / "err.json"),
                                      "--model", QWEN, "--prompt", "Ruth Calder", "--language", "English"])
    assert omlx_request.main() == 0
    return json.loads(out.read_text())


@pytest.mark.parametrize("kind, name", [("omlx", QWEN), ("mlx-serve", QWEN), ("mlx-audio", REPOSITORY), ("rapid-mlx", REPOSITORY)])
def test_speech_on_each_server(kind, name, serve, tmp_path, monkeypatch):
    server = serve(kind)
    with model_arbiter.asr_model_session("job", "test", QWEN, state_root=tmp_path / "state"):
        answer = transcribe(tmp_path, monkeypatch)
    asked = server.seen[-1]
    assert asked["model"] == name and asked["prompt"] == "Ruth Calder" and asked["response_format"] == "verbose_json"
    assert asked["key"] == ""                                                    # no key set: none sent
    assert answer["segments"] == [{**answer["segments"][0], "start": 0.0, "end": 2.0, "text": "Hello there."}]
    assert answer.get("model") in (None, QWEN)                                   # never the server's name for it
    assert (len(server.seen), asked["file"].rsplit(".")[-1]) == ((2, "flac") if kind == "rapid-mlx" else (1, "wav"))
    assert server.loaded == ([QWEN] if kind == "omlx" else [])


@pytest.mark.parametrize("kind", ["omlx", "ollama", "mlx-lm", "rapid-mlx", "mlx-serve"])
def test_text_on_each_server(kind, serve, tmp_path):
    server = serve(kind, key="invented")
    with model_arbiter.local_model_session("job", "test", state_root=tmp_path / "state", model="text") as config:
        assert podnote.ask(config["base_url"], omlx_client.headers(config), "Write.", 10) == ("Written.", "stop")
    asked = server.seen[-1]
    assert asked["chat_template_kwargs"] == {"enable_thinking": False}
    assert asked.get("reasoning_effort") == (None if kind == "omlx" else "none")
    assert server.loaded == []


def test_a_separate_text_service_is_used_for_every_text_step(serve, tmp_path, monkeypatch):
    speech, text = serve("omlx"), Server("ollama")
    speech.loaded = [QWEN]
    monkeypatch.setenv("PODNOTE_BASE_URL", text.url + "/v1")
    monkeypatch.setenv("PODNOTE_API_KEY", "its-own")
    import poddigest
    import podverify
    with podverify.Model() as model:
        assert model.config["base_url"] == text.url and omlx_client.headers(model.config) == {"Authorization": "Bearer its-own"}
    with poddigest.local_model(private=True) as ask:
        assert ask("Write.", 10) == "Written."
    assert speech.loaded == [QWEN] and speech.seen == []                         # left as it was
    text.http.shutdown()


def test_a_hosted_service_is_asked_nothing_extra(monkeypatch):
    monkeypatch.setattr(omlx_client, "local", lambda url: False)
    monkeypatch.setattr(omlx_client, "managed", lambda config: pytest.fail("a hosted service was probed"))
    assert omlx_client.no_thinking("https://models.example", {}) == {}


def test_a_server_that_wants_a_key_says_so(serve, monkeypatch):
    server = serve("ollama")
    monkeypatch.setattr(server, "get", lambda path, headers: (401, {"error": "no"}))
    with pytest.raises(Exception, match="401"):
        omlx_client.managed(omlx_client.config())


def test_a_key_goes_only_to_the_address_it_was_set_with(monkeypatch):
    import settings
    monkeypatch.setenv("PODNOTE_SERVER_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("OMLX_BASE_URL", "http://127.0.0.1:2")
    monkeypatch.setenv("OMLX_SCRIPT_API_KEY", "old-dummy")
    assert omlx_client.config() | {"model": ""} == {"base_url": "http://127.0.0.1:1", "model": "", "api_key": ""}
    monkeypatch.delenv("PODNOTE_SERVER_URL")
    monkeypatch.setitem(settings.FILE, "PODNOTE_SERVER_URL", "http://127.0.0.1:3")       # .env does not beat the environment
    assert omlx_client.config() | {"model": ""} == {"base_url": "http://127.0.0.1:2", "model": "", "api_key": "old-dummy"}


def test_plain_http_to_a_public_address_is_refused_for_text_too(monkeypatch):
    monkeypatch.setattr(omlx_client.socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", ("93.184.216.34", 80))])
    monkeypatch.setenv("PODNOTE_BASE_URL", "http://models.example/v1")
    with pytest.raises(omlx_client.OMLXError, match="Plain HTTP"):
        omlx_client.text_server()
