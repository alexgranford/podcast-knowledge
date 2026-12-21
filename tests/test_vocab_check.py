"""The vocabulary check: glossary, matching, places, fixes and suggestions, report, and its place in podnote."""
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

    def test_a_close_name_is_a_suspect_and_the_chunks_given_are_never_changed(self):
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
            [term("Ruth Foster"), term("India", "title"), term("Anselmo Dorrance", "credit"), term("Rowan Ellis")])
        named = by_name(report)
        self.assertEqual([], named["Ruth Foster"]["suspects"])           # lower-case surname alone: an ordinary word
        self.assertEqual("not_observed", named["India"]["status"])       # "Indian": another form, not a misspelling
        self.assertEqual("not_observed", named["Anselmo Dorrance"]["status"])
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


def fix(text, terms, language="en"):
    given = chunks(text)
    report = vocab_check.check(given, terms, language=language)
    return report, vocab_check.fixed_chunks(given, report["fixes"])[0]["text"]


class FixTests(unittest.TestCase):
    """What is fixed in the copy the note is written from, and what is only suggested to the note model."""

    def test_a_capitalised_misspelling_of_a_full_name_is_fixed_keeping_the_possessive(self):
        report, text = fix("Today Ruth Kalder joins us. Ruth Kalder's view is clear.", [term("Ruth Calder", "show notes", person=True)])
        self.assertEqual("Today Ruth Calder joins us. Ruth Calder's view is clear.", text)
        self.assertEqual(["Ruth Kalder", "Ruth Kalder"], [f["from"] for f in report["fixes"]])   # the 's stays as said
        self.assertEqual("a misspelling of the full name", report["fixes"][0]["why"])

    def test_a_show_name_of_several_words_is_fixed_and_an_approved_spelling_in_any_case(self):
        _, text = fix("Welcome to Harbour Tolk Weekly. Find tide watch online.",
                      [term("Harbour Talk Weekly", "show"), term("Tidewatch", "names.txt", "approved", ["Tide watch"])])
        self.assertEqual("Welcome to Harbour Talk Weekly. Find Tidewatch online.", text)

    def test_a_one_word_name_is_only_suggested(self):
        report, text = fix("Honey is sweet. Welcome to Tidewach.", [term("Money", "show"), term("Tidewatch", "show")])
        self.assertEqual("Honey is sweet. Welcome to Tidewach.", text)
        self.assertEqual({"honey", "tidewach"}, {s["text"] for s in report["suggestions"]})

    def test_another_person_with_a_like_name_is_not_fixed(self):
        _, text = fix("Ruth Carter published the study.", [term("Ruth Calder", "host")])
        self.assertEqual("Ruth Carter published the study.", text)

    def test_a_name_also_spelled_right_is_not_fixed_elsewhere(self):
        _, text = fix("Mark Kearnan and Mark Carnan spoke.", [term("Mark Carnan", "show notes", person=True)])
        self.assertEqual("Mark Kearnan and Mark Carnan spoke.", text)

    def test_a_run_across_punctuation_a_hyphen_or_a_possessive_is_not_fixed(self):
        for said in ("I met Ruth. Kalder said hi.", "Ruth, Kalder said hi.", "Ruth Kalder-Smith said hi.",
                     "Ruth Kalder\u2011Smith said hi.", "Smith\u2011Ruth Kalder said hi.", "Ruth Kalder2 said hi.",
                     "Ruth Kalder/Smith said hi.", "Ruth Kalder_ said hi.", "Ruth's Kalder report.", "The Ruth Kalders came."):
            with self.subTest(said):
                self.assertEqual(said, fix(said, [term("Ruth Calder", "show notes", person=True)])[1])

    def test_quotes_and_possessives_stay_outside_the_fix(self):
        terms = [term("Ruth Calder", "show notes", person=True)]
        self.assertEqual("He said ‘Ruth Calder’ was there.", fix("He said ‘Ruth Kalder’ was there.", terms)[1])
        self.assertEqual("Ruth Calder'S view.", fix("Ruth Kalder'S view.", terms)[1])
        self.assertEqual("Welcome to Kestrel's Harbour.",
                         fix("Welcome to Kestral's Harbour.", [term("Kestrel's Harbour", "show")])[1])
        self.assertEqual("They called it ‘Ruth Calder’s’.", fix("They called it ‘Ruth Kalder’s’.", terms)[1])
        self.assertEqual("Ruth's O'Brian report.", fix("Ruth's O'Brian report.", [term("Ruth O'Brien", "host")])[1])
        approved = vocab_check.glossary_terms([], ["Kalder => Calder"])
        self.assertEqual("They called it 'Calder'.", fix("They called it 'Kalder'.", approved)[1])
        self.assertEqual("‘Calder’s’ book", fix("‘Kalder’s’ book", approved)[1])

    def test_an_approved_rule_fixes_only_its_own_spelling(self):
        self.assertEqual("The well is deep.", fix("The well is deep.", vocab_check.glossary_terms([], ["We'll => Wheel"]))[1])
        self.assertEqual("Kestral arrived.", fix("Kestral arrived.", vocab_check.glossary_terms([], ["Kestral's => Kestrel's"]))[1])
        self.assertEqual("Kestrel's arrived.", fix("Kestral's arrived.", vocab_check.glossary_terms([], ["Kestral's => Kestrel's"]))[1])

    def test_an_approved_rule_writes_its_own_right_spelling(self):
        terms = vocab_check.glossary_terms([("Zoe Obrien", "credit")], ["Zoy Obrien => Zoë O'Brien"])
        self.assertEqual("Zoë O'Brien spoke.", fix("Zoy Obrien spoke.", terms)[1])
        both = vocab_check.glossary_terms([], ["Kalder => Calder", "kalder => Kolder"])
        report, text = fix("Kalder spoke.", both)                              # two rules disagree: neither
        self.assertEqual(("Kalder spoke.", []), (text, report["fixes"]))

    def test_an_approved_rule_that_does_not_match_as_written_is_not_suggested_either(self):
        report, _ = fix("The well is deep.", vocab_check.glossary_terms([], ["We'll => Wheel"]))
        self.assertEqual(([], []), (report["fixes"], report["suggestions"]))
        report, _ = fix("Kestral arrived.", vocab_check.glossary_terms([], ["Kestral's => Kestrel's"]))
        self.assertEqual(([], []), (report["fixes"], report["suggestions"]))

    def test_every_approved_spelling_counts_whatever_the_order(self):
        for rules in (["We'll => Wheel", "Well => Wheel"], ["Well => Wheel", "We'll => Wheel"]):
            terms = vocab_check.glossary_terms([], rules)
            self.assertEqual("Wheel. Wheel.", fix("Well. We'll.", terms)[1])

    def test_two_approved_rules_on_one_stretch_fix_neither(self):
        terms = vocab_check.glossary_terms([("Ruth Calder", "host")], ["Ruth Kalder => Ruth Calder", "Kalder => Ruth Calder"])
        self.assertEqual("Ruth Kalder spoke.", fix("Ruth Kalder spoke.", terms)[1])

    def test_an_unspaced_dash_is_an_interruption_not_a_join(self):
        self.assertEqual("Ruth Calder—she said", fix("Ruth Kalder—she said", [term("Ruth Calder", "host")])[1])

    def test_a_quoted_name_counts_as_capitalised(self):
        terms = [term("Ruth Calder", "host")]
        self.assertEqual("Ruth Kalder spoke. Later, 'Calder' disagreed.",
                         fix("Ruth Kalder spoke. Later, 'Calder' disagreed.", terms)[1])   # spelled right too
        self.assertEqual("He said 'Ruth Calder' spoke.", fix("He said 'Ruth Kalder' spoke.", terms)[1])

    def test_a_long_web_address_is_protected_whole(self):
        url = "https://example.org/" + "x" * 420 + "?guest=Kalder"
        report, text = fix("See " + url, vocab_check.glossary_terms([], ["Kalder => Calder"]))
        self.assertEqual(("See " + url, [], []), (text, report["fixes"], report["suggestions"]))
        self.assertEqual([], vocab_check.suggestions_for("See " + url, [{"text": "kalder", "may_be": ["Calder"], "count": 1}]))

    def test_a_part_with_only_a_split_word_gets_no_suggestion(self):
        self.assertEqual([], vocab_check.suggestions_for("The label reads Kalder½.", [{"text": "kalder1", "may_be": ["x"], "count": 1}]))

    def test_an_approved_occurrence_elsewhere_does_not_hide_a_conflict(self):
        terms = vocab_check.glossary_terms([("Ruth Calder", "host"), ("Ruth Kolder", "credit")], ["Ruth Kalder's => Ruth Calder"])
        for said in ("Ruth Kalder's introduction. Ruth Kalder spoke.", "Ruth Kalder spoke. Ruth Kalder's introduction."):
            report, text = fix(said, terms)
            self.assertIn("Ruth Kalder spoke", text)
            self.assertNotIn("Kolder", text)

    def test_an_approved_possessive_is_written_once(self):
        cases = (("Kestral => Kestrel", "Kestral's opening.", "Kestrel's opening."),
                 ("Kestral => Kestrel's", "Kestral's opening.", "Kestrel's opening."),
                 ("Kestral's => Kestrel's", "Kestral's opening.", "Kestrel's opening."),
                 ("Kestral's => Kestrel", "Kestral's opening.", "Kestrel opening."),
                 ("Kestral => Kestrel's", "They called it ‘Kestral’s’.", "They called it ‘Kestrel's’."))
        for rule, said, expected in cases:
            with self.subTest(rule=rule, said=said):
                self.assertEqual(expected, fix(said, vocab_check.glossary_terms([], [rule]))[1])

    def test_a_suggestion_is_given_only_where_its_written_form_occurs(self):
        report, _ = fix("We'll-known is printed there. The well is deep.", vocab_check.glossary_terms([], ["We'll => Wheel"]))
        names = [t["name"] for t in report["terms"]]
        self.assertEqual([], vocab_check.suggestions_for("The well is deep.", report["suggestions"], names))
        self.assertEqual(1, len(vocab_check.suggestions_for("We'll-known is printed.", report["suggestions"], names)))

    def test_forms_sharing_a_shorter_stem_are_one_word(self):
        self.assertTrue(vocab_check.same_stem("worked", "worker"))
        self.assertTrue(vocab_check.same_stem("realism", "realist"))
        self.assertEqual("Worked late.", fix("Worked late.", vocab_check.glossary_terms([], ["Worked => Worker"]))[1])

    def test_a_spaced_hyphen_still_joins(self):
        for said in ("Ruth Kalder -Smith spoke.", "Ruth Kalder - Smith spoke.", "Smith- Ruth Kalder spoke."):
            with self.subTest(said):
                self.assertEqual(said, fix(said, [term("Ruth Calder", "host")])[1])

    def test_the_published_copy_is_read_once(self):
        import hashlib
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "asr").mkdir()
            (root / "asr" / "transcript-v1.json").write_text('{"chunks": [{"text": "raw"}]}')
            data = b'{"chunks": [{"text": "fixed"}]}'
            sha = hashlib.sha256(data).hexdigest()
            vocab_check.note_copy(root, sha).write_bytes(data)
            (root / "note-record.json").write_text(json.dumps({"transcript_sha256": sha}))
            self.assertEqual("fixed", vocab_check.read_note_transcript(root)["chunks"][0]["text"])
            vocab_check.note_copy(root, sha).unlink()                          # pruned by a later note
            self.assertEqual("raw", vocab_check.read_note_transcript(root)["chunks"][0]["text"])

    def test_a_quotation_inside_a_name_run_is_not_its_apostrophe(self):
        terms = [term("Kestrel's Harbour", "show")]
        self.assertEqual("We visited ‘Kestral’ Harbour.", fix("We visited ‘Kestral’ Harbour.", terms)[1])
        self.assertEqual("We visited Kestrel's Harbour.", fix("We visited Kestral's Harbour.", terms)[1])

    def test_a_word_continued_by_a_mark_is_never_edited(self):
        terms = vocab_check.glossary_terms([], ["कमल => विमल"])
        report, text = fix("कमला आई।", terms, "hi")
        self.assertEqual(("कमला आई।", [], []), (text, report["fixes"], report["suggestions"]))
        self.assertEqual("विमल आई।", fix("कमल आई।", terms, "hi")[1])                  # on its own it is

    def test_a_possessive_suggestion_reaches_its_own_part(self):
        report, text = fix("Kalder's argument was persuasive.", [term("Ruth Calder", "host")])
        self.assertEqual(1, len(vocab_check.suggestions_for(text, report["suggestions"], ["Ruth Calder"])))
        report, text = fix("They called him 'Kalder'.", [term("Ruth Calder", "host")])
        self.assertEqual(1, len(vocab_check.suggestions_for(text, report["suggestions"], ["Ruth Calder"])))

    def test_each_written_form_keeps_its_own_names(self):
        terms = vocab_check.glossary_terms([], ["We'll => Wheel", "Well => Weald"])
        report = vocab_check.check(chunks("We'll-known.", "Well-known."), terms, language="en")
        found = vocab_check.suggestions_for("Well-known.", report["suggestions"], [t["name"] for t in report["terms"]])
        self.assertEqual([("well", ["Weald"])], [(s["form"], s["may_be"]) for s in found])

    def test_the_reason_follows_each_occurrence(self):
        terms = vocab_check.glossary_terms([("Ruth Calder", "host")], ["Ruth Kalder's => Ruth Calder"])
        report = vocab_check.check(chunks("Ruth Kalder's introduction. Ruth Kalder spoke."), terms, language="en")
        self.assertIn("or close", by_name(report)["Ruth Calder"]["suspects"][0]["why"])

    def test_a_right_name_split_across_windows_is_never_edited(self):
        for given, rule, expected in ((chunks("We flew to New", "York yesterday."), "York => New York", "We flew to New York yesterday."),
                                      (chunks("Our guest is Ruth", "Calder, who studies tides."), "Calder => Ruth Calder",
                                       "Our guest is Ruth Calder, who studies tides.")):
            report = vocab_check.check(given, vocab_check.glossary_terms([], [rule]), language="en")
            self.assertEqual(expected, " ".join(c["text"] for c in vocab_check.fixed_chunks(given, report["fixes"])))

    def test_an_article_alone_is_no_evidence(self):
        for said, name in (("The Guardian reported it.", "The Garden"), ("The Capitol was evacuated.", "The Capital")):
            with self.subTest(said):
                self.assertEqual(said, fix(said, [term(name, "show")])[1])

    def test_a_possessive_rule_is_suggested_only_where_its_possessive_is(self):
        terms = vocab_check.glossary_terms([], ["Kestral's => Kestrel's"])
        report = vocab_check.check(chunks("Kestral's-related work.", "Kestral arrived later."), terms, language="en")
        names = [t["name"] for t in report["terms"]]
        self.assertEqual([], vocab_check.suggestions_for("Kestral arrived later.", report["suggestions"], names))
        self.assertEqual(1, len(vocab_check.suggestions_for("Kestral's-related work.", report["suggestions"], names)))

    def test_one_rule_given_twice_is_one_owner(self):
        terms = vocab_check.glossary_terms([], ["Tide watch => Tidewatch"], {"tide watch": "Tidewatch"})
        report, text = fix("Welcome to tide watch.", terms)
        self.assertEqual("Welcome to Tidewatch.", text)
        self.assertEqual(1, by_name(report)["Tidewatch"]["suspects"][0]["count"])

    def test_overlapping_fixes_with_different_results_are_only_suggested(self):
        report, text = fix("Ruth Kalder spoke.", [term("Ruth Calder", "host"), term("Kolder", "names.txt", "approved", ["Kalder"])])
        self.assertEqual("Ruth Kalder spoke.", text)
        self.assertEqual({"ruth kalder", "kalder"}, {s["text"] for s in report["suggestions"]})

    def test_a_very_long_unspaced_chunk_is_checked_quickly(self):
        import time
        began = time.monotonic()
        vocab_check.check(chunks("x." * 10000, "." * 20000), [term("Ruth Calder", "host")], language="en")
        self.assertLess(time.monotonic() - began, 2)

    def test_a_surname_alone_or_a_lower_case_word_is_only_suggested(self):
        report, text = fix("Kalder argues. We sailed the ruth kalder route.",
                           [term("Ruth Calder", "show notes", person=True)])
        self.assertEqual("Kalder argues. We sailed the ruth kalder route.", text)
        self.assertEqual({"kalder": ["Calder (as in Ruth Calder)"], "ruth kalder": ["Ruth Calder"]},
                         {s["text"]: s["may_be"] for s in report["suggestions"]})

    def test_a_shortened_first_name_is_neither_fixed_nor_suggested(self):
        for said, name in (("I'm Josh Lindqvist, on X.", "Joshua Lindqvist"), ("Alex Lindqvist spoke.", "Alexa Lindqvist")):
            report, text = fix(said, [term(name, "show notes", person=True)])
            self.assertEqual(([], []), (report["fixes"], report["suggestions"]))

    def test_a_web_or_mail_address_is_left_alone(self):
        terms = vocab_check.glossary_terms([], ["Harbour Tolk => Harbour Talk"])
        self.assertEqual("Visit Harbour Talk now.", fix("Visit Harbour Tolk now.", terms)[1])    # otherwise fixed
        for said in ("Go to Harbour Tolk.co.uk now.", "Mail Harbour Tolk+news@mail.example now.",
                     "See https://example.org/?show=Harbour-Tolk now.", "Visit harbour-tolk.example now.",
                     "Visit https://example.org/news-Harbour-Tolk now."):
            with self.subTest(said):
                report, text = fix(said, terms)
                self.assertEqual((said, [], []), (text, report["fixes"], report["suggestions"]))

    def test_two_forms_of_one_word_are_not_a_misspelling_even_by_an_approved_rule(self):
        report, _ = fix("American Jewish leaders met.", [term("American Jews", "notes, once", person=True)])
        self.assertEqual(([], []), (report["fixes"], report["suggestions"]))
        for rule in (("Jewish", "Jews"), ("Indian", "India")):
            terms = vocab_check.glossary_terms([], [f"{rule[0]} => {rule[1]}"])
            report, text = fix(f"{rule[0]} researchers met.", terms)
            self.assertEqual(f"{rule[0]} researchers met.", text)

    def test_a_word_split_by_normalising_is_never_edited(self):
        report, text = fix("Welcome to Harbour Tolk½ now.", [term("Harbour Talk", "show")])
        self.assertEqual("Welcome to Harbour Tolk½ now.", text)

    def test_a_registry_stem_rule_is_no_spelling(self):
        terms = vocab_check.glossary_terms([], [], {"Okafr*": "Okafor*"})
        self.assertEqual([], terms)

    def test_a_name_spelled_as_another_listed_name_is_never_changed(self):
        report, text = fix("This has been the Harbour Book Club.",
                           [term("Harbor Book Club", "host"), term("Harbour Book Club", "show")])
        self.assertEqual("This has been the Harbour Book Club.", text)

    def test_a_word_close_to_two_names_is_only_suggested(self):
        report, text = fix("Thanks, Dana Kalder.", [term("Dana Calder", person=True), term("Dana Kolder", person=True)])
        self.assertEqual([], report["fixes"])
        self.assertEqual(["Dana Calder", "Dana Kolder"], sorted(report["suggestions"][0]["may_be"]))
        self.assertEqual(1, report["suggestions"][0]["count"])                 # one occurrence, two names

    def test_a_weak_name_from_the_notes_is_neither_fixed_nor_suggested(self):
        report, _ = fix("Are they Doubling Down here?", [term("Double Down", "notes, once")])
        self.assertEqual(([], []), (report["fixes"], report["suggestions"]))

    def test_a_title_word_is_suggested_not_fixed(self):
        report, _ = fix("Smart management of malaria matters.", [term("Malacca", "title")])
        self.assertEqual([], report["fixes"])

    def test_outside_the_fix_languages_only_approved_spellings_are_fixed(self):
        report, text = fix("Ruth Kalder und tide watch.", [term("Ruth Calder", "show notes", person=True),
                                                         term("Tidewatch", "names.txt", "approved", ["Tide watch"])], "de")
        self.assertEqual("Ruth Kalder und Tidewatch.", text)
        self.assertEqual(["ruth kalder"], [s["text"] for s in report["suggestions"]])

    def test_a_fix_whose_text_moved_is_skipped(self):
        stale = [{"chunk": 0, "start": 0, "end": 4, "from": "Ruth", "to": "X"}]
        self.assertEqual("Hello Ruth", vocab_check.fixed_chunks(chunks("Hello Ruth"), stale)[0]["text"])

    def test_suggestions_are_given_for_the_part_they_occur_in(self):
        suggestions = [{"text": "ruth kalder", "may_be": ["Ruth Calder"], "count": 2}, {"text": "kalder", "may_be": ["x"], "count": 1}]
        self.assertEqual(["ruth kalder", "kalder"], [s["text"] for s in vocab_check.suggestions_for("Then Ruth Kalder spoke.", suggestions)])
        self.assertEqual([], vocab_check.suggestions_for("Nothing here.", suggestions))
        self.assertEqual([], vocab_check.suggestions_for("See https://example.org/kalder now.", suggestions))
        self.assertEqual([], vocab_check.suggestions_for("Dan Kalder spoke.", suggestions[1:], ["Dan Kalder"]))

    def test_quotes_are_read_back_from_the_copy_the_published_note_was_written_from(self):
        import hashlib
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "asr").mkdir()
            raw = root / "asr" / "transcript-v1.json"
            raw.write_text("{}")
            self.assertEqual(raw, vocab_check.note_transcript(root))
            data = b'{"chunks": []}'
            sha = hashlib.sha256(data).hexdigest()
            copy = vocab_check.note_copy(root, sha)
            copy.write_bytes(data)
            self.assertEqual(raw, vocab_check.note_transcript(root))           # no note names it
            (root / "note-record.json").write_text(json.dumps({"transcript_sha256": sha}))
            self.assertEqual(copy, vocab_check.note_transcript(root))
            copy.write_text('{"chunks": [1]}')                                 # not the note's copy
            self.assertEqual(raw, vocab_check.note_transcript(root))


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
        fixed = self.podnote.corrected(json.loads((self.root / "asr" / "transcript-v1.json").read_text()), report)
        self.assertEqual("Welcome to Tidewach. Ruth Calder is here, and Ruth Calder again.", fixed["chunks"][0]["text"])
        self.assertEqual(2, fixed["vocabulary_fixes"])
        self.assertIn("Kalder", (self.root / "asr" / "transcript-v1.json").read_text())   # the transcript itself never changes
        sha = self.podnote.stage_note_transcript(self.root, fixed)
        (self.root / "note-record.json").write_text(json.dumps({"transcript_sha256": sha}))
        self.assertEqual(vocab_check.note_copy(self.root, sha), self.podnote.note_transcript(self.root))
        plain = json.loads((self.root / "asr" / "transcript-v1.json").read_text())
        sha = self.podnote.stage_note_transcript(self.root, plain)                      # a later note without fixes
        (self.root / "note-record.json").write_text(json.dumps({"transcript_sha256": sha}))
        self.podnote.prune_note_transcripts(self.root, sha)
        self.assertEqual([], list((self.root / "asr").glob("transcript-note-*.json")))
        self.assertEqual(self.root / "asr" / "transcript-v1.json", self.podnote.note_transcript(self.root))

    def test_a_skipped_check_removes_an_older_report(self):
        (self.root / "asr" / "transcript-v1.json").write_text(json.dumps({"chunks": chunks("東京の話")}))
        (self.root / "asr" / vocab_check.REPORT).write_text("{}")
        self.assertIsNone(self.podnote.vocabulary_check(self.root, {"show": "東京"}, "ja"))
        self.assertFalse((self.root / "asr" / vocab_check.REPORT).exists())

    def test_the_note_prompt_line_names_the_suggestions_in_this_part(self):
        line = self.podnote.misheard("We discussed the malaria route.", [{"text": "malaria", "may_be": ["Malacca"], "count": 1}])
        self.assertIn('"malaria" may be Malacca', line)
        self.assertIn("otherwise keep the word", line)
        self.assertEqual("", self.podnote.misheard("Nothing here.", [{"text": "malaria", "may_be": ["Malacca"], "count": 1}]))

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
