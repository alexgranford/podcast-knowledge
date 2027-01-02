"""The weekly themes digest: when it is due, which notes it covers, what it says, and the queue's turn at it;
and the quiet rule beside it."""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import explain
import poddigest
import podnote
import podqueue
import podshows
import store
import users

JO = {"name": "Jo", "role": "admin", "identities": ["telegram:111"], "deliver": "telegram:111"}
ROBIN = {"name": "Robin", "role": "member", "identities": ["whatsapp:440000000002"], "deliver": "whatsapp:440000000002"}
SLOT = "2026-12-14T07:00:00Z"                          # a Monday, 07:00 in London
LATER = datetime(2026, 12, 14, 7, 5, tzinfo=timezone.utc)
SINCE = "2026-12-01T00:00:00Z"
NEWS = {"name": "News", **podshows.SCHEDULE}


def moment(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def show(folder, followers=("jo",), themes=("jo",), quiet=()):
    return {"title": folder, "folder": folder, "hosts": [], "followers": list(followers), "quiet": list(quiet),
            "themes": {person: SINCE for person in themes}, **({"group": "news"} if themes else {})}


@pytest.fixture
def library(tmp_path, monkeypatch):
    monkeypatch.setattr(poddigest, "CACHE", tmp_path / "cache")
    users.STATE.mkdir(parents=True)
    users.path().write_text(json.dumps({"jo": JO, "robin": ROBIN}))
    save({"101": show("Quiet Hours"), "102": show("The Daily Courier")})
    group("News")
    clock = [LATER]
    monkeypatch.setattr(podqueue, "now", lambda: clock[0])
    return clock


def save(registry):
    podshows.STATE.mkdir(parents=True, exist_ok=True)
    podshows.registry_path().write_text(json.dumps(registry))


def note(number, folder="Quiet Hours", created="2026-12-09T10:00:00", verified=True, body=""):
    path = podshows.shows_root() / folder / f"2026-12-09 - Episode {number}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'---\norigin: agent\ncreated: "{created}"\nupdated: "{created}"\nshow: "{folder}"\nepisode: "Episode {number}"\n'
                    f'published: "2026-12-08T06:00:00"\nsource_url: https://podcasts.apple.com/gb/podcast/id101?i={number}\n'
                    f"apple_episode_id: '{number}'\n---\n# Episode {number}\n\n> [!abstract] Summary\n> **Participants:** **Ada** (host)\n"
                    f">\n> Summary {number}.\n\n## Key themes\n\n### Prices\n- **Lead** — Ada says prices rose 4%.\n{body}", encoding="utf-8")
    root = poddigest.CACHE / "jobs" / f"podcast-{number}"
    root.mkdir(parents=True, exist_ok=True)
    (root / "note-record.json").write_text(json.dumps({"written": created}))
    if verified:
        (root / "verify-record.json").write_text(json.dumps({"verified_at": created}))
    return path


def answer(*ids):
    return "\n\n".join(f"### Theme {n}\n> Line {n}.\nAda argues a point. [E{n}]" for n in ids)


def turn(text=None, failure=None):
    """One queue tick, with the model's answer (or its failure) given; the subprocess runs in-process."""
    def run(command, timeout):
        _, _, _, person, group, slot, file = command
        try:
            Path(file).write_text(json.dumps(poddigest.compose(person, group, slot)))
        except poddigest.DigestError as error:
            return 1, f"STOPPED: {error}\n"
        return 0, ""
    model = mock.Mock(return_value=(text, podnote.MODEL), side_effect=failure)
    with mock.patch.object(podqueue, "run_owned", run), mock.patch.object(poddigest, "write", model), \
            mock.patch.object(podqueue, "deliver"):
        said = podqueue.run()
    return said, model


def digest_notes():
    return sorted((podshows.shows_root() / "_Digests").glob("*.md"))


def outbox():
    with store.transaction() as db:
        return [(row["person"], row["text"]) for row in db.execute("SELECT * FROM outbox ORDER BY id")]


# ---- when

@pytest.mark.parametrize("at, slot", [
    ("2026-12-14T07:00:00Z", "2026-12-14T07:00:00Z"), ("2026-12-14T06:59:59Z", "2026-12-07T07:00:00Z"),
    ("2026-12-20T23:00:00Z", "2026-12-14T07:00:00Z"),
    ("2026-10-26T06:30:00Z", "2026-10-19T06:00:00Z"), ("2026-10-26T07:00:00Z", "2026-10-26T07:00:00Z"),   # clocks back 25 Oct
    ("2027-03-29T05:59:00Z", "2027-03-22T07:00:00Z"), ("2027-03-29T06:00:00Z", "2027-03-29T06:00:00Z")])  # clocks on 28 Mar
def test_the_slot_is_monday_seven_in_london_whatever_the_clocks_do(at, slot):
    assert poddigest.stamp(poddigest.latest_slot(moment(at), podshows.group_settings("news"))) == slot


def test_due_only_for_someone_with_followed_shows_and_once(library):
    assert poddigest.due(LATER) == ("jo", "news", SLOT)
    poddigest.finish("jo", "news", SLOT, {"episodes": [], "messages": []}, LATER)
    assert poddigest.due(LATER) == ("", "", "")
    save({"101": show("Quiet Hours", followers=())})                             # unfollowed: no digest from it
    assert poddigest.due(moment("2026-12-21T08:00:00Z")) == ("", "", "")


def test_a_digest_switched_on_after_the_slot_waits_for_the_next(library):
    save({"101": {**show("Quiet Hours"), "themes": {"jo": "2026-12-14T09:00:00Z"}}})
    assert poddigest.due(moment("2026-12-15T08:00:00Z")) == ("", "", "")
    assert poddigest.due(moment("2026-12-21T08:00:00Z"))[0] == "jo"


