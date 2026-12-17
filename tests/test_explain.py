"""The explanations from a folder of reference notes: what is taught, what is refused, and who may read the folder."""
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import explain
import poddigest
import podnote
import podshows

SECRET = "The tide gauge reads the sea level every 6 minutes"
ANSWER = ("QUESTION: Why does a gauge need a long record?\n" + "The sea goes up and down all day, so one reading says little. " * 4
          + "\n\nTERMS\n- **Tide gauges** — instruments that read the sea level.\n- **Moon phase** — not in the library.")
CHOICE = "CONCEPT: tide gauges | one reading is mostly tide | 1"
FINE = "\n".join(f"{n} | reads the sea level | RIGHT" for n in range(1, 10))
WRONG = FINE.replace("2 | reads the sea level | RIGHT", "2 | reads it every few minutes | **WRONG**")
BEG = "It works so.\nWRONG | 1 | the sea only goes up"
THEME = ("Old tide gauges mislead\n\nAda says tide gauges and the moon phase matter. A harbour master in a northern village "
         "painted new marks after a storm.")
RETOLD = ANSWER.replace("\n\nTERMS", "A harbour master in a northern village painted marks after a storm.\n\nTERMS")


@pytest.fixture
def folder():
    path = podshows.ROOT / "Reference"
    (path / "01").mkdir(parents=True)
    (path / "README.md").write_text("# Contents\n\nA list.")
    (path / "01" / "01 - Gauges.md").write_text("---\ntags: [x]\n---\n# Tide gauges\n\n" + SECRET + ".\n\n```mermaid\nflowchart\n```\n\n"
                                                "## Related topics\n\n- [Other](other.md)\n")
    (path / "Glossary.md").write_text("# Glossary\n\n## T\n\n### Tide gauge\n\nAn instrument.\n\n### TG\n\nSee **Tide gauge**.\n")
    return path


def test_the_library_is_read_without_diagrams_links_or_contents_pages(folder):
    article, = explain.library(folder)
    assert article["title"] == "Tide gauges" and article["gist"].startswith("The tide gauge")
    assert "flowchart" not in article["text"] and "Related" not in article["text"]
    assert explain.glossary(folder) == {"Tide gauge": "An instrument.", "TG": "An instrument."}


def test_an_idea_is_taught_once_from_its_article_with_terms_the_library_knows(folder):
    ask = mock.Mock(side_effect=[CHOICE, ANSWER, "FITS - yes", FINE, "ALL RIGHT", CHOICE])
    first, second = explain.explain(ask, [THEME, THEME], folder)
    assert first["question"] == "Why does a gauge need a long record?" and first["articles"][0]["title"] == "Tide gauges"
    assert first["terms"] == ["**Tide gauges** — instruments that read the sea level."] and "TERMS" not in first["text"]
    assert second is None and ask.call_count == 6                                  # the same idea is not taught twice


@pytest.mark.parametrize("answers", [
    ["NONE"], ["CONCEPT: tides | why | 9"], [CHOICE, "NONE"],
    [CHOICE, ANSWER, "DOES NOT FIT - a detail."], [CHOICE, RETOLD, RETOLD],
    [CHOICE, ANSWER, "FITS", WRONG, ANSWER, "FITS", WRONG], [CHOICE, ANSWER, "FITS", "1 | nothing | RIGHT", ANSWER, "FITS", "No idea."],
    [CHOICE, ANSWER, "FITS", FINE, BEG, ANSWER, "FITS", FINE, BEG],
    [CHOICE, ANSWER.replace("little", "47% of it"), ANSWER.replace("little", "47% of it")],
    [CHOICE, ANSWER.replace("little", "little, as in 2024"), "QUESTION: Why?\nToo short."],
    [RuntimeError("down")]])
def test_what_does_not_hold_up_is_left_out(folder, answers):
    ask = mock.Mock(side_effect=answers)
    assert explain.explain(ask, [THEME], folder) == [None] and ask.call_count == len(answers)


def test_an_explanation_that_retells_the_episode_is_written_again(folder):
    ask = mock.Mock(side_effect=[CHOICE, RETOLD, ANSWER, "FITS", FINE, "WRONG | none | ALL RIGHT"])
    assert "harbour" not in explain.explain(ask, [THEME], folder)[0]["text"] and "harbour, marks" in ask.call_args_list[2].args[0]


