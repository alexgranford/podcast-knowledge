"""Vocabulary check: how a finished transcript spells the names this episode is likely to say, and the
misspellings safe to correct.

The report says, for each name in the episode's glossary, whether the transcript has it as spelled
(`matched`), has something close to it (`suspect`), has neither (`not_observed`, which does not mean the
name was dropped: it may simply not have been said), or has a word close to two names at once
(`conflict`). It serves every speech model alike, and matters most for one that cannot be given the
names before it transcribes (Cohere Transcribe 2).

The glossary (glossary_terms):
- the episode's names, as the ASR context is built from them (podnote.episode_names): hosts, credits,
  guests the show notes name, and the show's own short name; expected in this episode;
- approved spellings: names.txt rules ("Wrong => Right", for the episode's language; not stem rules
  with "*") and the show's registry name fixes. These are not expected in any one episode; they are
  reported only when the transcript has the right spelling or the known wrong one.

Matching is on words, case and accents ignored, a possessive dropped and other apostrophes removed
("Kestrel's" = "kestrel", "O'Brien" = "obrien"). A person counts as matched by the full name or the
surname alone (counted apart; a surname two people share names neither; a name the notes give only once
is matched by its full name only, since such names are often not people: "American Jews", "Shaking
Them"). A suspect is a word (or run of words, for a name of several words) that is close in spelling and
sound to the name: a known wrong spelling from an approved rule; else, for a capitalised word, a close
spelling or a similar sound with a fair spelling likeness; for a lower-case word (often an ordinary
word, as "malaria" for Malacca), at least five letters and either a very close spelling or both a similar
sound and a fair spelling likeness. A person's surname alone counts only when capitalised; another form
of the same word ("India", "Indian"; "Jews", "Jewish") never counts. These thresholds favour finding real
misspellings over a short list, so being a suspect is never enough to be fixed.

Fixes and suggestions (the report's `fixes` and `suggestions`). The transcript on disk never changes:
podnote makes the fixes in its own copy, writes the note from it, and keeps that copy with a written note
(asr/transcript-note-<fingerprint>.json, named in note-record.json; note_transcript reads it back for the
fact check and the digest). The report holds the latest check's proposed fixes and suggestions, not
necessarily those of the published note. Separately, and as before 6.7, names.txt and the registry's
rules are applied to the finished note's text as written (podnote.apply_names), unconditionally: they
are the user's own rules.
- **Fixed**, in any language written with spaces between words: an approved rule's known wrong spelling,
  as written (case, apostrophe glyph and spacing aside: "We'll" is not "well"). In English only (FIX_LANGUAGES;
  elsewhere names change form with grammar): a misspelling of a person's full name or of the show's name
  of two or more words, every word capitalised, as many words as the name, at least one word exactly the
  name's and every other close in spelling and sound or very close in spelling ("Ruth Kalder" -> Ruth
  Calder; "Ruth Carter" is another sound, so not), when the name is nowhere spelled right (two spellings
  may be two people) and the run is not a plural ("the Kalders").
- **Never fixed**: a word close to two names, or overlapping another fix with a different result; a run
  across punctuation, joined to another word by a hyphen or a slash ("Kalder-Smith"), with a digit or "_"
  glued to it ("Kalder2"), or with an
  apostrophe where the name has none ("Ruth's Kalder"). Quotation marks, and a possessive the name does
  not have, stay as said around the fix.
- **Suggested** to the note model, for the part of the transcript it appears in (at most SUGGEST per part,
  most frequent first; a run cut by a part boundary is not given): every other suspect (a one-word name,
  a lower-case word, "malaria" for Malacca; a surname alone; a title word), as "this may be that name".
  The model keeps the word unless the passage is about the name.
- **Neither**: a shortened first name ("Josh" for Joshua, "Alex" for Alexa), another form of the same
  word (even by an approved rule), a word in a web or mail address, a word that normalising splits in
  two ("Tolk½"), text spelled as another glossary name lists it, and a name the notes give once unless it
  looks like a person's.

Where: the first five places a suspect occurs (`places_truncated` says when there were more; `count` is
always the total) are each given as its window, the window's time span and a few words around it. Never a finer time: Qwen3-ASR gives one segment per window, and Cohere's segments tile the window
whatever was said, so neither says where a word was spoken.

Run on a job folder: `vocab_check.py <job folder>` prints the report (written as asr/vocab-check-v1.json
by podnote after transcription and again before the note is written).
"""
from __future__ import annotations