# ---- what

def test_notes_from_the_start_to_the_cut_off_that_no_digest_covered(library):
    note(1, created="2026-11-30T10:00:00")                                        # before it was switched on
    note(2)
    note(3, created="2026-12-14T06:59:59")
    note(4, created="2026-12-14T07:00:00")                                        # at the cut-off: next week's
    said, _ = turn(answer(1, 2))
    assert said == ""
    with store.transaction() as db:
        assert {row["episode"] for row in db.execute("SELECT episode FROM digested")} == {"podcast-2", "podcast-3"}
    library[0] = moment("2026-12-21T07:05:00Z")
    note(2, created="2026-12-09T10:00:00", body="made again")                     # covered: not a second time
    _, model = turn(answer(1))
    assert [item["episode"] for item in model.call_args.args[0]] == ["podcast-4"]


def test_a_missed_monday_is_caught_up_in_one_digest(library):
    note(1), note(2, created="2026-12-16T10:00:00")
    library[0] = moment("2026-12-23T12:00:00Z")
    _, model = turn(answer(1, 2))
    assert len(model.call_args.args[0]) == 2 and len(outbox()) == 1
    assert turn(answer(1))[1].called is False


def test_one_episode_is_enough_and_none_sends_nothing(library):
    _, model = turn(answer(1))
    assert not model.called and outbox() == [] and poddigest.due(LATER) == ("", "", "")
    note(1, created="2026-12-15T10:00:00")
    library[0] = moment("2026-12-21T07:05:00Z")
    turn(answer(1))
    assert len(outbox()) == 1


def test_a_note_never_checked_goes_in_marked_unverified(library):
    note(1), note(2, "The Daily Courier", verified=False)
    turn(answer(1, 2))
    text = digest_notes()[0].read_text()
    assert text.count("unverified") == 2 and "|The Daily Courier]] (unverified)" in text
    assert "|Episode 1]] · Quiet Hours, 8 Dec · [listen](https://podcasts.apple.com/gb/podcast/id101?i=1)\n" in text
    assert "**Theme 1**\nLine 1.\n" in outbox()[0][1] and "**Theme 2**\nLine 2. (unverified)" in outbox()[0][1]


def test_a_note_made_again_is_unverified_until_checked_again(library):
    path = note(1)
    assert poddigest.is_verified(path.read_text())
    (poddigest.CACHE / "jobs/podcast-1/note-record.json").write_text(json.dumps({"written": "2026-12-10T10:00:00"}))
    assert not poddigest.is_verified(path.read_text())


def test_a_flood_is_held_over_not_dropped(library):
    for number in range(1, poddigest.MOST + 3):
        note(number)
    turn(answer(*range(1, poddigest.MOST + 1)))
    assert "2 more episodes are held for the next digest." in digest_notes()[0].read_text()
    library[0] = moment("2026-12-21T07:05:00Z")
    assert len(turn(answer(1, 2))[1].call_args.args[0]) == 2


def test_the_model_reads_the_summary_themes_and_disputed_claims_only(library):
    path = note(1, body="\n## Claims checked\n\n| Claim | Who | Verdict | Sources |\n| --- | --- | --- | --- |\n"
                        "| Rates fell | Ada | ⚠️ Disputed — they rose | [^1] |\n| It rained | Ada | ✅ Supported by sources | [^2] |\n\n"
                        "## References\n\n### Books\nA Book\n")
    read = poddigest.evidence(path.read_text())
    assert "Summary 1." in read and "prices rose 4%" in read and "Rates fell — Ada — ⚠️ Disputed — they rose" in read
    assert "It rained" not in read and "A Book" not in read and "origin" not in read


# ---- what it says

def episodes(*shows):
    return [{"episode": f"podcast-{n}", "show": name, "title": f"Episode {n}", "published": "2026-12-08", "made": "",
             "url": f"https://example.com/{n}", "verified": True, "text": "", "transcript": ""} for n, name in enumerate(shows, 1)]


def test_links_come_from_the_code_and_shared_themes_are_counted():
    text, = poddigest.render("Opening.\n\n### **Both** shows\nFirst point [E1]. Second point. [E1, E2]\n\n### One show\nOnly here (E2).",
                             episodes("A Show", "B Show"), NEWS, moment(SLOT))
    assert text.startswith("📚 **News podcasts: week to 14 December 2026**\n\nOpening.")
    assert "**Both shows**\n_Across 2 shows_\nFirst point ([A Show](https://example.com/1)). " \
           "Second point ([A Show](https://example.com/1); [B Show](https://example.com/2))." in text
    assert "**One show**\nOnly here ([B Show](https://example.com/2))." in text and "E1" not in text


def test_the_same_source_is_linked_once_per_theme():
    text, = poddigest.render("### T\nOne. [E1]\n\nTwo. [E1]\n\nThree. [E2]\n\nFour. [E1]", episodes("A Show", "B Show"), NEWS, moment(SLOT))
    assert "One.\n\nTwo ([A Show](https://example.com/1)).\n\nThree ([B Show](https://example.com/2)).\n\nFour ([A Show]" in text


def drafted(plan, *texts, transcripts=("spoken one", "spoken two"), shows=("A Show", "B Show")):
    """(the digest's text, the prompts) when the model answers with this plan, these sections and their headlines."""
    given = [{**item, "text": f"note {n}", "transcript": words} for n, (item, words) in enumerate(zip(episodes(*shows), transcripts), 1)]
    ask = mock.Mock(side_effect=[plan, *texts])
    return poddigest.draft(ask, given), [call.args[0] for call in ask.call_args_list]


