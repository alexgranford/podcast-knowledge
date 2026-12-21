#!/usr/bin/env python3
"""Unit tests for the check of people's names: who is asked about, the evidence rules, what the note gets."""

from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import people_check as people
import podnote
import podverify


def hit(title, snippet="", url="https://example.org/a"):
    return {"title": title, "snippet": snippet, "url": url}


def person(name, role="", about="", evidence=(), said=""):
    return {"name": name, "role": role, "about": about, "said": said,
            "evidence": {f"E{n}": h for n, h in enumerate(evidence, 1)}}


def correct(right, *cited):
    return {"action": "correct", "correct": right, "evidence": list(cited)}


class SpellingTests(unittest.TestCase):

    def test_a_name_keeps_its_own_last_s(self):
        for name in ("Orla Sachs", "Ivo Voorhuis", "Tamsin Rhodes"):
            self.assertEqual(name, people.without_possessive(name))
            self.assertEqual(name, people.without_possessive(name + "’"))
        self.assertEqual("Orla Kim", people.without_possessive("Orla Kim's"))
        body = "\n## Key themes\n\n### T\n> Orla Sachs and Ivo Voorhuis's plan. Tamsin Rhodes agrees.\n"
        self.assertEqual({"Orla Sachs", "Ivo Voorhuis", "Tamsin Rhodes"}, set(podverify.candidate_names(body)))

    def test_a_name_does_not_run_into_the_next_sentence(self):
        body = "\n## Key themes\n\n### T\n> It was sold to Harlow. Mira Holt objected to J. Edgar Pell.\n"
        self.assertEqual({"Mira Holt", "J. Edgar Pell"}, set(podverify.candidate_names(body)))

    def test_the_summary_ends_with_its_callout(self):
        body = "> [!abstract] Summary\n> Mira Holt spoke.\n>\n> At length.\n\n## Key themes\n\nOther\n\n## References\n"
        self.assertEqual("Mira Holt spoke.\n\nAt length.", podverify.summary_text(body).strip())

    def test_variants(self):
        for heard, right in (("Clem DeLarke", "Clem Delark"), ("Jon Tolanar", "Jon Toolenaar"), ("Tay Rim", "Tae Rim"),
                             ("R. Ivo Sachs", "Ivo Sacks"), ("Mira De Lange", "Mira Delange"), ("Gunes Pell", "Güneş Pell")):
            self.assertTrue(people.variant(heard, right), (heard, right))
        for heard, right in (("Sam Ellery", "Sam Oldman"), ("President Marlow", "Tobias Marlow"), ("Ivo Sachs", "Orla Sachs")):
            self.assertFalse(people.variant(heard, right), (heard, right))

    def test_speakers(self):
        quotes = ['"a b" — Mira Holt, quoting Ivo Sacks', '"c" — Pebble', '"d" — an essay by Orla Kim', '"e" — the speaker',
                  '"f" — Sprint Eighty9', '"g" — Kim, via X']
        found = people.speakers(quotes, podnote.split_entry)
        self.assertEqual(["Mira Holt", "Ivo Sacks", "Pebble", "Orla Kim", "Sprint Eighty9", "Kim"], found)


