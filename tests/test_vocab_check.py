"""The audit-only vocabulary check: glossary, matching, places, report, and its place in front_half."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import vocab_check  # noqa: E402


def chunks(*texts):
    return [{"id": i + 1, "text": t} for i, t in enumerate(texts)]


def term(name, source="host", scope="episode", aliases=(), person=False):
    return {"name": name, "source": source, "scope": scope, "aliases": list(aliases), **({"person": True} if person else {})}


def by_name(report):
    return {item["name"]: item for item in report["terms"]}


class GlossaryTests(unittest.TestCase):

    def test_episode_names_then_approved_spellings_with_their_wrong_ones(self):
        terms = vocab_check.glossary_terms(
            [("Maya Lindqvist", "host"), ("Tidewatch", "show")],
            ["Tide watch => Tidewatch", "@Tidewatch => Maya Lindqvist", "!drop me", "Okafr* => Okafor*",
             "Rowan Elis => Rowan Ellis"],
            {"Calder Ruth": "Ruth Calder"})
        named = {t["name"]: t for t in terms}
        self.assertEqual(["Tide watch"], named["Tidewatch"]["aliases"])
        self.assertEqual("episode", named["Tidewatch"]["scope"])         # an episode name keeps its scope
        self.assertEqual("approved", named["Rowan Ellis"]["scope"])
        self.assertEqual(["Calder Ruth"], named["Ruth Calder"]["aliases"])
        self.assertNotIn("Okafor*", named)                               # a stem rule is not a spelling
        self.assertEqual(4, len(terms))

    def test_the_fingerprint_follows_the_glossary(self):
        a = vocab_check.glossary_terms([("Maya Lindqvist", "host")], [])
        b = vocab_check.glossary_terms([("Maya Lindqvist", "host"), ("Tidewatch", "show")], [])
        self.assertNotEqual(vocab_check.fingerprint(a), vocab_check.fingerprint(b))


class MatchingTests(unittest.TestCase):

    def test_matched_by_full_name_or_surname_case_and_accents_ignored(self):
        report = vocab_check.check(chunks("Welcome, I'm maya lindqvist.", "As Lindqvist said, Zoë O’Brien agreed."),
                                   [term("Maya Lindqvist"), term("Zoe OBrien", "credit")])
        named = by_name(report)
        self.assertEqual(("matched", 1, 1), (named["Maya Lindqvist"]["status"], named["Maya Lindqvist"]["matched"],
                                             named["Maya Lindqvist"]["surname_only"]))
        self.assertEqual("matched", named["Zoe OBrien"]["status"])

    def test_a_close_name_is_a_suspect_and_never_changed(self):
        text = "Today Ruth Kalder joins us. Kalder argues the tide turns."
        given = chunks(text)
        report = vocab_check.check(given, [term("Ruth Calder", "show notes", person=True)])
        item = by_name(report)["Ruth Calder"]
        self.assertEqual("suspect", item["status"])
        self.assertEqual({"ruth kalder": 1, "kalder": 1}, {s["text"]: s["count"] for s in item["suspects"]})
        self.assertEqual(text, given[0]["text"])                         # report only

    def test_a_coined_one_word_name_is_found_in_lower_case(self):
        report = vocab_check.check(chunks("welcome to tidewach, and the harbour"), [term("Tidewatch", "show")])
        self.assertEqual(["tidewach"], [s["text"] for s in by_name(report)["Tidewatch"]["suspects"]])

    def test_ordinary_words_and_word_forms_are_not_suspects(self):
        report = vocab_check.check(
            chunks("He ran faster than Indian ships, and are going home; the harbour is busy. Rowan said so."),
            [term("Ruth Foster"), term("India", "title"), term("Arsenio Dominguez", "credit"), term("Rowan Ellis")])
        named = by_name(report)
        self.assertEqual([], named["Ruth Foster"]["suspects"])           # lower-case surname alone: an ordinary word
        self.assertEqual("not_observed", named["India"]["status"])       # "Indian": another form, not a misspelling
        self.assertEqual("not_observed", named["Arsenio Dominguez"]["status"])
        self.assertEqual("not_observed", named["Rowan Ellis"]["status"])  # a first name alone proves nothing

    def test_an_approved_spelling_reports_only_its_known_wrong_one(self):
        terms = [term("Tidewatch", "names.txt", "approved", ["Tide watch"]), term("Northwind Capital", "names.txt", "approved")]
        report = vocab_check.check(chunks("This is Tide watch. Northwind Capitol says hello."), terms)
        named = by_name(report)
        self.assertEqual("suspect", named["Tidewatch"]["status"])
        self.assertIn("approved rule", named["Tidewatch"]["suspects"][0]["why"])
        self.assertNotIn("Northwind Capital", named)                     # no fuzzy look for a global spelling
        quiet = vocab_check.check(chunks("Nothing about it."), terms)
        self.assertEqual([], quiet["terms"])

    def test_a_word_close_to_two_names_is_a_conflict(self):
        report = vocab_check.check(chunks("Then Marten spoke."), [term("Ana Martin"), term("Ola Marton")])
        named = by_name(report)
        self.assertEqual("conflict", named["Ana Martin"]["status"])
        self.assertEqual(["Ola Marton"], named["Ana Martin"]["conflicts_with"])

    def test_a_full_name_is_one_occurrence_and_a_shared_surname_names_neither(self):
        report = vocab_check.check(chunks("Maya Lindqvist spoke. Lindqvist agreed. Lindqvist again."),
                                   [term("Maya Lindqvist"), term("Erik Lindqvist", "show notes", person=True)])
        named = by_name(report)
        self.assertEqual((1, 0), (named["Maya Lindqvist"]["matched"], named["Maya Lindqvist"]["surname_only"]))
        self.assertEqual("not_observed", named["Erik Lindqvist"]["status"])

    def test_every_occurrence_of_a_suspect_spelling_is_counted(self):
        report = vocab_check.check(chunks("Kalder said. Then Kalder. And Kalder."), [term("Ruth Calder")])
        self.assertEqual(3, by_name(report)["Ruth Calder"]["suspects"][0]["count"])

    def test_a_lower_case_ordinary_word_is_not_a_surname(self):
        report = vocab_check.check(chunks("We need more green energy."), [term("Alice Green")])
        self.assertEqual("not_observed", by_name(report)["Alice Green"]["status"])
        report = vocab_check.check(chunks("Green said so."), [term("Alice Green")])
        self.assertEqual(1, by_name(report)["Alice Green"]["surname_only"])

    def test_a_name_the_notes_give_once_is_matched_by_its_full_name_only(self):
        report = vocab_check.check(chunks("Calder disagreed. Then Kalder spoke, and Ruth Kalder."),
                                   [term("Ruth Calder", "notes, once", person=True), term("Ruth Moss", "show notes", person=True)])
        item = by_name(report)["Ruth Calder"]
        self.assertEqual((0, ["ruth kalder"]), (item["surname_only"], [s["text"] for s in item["suspects"]]))

    def test_a_name_is_never_pieced_together_across_windows(self):
        given = [{"id": 1, "text": "Our next guest is Ruth"}, {"id": 3, "text": "Kalder published. Ruth Calder too."}]
        item = by_name(vocab_check.check(given, [term("Ruth Calder")]))["Ruth Calder"]
        self.assertEqual(1, item["matched"])
        self.assertNotIn("ruth kalder", [s["text"] for s in item["suspects"]])
        self.assertEqual("[kalder] published ruth calder too", item["suspects"][0]["places"][0]["context"])

    def test_an_approved_rule_never_flags_its_own_right_spelling(self):
        terms = vocab_check.glossary_terms([], ["Jean Luc => Jean-Luc", "York => New York"])
        named = {t["name"]: t for t in terms}
        self.assertEqual([], named["Jean-Luc"]["aliases"])           # the same words: nothing to tell apart
        report = vocab_check.check(chunks("We visited New York, then York."), terms)
        item = by_name(report)["New York"]
        self.assertEqual((1, 1), (item["matched"], item["suspects"][0]["count"]))   # only the separate York

    def test_a_correct_full_name_raises_no_suspect_against_itself(self):
        report = vocab_check.check(chunks("Martin Marton joined us."), [term("Martin Marton")])
        self.assertEqual("matched", by_name(report)["Martin Marton"]["status"])

    def test_places_after_the_fifth_are_left_out_and_said_so(self):
        report = vocab_check.check(chunks(" ".join(["Kalder said."] * 7)), [term("Ruth Calder")])
        found = by_name(report)["Ruth Calder"]["suspects"][0]
        self.assertEqual((7, 5, True), (found["count"], len(found["places"]), found["places_truncated"]))

    def test_a_possessive_is_the_name(self):
        report = vocab_check.check(chunks("Ruth Calder's book and Kestrel’s List."), [term("Ruth Calder"), term("Kestrel's List", "show")])
        self.assertEqual({"matched"}, {t["status"] for t in report["terms"]})

    def test_an_organisation_from_the_notes_has_no_surname(self):
        terms = vocab_check.glossary_terms([("Northwind Capital", "show notes"), ("Ruth Calder", "show notes")], [],
                                           people={"Ruth Calder"})
        report = vocab_check.check(chunks("Capital flows. Calder agreed."), terms)
        named = by_name(report)
        self.assertEqual("not_observed", named["Northwind Capital"]["status"])
        self.assertEqual(1, named["Ruth Calder"]["surname_only"])

    def test_a_shared_surname_raises_no_suspect_for_either(self):
        report = vocab_check.check(chunks("Then Kalder spoke."), [term("Ruth Calder"), term("Ann Calder", "credit")])
        self.assertEqual({"not_observed"}, {t["status"] for t in report["terms"]})

    def test_an_empty_spelling_is_no_term(self):
        self.assertEqual([], vocab_check.glossary_terms([("…", "show")], ["!? => ...", "x => ''"]))

    def test_summary_counts_every_status(self):
        report = vocab_check.check(chunks("Maya Lindqvist here."), [term("Maya Lindqvist"), term("Daniel Okafor")])
        self.assertEqual(1, report["summary"]["matched"])
        self.assertEqual(1, report["summary"]["not_observed"])
        self.assertEqual(vocab_check.SCHEMA_VERSION, report["schema_version"])


class PlaceTests(unittest.TestCase):

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / "asr").mkdir(parents=True)
        plan = {"windows": [{"sequence": 1, "start_ms": 0, "end_ms": 600000},
                            {"sequence": 2, "start_ms": 600000, "end_ms": 1200000},
                            {"sequence": 3, "start_ms": 1200000, "end_ms": 1800000}]}
        (self.root / "asr" / "window-plan-v1.json").write_text(json.dumps(plan))

    def test_the_window_by_its_id_its_span_and_the_words_around(self):
        places = vocab_check.places_for(self.root)
        self.assertEqual({1, 2, 3}, set(places))
        given = [{"id": 1, "text": "One two three Kalder once."},
                 {"id": 3, "text": "Hello there all, Ruth Kalder speaks now."}]     # window 2 was silent
        report = vocab_check.check(given, [term("Ruth Calder")], places)
        found = {p["window"]: p for s in by_name(report)["Ruth Calder"]["suspects"] for p in s["places"]}
        self.assertEqual((1200.0, 1800.0), (found[3]["start_s"], found[3]["end_s"]))
        self.assertEqual("hello there all [ruth kalder] speaks now", found[3]["context"])
        self.assertEqual("one two three [kalder] once", found[1]["context"])   # never runs into the next window
        lines = vocab_check.report_lines(report)
        self.assertIn("window 3 (20:00–30:00): …hello there all [ruth kalder] speaks now…", lines[1])

    def test_no_plan_gives_no_places(self):
        self.assertEqual({}, vocab_check.places_for(self.root / "missing"))
        report = vocab_check.check(chunks("Ruth Kalder."), [term("Ruth Calder")])
        self.assertEqual(1, report["terms"][0]["suspects"][0]["places"][0]["window"])


class PipelineTests(unittest.TestCase):
    """podnote.vocabulary_check: written beside the transcript, summarised in the log, never fatal."""

    def setUp(self):
        import podnote
        from unittest import mock
        self.podnote = podnote
        self.logged = []
        patcher = mock.patch.object(podnote, "log", self.logged.append)
        patcher.start()
        self.addCleanup(patcher.stop)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / "asr").mkdir()

    def test_writes_the_report_and_logs_one_line(self):
        (self.root / "asr" / "transcript-v1.json").write_text(json.dumps(
            {"model": "m", "chunks": chunks("Welcome to Tidewach. Ruth Kalder is here, and Ruth Kalder again.")}))
        metadata = {"show": "Tidewatch: Notes from the Harbour", "episode": "Ruth Calder on tides",
                    "episode_description": "Ruth Calder joins. Ruth Calder explains."}
        report = self.podnote.vocabulary_check(self.root, metadata, "en")
        saved = json.loads((self.root / "asr" / vocab_check.REPORT).read_text())
        self.assertEqual(report, saved)
        self.assertEqual({"Ruth Calder", "Tidewatch"}, {t["name"] for t in saved["terms"] if t["status"] == "suspect"})
        self.assertTrue(self.logged[-1].startswith("Vocabulary check (m): "))

    def test_a_broken_module_is_logged_and_the_episode_goes_on(self):
        from unittest import mock
        (self.root / "asr" / "transcript-v1.json").write_text(json.dumps({"chunks": chunks("Hello.")}))
        with mock.patch.dict(sys.modules, {"vocab_check": None}):          # import fails
            self.assertIsNone(self.podnote.vocabulary_check(self.root, {"show": "Tidewatch"}, "en"))
        self.assertIn("vocabulary check skipped", self.logged[-1])

    def test_a_language_without_spaces_is_not_checked(self):
        (self.root / "asr" / "transcript-v1.json").write_text(json.dumps({"chunks": chunks("東京の話")}))
        self.assertIsNone(self.podnote.vocabulary_check(self.root, {"show": "東京"}, "ja"))
        self.assertIn("without spaces", self.logged[-1])
        self.assertFalse((self.root / "asr" / vocab_check.REPORT).exists())

    def test_a_failure_is_logged_and_the_episode_goes_on(self):
        self.assertIsNone(self.podnote.vocabulary_check(self.root, {"show": "Tidewatch"}, "en"))   # no transcript
        self.assertIn("vocabulary check skipped", self.logged[-1])
        self.assertFalse((self.root / "asr" / vocab_check.REPORT).exists())


class CommandTests(unittest.TestCase):

    def test_prints_a_saved_report(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "asr").mkdir()
            report = vocab_check.check(chunks("Maya Lindqvist."), [term("Maya Lindqvist"), term("Daniel Okafor")], model="m")
            (Path(folder) / "asr" / vocab_check.REPORT).write_text(json.dumps(report))
            self.assertEqual(0, vocab_check.main([folder]))
            self.assertEqual(1, vocab_check.main([str(Path(folder) / "nothing")]))
            self.assertEqual(2, vocab_check.main([]))


if __name__ == "__main__":
    unittest.main()