def test_themes_are_planned_from_the_notes_and_written_from_their_own_transcripts():
    text, (plan, first, second) = drafted("### One\nBrief one. [E1]\n\n### Two\nBrief two. [E1, E2]",
                                          "### One\nSUMMARY: Line one [E1]. A fact. Up 7%.\nTEXT:\nFirst section.",
                                          "**SUMMARY:** Line two.\n\n**TEXT:**\n\nBoth say so. [E2, E1]")
    assert "note 1" in plan and "note 2" in plan and "spoken" not in plan
    assert "starts with the name of whoever holds it" in plan                 # an accusation is never a bare heading
    assert "spoken one" in first and "spoken two" not in first and "Brief one." in first and "- Two" in first
    assert "spoken one" in second and "spoken two" in second and "[E1, E2]" in second
    assert text == "### One\n> Line one. A fact.\nFirst section. [E1]\n\n### Two\n> Line two.\nBoth say so. [E2, E1]"
    assert all(prompt.index("END OF THE") < prompt.index("British English") for prompt in (plan, first, second))


@pytest.mark.parametrize("answer, box, text", [
    ("SUMMARY: One.\nTwo.\nTEXT:\nThree.\n\n- **Four** — five.", "> One. Two.\n", "Three.\n\n- **Four** — five."),
    ("SUMMARY: Up 9%. Dr. Ada says up 4%. Fine.\nTEXT:\nThree.", "> Dr. Ada says up 4%. Fine.\n", "Three."),
    ("SUMMARY: - One.\n- Two.\nTEXT:\nThree.", "> One. Two.\n", "Three."),
    ("Only text.", "", "Only text."),
    ("SUMMARY: One.", "", "One."),
    ("SUMMARY: One.\nTEXT:\n", "> One.\n", "")])
def test_a_section_is_read_as_its_box_and_its_text(answer, box, text):
    assert poddigest.parts(answer, "Prices rose 4%.") == (box, text)


def test_an_episode_the_plan_passed_over_still_gets_a_theme():
    text, prompts = drafted("### One\nBrief. [E1]", "First.", "SUMMARY: Line two.\nTEXT:\nSecond.")
    assert "### Episode 2\n> Line two.\nSecond. [E2]" in text and len(prompts) == 3


def test_a_section_that_names_the_wrong_episode_gets_the_plans():
    text, _ = drafted("### One\nBrief. [E1]\n### Two\nBrief. [E2]", "Point [E2].", "Point.")
    assert "### One\nPoint. [E1]" in text


def test_too_long_transcripts_are_left_out(monkeypatch):
    monkeypatch.setattr(poddigest, "TRANSCRIPTS", 1)
    _, prompts = drafted("### One\nBrief. [E1, E2]", "Point.")
    assert "spoken" not in prompts[1] and "note 1" in prompts[1] and "TRANSCRIPT\n" not in prompts[1]


def test_transcripts_the_server_has_no_memory_for_are_left_out_of_that_theme(capsys):
    text, prompts = drafted("### One\nBrief. [E1]\n### Two\nBrief. [E2]", RuntimeError("memory limit"), "Point.", "Other.")
    assert "spoken one" in prompts[1] and "spoken" not in prompts[2] and "note 1" in prompts[2] and "spoken two" in prompts[3]
    assert "### One\nPoint. [E1]" in text and "memory limit" in capsys.readouterr().err


def test_hermes_main_model_writes_only_when_asked_and_the_local_one_takes_over(monkeypatch, capsys):
    given = episodes("A Show")
    main = mock.Mock(side_effect=["### One\nBrief. [E1]", "SUMMARY: Line.\nTEXT:\nPoint."], model="main-model")
    here = mock.Mock(side_effect=lambda prompt, most: "### One\nBrief. [E1]" if "Plan a briefing" in prompt else "Local.")
    local = mock.MagicMock()
    local.return_value.__enter__.return_value = here
    monkeypatch.setattr(poddigest, "local_model", local)
    made_here = ("### One\nLocal. [E1]", podnote.MODEL)
    with mock.patch.object(poddigest, "hermes_ask", return_value=main) as hermes:
        monkeypatch.delenv("PODNOTE_DIGEST_MODEL", raising=False)
        assert poddigest.write(given) == made_here and not hermes.called
        monkeypatch.setenv("PODNOTE_DIGEST_MODEL", "hermes")
        local.reset_mock()
        assert poddigest.write(given) == ("### One\n> Line.\nPoint. [E1]", "main-model") and not local.called
        main.side_effect = ["### One\nBrief. [E1]", RuntimeError("key sk-secret refused")]      # fails half-way
        assert poddigest.write(given) == made_here
        hermes.side_effect = ImportError("no Hermes here")
        assert poddigest.write(given) == made_here
    assert "RuntimeError" in (said := capsys.readouterr().err) and "secret" not in said


def test_two_episodes_of_one_show_are_not_two_shows():
    text, = poddigest.render("### T\nPoint. [E1, E2]", episodes("A Show", "A Show"), NEWS, moment(SLOT))
    assert "Across" not in text and "[A Show, 8 Dec](https://example.com/2)" in text


def test_an_episode_left_out_is_named_as_such():
    text, = poddigest.render("### T\nPoint. [E1]", episodes("A Show", "B Show"), NEWS, moment(SLOT))
    assert "B Show: [Episode 2](https://example.com/2), 8 Dec (not discussed above)" in text


@pytest.mark.parametrize("bad", ["Just prose.", "### T\nNo episode named.", "### T\nPoint [E9].", ""])
def test_an_answer_that_cannot_be_traced_is_refused(bad):
    with pytest.raises(poddigest.DigestError):
        poddigest.render(bad, episodes("A Show"), NEWS, moment(SLOT))


def test_a_long_digest_is_split_between_themes_and_numbered():
    body = "\n\n".join(f"### Theme {n}\n" + "Words and 📚 more. " * 60 + "[E1]" for n in range(6))
    parts = poddigest.render(body, episodes("A Show"), NEWS, moment(SLOT))
    assert len(parts) > 1 and all(poddigest.size(part) <= poddigest.PART for part in parts)
    assert all(f"({n}/{len(parts)})\n\n**" in part for n, part in enumerate(parts, 1))


