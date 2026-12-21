"""Vocabulary check: an audit of how a finished transcript spells the names this episode is likely to say.

Report only. The transcript is never changed and nothing is corrected; the report says, for each name in
the episode's glossary, whether the transcript has it as spelled (`matched`), has something close to it
(`suspect`), has neither (`not_observed`, which does not mean the name was dropped: it may simply not
have been said), or has a word close to two names at once (`conflict`). It serves every speech model
alike, and matters most for one that cannot be given the names before it transcribes (Cohere Transcribe 2).

The glossary (glossary_terms):
- the episode's names, as the ASR context is built from them (podnote.episode_names): hosts, credits,
  guests the show notes name, and the show's own short name; expected in this episode;
- approved spellings: names.txt rules ("Wrong => Right", for the episode's language) and the show's
  registry name fixes. These are not expected in any one episode; they are reported only when the
  transcript has the right spelling or the known wrong one.

Matching is on words, case and accents ignored, apostrophes dropped ("Kestrel's" = "kestrels"). A person
counts as matched by the full name or the surname alone (counted apart; a surname two people share
names neither; a name the notes give only once is matched by its full name only, since such names are
often not people: "American Jews", "Shaking Them"). A suspect is a word (or run of words, for a
name of several words) that is close in spelling and sound to the name: a known wrong spelling from an
approved rule; else, for a capitalised word, a close spelling or a similar sound with a fair spelling
likeness; for a lower-case word (often an ordinary word, as "malaria" for Malacca), at least five letters
and either a very close spelling or both a similar sound and a fair spelling likeness. A person's surname
alone counts only when capitalised; another form of the same word ("India", "Indian") never counts. These thresholds favour finding real misspellings
over a short list: a suspect is for a person to look at, never a correction.

Where: the first five places a suspect occurs (`places_truncated` says when there were more; `count` is
always the total) are each given as its window, the window's time span and a few words around it. Never a finer time: Qwen3-ASR gives one segment per window, and Cohere's segments tile the window
whatever was said, so neither says where a word was spoken.

Run on a job folder: `vocab_check.py <job folder>` prints the report (written as asr/vocab-check-v1.json
by podnote after transcription).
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
ENDINGS = {"s", "es", "n", "an", "ian", "ns", "ans", "ians", "i", "is", "ish", "al", "ally", "ly", "ed", "ing", "er", "ers", "ese",
           "ism", "ist", "ists", "ic", "ical", "ically", "y"}   # "India"/"Indian": a form, not a misspelling


def norm(text: str) -> str:
    """Case folded, accents and apostrophes removed: one spelling of each word for matching."""
    text = unicodedata.normalize("NFKD", str(text or ""))
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"(?<=\w)['’ʼ`]s\b", "", text)        # a possessive is the name ("Calder's", "Kestrel's")
    return re.sub(r"['’ʼ`]", "", text).casefold()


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


def close(candidate: str, target: str, capitalised: bool) -> bool:
    """Whether a transcript word (or run joined by spaces) reads as a misspelling of a name's word(s)."""
    if (candidate == target or len(candidate) < MIN_TERM or not target
            or not 0.6 <= len(candidate) / len(target) <= 1.67):
        return False
    short, long = sorted((candidate, target), key=len)
    if long.startswith(short) and long[len(short):] in ENDINGS:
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
    approved += [(wrong, right, "show fixes") for wrong, right in (fixes or {}).items() if words(wrong) and words(right)]
    for wrong, right, source in approved:
        term = terms.setdefault(norm(right), {"name": right, "source": source, "scope": "approved", "aliases": []})
        if words(wrong) != words(right) and wrong not in term["aliases"]:
            term["aliases"].append(wrong)
    return list(terms.values())