import difflib
import hashlib
import json
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
REPORT = "vocab-check-v1.json"
CLOSE = 0.8            # a spelling this close is a suspect on its own (capitalised words)
FAIR = 0.55            # a spelling this close, with a similar sound, is a suspect
NEAR = 0.85            # a lower-case word this close is a suspect whatever its sound ("tidewach")
MIN_LOWER = 5          # a lower-case suspect is at least this long ("sign" is not taken for Shahin)
MIN_TERM = 4           # a name word shorter than this is not looked for alone ("Li", "Ng")
PLACES = 5             # places kept per suspect spelling
CONTEXT = 6            # words either side of an occurrence in its excerpt
FIX_LANGUAGES = {"en"}  # names keep one form; where they change ending with grammar, only suggestions
NOTE_COPY = "transcript-note-{}.json"   # the corrected transcript a published note was written from, by fingerprint
ADDRESS = re.compile(r"://|@|www\.|\w\.[^\W\d_]{2}")     # what makes a run of non-spaces a web or mail address
HYPHENS = "-‐‑"        # a hyphen inside a name ("Ashworth-Lyle")
JOINS = HYPHENS + "/"  # what joins a run to another word ("Kalder-Smith", "Kalder/Smith"): no fix (a dash,
                       # "Kalder—she said", is an interruption, not a join)
NEAR_FIX = 0.85        # a differing word of a fixed name: this close, or the same sound
SUGGEST = 8            # suggestions given to the note model per part of the transcript
ENDINGS = {"s", "es", "n", "an", "ian", "ns", "ans", "ians", "i", "is", "ish", "al", "ally", "ly", "ed", "ing", "er", "ers", "ese",
           "ism", "ist", "ists", "ic", "ical", "ically", "y"}   # "India"/"Indian": a form, not a misspelling


def norm(text: str) -> str:
    """Case folded, accents and apostrophes removed: one spelling of each word for matching."""
    text = unicodedata.normalize("NFKD", str(text or ""))
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"(?<=\w)['’ʼ`][sS]\b", "", text)        # a possessive is the name ("Calder's", "Kestrel's")
    return re.sub(r"['’ʼ`]", "", text).casefold()


def web_spans(text: str) -> list[tuple[int, int]]:
    """Each web or mail address in a text, whole: the run of non-spaces it is in, however long."""
    return [m.span() for m in re.finditer(r"\S+", text) if ADDRESS.search(m.group())]


def joined_by_mark(text: str, start: int, end: int) -> bool:
    """Whether a matched word continues past its edges through a combining or spacing mark (a vowel sign
    in many scripts): then it is part of a longer word, never edited or suggested."""
    mark = lambda c: unicodedata.category(c).startswith("M")
    return (end < len(text) and mark(text[end])) or (start > 0 and mark(text[start - 1]))


def bare(token: str) -> str:
    """A written word without its outer quotes and possessive ("‘Kalder’s’" -> "kalder", "We'll" stays),
    as compared when a suggestion is given to a part."""
    token = re.sub(r"^['’ʼ]+", "", surface(token))
    return re.sub(r"(?:'s)?'?$", "", token) or token


def capitalised(token: str) -> bool:
    """Whether a word as written starts with a capital, an opening quote aside ("'Calder'")."""
    first = re.search(r"[^\W\d_]", token)
    return bool(first and first.group().isupper())


def words(text: str) -> list[str]:
    return re.findall(r"\w+", norm(text))


CODES = {**dict.fromkeys("bfpv", "1"), **dict.fromkeys("cgjkqsxz", "2"), **dict.fromkeys("dt", "3"),
         "l": "4", **dict.fromkeys("mn", "5"), "r": "6"}


def sound(word: str) -> str:
    """A rough sound key: the first letter's class and the next consonant classes (Soundex-like, but the
    first letter is coded too, so "Kanter" and "cantor" agree), at most three codes."""
    word = norm(word)
    first = {"c": "k", "q": "k", "z": "s", "x": "s", "j": "g", "w": "v", "y": "i", "e": "a", "i": "a",
             "o": "a", "u": "a"}.get(word[:1], word[:1])
    codes, last = [], CODES.get(word[:1], "")
    for letter in word[1:]:
        code = CODES.get(letter, "")
        if code and code != last:
            codes.append(code)
        if letter not in "hw":
            last = code
    return first + "".join(codes[:3])