# ---- the queue's turn

def test_the_digest_goes_before_the_next_episode_and_leaves_it_queued(library):
    note(1)
    podqueue.add("https://podcasts.apple.com/gb/podcast/id123?i=1000000000001")
    with mock.patch.object(podqueue, "run_podnote") as runner:
        turn(answer(1))
    assert not runner.called and len(podqueue.load_state()) == 1
    assert [person for person, _ in outbox()] == ["jo"]


def test_failures_are_retried_then_told_and_the_episodes_wait(library):
    note(1)
    broken = poddigest.DigestError("the model wrote no themes")
    for wait in podqueue.RETRY_HOURS:
        assert turn(failure=broken)[0] == ""
        assert turn(failure=broken)[1].called is False                           # not before its time
        library[0] = LATER + podqueue.timedelta(hours=wait)
    said, _ = turn(failure=broken)
    assert said.startswith("🔴 The News themes digest") and outbox() == [] and poddigest.due(library[0]) == ("", "", "")
    library[0] = moment("2026-12-21T07:05:00Z")
    assert [item["episode"] for item in turn(answer(1))[1].call_args.args[0]] == ["podcast-1"]
    assert len(outbox()) == 1


def test_a_crash_before_the_commit_sends_nothing_and_after_it_never_twice(library):
    note(1)
    with mock.patch.object(store, "send_later", side_effect=OSError("disk")), pytest.raises(OSError):
        turn(answer(1))
    assert outbox() == [] and poddigest.due(LATER) == ("jo", "news", SLOT)
    turn(answer(1))
    made = {"episodes": ["podcast-1"], "messages": ["again"]}
    poddigest.finish("jo", "news", SLOT, made, LATER)                                            # a second writer for the same Monday
    assert len(outbox()) == 1


def test_preview_saves_and_queues_nothing(library, capsys):
    note(1)
    with mock.patch.object(poddigest, "write", return_value=(answer(1), podnote.MODEL)):
        text = poddigest.preview("2026-12-14", 7, "Quiet Hours")
        assert "## Theme 1" in text and digest_notes() == []
        poddigest.preview("2026-12-14", 7, "Quiet Hours", save=True)
    assert [path.name for path in digest_notes()] == ["2026-12-14 - Selected digest (sample).md"] and outbox() == [] and poddigest.due(LATER) == ("jo", "news", SLOT)


# ---- quiet

EP = "https://podcasts.apple.com/gb/podcast/id101?i=7"


def tick(output, verdict="verified: 0 fixes, 0 claims checked"):
    with mock.patch.object(podqueue, "run_podnote", return_value=(0 if "STOPPED" not in output else 1, output)), \
            mock.patch.object(podqueue, "run_verify", return_value=verdict), mock.patch.object(podqueue, "deliver"):
        return podqueue.run()


@pytest.fixture
def quiet(library):
    library[0] = moment("2026-12-09T12:00:00Z")                                   # no digest due: done below
    poddigest.finish("jo", "news", "2026-12-07T07:00:00Z", {"episodes": [], "messages": []}, LATER)
    save({"101": show("Quiet Hours", followers=("jo", "robin"), quiet=("jo",))})
    return library


def test_quiet_holds_back_only_that_persons_message(quiet):
    path = note(7)
    podqueue.add(EP, force=True)
    with mock.patch.object(podqueue, "recipients", return_value=["robin"]):
        assert tick(f"NOTE: {path}\nSTATUS: complete\n") == ""
    assert [person for person, _ in outbox()] == ["robin"]
    assert podqueue.load_state() == {}


def test_quiet_also_holds_back_the_printed_copy(quiet):
    users.path().write_text(json.dumps({"jo": {**JO, "deliver": ""}}))
    path = note(7)
    podqueue.add(EP, force=True)
    assert tick(f"NOTE: {path}\nSTATUS: complete\n") == ""


def test_quiet_never_hides_a_failure(quiet):
    podqueue.add(EP, force=True)
    assert tick("STOPPED: the feed is broken\n").startswith("🔴")


def test_a_quiet_member_is_not_promised_or_sent_a_made_note(quiet, monkeypatch):
    save({"101": show("Quiet Hours", followers=("robin",), quiet=("robin",))})
    path = note(7)
    for name, value in (("PLATFORM", "whatsapp"), ("USER_ID", "440000000002"), ("USER_NAME", "Robin")):
        monkeypatch.setenv(f"HERMES_SESSION_{name}", value)
    with mock.patch.object(podqueue, "deliver"), mock.patch.object(podqueue, "in_library", return_value=path):
        assert podqueue.add(EP) == "Already in the library; not queued."
    assert [(person, "sent" in text) for person, text in outbox()] == [("jo", False)]


def test_made_meanwhile_reaches_only_those_not_quiet(quiet):
    save({"101": show("Quiet Hours", quiet=("robin",))})
    path = note(7)
    podqueue.add(EP, force=True)
    with mock.patch.object(users, "requesters", return_value=["robin"]):
        assert tick(f"EXISTS: {path}\n") == ""
    assert outbox() == []


# ---- the settings

def command(*words):
    with mock.patch.object(sys, "argv", ["podshows.py", *words]), mock.patch.object(podshows, "render"):
        return podshows.main()