class AcceptTests(unittest.TestCase):

    def test_a_correction_needs_the_role_in_its_evidence(self):
        good = person("Ivo Sachs", "Lantern Labs founder", evidence=[hit("Ivo Sacks", "founder of Lantern Labs")])
        self.assertEqual(("corrected", "Ivo Sacks", "https://example.org/a"), people.accept(good, correct("Ivo Sacks", "E1")))
        other = person("Ivo Sachs", "Lantern Labs founder", evidence=[hit("Ivo Sacks", "a cellist from Leeds")])
        self.assertEqual("", people.accept(other, correct("Ivo Sacks", "E1"))[0])
        title_only = person("Ivo Sachs", "CEO", evidence=[hit("Ivo Sacks", "CEO of a bakery")])
        self.assertEqual("", people.accept(title_only, correct("Ivo Sacks", "E1"))[0])

    def test_a_correction_must_stand_in_the_evidence_it_cites(self):
        who = person("Ivo Sachs", "Lantern Labs founder", evidence=[hit("Lantern Labs", "the founder speaks"), hit("Ivo Sacks", "x")])
        self.assertEqual("", people.accept(who, correct("Ivo Sacks", "E1"))[0])
        self.assertEqual("", people.accept(who, correct("Ivo Sacks", "E9"))[0])
        self.assertEqual("", people.accept(who, {"action": "correct", "correct": None, "evidence": None})[0])

    def test_the_commoner_spelling_wins(self):
        who = person("Ivo Sachs", "Lantern Labs founder", evidence=[
            hit("Ivo Sachs", "Lantern Labs founder"), hit("Ivo Sachs talks", "Lantern Labs"), hit("Ivo Sacks", "Lantern Labs")])
        self.assertEqual("", people.accept(who, correct("Ivo Sacks", "E3"))[0])

    def test_several_sources_do_for_a_loosely_said_role(self):
        sources = [hit("Josh Gotthelm", "Representative for the fifth district", f"https://example.org/{n}") for n in range(3)]
        who = person("Josh Gothelm", "representatives", evidence=sources)
        self.assertEqual("corrected", people.accept(who, correct("Josh Gotthelm", "E1", "E2", "E3"))[0])
        self.assertEqual("", people.accept(who, correct("Josh Gotthelm", "E1"))[0])

    def test_the_very_words_quoted_identify_the_writer(self):
        who = person("Tay Rim", said="Tay Rim writes, Orwellian, a crisis for the harbour board after the flood",
                     evidence=[hit("Round-up", "Tae Rim: Orwellian. A crisis for the harbour board")])
        self.assertEqual(("corrected", "Tae Rim"), people.accept(who, correct("Tae Rim", "E1"))[:2])

    def test_another_first_name_needs_far_more(self):
        sources = [hit("Mark Kerr", "former Harbourlight game developer", f"https://example.org/{n}") for n in range(3)]
        who = person("Matt Kerr", "Harbourlight game developer", evidence=sources)
        self.assertEqual("corrected", people.accept(who, correct("Mark Kerr", "E1", "E2", "E3"))[0])
        self.assertEqual("", people.accept(who, correct("Mark Kerr", "E1", "E2"))[0])
        known = person("Matt Kerr", "Harbourlight game developer", evidence=[*sources, hit("Matt Kerr", "a chef")])
        self.assertEqual("", people.accept(known, correct("Mark Kerr", "E1", "E2", "E3"))[0])

    def test_the_name_as_heard_counts_in_every_source(self):
        who = person("Orla Marlow", "Trade Secretary", evidence=[
            hit("Orla Marlow", "politician", "https://example.org/1"), hit("Orla Marlow", "Trade Secretary since 2021", "https://example.org/2"),
            hit("Orla M. Marlow", "Trade Department", "https://example.org/3")])
        self.assertEqual(("confirmed", "Orla Marlow"), people.accept(who, correct("Orla M. Marlow", "E3"))[:2])
        self.assertEqual("", people.accept(who, correct("Orla M. Marlow"))[0])                  # it must cite something

    def test_initials_are_one_name_however_written(self):
        for heard, right in (("JD Marlow", "J. D. Marlow"), ("J.D. Marlow", "JD Marlow")):
            who = person(heard, "harbour master", evidence=[hit(right, "harbour master")])
            self.assertEqual(("confirmed", heard), people.accept(who, correct(right, "E1"))[:2])

    def test_initials_and_titles_never_ease_a_correction(self):
        role = "Harbourland economist"
        who = person("J. D. Marlow", role, evidence=[hit("JD Marlowe", role)])
        self.assertEqual("", people.accept(who, correct("JD Marlowe", "E1"))[0])
        who = person("J. D. Marlow", role, evidence=[hit("J. P. Marlow", role)])
        self.assertEqual("", people.accept(who, correct("J. P. Marlow", "E1"))[0])
        who = person("JD Marlow", role, evidence=[hit(n, role, f"https://example.org/{n}") for n in ("JD Marlowe", "J. D. Marlowe", "JD Marlow")])
        self.assertEqual("", people.accept(who, correct("JD Marlowe", "E1"))[0])
        who = person("President Marlow", "Harbourland", evidence=[hit("Marlowe", "Harbourland president")])
        self.assertEqual("", people.accept(who, correct("Marlowe", "E1"))[0])
        who = person("Lady Bird", "campaigner", evidence=[hit("Larry Bird", "a player")])
        self.assertEqual("", people.accept(who, correct("Larry Bird", "E1"))[0])

    def test_unsure_yet_sources_on_the_subject_agree(self):
        pages = [hit("Orla Marlow", "on the harbour plan", f"https://example.org/{n}") for n in range(3)]
        self.assertEqual("confirmed", people.accept(person("Orla Marlow", about="harbour plan", evidence=pages), {"action": "unsure"})[0])
        self.assertEqual("", people.accept(person("Orla Marlow", about="harbour plan", evidence=pages[:2]), {"action": "unsure"})[0])
        self.assertEqual("", people.accept(person("Orla Marlow", about="model prices", evidence=pages), {"action": "unsure"})[0])

    def test_a_page_counts_once(self):
        source = hit("Mark Kerr", "former Harbourlight game developer")
        who = person("Matt Kerr", "Harbourlight game developer", evidence=[source, dict(source, title="Mark Kerr again")])
        self.assertEqual("", people.accept(who, correct("Mark Kerr", "E1", "E1", "E1", "E2"))[0])

    def test_an_occupation_alone_is_not_who_someone_is(self):
        who = person("John Marsh", "Oxford historian", evidence=[hit("Jon Marsh", "Cambridge historian")])
        self.assertEqual("", people.accept(who, correct("Jon Marsh", "E1"))[0])
        who = person("Ivo Sachs", "Lantern Labs founder", evidence=[hit("Ivo Sacks", "founder of Beacon Labs")])
        self.assertEqual("", people.accept(who, correct("Ivo Sacks", "E1"))[0])

    def test_fragments_are_one_page(self):
        bio = [hit("Mark Kerr", "Harbourlight game developer", f"https://example.org/bio{end}") for end in ("", "#career", "#early")]
        who = person("Matt Kerr", "Harbourlight game developer", evidence=bio)
        self.assertEqual("", people.accept(who, correct("Mark Kerr", "E1", "E2", "E3"))[0])

    def test_a_correction_brings_no_marks_into_the_note(self):
        who = person("Ivo Sachs", "Lantern Quay founder", evidence=[hit('Ivo Sacks| "x"', "founder of Lantern Quay")])
        for given in ("Ivo Sacks|", 'Ivo Sacks"'):
            self.assertIn(people.accept(who, correct(given, "E1"))[1], ("", "Ivo Sacks"))

    def test_a_namesake_does_not_confirm(self):
        who = person("Sam Ellery", about="model prices", evidence=[hit("Sam Ellery", "American actor (born 1944)")])
        self.assertEqual("", people.accept(who, {"action": "keep", "evidence": ["E1"]})[0])
        fits = person("Sam Ellery", "actor", evidence=[hit("Sam Ellery", "American actor (born 1944)")])
        self.assertEqual("confirmed", people.accept(fits, {"action": "keep", "evidence": ["E1"]})[0])

    def test_a_fuller_name_confirms_the_one_heard(self):
        for heard, right in (("Dean Hall", "Dean W. Hall"), ("Theo", "Theo Browning"), ("Jens Hu", 'Jen-Hsun "Jensen" Hu')):
            who = person(heard, "policy researcher", evidence=[hit(f"{heard} and {right}", "policy researcher")])
            self.assertEqual(("confirmed", heard), people.accept(who, correct(right, "E1"))[:2])
        who = person("Nabil Karimi", "policy researcher", evidence=[hit("Nabeel S. Karimi", "policy researcher")])
        self.assertEqual(("corrected", "Nabeel Karimi"), people.accept(who, correct("Nabeel S. Karimi", "E1"))[:2])

    def test_small_letters_become_a_name(self):
        who = person("Mat Schuler", "Otterside founder", evidence=[hit("mat shuler", "founder of otterside")])
        self.assertEqual("Mat Shuler", people.accept(who, correct("mat shuler", "E1"))[1])