def test_a_sentence_the_articles_contradict_is_corrected_and_checked_again(folder):
    ask = mock.Mock(side_effect=[CHOICE, ANSWER, "FITS", WRONG, ANSWER, "FITS", FINE, "WRONG | none | ALL RIGHT"])
    assert explain.explain(ask, [THEME], folder)[0] and "reads it every few minutes" in ask.call_args_list[4].args[0]


def test_one_claim_the_articles_are_silent_on_is_let_through_and_two_are_not():
    said = ["One.", "Two.", "Three."]
    assert explain.faults("1 | a | RIGHT\n2 | nothing | UNSUPPORTED\n3 | nothing | EVERYDAY", said) == []
    assert len(explain.faults("1 | a | RIGHT\n2 | nothing | UNSUPPORTED", said)) == 2
    assert len(explain.faults("1 | a | RIGHT\n2. | b | WRONG\n3 | c | RIGHT", said)) == 1


def test_a_figure_from_nowhere_is_written_again(folder):
    ask = mock.Mock(side_effect=[CHOICE, ANSWER.replace("little", "47% of it"), ANSWER, "FITS", FINE, "WRONG | none | ALL RIGHT"])
    assert explain.explain(ask, [THEME], folder)[0] and "47" in ask.call_args_list[2].args[0]


@pytest.mark.parametrize("address, inside", [("192.168.1.9", True), ("127.0.0.1", True), ("100.80.0.2", True), ("93.184.216.34", False)])
def test_only_a_server_on_the_local_network_is_private(address, inside):
    with mock.patch.object(explain.socket, "getaddrinfo", return_value=[(0, 0, 0, "", (address, 0))]):
        assert explain.private("https://models.example/v1") is inside
    with mock.patch.object(explain.socket, "getaddrinfo", side_effect=OSError):
        assert explain.private("https://models.example/v1") is False


def test_a_hosted_text_model_is_never_given_the_library(folder, monkeypatch):
    monkeypatch.setenv("PODNOTE_BASE_URL", "https://models.example/v1")
    monkeypatch.setattr(explain, "private", lambda url: False)
    with mock.patch.object(podnote, "ask") as ask:
        boxes, why = poddigest.background("### T\nPoint. [E1]", 1, {"knowledge": "Reference"})
    assert boxes == [None] and why and not ask.called


def test_hermes_main_model_sees_neither_the_library_nor_what_is_made_from_it(folder, monkeypatch):
    """The whole digest with Hermes' main model writing it: every prompt it gets is searched."""
    note = podshows.ROOT / "Podcasts" / "A Show" / "2026-12-09 - One.md"
    item = {"episode": "podcast-1", "path": note, "show": "A Show", "title": "One", "published": "2026-12-08", "made": "", "url": "",
            "verified": True, "text": "Ada on tide gauges.", "transcript": "spoken"}
    main = mock.Mock(side_effect=["### Old gauges\nBrief. [E1]", "SUMMARY: Line.\nTEXT:\nTide gauges matter."], model="main-model")
    here = mock.Mock(side_effect=[(CHOICE, "stop"), (ANSWER, "stop"), ("FITS", "stop"), (FINE, "stop"), ("ALL RIGHT", "stop")])
    monkeypatch.setenv("PODNOTE_DIGEST_MODEL", "hermes")
    monkeypatch.setenv("PODNOTE_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setattr(poddigest, "hermes_ask", lambda: main)
    monkeypatch.setattr(podnote, "ask", here)
    text, model = poddigest.write([item])
    boxes, why = poddigest.background(text, 1, {"knowledge": "Reference"})
    made = poddigest.digest_note(text, model, [item], boxes, why, {"name": "Sea", **podshows.SCHEDULE}, poddigest.datetime.now(poddigest.timezone.utc))
    assert "> **Why does a gauge need a long record?**" in made and "[[Reference/01/01 - Gauges|Tide gauges]]" in made
    assert main.call_count == 2 and here.call_count == 5 and SECRET in here.call_args_list[1].args[2]
    sent = " ".join(str(call) for call in main.call_args_list)
    assert "tide gauge reads" not in sent and "one reading" not in sent and "Reference" not in sent