def test_settings_are_for_several_shows_at_once_or_none(library, capsys):
    save({"101": show("Quiet Hours", themes=()), "102": show("The Daily Courier", themes=())})
    assert command("quiet", "Quiet Hours; Daily Courier = on") == 0
    assert command("themes", "Quiet Hours; Daily Courier = on") == 0
    registry = podshows.load()
    assert all(entry["quiet"] == ["jo"] and list(entry["themes"]) == ["jo"] for entry in registry.values())
    assert registry["101"]["followers"] == ["jo"]
    with pytest.raises(LookupError):
        command("quiet", "Quiet Hours; No Such Show = off")
    assert podshows.load()["101"]["quiet"] == ["jo"]
    command("quiet", "Quiet Hours = off")
    assert podshows.load()["101"]["quiet"] == [] and podshows.load()["101"]["themes"]
    capsys.readouterr()
    command("list")
    assert "Quiet Hours [followed by 1] [themes]" in capsys.readouterr().out


def test_themes_needs_a_followed_show_and_keeps_its_start(library):
    save({"101": show("Quiet Hours"), "102": show("The Daily Courier", followers=(), themes=())})
    with pytest.raises(SystemExit, match="follow first: The Daily Courier"):
        command("themes", "Daily Courier = on")
    command("themes", "Quiet Hours = on")
    assert podshows.load()["101"]["themes"] == {"jo": SINCE}


def test_members_cannot_change_them(library, monkeypatch, capsys):
    monkeypatch.setenv("HERMES_SESSION_PLATFORM", "whatsapp")
    monkeypatch.setenv("HERMES_SESSION_USER_ID", "440000000002")
    assert command("quiet", "Quiet Hours = on") == 1
    assert "Only Jo" in capsys.readouterr().out


# ---- a check that never finished

def test_the_note_says_so_only_after_the_last_try(library):
    path = note(1)
    podqueue.schedule_verification(str(path), 0)
    assert "Not verified" not in path.read_text()
    podqueue.schedule_verification(str(path), len(podqueue.RETRY_HOURS))
    podqueue.mark_unverified(str(path))
    assert path.read_text().count("> - Not verified: the check did not finish.") == 1
    import podverify
    assert "Not verified" not in podverify.strip_generated(path.read_text())      # a later check replaces it


def test_the_main_model_is_asked_plainly_and_within_one_time_limit(monkeypatch):
    import types
    choice = types.SimpleNamespace(finish_reason="stop", message=types.SimpleNamespace(content=" An answer. "))
    client = mock.Mock()
    client.chat.completions.create.return_value = types.SimpleNamespace(choices=[choice])
    resolve = mock.Mock(return_value=(client, "main-model"))
    for name, parts in (("agent", {}), ("agent.auxiliary_client", {"resolve_provider_client": resolve}), ("hermes_cli", {}),
                        ("hermes_cli.config", {"load_config": lambda: {"model": {"provider": "cloud", "default": "main-model"}}})):
        module = types.ModuleType(name)
        module.__dict__.update(parts)
        monkeypatch.setitem(sys.modules, name, module)
    ask = poddigest.hermes_ask()
    assert ask("A prompt", 100) == "An answer."
    sent = client.chat.completions.create.call_args.kwargs
    assert sent["model"] == "main-model" and "tools" not in sent and len(sent["messages"]) == 1
    choice.finish_reason = "length"
    with pytest.raises(poddigest.DigestError, match="not complete"):
        ask("A prompt", 100)
    monkeypatch.setattr(poddigest, "HERMES_SECONDS", 0)
    with pytest.raises(poddigest.DigestError, match="too long"):
        poddigest.hermes_ask()("A prompt", 100)
    resolve.return_value = (client, "another-model")                              # never a quiet substitute
    with pytest.raises(poddigest.DigestError, match="not available"):
        poddigest.hermes_ask()


# ---- groups, the note and the way to it

def group(name="Trade", **settings):
    everything = podshows.groups()
    everything[name.lower()] = {"name": name, **settings}
    podshows.STATE.mkdir(parents=True, exist_ok=True)
    (podshows.STATE / "digests.json").write_text(json.dumps(everything))


def test_each_group_has_its_own_digest_note_and_progress(library):
    group(folder="Work/Digests", tags=["ai"])
    save({"101": show("Quiet Hours"), "102": {**show("The Daily Courier"), "group": "trade"}})
    note(1), note(2, "The Daily Courier")
    turn(answer(1))
    assert poddigest.due(LATER) == ("jo", "trade", SLOT)
    with mock.patch.object(podqueue, "run_podnote"):
        turn(answer(1))
    assert poddigest.due(LATER) == ("", "", "")
    first, second = (text for _, text in outbox())
    assert "News podcasts: week to" in first and "Trade podcasts: week to 14 December 2026" in second
    assert "/_Digests/2026-12-14 - News digest" in first and "Work/Digests/2026-12-14 - Trade digest" in second
    text = (podshows.ROOT / "Work/Digests/2026-12-14 - Trade digest.md").read_text()
    assert "tags: [ai]" in text and 'digest: "Trade"' in text and "Episode 2" in text and "Episode 1" not in text
    assert podnote.validate(text, episode=False) == []


def test_a_failure_in_one_group_does_not_hold_up_the_other(library):
    group()
    save({"101": show("Quiet Hours"), "102": {**show("The Daily Courier"), "group": "trade"}})
    note(1), note(2, "The Daily Courier")
    turn(failure=poddigest.DigestError("no"))
    assert poddigest.due(LATER) == ("jo", "trade", SLOT)


def test_the_note_has_summaries_lists_and_links_to_the_episodes_notes(library):
    path = note(1)
    turn("### A **claim**\n> The line. Two cases, up 4%.\nAda lists them:\n\n- **Prices** — up. [E1]\n- **Volumes** — down. [E1]")
    text = digest_notes()[0].read_text()
    assert "In brief" not in text and "**A claim**\nThe line.\n" in outbox()[0][1] and "Two cases" not in outbox()[0][1]
    target = path.relative_to(podshows.ROOT).with_suffix("").as_posix()
    assert f"## A claim\n\n> [!abstract] In short\n> The line. Two cases, up 4%.\n\nAda lists them:\n\n- **Prices** — up.\n- **Volumes** — down ([[{target}|Quiet Hours]])." in text
    assert "explanation" not in text.lower()