class RespellTests(unittest.TestCase):

    def test_the_whole_name_and_the_surname_alone(self):
        fixes = people.fixes([{"heard": "Ivo Sachs", "name": "Ivo Sacks", "status": "corrected"}])
        self.assertEqual("Ivo Sacks spoke. Sacks's plan; Mr Sacks left. Goldman Sachs and Sachs Capital stay. "
                         "https://example.org/Sachs",
                         people.respell("Ivo Sachs spoke. Sachs's plan; Mr Sachs left. Goldman Sachs and Sachs Capital stay. "
                                        "https://example.org/Sachs", fixes))

    def test_a_surname_two_people_share_is_left_alone(self):
        found = [{"heard": "Ivo Sachs", "name": "Ivo Sacks", "status": "corrected"},
                 {"heard": "Orla Sachs", "name": "Orla Sachs", "status": "confirmed"}]
        self.assertEqual({"Ivo Sachs": "Ivo Sacks"}, people.fixes(found))


    def test_a_surname_that_is_an_ordinary_word_is_left_alone(self):
        found = [{"heard": "Will Power", "name": "Will Powell", "status": "corrected"}]
        self.assertEqual({"Will Power": "Will Powell"}, people.fixes(found, "on the power of music"))

    def test_a_surname_the_host_has_is_left_alone(self):
        found = [{"heard": "Ivo Sachs", "name": "Ivo Sacks", "status": "corrected"}]
        self.assertEqual({"Ivo Sachs": "Ivo Sacks"}, people.fixes(found, "", ["Orla Sachs"]))

    def test_corrections_do_not_chain(self):
        self.assertEqual("Mira Holt and Mira Hall", people.respell("Mira Hold and Mira Holt", {"Mira Hold": "Mira Holt", "Mira Holt": "Mira Hall"}))
        self.assertEqual("Sachs.ai and Sacks.", people.respell("Sachs.ai and Sachs.", {"Sachs": "Sacks"}))

    def test_an_employer_in_the_role_is_not_a_title(self):
        class One:
            def ask(self, prompt, limit=2500):
                name = "Marlow Reed" if "Marlow Reed" in prompt else "Harbour Trade Minister Rowan"
                role = "founder of Marlow Group" if name == "Marlow Reed" else "Harbour Trade Minister"
                return {"people": [{"id": "P1", "kind": "person", "name": name, "role": role, "action": "unsure"}]}
        self.assertEqual([], people.tidy({"works": 42})["works"])
        class Two:
            def ask(self, prompt, limit=2500):
                return {"people": [{"id": "P1", "kind": "person", "name": "", "action": "correct", "correct": "Tobias Marlow", "evidence": ["E1"]}]}
        look = dict(wikipedia=lambda q, n: [], wiki_url=str, web=lambda q, n: [hit("Tobias Marlow", "President of Harbourland")])
        found = people.check(["President Marlow"], "", "", {}, Two(), **look)
        self.assertEqual([("President Marlow", "confirmed")], [(p["name"], p["status"]) for p in found["people"]])
        self.assertEqual([], people.check(["Marlow"], "", "", {}, Two(), hosts=["Tobias Marlow"], **look)["people"])
        self.assertEqual(["Lantern's CEO"], people.check(["Lantern's CEO"], "", "", {}, Two(), **look)["others"])
        for name, kept in (("Marlow Reed", "Marlow Reed"), ("Harbour Trade Minister Rowan", "Rowan")):
            found = people.check([name], "", "", {}, One(), wikipedia=lambda q, n: [], wiki_url=str, web=lambda q, n: [])
            self.assertEqual(kept, found["people"][0]["name"])

    def test_addresses_sources_titles_and_the_log_are_left_alone(self):
        fixes = {"Ivo Sachs": "Ivo Sacks", "Sachs": "Sacks"}
        for kept in ("[a](https://www.Sachs.com/a)", "see https://example.org?q=Ivo+Sachs&lang=en", "- *Sachs* (Orla Kim)",
                     "[^1]: [Ivo Sachs speaks](https://example.org) — Ivo Sachs", "> [!info]- Verification log\n> - Ivo Sachs → x (name)"):
            self.assertEqual(kept, people.respell(kept, fixes))
        self.assertEqual("**Sacks** and **Ivo Sacks**", people.respell("**Sachs** and **Ivo Sachs**", fixes))