def likeness(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def same_stem(a: str, b: str) -> bool:
    """Two forms of one word: one is the other plus an ending ("India", "Indian"), or both are one stem
    of at least three letters plus endings ("Jews", "Jewish")."""
    short, long = sorted((a, b), key=len)
    if long.startswith(short) and long[len(short):] in ENDINGS:
        return True
    stems = lambda w: {w} | {w[:-len(e)] for e in ENDINGS if w.endswith(e) and len(w) - len(e) >= 3}
    return bool(stems(a) & stems(b))                                   # "worked", "worker": work + ed, er


def close(candidate: str, target: str, capitalised: bool) -> bool:
    """Whether a transcript word (or run joined by spaces) reads as a misspelling of a name's word(s)."""
    if (candidate == target or len(candidate) < MIN_TERM or not target
            or not 0.6 <= len(candidate) / len(target) <= 1.67):
        return False
    if same_stem(candidate, target):
        return False                                   # another form of the same word ("India", "Indian")
    ratio = likeness(candidate, target)
    same_sound = sound(candidate)[:3] == sound(target)[:3] and len(sound(target)) >= 3   # first letter, two consonants
    if capitalised:
        return ratio >= CLOSE or (same_sound and ratio >= FAIR)
    return len(candidate) >= MIN_LOWER and ((same_sound and ratio >= FAIR) or ratio >= NEAR)


def one_window(tokens: list[tuple[str, bool, int]], start: int, width: int) -> bool:
    """Whether a run of words lies in one window: a name is never pieced together across windows."""
    return start + width <= len(tokens) and len({t[2] for t in tokens[start:start + width]}) == 1


def near(key: list[str], surname: str, tokens: list[tuple[str, bool, int]], i: int, person: bool) -> list[str]:
    """The misspellings of a name that start at token i (at most one). Word by word: a run as long as the
    name whose words are each the name's word or close to it, at least one of them not exact ("Sarah
    Hayter"); a person's surname alone when capitalised ("Hayter"); a one-word name, or a name of several
    words heard as one ("economics", "Kestrelslist"), also in lower case."""
    n = len(key)
    run = [t[0] for t in tokens[i:i + n]]
    if n >= 2 and len(run) == n and run != key and one_window(tokens, i, n) and all(
            w == k or (len(k) >= MIN_TERM and close(w, k, tokens[i + j][1])) for j, (w, k) in enumerate(zip(run, key))):
        return [" ".join(run)]
    word, capitalised = tokens[i][0], tokens[i][1]
    if surname and capitalised and word != surname and close(word, surname, True):
        return [word]
    if n == 1 and len(key[0]) >= MIN_TERM and close(word, key[0], capitalised):
        return [word]
    joined = "".join(key)
    if n >= 2 and not person and 0.75 <= len(word) / len(joined) <= 1.33 and close(word, joined, capitalised):
        return [word]
    return []


def glossary_terms(names: list[tuple[str, str]], rules: list[str], fixes: dict[str, str] | None = None,
                   people: set[str] | None = None) -> list[dict[str, Any]]:
    """The episode's glossary. names: (name, source) from podnote.vocabulary_names; rules: names.txt lines
    for the episode's language; fixes: the show's registry name fixes (wrong -> right); people: the names
    from the notes that look like people's."""
    terms: dict[str, dict[str, Any]] = {}
    for name, source in names:
        if words(name):
            terms.setdefault(norm(name), {"name": name, "source": source, "scope": "episode", "aliases": [],
                                          **({"person": True} if name in (people or set()) else {})})
    approved = [(wrong, right, "names.txt") for wrong, right in
                (tuple(part.strip() for part in line.split("=>", 1)) for line in rules
                 if "=>" in line and not line.startswith(("@", "!")))
                if words(wrong) and words(right) and "*" not in wrong + right]
    approved += [(wrong, right, "show fixes") for wrong, right in (fixes or {}).items()
                 if words(wrong) and words(right) and "*" not in wrong + right]       # a stem rule is no spelling
    for wrong, right, source in approved:
        term = terms.setdefault(norm(right), {"name": right, "source": source, "scope": "approved", "aliases": []})
        if words(wrong) == words(right):
            continue
        rights = term.setdefault("rights", {})           # each approved spelling's own right one
        said = surface(wrong)
        if said in rights and rights[said] != right:
            rights[said] = None                          # two rules disagree: neither is applied
        else:
            rights.setdefault(said, right)
        if said not in [surface(a) for a in term["aliases"]]:
            term["aliases"].append(wrong)
    return list(terms.values())


def reason(kinds: dict[tuple[int, int], str], starts: list[int], width: int, given: str) -> str:
    """Why a suspect spelling is one, from its occurrences: an approved rule's, close, or both."""
    found = {kinds.get((i, width)) for i in starts}
    if found == {"approved", "close"}:
        return "an approved rule's known wrong spelling, or close in spelling and sound"
    return "an approved rule's known wrong spelling" if found == {"approved"} else "close in spelling and sound" if found == {"close"} else given


def fingerprint(terms: list[dict[str, Any]]) -> str:
    return hashlib.sha256(json.dumps(terms, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def is_person(term: dict[str, Any]) -> bool:
    """Hosts and credits are people; a name from the notes only when the glossary marked it one (an
    organisation such as "Northwind Capital" has no surname to match alone)."""
    return term["source"] in ("host", "credit") or bool(term.get("person"))


def check(chunks: list[dict[str, Any]], terms: list[dict[str, Any]], places: dict[int, dict[str, Any]] | None = None,
          model: str = "", language: str = "") -> dict[str, Any]:
    """The report for a transcript's chunks (one per window with speech; a chunk's id is its window's
    sequence) against the glossary. places: each window's span by sequence (places_for); language: the
    episode's, which says whether misspellings may be fixed (FIX_LANGUAGES)."""
    tokens: list[tuple[str, bool, int]] = []           # (word, capitalised in the transcript, window number)
    spans: list[tuple[int, int, int, bool]] = []       # (chunk index, start, end in its text, in a web address)
    for index, chunk in enumerate(chunks):
        raw = unicodedata.normalize("NFC", str(chunk.get("text") or ""))   # fixes are placed in this form
        window = int(chunk.get("id") or index + 1)     # a chunk's id is its window's sequence
        web = web_spans(raw)
        for match in re.finditer(r"[\w'’ʼ]+", raw):
            parts = words(match.group())
            guarded = (len(parts) > 1 or any(a < match.end() and match.start() < b for a, b in web)
                       or joined_by_mark(raw, match.start(), match.end()))
            for part in parts:                         # several parts ("½") share one span: never edited
                tokens.append((part, capitalised(match.group()), window))
                spans.append((index, match.start(), match.end(), guarded))
    flat = [t[0] for t in tokens]
    at: dict[str, list[int]] = {}                      # each word's positions: exact and alias look-ups
    for i, w in enumerate(flat):
        at.setdefault(w, []).append(i)
    found: list[dict[str, Any]] = []
    owners: dict[tuple[int, int], list[str]] = {}      # a suspect span -> the names it is close to
    named: set[int] = set()                            # positions inside any name as spelled: never fixed
    surnames: dict[str, int] = {}
    for term in terms:
        if term["scope"] == "episode" and is_person(term) and len(words(term["name"])) >= 2:
            surnames[words(term["name"])[-1]] = surnames.get(words(term["name"])[-1], 0) + 1
    for term in terms:
        key = words(term["name"])
        n = len(key)
        surname = key[-1] if (is_person(term) and n >= 2 and len(key[-1]) >= MIN_TERM
                              and term["source"] != "notes, once") else ""     # a weak name: full runs only
        shared = surname and surnames.get(surname, 0) > 1    # two people's surname alone names neither
        anywhere = [i for i in at.get(key[0], []) if flat[i:i + n] == key]
        exact = [i for i in anywhere if one_window(tokens, i, n)]
        inside = {i + j for i in exact for j in range(n)}
        named |= {i + j for i in anywhere for j in range(n)}     # "New | York" across windows is never edited
        alone = [i for i, w in enumerate(flat)
                 if surname and not shared and w == surname and tokens[i][1] and i not in inside]   # "green" is no Green
        aliases = [words(a) for a in term["aliases"]]
        suspects: dict[str, list[int]] = {}
        why: dict[str, str] = {}
        kinds: dict[tuple[int, int], str] = {}         # each occurrence's own reason: approved or close
        for alias in aliases:
            for i in at.get(alias[0], []) if alias else []:
                if (alias and flat[i:i + len(alias)] == alias and one_window(tokens, i, len(alias))
                        and not any(i + j in inside for j in range(len(alias)))   # "York" inside "New York"
                        and approved_at(chunks, spans, i, len(alias), term) is not None):   # as written: "We'll" is no "well"
                    text = " ".join(alias)
                    if i not in suspects.get(text, []):
                        suspects.setdefault(text, []).append(i)
                    why[text] = "an approved rule's known wrong spelling"
                    kinds[(i, len(alias))] = "approved"
        if term["scope"] == "episode":                 # approved spellings: only their known wrong ones
            for i in range(len(flat)):
                if i in inside:                                # within a correct occurrence of this name
                    continue
                for found_text in near(key, "" if shared else surname, tokens, i, is_person(term)):
                    if (i, len(found_text.split())) not in kinds:       # an occurrence, not a spelling, is approved
                        suspects.setdefault(found_text, []).append(i)
                        why.setdefault(found_text, "close in spelling and sound")
                        kinds[(i, len(found_text.split()))] = "close"
            covered = {i + j for text, starts in suspects.items() if len(text.split()) > 1 for i in starts
                       for j in range(len(text.split()))}
            for text in [t for t in suspects if len(t.split()) == 1]:   # "Hayter" inside "Ruth Kalder": once
                suspects[text] = [i for i in suspects[text] if i not in covered or kinds.get((i, 1)) == "approved"]
                if not suspects[text]:
                    del suspects[text]
        for text, starts in suspects.items():
            for i in starts:
                if term["name"] not in owners.setdefault((i, len(text.split())), []):
                    owners[(i, len(text.split()))].append(term["name"])
        status = "matched" if exact or alone else "not_observed"
        if suspects:
            status = "suspect" if not (exact or alone) else "matched, with suspects"
        if term["scope"] == "approved" and status == "not_observed":
            continue                                   # an approved spelling this episode has no reason to say
        found.append({
            "name": term["name"], "source": term["source"], "scope": term["scope"], "status": status,
            "matched": len(exact), "surname_only": len(alone),
            "suspects": [{"text": text, "count": len(starts), "why": reason(kinds, starts, len(text.split()), why[text]),
                          "places": [where(tokens, i, len(text.split()), places) for i in starts[:PLACES]],
                          "places_truncated": len(starts) > PLACES}
                         for text, starts in sorted(suspects.items(), key=lambda item: -len(item[1]))],
            "_spans": [(i, len(text.split())) for text, starts in suspects.items() for i in starts],
            "_term": term, "_suspects": suspects, "_why": why, "_kinds": kinds,
        })
    for item in found:
        rivals = sorted({other for span in item.pop("_spans") for other in owners.get(span, [])} - {item["name"]})
        if rivals:
            item["status"] = "conflict"
            item["conflicts_with"] = rivals
    fixes, suggestions = corrections(found, tokens, spans, chunks, owners, places, language, named)
    summary = {status: sum(1 for item in found if item["status"] == status)
               for status in ("matched", "matched, with suspects", "suspect", "conflict", "not_observed")}
    return {"schema_version": SCHEMA_VERSION, "model": model, "glossary_sha256": fingerprint(terms),
            "summary": summary, "terms": found, "fixes": fixes, "suggestions": suggestions}


def placed(chunks: list[dict[str, Any]], spans: list[tuple[int, int, int, bool]], i: int, width: int,
           keep_possessive: bool) -> tuple[str, int, int]:
    """(chunk text, start, end) of a run as written: opening and closing quotes left out, and a
    possessive too unless kept ("‘Kalder’s’" -> "Kalder")."""
    chunk, start, end = spans[i][0], spans[i][1], spans[i + width - 1][2]
    raw = unicodedata.normalize("NFC", str(chunks[chunk].get("text") or ""))
    while start < end and raw[start] in "'’ʼ":
        start += 1
    tail = re.search(r"(['’ʼ][sS])?(['’ʼ])?$", raw[start:end])
    end -= len(tail.group(2) or "") + (0 if keep_possessive else len(tail.group(1) or ""))
    return raw, start, end


def approved_at(chunks: list[dict[str, Any]], spans: list[tuple[int, int, int, bool]], i: int, width: int,
                term: dict[str, Any]) -> tuple[int, int, str | None] | None:
    """Whether an approved rule's wrong spelling is written here as the rule writes it (case, apostrophe
    glyph and spacing aside): (start, end, its right spelling, None when two rules disagree), with or
    without a possessive after it (kept as said), else None."""
    rights = term.get("rights") or {surface(a): term["name"] for a in term.get("aliases", [])}
    raw, start, whole = placed(chunks, spans, i, width, True)
    _, _, bare = placed(chunks, spans, i, width, False)
    if start < whole and surface(raw[start:whole]) in rights:          # the rule's own spelling, possessive and all
        return start, whole, rights[surface(raw[start:whole])]
    if start < bare and surface(raw[start:bare]) in rights:
        right = rights[surface(raw[start:bare])]
        ends_possessive = bool(right and re.search(r"['’ʼ][sS]$", right))
        return start, whole if ends_possessive else bare, right    # "Kestral's" -> "Kestrel's", once
    return None


def shortened(word: str, name_word: str) -> bool:
    """A shortened first name, not a misspelling: "Josh" for Joshua, "Alex" for Alexa."""
    return word != name_word and name_word.startswith(word) and len(word) >= 2


def plural(word: str, name_word: str) -> bool:
    """A name with an ending added ("Kalders" for Calder): another word, perhaps the family or a plural."""
    return word.endswith("s") and not name_word.endswith("s") and likeness(word[:-1], name_word) > likeness(word, name_word)


def whole_run(text: str, parts: list[tuple[int, int, int, bool]], start: int, end: int) -> bool:
    """Whether the words of a run stand together as one name: only spaces or a hyphen between them, and
    nothing joining it to a word before or after ("Kalder-Smith", "Kalder/Smith" is another name)."""
    gaps = [text[a[2]:b[1]] for a, b in zip(parts, parts[1:])]
    before, after = text[:start].rstrip(" \t")[-1:], text[end:].lstrip(" \t")[:1]   # "Kalder -Smith" too
    return (all(re.fullmatch(rf"[ \t]+|[ \t]*[{re.escape(HYPHENS)}][ \t]*", gap) for gap in gaps)
            and not (before and before in JOINS) and not (after and after in JOINS))


def surface(text: str) -> str:
    """A spelling as written, compared loosely: case, apostrophe glyphs and the spacing or hyphen between
    words ignored, apostrophes kept ("We'll" is not "well")."""
    text = re.sub(r"[’ʼ`]", "'", unicodedata.normalize("NFC", text)).casefold()
    return " ".join(re.split(rf"[\s{re.escape(HYPHENS)}]+", text.strip()))


def apostrophes_agree(said: list[str], name: list[str]) -> bool:
    """Each word of the run has an apostrophe of the same kind as the name's word ("Ruth's O'Brian" is not
    Ruth O'Brien; "Kestral's" may be Kestrel's; "‘Kestral’ Harbour" is a quotation, not Kestrel's Harbour)."""
    def shape(word: str) -> str:              # possessive, closing quote, inside a name ("O'Brien"), none
        word = re.sub(r"[’ʼ]", "'", word)
        return "s" if re.search(r"'[sS]$", word) else "q" if word.endswith("'") else "i" if "'" in word else ""
    return len(said) == len(name) and all(shape(a) == shape(b) for a, b in zip(said, name))


FUNCTION_WORDS = {"a", "an", "the", "of", "and", "or", "in", "on", "at", "to", "for", "with", "by", "from"}


def strong(run: list[str], key: list[str]) -> bool:
    """Spelling evidence enough to fix a name, not only to suggest it: at least one word exactly the
    name's, and every other close in spelling and sound ("Sarah Hayter" for Sarah Haider), or very
    close in spelling ("Ask Rovan Anything" for Ask Rowan Anything). "Ruth Carter" is not Ruth Calder: another sound;
    "The Guardian" is not The Garden: "The" alone agrees."""
    differing = [(w, k) for w, k in zip(run, key) if w != k]
    informative = any(w == k and k not in FUNCTION_WORDS for w, k in zip(run, key))   # "The" alone is no evidence
    return (informative and all(
        (sound(w)[:3] == sound(k)[:3] and likeness(w, k) >= FAIR) or likeness(w, k) >= NEAR_FIX for w, k in differing))


def corrections(found: list[dict[str, Any]], tokens: list[tuple[str, bool, int]], spans: list[tuple[int, int, int, bool]],
                chunks: list[dict[str, Any]], owners: dict[tuple[int, int], list[str]],
                places: dict[int, dict[str, Any]] | None, language: str,
                named: set[int] | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Which suspects are fixed in the copy the note is written from, and which are only suggested to the
    note model (see the module's docstring). Takes the private fields check() left on each item. named:
    positions inside a glossary name spelled as listed (the registry may hold two spellings of one name,
    one of them wrong). Never fixed nor suggested: a shortened first name, another form of the same word,
    a word in a web or mail address, a listed name as spelled."""
    fixes: list[dict[str, Any]] = []
    seen: dict[str, set[tuple[int, int]]] = {}
    suggested: dict[str, dict[str, Any]] = {}
    for item in found:
        term, suspects, why, kinds = item.pop("_term"), item.pop("_suspects"), item.pop("_why"), item.pop("_kinds")
        key = words(term["name"])
        person = is_person(term)
        weak = term["source"] == "notes, once" and not term.get("person")    # often not a name at all
        for text, starts in suspects.items():
            run = text.split()
            width = len(run)
            aligned = width == len(key)
            stem = aligned and any(w != k and same_stem(w, k) for w, k in zip(run, key))
            name_words = re.findall(r"[\w'’ʼ]+", unicodedata.normalize("NFC", term["name"]))
            for i in starts:
                approved = kinds.get((i, width)) == "approved"
                nickname = not approved and person and aligned and width >= 2 and shortened(run[0], key[0])
                surname = not approved and width == 1 and len(key) > 1 and person      # "Hayter" for Calder alone
                shown = f"{term['name'].split()[-1]} (as in {term['name']})" if surname else term["name"]
                if nickname or stem or any(spans[i + j][3] or i + j in (named or set()) for j in range(width)):
                    continue
                chunk = spans[i][0]
                raw, start, end = placed(chunks, spans, i, width, bool(re.search(r"['’ʼ][sS]$", term["name"])))
                right = term["name"]
                if approved:                                   # as the rule writes it, to its own right spelling
                    found_at = approved_at(chunks, spans, i, width, term)
                    start, end, right = found_at if found_at else (start, start, None)
                said = raw[start:end]
                said_words = re.findall(r"[\w'’ʼ]+", said)
                letters = all(re.fullmatch(r"[^\W\d_]+(?:['’ʼ][^\W\d_]*)*", w) for w in said_words)   # "Kalder2": no name
                if len(owners.get((i, width), [])) <= 1 and chunk == spans[i + width - 1][0] and start < end and letters and (
                        whole_run(raw, [spans[i + j] for j in range(width)], start, end)) and (
                        (approved and right) or (
                        not approved and language in FIX_LANGUAGES and term["scope"] == "episode"
                        and (person or term["source"] == "show")
                        and aligned and width >= 2 and all(tokens[i + j][1] for j in range(width))
                        and not (item["matched"] or item["surname_only"])   # the name as spelled too: perhaps two people
                        and strong(run, key) and not plural(run[-1], key[-1])
                        and apostrophes_agree(said_words, name_words))):
                    fixes.append({"from": said, "to": right, "name": term["name"],
                                  "why": "an approved spelling" if approved else "a misspelling of the full name",
                                  "window": tokens[i][2], "chunk": chunk, "start": start, "end": end,
                                  "context": where(tokens, i, width, places)["context"], "_text": text, "_shown": shown,
                                  "_at": (i, width), "_form": form_of(said, approved, term)})
                elif not weak:
                    suggest(suggested, seen, text, shown, (i, width), form_of(raw[start:end] if start < end else text, approved, term))
    fixes.sort(key=lambda f: (f["chunk"], f["start"], -f["end"]))
    kept: list[dict[str, Any]] = []
    group: list[dict[str, Any]] = []
    for fix in fixes + [None]:                         # overlapping fixes with different results: none is made
        if fix is not None and group and fix["chunk"] == group[0]["chunk"] and fix["start"] < max(g["end"] for g in group):
            group.append(fix)
            continue
        if group:
            if len({(g["start"], g["end"], g["to"]) for g in group}) == 1:
                kept.append(group[0])
            else:
                for g in group:
                    suggest(suggested, seen, g["_text"], g["_shown"], g["_at"], g["_form"])
        group = [fix] if fix is not None else []
    for fix in kept:
        for key in ("_text", "_shown", "_at"):
            fix.pop(key)
    return kept, sorted(suggested.values(), key=lambda s: -s["count"])


def form_of(said: str, approved: bool, term: dict[str, Any]) -> str:
    """A suggestion's spelling as written, compared word by word: outer quotes and a possessive aside,
    except the possessive an approved rule's own wrong spelling has ("Kestral's => Kestrel's")."""
    found = re.findall(r"[\w'’ʼ]+", said)
    rights = term.get("rights") or {surface(a): term["name"] for a in term.get("aliases", [])}
    own = approved and surface(said) in rights and re.search(r"'s$", surface(said))
    return " ".join([bare(w) for w in found[:-1]] + ([surface(found[-1]).lstrip("'")] if own else [bare(found[-1])])) if found else ""


def suggest(suggested: dict[tuple[str, str], dict[str, Any]], seen: dict[tuple[str, str], set], text: str, shown: str,
            at: tuple[int, int], said: str) -> None:
    """Add one occurrence of a suspect to the suggestions: one per spelling as written (outer quotes and
    possessive aside), with the names it may be and how often it occurs; a part is given it only where
    that spelling occurs."""
    form = said or text
    entry = suggested.setdefault((text, form), {"text": text, "form": form, "may_be": [], "count": 0})
    if shown not in entry["may_be"]:
        entry["may_be"].append(shown)
    seen.setdefault((text, form), set()).add(at)
    entry["count"] = len(seen[(text, form)])


def fixed_chunks(chunks: list[dict[str, Any]], fixes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The chunks with the report's fixes made (a fix whose text is no longer where it was is skipped)."""
    out = [dict(chunk) for chunk in chunks]
    for fix in sorted(fixes, key=lambda f: (f["chunk"], f["start"]), reverse=True):
        if 0 <= fix["chunk"] < len(out):
            text = unicodedata.normalize("NFC", str(out[fix["chunk"]].get("text") or ""))
            if text[fix["start"]:fix["end"]] == fix["from"]:
                out[fix["chunk"]]["text"] = text[:fix["start"]] + fix["to"] + text[fix["end"]:]
    return out


def note_copy(root: Path, fingerprint: str) -> Path:
    return root / "asr" / NOTE_COPY.format(fingerprint[:16])


def read_note_transcript(root: Path) -> dict[str, Any]:
    """The transcript the published note was written from, read once ({} when there is none): the copy
    whose fingerprint the record names, from the very bytes checked, else the transcript itself."""
    raw = root / "asr" / "transcript-v1.json"
    try:
        wanted = json.loads((root / "note-record.json").read_text(encoding="utf-8")).get("transcript_sha256")
        data = note_copy(root, str(wanted or "")).read_bytes() if wanted else b""
        if wanted and hashlib.sha256(data).hexdigest() == wanted:
            return json.loads(data.decode("utf-8"))
    except (OSError, ValueError, AttributeError):
        pass
    try:
        return json.loads(raw.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def note_transcript(root: Path) -> Path:
    """The transcript the published note was written from, for reading quotes back (fact check, digest):
    the corrected copy kept with the note (note_copy, by the fingerprint in note-record.json), else the
    transcript itself. A copy is kept before the note is written and older ones removed only after the
    record names the new one, so a re-make that fails before its note is written leaves the note and its copy
    as they were."""
    raw = root / "asr" / "transcript-v1.json"
    try:
        wanted = json.loads((root / "note-record.json").read_text(encoding="utf-8")).get("transcript_sha256")
        copy = note_copy(root, str(wanted or ""))
        if wanted and hashlib.sha256(copy.read_bytes()).hexdigest() == wanted:
            return copy
    except (OSError, ValueError, AttributeError):
        pass
    return raw


def suggestions_for(part: str, suggestions: list[dict[str, Any]], names: list[str] | None = None) -> list[dict[str, Any]]:
    """The suggestions that occur in this part of the transcript (at most SUGGEST): their words and their
    spelling as written at the same place, not in a web or mail address, not a word that normalising
    splits or a mark continues, and not inside a listed name spelled as listed (names), as the check does.
    A run cut by the part's edge is not in it."""
    part = unicodedata.normalize("NFC", part)
    for a, b in reversed(web_spans(part)):
        part = part[:a] + " | " + part[b:]
    flat: list[str] = []
    written: list[str] = []
    owned: list[str] = []
    for match in re.finditer(r"[\w'’ʼ]+|\|", part):
        parts = words(match.group())
        whole = len(parts) == 1 and not joined_by_mark(part, match.start(), match.end())
        flat.append(parts[0] if whole else "|")
        written.append(bare(match.group()) if whole else "|")
        owned.append(surface(match.group()).lstrip("'").rstrip("'") if whole else "|")   # possessive kept
    guarded = set()
    for name in names or []:
        key = words(name)
        for i in range(len(flat) - len(key) + 1):
            if key and flat[i:i + len(key)] == key:
                guarded.update(range(i, i + len(key)))

    def there(s: dict[str, Any]) -> bool:
        key, form = s["text"].split(), (s.get("form") or s["text"]).split()
        same = lambda i: all((owned if re.search(r"'s$", f) else written)[i + j] == f for j, f in enumerate(form))
        return any(flat[i:i + len(key)] == key and len(form) == len(key) and same(i)
                   and not any(j in guarded for j in range(i, i + len(key))) for i in range(len(flat)))
    return [s for s in suggestions if there(s)][:SUGGEST]


def where(tokens: list[tuple[str, bool, int]], start: int, width: int,
          places: dict[int, dict[str, Any]] | None) -> dict[str, Any]:
    """Where an occurrence is: its window, the window's span when the plan gives it, and a few words
    around it. Never a finer time: segment times are not trusted (Cohere's tile the window whatever was
    said; Qwen3-ASR gives one per window), so the excerpt is what lets a person find it."""
    window = tokens[start][2]
    place = (places or {}).get(window, {})
    out: dict[str, Any] = {"window": window}
    if "start_s" in place:
        out.update(start_s=place["start_s"], end_s=place["end_s"])
    before = [t[0] for t in tokens[max(0, start - CONTEXT):start] if t[2] == window]
    after = [t[0] for t in tokens[start + width:start + width + CONTEXT] if t[2] == window]
    out["context"] = " ".join(before + ["[" + " ".join(t[0] for t in tokens[start:start + width]) + "]"] + after)
    return out


def places_for(root: Path) -> dict[int, dict[str, Any]]:
    """Each window's time span, by its sequence, from the window plan ({} without one)."""
    try:
        plan = json.loads((root / "asr" / "window-plan-v1.json").read_text(encoding="utf-8"))
        return {int(w["sequence"]): {"start_s": round(int(w["start_ms"]) / 1000, 1), "end_s": round(int(w["end_ms"]) / 1000, 1)}
                for w in plan.get("windows") or []}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def clock(seconds: float) -> str:
    seconds = int(seconds)
    return f"{seconds // 3600}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}" if seconds >= 3600 else f"{seconds // 60}:{seconds % 60:02d}"


def place_text(place: dict[str, Any]) -> str:
    span = f" ({clock(place['start_s'])}–{clock(place['end_s'])})" if "start_s" in place else ""
    return f"window {place['window']}{span}: …{place.get('context', '')}…"


def report_lines(report: dict[str, Any]) -> list[str]:
    """The report for a person: one line per name worth a look, then the names not heard."""
    lines = [f"Vocabulary check ({report.get('model') or 'unknown model'}): "
             + ", ".join(f"{count} {status}" for status, count in report["summary"].items() if count)
             + (f"; {len(report['fixes'])} to fix" if report.get("fixes") else "")
             + (f"; {len(report['suggestions'])} to suggest" if report.get("suggestions") else "")]
    for item in report["terms"]:
        if item["status"] in ("matched", "not_observed"):
            continue
        heard = "; ".join(f"“{s['text']}” ×{s['count']}, first at {place_text(s['places'][0])}" for s in item["suspects"])
        extra = f"; also close to {', '.join(item['conflicts_with'])}" if item.get("conflicts_with") else ""
        lines.append(f"- {item['name']} [{item['source']}] {item['status']}, {item['matched']} as spelled"
                     + (f" (+{item['surname_only']} by surname)" if item.get("surname_only") else "") + f": {heard}{extra}")
    for fix in report.get("fixes") or []:
        lines.append(f"To fix in the note's copy: “{fix['from']}” → {fix['to']}, window {fix['window']}: …{fix['context']}…")
    if report.get("suggestions"):
        lines.append("To suggest to the note model (at most eight per part): " + "; ".join(
            f"“{s.get('form') or s['text']}” ×{s['count']} may be {' or '.join(s['may_be'])}" for s in report["suggestions"]))
    missing = [item["name"] for item in report["terms"] if item["status"] == "not_observed"]
    if missing:
        lines.append("Not heard (perhaps not said): " + ", ".join(missing))
    return lines


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: vocab_check.py <job folder>", file=sys.stderr)
        return 2
    path = Path(argv[0]) / "asr" / REPORT
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        print(f"no vocabulary check report at {path}: {error}", file=sys.stderr)
        return 1
    print("\n".join(report_lines(report)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