def test_made_again_it_replaces_its_own_note_and_never_another(library):
    note(1)
    folder = podshows.shows_root() / "_Digests"
    folder.mkdir(parents=True)
    (folder / "2026-12-14 - News digest.md").write_text("My own notes.")
    with mock.patch.object(store, "send_later", side_effect=OSError("disk")), pytest.raises(OSError):
        turn(answer(1))
    turn(answer(1))
    assert [path.name for path in digest_notes()] == ["2026-12-14 - News digest 2.md", "2026-12-14 - News digest.md"]
    assert (folder / "2026-12-14 - News digest.md").read_text() == "My own notes."


def test_a_note_that_cannot_be_saved_puts_the_whole_digest_in_the_chat(library):
    note(1)
    with mock.patch.object(poddigest, "atomic_write", side_effect=OSError("full")):
        turn(answer(1))
    text = outbox()[0][1]
    assert "Ada argues a point ([Quiet Hours](https://podcasts" in text and "could not be saved" in text


def test_the_link_names_the_note_only_after_the_hash(monkeypatch):
    path = podshows.ROOT / "Work & Co/2026-12-14 - Trade (new) digest.md"
    monkeypatch.delenv("PODNOTE_OPEN_URL", raising=False)
    monkeypatch.setenv("PODNOTE_VAULT", "My vault")
    assert poddigest.open_link(path) == ""
    monkeypatch.setenv("PODNOTE_OPEN_URL", "https://example.com/open/")
    link = poddigest.open_link(path)
    assert link == "https://example.com/open/#vault=My%20vault&file=Work%20%26%20Co%2F2026-12-14%20-%20Trade%20%28new%29%20digest"


# ---- each group's own schedule

WEEKDAYS = {"days": ["mon", "tue", "wed", "thu", "fri"], "skip": ["sat", "sun"]}


def weekday_news(**more):
    group("News", **WEEKDAYS, **more)


@pytest.mark.parametrize("at, slot", [
    ("2026-12-17T07:00:00Z", "2026-12-17T07:00:00Z"), ("2026-12-17T06:59:59Z", "2026-12-16T07:00:00Z"),
    ("2026-12-18T23:59:59Z", "2026-12-18T07:00:00Z"),                             # Friday, to its end
    ("2026-12-19T00:00:00Z", None), ("2026-12-20T12:00:00Z", None),               # Saturday, Sunday
    ("2026-12-21T06:59:59Z", None), ("2026-12-21T07:00:00Z", "2026-12-21T07:00:00Z"),   # not Friday's, early on Monday
    ("2026-10-23T06:00:00Z", "2026-10-23T06:00:00Z"), ("2026-10-26T06:30:00Z", None), ("2026-10-26T07:00:00Z", "2026-10-26T07:00:00Z"),
    ("2027-06-18T22:59:00Z", "2027-06-18T06:00:00Z"), ("2027-06-18T23:00:00Z", None)])   # Saturday begins in London, not in UTC
def test_a_weekday_digest_has_no_slot_from_saturday_to_monday_seven(at, slot):
    found = poddigest.latest_slot(moment(at), {**NEWS, **WEEKDAYS})
    assert (found and poddigest.stamp(found)) == slot


def test_a_missed_friday_and_the_weekends_notes_go_into_mondays_digest(library):
    weekday_news()
    poddigest.finish("jo", "news", "2026-12-17T07:00:00Z", {"episodes": [], "messages": []}, LATER)
    note(1, created="2026-12-17T12:00:00"), note(2, created="2026-12-19T12:00:00"), note(3, created="2026-12-21T08:00:00")
    for closed in ("2026-12-19T00:00:00Z", "2026-12-20T18:00:00Z", "2026-12-21T06:55:00Z"):
        assert poddigest.due(moment(closed)) == ("", "", "")
    library[0] = moment("2026-12-21T07:00:00Z")
    _, model = turn(answer(1, 2))
    assert [item["episode"] for item in model.call_args.args[0]] == ["podcast-1", "podcast-2"]
    assert outbox()[0][1].startswith("📚 **News podcasts: Monday 21 December 2026**") and poddigest.due(library[0]) == ("", "", "")


def test_a_failed_friday_is_not_tried_again_at_the_weekend(library):
    weekday_news()
    note(1, created="2026-12-17T12:00:00")
    library[0] = moment("2026-12-18T20:00:00Z")
    for hours in (0, 1, 3):
        library[0] = moment("2026-12-18T20:00:00Z") + podqueue.timedelta(hours=hours)
        turn(failure=poddigest.DigestError("no"))                                 # the next try falls on Saturday
    for hours in range(0, 55):                                                    # Saturday 00:00 to Monday 06:00
        library[0] = moment("2026-12-19T00:00:00Z") + podqueue.timedelta(hours=hours)
        assert turn(answer(1))[1].called is False
    library[0] = moment("2026-12-21T07:00:00Z")
    assert turn(answer(1))[1].called and len(outbox()) == 1


def test_a_digest_finished_after_midnight_goes_out_on_monday(library):
    weekday_news()
    made = {"episodes": ["podcast-1"], "messages": ["Friday's"]}
    poddigest.finish("jo", "news", "2026-12-18T07:00:00Z", made, moment("2026-12-19T00:10:00Z"))
    with store.transaction() as db:
        assert [row["next_try"] for row in db.execute("SELECT next_try FROM outbox")] == ["2026-12-21T07:00:00Z"]
    sent = []
    with mock.patch.object(podqueue.notify, "deliver", lambda person, text: sent.append(text) or "sent"):
        library[0] = moment("2026-12-20T12:00:00Z")
        assert podqueue.deliver() == 0
        library[0] = moment("2026-12-21T07:00:00Z")
        assert podqueue.deliver() == 1 and sent == ["Friday's"]