class ScriptedModel:
    """Answers the two people prompts from tables; `skip` ids are left out of every first answer."""

    def __init__(self, roles, verdicts, skip=()):
        self.roles, self.verdicts, self.skip, self.calls = roles, verdicts, set(skip), []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def ask(self, prompt, limit=2500):
        self.calls.append(prompt)
        if prompt.startswith("Below are names"):
            answers = []
            for key, name in re.findall(r"(?m)^(P\d+): (.+)$", prompt):
                if name in self.skip:
                    self.skip.discard(name)
                    continue
                role = self.roles.get(name)
                answers.append({"id": key, "kind": "person" if role is not None else "other", "name": name, "role": role or ""})
            return {"people": answers}
        if prompt.startswith("People named in a podcast"):
            answers = []
            for key, name, block in re.findall(r'(?ms)^(P\d+): heard as "(.+?)";(.*?)(?=^P\d+: heard|\Z)', prompt):
                right = self.verdicts.get(name)
                cited = re.findall(r"(E\d+): [^\n]*" + re.escape(right), block) if right else []
                answers.append({"id": key, "action": "keep" if right == name else "correct" if cited else "unsure",
                                "correct": right or "", "evidence": cited})
            return {"people": answers}
        return {}


NOTE = """---
origin: agent
model: gemma-4-26B-A4B-it-qat-4bit
created: "2026-10-07T10:00:00"
updated: "2026-10-07T10:00:00"
show: "Harbour Talk"
episode: "The Sachs plan"
hosts: ["Rowan Ellis"]
guests: ["Ivo Sachs"]
source_url: https://podcasts.apple.com/gb/podcast/show/id1?i=1000000000001
apple_episode_id: '1000000000001'
duration: 4200
---
# The Sachs plan

**Harbour Talk** · 2026-10-07 · ⏱ 1h 10m

> [!abstract] Summary
> **Participants:** **Rowan Ellis** (host), **Ivo Sachs** (guest)
>
> Ivo Sachs defends the plan.

## Key themes

### The plan
> Sachs wants a new quay.

## References

### Quotes
- "we will build the quay before the winter" — Ivo Sachs
- "not one stone of it will ever stand" — Quill Doubtful
"""
SAID = "Lantern Labs founder Ivo Sachs said we will build the quay before the winter. Quill Doubtful wrote not one stone of it will ever stand."