def fingerprint(terms: list[dict[str, Any]]) -> str:
    return hashlib.sha256(json.dumps(terms, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def is_person(term: dict[str, Any]) -> bool:
    """Hosts and credits are people; a name from the notes only when the glossary marked it one (an
    organisation such as "Northwind Capital" has no surname to match alone)."""
    return term["source"] in ("host", "credit") or bool(term.get("person"))


def check(chunks: list[dict[str, Any]], terms: list[dict[str, Any]], places: dict[int, dict[str, Any]] | None = None,
          model: str = "") -> dict[str, Any]:
    """The report for a transcript's chunks (one per window with speech; a chunk's id is its window's
    sequence) against the glossary. places: each window's span by sequence (places_for)."""
    tokens: list[tuple[str, bool, int]] = []           # (word, capitalised in the transcript, window number)
    for index, chunk in enumerate(chunks):
        raw = unicodedata.normalize("NFC", str(chunk.get("text") or ""))
        window = int(chunk.get("id") or index + 1)     # a chunk's id is its window's sequence
        for match in re.finditer(r"[\w'’ʼ]+", raw):
            for part in words(match.group()):
                tokens.append((part, match.group()[:1].isupper(), window))
    flat = [t[0] for t in tokens]
    at: dict[str, list[int]] = {}                      # each word's positions: exact and alias look-ups
    for i, w in enumerate(flat):
        at.setdefault(w, []).append(i)
    found: list[dict[str, Any]] = []
    owners: dict[tuple[int, int], list[str]] = {}      # a suspect span -> the names it is close to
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
        exact = [i for i in at.get(key[0], []) if flat[i:i + n] == key and one_window(tokens, i, n)]
        inside = {i + j for i in exact for j in range(n)}
        alone = [i for i, w in enumerate(flat)
                 if surname and not shared and w == surname and tokens[i][1] and i not in inside]   # "green" is no Green
        aliases = [words(a) for a in term["aliases"]]
        suspects: dict[str, list[int]] = {}
        why: dict[str, str] = {}
        for alias in aliases:
            for i in at.get(alias[0], []) if alias else []:
                if (alias and flat[i:i + len(alias)] == alias and one_window(tokens, i, len(alias))
                        and not any(i + j in inside for j in range(len(alias)))):   # "York" inside "New York"
                    text = " ".join(alias)
                    suspects.setdefault(text, []).append(i)
                    why[text] = "an approved rule's known wrong spelling"
        if term["scope"] == "episode":                 # approved spellings: only their known wrong ones
            for i in range(len(flat)):
                if i in inside:                                # within a correct occurrence of this name
                    continue
                for found_text in near(key, "" if shared else surname, tokens, i, is_person(term)):
                    if found_text not in why:
                        suspects.setdefault(found_text, []).append(i)
                        why[found_text] = "close in spelling and sound"
                    elif why[found_text] == "close in spelling and sound":
                        suspects[found_text].append(i)
            covered = {i + j for text, starts in suspects.items() if len(text.split()) > 1 for i in starts
                       for j in range(len(text.split()))}
            for text in [t for t in suspects if len(t.split()) == 1]:   # "Hayter" inside "Ruth Kalder": once
                suspects[text] = [i for i in suspects[text] if i not in covered]
                if not suspects[text]:
                    del suspects[text]
        for text, starts in suspects.items():
            for i in starts:
                owners.setdefault((i, len(text.split())), []).append(term["name"])
        status = "matched" if exact or alone else "not_observed"
        if suspects:
            status = "suspect" if not (exact or alone) else "matched, with suspects"
        if term["scope"] == "approved" and status == "not_observed":
            continue                                   # an approved spelling this episode has no reason to say
        found.append({
            "name": term["name"], "source": term["source"], "scope": term["scope"], "status": status,
            "matched": len(exact), "surname_only": len(alone),
            "suspects": [{"text": text, "count": len(starts), "why": why[text],
                          "places": [where(tokens, i, len(text.split()), places) for i in starts[:PLACES]],
                          "places_truncated": len(starts) > PLACES}
                         for text, starts in sorted(suspects.items(), key=lambda item: -len(item[1]))],
            "_spans": [(i, len(text.split())) for text, starts in suspects.items() for i in starts],
        })
    for item in found:
        rivals = sorted({other for span in item.pop("_spans") for other in owners.get(span, [])} - {item["name"]})
        if rivals:
            item["status"] = "conflict"
            item["conflicts_with"] = rivals
    summary = {status: sum(1 for item in found if item["status"] == status)
               for status in ("matched", "matched, with suspects", "suspect", "conflict", "not_observed")}
    return {"schema_version": SCHEMA_VERSION, "model": model, "glossary_sha256": fingerprint(terms),
            "summary": summary, "terms": found}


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
             + ", ".join(f"{count} {status}" for status, count in report["summary"].items() if count)]
    for item in report["terms"]:
        if item["status"] in ("matched", "not_observed"):
            continue
        heard = "; ".join(f"“{s['text']}” ×{s['count']}, first at {place_text(s['places'][0])}" for s in item["suspects"])
        extra = f"; also close to {', '.join(item['conflicts_with'])}" if item.get("conflicts_with") else ""
        lines.append(f"- {item['name']} [{item['source']}] {item['status']}, {item['matched']} as spelled"
                     + (f" (+{item['surname_only']} by surname)" if item.get("surname_only") else "") + f": {heard}{extra}")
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