def test_a_weekly_digest_is_still_written_late_even_on_saturday(library):
    note(1)
    library[0] = moment("2026-12-19T12:00:00Z")
    turn(answer(1))
    assert outbox()[0][1].startswith("📚 **News podcasts: week to 14 December 2026**")


def test_two_groups_keep_their_own_days(library):
    weekday_news()
    group("Trade")
    save({"101": show("Quiet Hours"), "102": {**show("The Daily Courier"), "group": "trade"}})
    nothing = {"episodes": [], "messages": []}
    for name in ("news", "trade"):
        assert poddigest.due(LATER) == ("jo", name, SLOT)
        poddigest.finish("jo", name, SLOT, nothing, LATER)
    tuesday = moment("2026-12-15T07:00:00Z")
    assert poddigest.due(tuesday) == ("jo", "news", "2026-12-15T07:00:00Z")
    poddigest.finish("jo", "news", "2026-12-15T07:00:00Z", nothing, tuesday)
    assert poddigest.due(tuesday) == ("", "", "")


def test_an_earlier_time_the_same_day_does_not_make_a_second_digest(library):
    poddigest.finish("jo", "news", SLOT, {"episodes": [], "messages": []}, LATER)
    group("News", time="06:00")
    assert poddigest.due(LATER) == ("", "", "")


@pytest.mark.parametrize("text, days", [
    ("mon-fri", ["mon", "tue", "wed", "thu", "fri"]), ("fri, mon,Wednesday", ["mon", "wed", "fri"]), ("sat,sun", ["sat", "sun"]),
    ("Monday-Wed, tue", ["mon", "tue", "wed"]), ("", [])])
def test_days_are_saved_as_a_list_however_they_are_given(text, days):
    assert podshows.weekdays(text) == days


@pytest.mark.parametrize("wrong", ["moon", "fri-mon", "mon-tue-wed", "weekdays", "mon-", "monda"])
def test_what_is_not_days_is_refused(wrong):
    with pytest.raises(SystemExit, match="not days"):
        podshows.weekdays(wrong)


def test_a_schedule_is_checked_saved_as_given_and_cleared(library):
    said = podshows.change_group("News", None, {"days": "mon-fri", "skip": "sat,sun", "time": "6:30"})
    assert "Mon, Tue, Wed, Thu, Fri from 06:30, never on Sat, Sun" in said
    assert podshows.groups()["news"] == {"name": "News", **WEEKDAYS, "time": "06:30"}
    for wrong in ({"skip": "fri"}, {"time": "25:00"}, {"time": "noon"}, {"days": "sat"}):
        with pytest.raises(SystemExit):
            podshows.change_group("News", None, wrong)
    with pytest.raises(SystemExit, match="Mon cannot be both"):
        podshows.change_group("Trade", "Quiet Hours", {"skip": "mon"})            # against the default day too
    assert list(podshows.groups()) == ["news"] and podshows.load()["101"]["group"] == "news"
    podshows.change_group("News", None, {"days": "", "skip": "", "time": ""})
    assert podshows.groups()["news"] == {"name": "News"} and podshows.group_settings("news") == NEWS


def test_a_show_put_in_a_digest_without_a_group_gets_its_own(library, capsys):
    save({"101": show("Quiet Hours", themes=()), "102": show("The Daily Courier")})
    command("themes", "Quiet Hours; Daily Courier = on")
    assert podshows.load()["101"]["group"] == "quiet hours" and podshows.load()["102"]["group"] == "news"
    assert podshows.groups()["quiet hours"] == {"name": "Quiet Hours"}
    assert "Quiet Hours: Mon from 07:00" in capsys.readouterr().out
    command("themes", "Quiet Hours = off")
    assert podshows.load()["101"]["group"] == "quiet hours"                       # its settings wait for it


def test_a_show_left_without_a_group_is_in_no_digest_and_status_says_so(library):
    alone = show("Quiet Hours")
    del alone["group"]
    save({"101": alone})
    assert poddigest.due(LATER) == ("", "", "") and "in no digest until in a group" in poddigest.status()


def test_a_group_names_its_shows_that_are_not_switched_on(library):
    save({"101": show("Quiet Hours", themes=()), "102": show("The Daily Courier")})
    assert "themes <show> = on): Quiet Hours" in podshows.change_group("News", "Quiet Hours", {})


def test_a_show_never_joins_a_group_that_only_shares_its_name(library):
    group("Quiet Hours")
    save({"101": show("Quiet Hours", themes=())})
    with pytest.raises(SystemExit, match="already a group"):
        command("themes", "Quiet Hours = on")
    assert podshows.load()["101"]["themes"] == {}


def test_status_gives_the_schedule_and_only_a_try_that_will_happen(library):
    weekday_news()
    note(1, created="2026-12-17T12:00:00")
    library[0] = moment("2026-12-18T20:00:00Z")
    turn(failure=poddigest.DigestError("no"))
    said = poddigest.status()
    assert "never on Sat, Sun" in said and "again at 2026-12-18T21:00:00Z" in said
    library[0] = moment("2026-12-18T22:00:00Z")
    turn(failure=poddigest.DigestError("no")), turn(failure=poddigest.DigestError("no"))
    library[0] = moment("2026-12-18T23:30:00Z")
    turn(failure=poddigest.DigestError("no"))
    assert "again at" not in poddigest.status()


def test_preview_needs_shows_or_a_group(library):
    with pytest.raises(LookupError, match="name a group"):
        poddigest.preview("2026-12-14", 7, "")