class PassTests(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path, self.job = self.root / "note.md", self.root / "job"
        self.job.mkdir()
        self.path.write_text(NOTE, encoding="utf-8")
        self.searched = []

        def web(query, limit=4):
            self.searched.append(query)
            return [hit("Ivo Sacks", "founder of Lantern Labs")] if "Ivo" in query else []

        for target, name, value in ((podverify, "web", web), (podverify, "wikipedia", lambda q, limit=3: []),
                                    (podverify, "job_files", lambda text: (SAID, "A talk.")),
                                    (podverify, "job_dir", lambda text: self.job), (podnote, "STATE", self.root)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def model(self, **more):
        return ScriptedModel({"Ivo Sachs": "Lantern Labs founder", "Quill Doubtful": ""}, {"Ivo Sachs": "Ivo Sacks"}, **more)

    def test_corrected_everywhere_and_the_doubtful_listed(self):
        podverify.verify(self.path, self.model())
        text = self.path.read_text()
        self.assertIn("# The Sachs plan\n", text)                         # the publisher's own title
        self.assertIn('episode: "The Sachs plan"', text)
        self.assertIn('guests: ["Ivo Sacks"]', text)
        self.assertIn("> Ivo Sacks defends", text)
        self.assertIn("> Sacks wants a new quay.", text)
        self.assertIn("> [!quote] Ivo Sacks\n", text)                     # the credit of a quote too
        self.assertIn("## Names not confirmed\n\nSpelled as heard; no source confirmed them: Quill Doubtful.\n\n## References", text)
        self.assertIn("> - Ivo Sachs → Ivo Sacks (name)", text)
        record = json.loads((self.job / "verify-record.json").read_text())
        self.assertEqual("Ivo Sacks", record["name_fixes"]["Ivo Sachs"])

    def test_a_confirmed_name_is_known_next_time(self):
        podverify.verify(self.path, self.model())
        self.assertEqual(["Ivo Sachs"], json.loads((self.root / "people.json").read_text())["Harbour Talk"]["Ivo Sacks"]["heard"])
        self.searched.clear()
        self.path.write_text(NOTE.replace("7T10", "8T10"), encoding="utf-8")
        podverify.verify(self.path, self.model())
        self.assertIn("> Ivo Sacks defends", self.path.read_text())
        self.assertFalse([q for q in self.searched if "Ivo" in q])

    def test_a_name_left_out_is_asked_again(self):
        podverify.verify(self.path, self.model(skip=["Ivo Sachs"]))
        self.assertIn("> Ivo Sacks defends", self.path.read_text())

    def test_a_name_never_judged_is_said(self):
        class Silent(ScriptedModel):
            def ask(self, prompt, limit=2500):
                return {}
        podverify.verify(self.path, Silent({}, {}))
        text = self.path.read_text()
        self.assertIn("These names could not be checked and are as heard: Ivo Sachs", text)
        self.assertIn("> Ivo Sachs defends", text)

    def test_another_person_heard_the_same_is_looked_up(self):
        podverify.verify(self.path, self.model())                             # Ivo Sachs is Ivo Sacks of Lantern Labs
        for role in ("", "a cellist from Leeds"):
            self.searched.clear()
            self.path.write_text(NOTE.replace("7T10", "8T10") + ("\n" if role else ""), encoding="utf-8")
            with mock.patch.object(podverify, "web", lambda q, limit=4: self.searched.append(q) or []):
                podverify.verify(self.path, ScriptedModel({"Ivo Sachs": role, "Quill Doubtful": ""}, {}))
            self.assertTrue([q for q in self.searched if "Ivo Sachs" in q])
            self.assertIn("> Ivo Sachs defends", self.path.read_text())

    def test_two_people_of_nearly_one_name_stay_two(self):
        body = NOTE.replace("Quill Doubtful", "Rowen Ellis")                  # the host is Rowan Ellis
        self.path.write_text(body, encoding="utf-8")
        with mock.patch.object(podverify, "job_files", lambda text: (SAID.replace("Quill Doubtful", "Rowen Ellis"), "Rowan Ellis hosts.")):
            podverify.verify(self.path, ScriptedModel({"Ivo Sachs": "", "Rowen Ellis": "musician"}, {"Rowen Ellis": "Rowan Ellis"}))
        self.assertIn("> [!quote] Rowen Ellis\n", self.path.read_text())

    def test_no_verdict_is_said(self):
        class NoVerdicts(ScriptedModel):
            def ask(self, prompt, limit=2500):
                return {"people": [{"id": ["P1"]}, None, 3]} if prompt.startswith("People named") else super().ask(prompt, limit)
        podverify.verify(self.path, NoVerdicts({"Ivo Sachs": "Lantern Labs founder", "Quill Doubtful": ""}, {}))
        self.assertIn("could not be checked and are as heard: Ivo Sachs", self.path.read_text())

    def test_nothing_is_remembered_when_the_note_is_not_written(self):
        with mock.patch.object(podnote, "validate", lambda text: ["bad"]), self.assertRaises(podverify.VerifyError):
            podverify.verify(self.path, self.model())
        self.assertFalse((self.root / "people.json").exists())
        self.assertFalse((self.job / "verify-record.json").exists())
        with self.assertRaises(podverify.VerifyError):
            podverify.names_only(self.path, self.model())

    def test_a_failed_pass_keeps_the_last_record(self):
        podverify.verify(self.path, self.model())
        record = (self.job / "verify-record.json").read_text()
        self.path.write_text(self.path.read_text() + "\nEdited.\n", encoding="utf-8")
        with mock.patch.object(podnote, "validate", lambda text: ["bad"]), self.assertRaises(podverify.VerifyError):
            podverify.verify(self.path, self.model())
        self.assertEqual(record, (self.job / "verify-record.json").read_text())

    def test_the_log_alone_does_not_carry_a_correction(self):
        log = "> [!info]- Verification log\n> - Sachs → Sacks (name)\n"
        self.assertEqual({}, podverify.still_true({"Sachs": "Sacks"}, log))
        self.assertEqual({"Sachs": "Sacks"}, podverify.still_true({"Sachs": "Sacks"}, "Sacks spoke.\n" + log))

    def test_a_namesake_does_not_take_over_the_memory(self):
        podverify.verify(self.path, self.model())
        self.path.write_text(NOTE.replace("Ivo Sachs", "Ivo Sacks"), encoding="utf-8")
        podverify.verify(self.path, ScriptedModel({"Ivo Sacks": "Leeds cellist", "Quill Doubtful": ""}, {}))
        self.assertEqual("Lantern Labs founder", json.loads((self.root / "people.json").read_text())["Harbour Talk"]["Ivo Sacks"]["role"])

    def test_two_people_never_vouch_for_each_other(self):
        notes_ = "With Jon Marsh."
        found = people.check(["John Marsh", "Jon Marsh"], "", notes_, {},
                             ScriptedModel({"John Marsh": "Oxford historian", "Jon Marsh": "Oxford historian"}, {"John Marsh": "Jon Marsh"}),
                             wikipedia=lambda q, n: [], wiki_url=str, web=lambda q, n: [])
        self.assertEqual({}, people.fixes(found["people"]))

    def test_a_damaged_memory_is_read_past(self):
        (self.root / "people.json").write_text('{"Harbour Talk": {"Ivo Sacks": null, "Orla Kim": {"heard": null}}, "x": 3}')
        podverify.verify(self.path, self.model())
        self.assertIn("> Ivo Sacks defends", self.path.read_text())

    def test_names_only_twice_changes_nothing(self):
        podverify.verify(self.path, ScriptedModel({}, {}))
        podverify.names_only(self.path, self.model())
        once = self.path.read_text()
        self.assertEqual(0, podverify.names_only(self.path, self.model()))
        self.assertEqual(once, self.path.read_text())

    def test_names_only_needs_a_verified_note(self):
        with self.assertRaises(podverify.VerifyError):
            podverify.names_only(self.path, self.model())

    def test_names_only_on_a_verified_note(self):
        podverify.verify(self.path, ScriptedModel({}, {}))
        before = self.path.read_text()
        self.assertIn("Ivo Sachs", before)
        self.assertEqual(1, podverify.names_only(self.path, self.model()))
        text = self.path.read_text()
        self.assertIn("> [!quote] Ivo Sacks\n", text)
        self.assertEqual(1, text.count("## Names not confirmed"))
        self.assertEqual((-1, 0), podverify.verify(self.path, self.model()))      # still the verified note
        podverify.names_only(self.path, self.model())
        self.assertEqual(1, self.path.read_text().count("## Names not confirmed"))


if __name__ == "__main__":
    unittest.main()