def test_a_group_is_checked_before_it_is_saved(library):
    (podshows.ROOT / "Reference").mkdir(parents=True)
    said = podshows.change_group("Trade", "Quiet Hours", {"knowledge": "Reference", "tags": "ai, history", "folder": None, "reader": None})
    assert "Quiet Hours" in said and podshows.load()["101"]["group"] == "trade"
    podshows.change_group("trade", None, {"reader": "Someone new to it."})
    assert podshows.group_settings("TRADE") == {"name": "Trade", **podshows.SCHEDULE, "knowledge": "Reference", "tags": ["ai", "history"], "reader": "Someone new to it."}
    for wrong in ({"folder": "../elsewhere"}, {"knowledge": "No such folder"}, {"folder": "/etc"}):
        with pytest.raises(SystemExit):
            podshows.change_group("Other", None, wrong)
    assert list(podshows.groups()) == ["news", "trade"]


def test_review_a_folder_outside_the_notes_folder_never_stops_a_digest(monkeypatch):
    import podshows
    def outside(folder):
        raise SystemExit(f"not a folder inside the notes folder: {folder}")
    monkeypatch.setattr(podshows, "inside_root", outside)
    text = answer(1)
    boxes, why = poddigest.background(text, 1, {"knowledge": "Lib"})
    assert boxes == [None] and why


@pytest.mark.parametrize("answer", [
    "SUMMARY: <box> Prices fell 5%. Ann Lee expects more. </box>\nTEXT:\n<box>\nDemand is weak.\n</box>\n\n- **Cost** — It is < 3%.",
    "SUMMARY: BOX Prices fell 5%. Ann Lee expects more.\nTEXT:\nBOX\nDemand is weak.\n\n- **Cost** — It is < 3%.",
    "SUMMARY: Box: Prices fell 5%. Ann Lee expects more.\nTEXT:\nBox:\nDemand is weak.\n\n- **Cost** — It is < 3%.",
    "SUMMARY: [!NOTE] Prices fell 5%. Ann Lee expects more.\nTEXT:\n> Demand is weak.\n>\n> - **Cost** — It is < 3%.",
    "SUMMARY:\n> [!NOTE]\n> Prices fell 5%. Ann Lee expects more.\nTEXT:\n<p>Demand is weak.</p>\n\n<ul>\n<li>**Cost** — It is < 3%.</li>\n</ul>",
    "SUMMARY: <Prices fell 5%. Ann Lee expects more.>\nTEXT:\n┌──────┐\n| Demand is weak. |\n└------┘\n\n- **Cost** — It is < 3%.",
    'SUMMARY: <div style="border: 1px solid">Prices fell 5%. Ann Lee expects more.</div>\nTEXT:\nDemand is weak.\n\n- **Cost** — It is < 3%.',
])
def test_layout_the_model_made_up_is_taken_out_and_the_words_stay(answer):
    box, text = poddigest.parts(answer, "Prices fell 5%. It is < 3%.")
    assert box == "> Prices fell 5%. Ann Lee expects more.\n"
    assert text == "Demand is weak.\n\n- **Cost** — It is < 3%."


def test_episode_marks_stay_out_of_the_titles():
    episodes = [{"title": "One"}, {"title": "Two"}]
    answer = "### Rates will fall E1, E2\nAnn says so. [E1, E2]\n\n### Category E is next [E2]\nBen says so. [E2]"
    assert [title for title, _, _ in poddigest.planned(answer, episodes)] == ["Rates will fall", "Category E is next"]
    product = "### Everyone pays for Plan E5\nAnn says so. [E1, E2]"
    assert poddigest.planned(product, episodes)[0][0] == "Everyone pays for Plan E5"


@pytest.mark.parametrize("name, span, said", [("Insurance", None, "Insurance podcasts: week to 4 January 2027"),
                                              ("The Tide Podcast", 31, "The Tide Podcast: 31 days to 4 January 2027"),
                                              ("Insurance", 1, "Insurance podcasts: Monday 4 January 2027")])
def test_a_digest_is_named_after_its_group_and_period(name, span, said):
    group = {"name": name, "days": ["Mon"], **({"span": span} if span else {})}
    assert poddigest.heading(group, datetime(2027, 1, 4, 7, tzinfo=timezone.utc)) == said


@pytest.mark.parametrize("answer, said", [
    (">5% of policies expired.", ">5% of policies expired."), ("BOX shares rose.", "BOX shares rose."),
    ("> Quoted.\n>\n> More.", "Quoted.\n\nMore."), (">[!NOTE] Mind this.", "Mind this."),
    ("<tr><td>2025</td><td>171</td></tr>", "2025 171"), ("<p>One.</p><p>Two.</p>", "One.\nTwo.")])
def test_tidying_never_takes_or_joins_words(answer, said):
    assert poddigest.tidy(answer) == said


def test_the_text_may_start_on_the_line_of_its_label():
    for label in ("TEXT: ", "**TEXT:** ", "**TEXT**: ", "TEXT\n"):
        box, text = poddigest.parts(f"SUMMARY: Owners sell within years.\n\n{label}Adam explains why.\n\n- **Dale** \u2014 sold.", "")
        assert (box, text) == ("> Owners sell within years.\n", "Adam explains why.\n\n- **Dale** \u2014 sold."), label


def test_a_server_failure_in_a_good_answer_is_named(monkeypatch):
    import omlx_client
    import podnote

    class Answer:
        def raise_for_status(self): pass
        def json(self): return {"error": {"message": "prompt too long"}}
    monkeypatch.setattr(podnote.requests, "post", lambda *a, **k: Answer())
    monkeypatch.setattr(omlx_client, "no_thinking", lambda *a: {})
    with pytest.raises(RuntimeError, match="prompt too long"):
        podnote.ask("http://server", {}, "hello", 10)
