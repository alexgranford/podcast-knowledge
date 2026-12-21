#!/usr/bin/env python3
"""people_check — the spelling of every person a note names, against outside sources (part of podverify).

A speech model writes a name as it sounds, so a person quoted once is often misspelled, and nothing in the
episode's own notes says otherwise. For every person named in the summary, the key themes and the credit of
each quote:

1. who they are, as the episode says it ("Lantern Labs founder"), read from the transcript around the name;
2. evidence: the show notes, the names already confirmed for this show, Wikipedia and a web search for the
   name with that role; when those settle nothing, one more search for the role with the first name;
3. a verdict from the model on that evidence only, guarded here: a correction must be a spelling variant of
   what was heard, stand in the evidence cited, be the commoner spelling there, and that evidence must share
   a word with the person's role. A name is confirmed only when evidence spells it so.

A correction is made everywhere in the note. A name nothing confirms stays as heard and is listed in the note
as not confirmed. What was confirmed is kept per show (PODNOTE_STATE/people.json), so it is known next time.
An item the model leaves out of its answer is asked about again, and never counts as checked.
"""
from __future__ import annotations

import contextlib
import difflib
import fcntl
import json
import re
import unicodedata
from pathlib import Path

from verify_prompts import PEOPLE_PROMPT, PEOPLE_VERDICT_PROMPT

BATCH = 8                       # items per model call: a long list came back empty
MAX_PEOPLE = 60                 # people checked per note, the quoted first
KEEP_PER_SHOW = 400
HEADING = "Names not confirmed"
SECTION = re.compile(rf"(?ms)^## {HEADING}\n.*?(?=^## |^> \[!info\]- |^\[\^|\Z)")
CAPITAL = "A-ZÀ-ÖØ-ÞĆČĐĞİŁŃŐŘŚŠŞŰŹŻŽ"
PLAIN_NAME = re.compile(r"[^\W\d_][\w .'’-]*")          # what a correction may be made of: nothing that breaks a table or a property
SPEAKER = re.compile(rf"[{CAPITAL}][\w'’.-]*(?:\s+(?:[{CAPITAL}][\w'’.-]*|bin|al|de|van|von|der|ben|ibn))*")
# Words that say nothing about which person is meant.
STOP = set("the and for from with who his her its their this that was were has have had said says writes wrote of in on at "
           "to an is it as by or be posted according one another other person people speaker about what".split())
VAGUE = STOP | set("former current new host guest user account representative representatives "
            "ceo cto cfo chief officer founder cofounder president director head executive member senior company "
            "historian researcher journalist reporter author writer professor doctor lawyer economist analyst investor "
            "engineer scientist developer programmer politician actor singer artist activist commentator columnist expert "
            "surgeon nurse teacher lecturer academic scholar critic editor blogger podcaster presenter broadcaster comedian "
            "filmmaker producer musician composer poet novelist philosopher psychologist psychiatrist biologist physicist "
            "chemist mathematician theologian priest rabbi bishop judge barrister solicitor attorney banker trader broker "
            "consultant adviser advisor manager entrepreneur businessman businesswoman billionaire designer architect "
            "soldier general diplomat ambassador minister secretary senator congressman congresswoman mayor governor "
            "footballer athlete coach chef farmer student owner partner spokesman spokeswoman spokesperson leader boss "
            "labs lab inc ltd group institute university college team organisation organization firm business "
            "twitter social media post podcast episode show named called unnamed unknown".split())
HONORIFICS = {"mr", "mrs", "ms", "mister", "dr"}
RANKS = {"minister", "secretary", "president", "chancellor", "general", "senator", "governor", "mayor", "justice", "ambassador",
         "representative", "congressman", "congresswoman", "ceo", "director", "chairman", "chair", "king", "queen", "prince"}
TITLES = {"mister", "mr", "mrs", "ms", "dr", "sir", "lord", "lady", "senator", "president", "professor", "judge", "justice", "minister"}
LINKING = {"but", "and", "or", "while", "when", "as", "if", "that", "because", "though", "although", "however", "then",
           "for", "with", "by", "to", "from", "of", "in", "on", "the", "both", "unlike", "like", "after", "before"}


def fold(text: str) -> str:
    """Lower case, no accents, one kind of apostrophe: "Güneş" and "Gunes" are one spelling for finding."""
    plain = unicodedata.normalize("NFKD", text.replace("’", "'"))
    return "".join(c for c in plain if not unicodedata.combining(c)).casefold()


def without_possessive(name: str) -> str:
    """"Voorhuis's" and "Kim's" lose the ending; "Voorhuis" and "Sachs" keep their own s."""
    return re.sub(r"['’]s?$", "", name.rstrip(".,;:")).rstrip(".,;:'’")


def initials_joined(text: str) -> str:
    """"J. D. Marlow" and "J.D. Marlow" as "JD Marlow"."""
    return re.sub(r"\b(\w)\.\s?(\w)\.(?=\s)", r"\1\2", text)


def stands_in(name: str, text: str) -> bool:
    return bool(name) and re.search(rf"(?<!\w){re.escape(fold(name))}(?!\w)", fold(text)) is not None


def spelled_in(name: str, text: str) -> str:
    """The name with the capitals and accents the text gives it, "" when it is not there."""
    size = len(name.split())
    for match in re.finditer(r"(?=(?<!\w)([\w.'’-]+(?:\s+[\w.'’-]+){%d}))" % (size - 1), text):
        found = without_possessive(match.group(1))
        if fold(found) == fold(name):
            return " ".join(found.split())
    return ""


def words_of(name: str) -> list[str]:
    """The name's words for comparing: folded, without initials ("Mira W. Holt" is "Mira Holt")."""
    words = re.sub(r"[^\w\s]", "", fold(name.replace("-", " "))).split()
    return [w for w in words if len(w) > 1] or words


def bones(word: str) -> str:
    """The consonants as they sound, doubles once: "tolanar" and "toolenaar" are both "tlnr"."""
    sounds = word.replace("ck", "k").replace("ph", "f").translate(str.maketrans("cqzdbgvy", "kkstpkfi"))
    return re.sub(r"(.)\1+", r"\1", re.sub(r"[aeiouhw]", "", sounds))


def variant(heard: str, right: str) -> bool:
    """Could `right` have been heard as `heard`: the same words, each spelled or sounding nearly the same, or
    the same letters split into words differently ("De Lange", "Delange")?"""
    a, b = words_of(heard), words_of(right)
    if not a or not b:
        return False
    close = lambda x, y: difflib.SequenceMatcher(None, x, y, autojunk=False).ratio()
    if len(a) != len(b):
        return "".join(a)[0] == "".join(b)[0] and close("".join(a), "".join(b)) >= 0.9
    # a short word may differ in one letter ("Tay", "Tae"), which a ratio alone calls too much
    one_off = lambda x, y: len(x) == len(y) <= 4 and x[0] == y[0] and sum(c != d for c, d in zip(x, y)) == 1
    sounds = lambda x, y: x[0] == y[0] and len(bones(x)) >= 3 and bones(x) == bones(y)
    if not all(close(x, y) >= 0.66 or one_off(x, y) or sounds(x, y) for x, y in zip(a, b)):
        return False
    return close(" ".join(a), " ".join(b)) >= 0.75 or (len(a) > 1 and sum(x != y for x, y in zip(a, b)) == 1)


def half_heard(heard: str, right: str) -> bool:
    """One name the same, the other only its first letter ("Matt Pell", "Mark Pell"): needs far more proof."""
    a, b = words_of(heard), words_of(right)
    return len(a) == len(b) == 2 and [x == y for x, y in zip(a, b)].count(True) == 1 and all(x[0] == y[0] for x, y in zip(a, b))


def as_long_as(heard: str, right: str) -> str:
    """The right spelling without a middle initial the episode did not say ("Nabeel S. Karimi")."""
    bare_ = [w for w in right.split() if len(w.strip(".")) > 1]
    return " ".join(bare_) if len(right.split()) > len(heard.split()) == len(bare_) else right


def telling(text: str, name: str = "", vague: set[str] = VAGUE) -> set[str]:
    """The words that say who someone is, without their name."""
    return {w for w in re.findall(r"\w{2,}", fold(text)) if w not in vague} - set(re.findall(r"\w+", fold(name)))


def in_capitals(name: str) -> str:
    """A name a page gives in small letters ("mira holt") as a name is written."""
    return name if any(c.isupper() for c in name) else " ".join(word[:1].upper() + word[1:] for word in name.split())


def speakers(quotes: list[str], split_entry) -> list[str]:
    """The names in the credit after each quote; a single word counts when the credit begins with it."""
    found = []
    for quote in quotes:
        who = (split_entry(quote) + [""])[1]
        for match in SPEAKER.finditer(who):
            name = without_possessive(match.group(0))
            single = len(name.split()) == 1
            if name and not (single and (match.start() or re.search(r"\d", name) or len(name) < 3)):
                found.append(name)
    return list(dict.fromkeys(found))


def said_about(name: str, transcript: str, places: int = 2, width: int = 220) -> str:
    """The words around the first places the name is said (its last word when the whole is not there)."""
    for part in dict.fromkeys((name, name.split()[-1])):
        hits = list(re.finditer(rf"(?<!\w){re.escape(part)}(?!\w)", transcript))[:places]
        if hits:
            return " […] ".join(transcript[max(0, m.start() - width):m.end() + width].strip() for m in hits)
    return ""


LISTS = ("people", "names", "works", "claims")


def tidy(reply) -> dict:
    """A model's JSON answer with every list item a dictionary of texts: anything else would stop the pass."""
    if not isinstance(reply, dict):
        return {}
    text = lambda value: value if isinstance(value, str) else str(value) if isinstance(value, (int, float)) else ""
    out = {key: [] for key in LISTS}
    for key, value in reply.items():
        if key in LISTS and not isinstance(value, list):
            continue
        if isinstance(value, list):
            value = [{str(k): [e for e in v if isinstance(e, str)] if k == "evidence" and isinstance(v, list)
                      else [] if k == "evidence" else text(v) for k, v in item.items()}
                     for item in value if isinstance(item, dict)]
        out[key] = value
    return out


def ask_all(model, blocks: dict[str, str], prompt: str, field: str, allowed: set[str]) -> tuple[dict[str, dict], list[str]]:
    """(answer by id, ids never answered): in batches, and once more for whatever an answer left out or
    answered without one of the allowed values in `field`."""
    answers: dict[str, dict] = {}
    for _ in range(2):
        waiting = [key for key in blocks if key not in answers]
        for at in range(0, len(waiting), BATCH):
            batch = waiting[at:at + BATCH]
            listed = tidy(model.ask(prompt.format(people="\n\n".join(blocks[key] for key in batch)))).get("people")
            for item in listed if isinstance(listed, list) else []:
                if item.get("id") in batch and item.get(field) in allowed:
                    answers.setdefault(item["id"], item)
    return answers, [key for key in blocks if key not in answers]


# ---------------------------------------------------------------- the names confirmed so far, per show

def load(path: Path) -> dict[str, dict[str, dict]]:
    """{show: {name: {role, source, at, heard}}}; an entry that is not that is left out."""
    try:
        store = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    text = lambda value: value if isinstance(value, str) else ""
    return {show: {name: {**{k: text(entry.get(k)) for k in ("role", "source", "at")},
                          "heard": [h for h in entry.get("heard") or [] if isinstance(h, str)]
                          if isinstance(entry.get("heard"), list) else []}
                   for name, entry in names.items() if isinstance(entry, dict)}
            for show, names in (store.items() if isinstance(store, dict) else ()) if isinstance(names, dict)}


@contextlib.contextmanager
def held(path: Path):
    """One writer at a time: two passes would lose each other's names."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_name(path.name + ".lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def remember(path: Path, show: str, confirmed: list[dict], when: str, write) -> None:
    """Add what a web or encyclopaedia source confirmed, once the note is written. Never costs the pass."""
    learned = [p for p in confirmed if p.get("source") and p.get("role")]
    if not show or not learned:
        return
    try:
        with held(path):
            store = load(path)
            names = store.get(show, {})
            for person in learned:
                old = names.pop(person["name"], {})
                heard = set(old.get("heard", [])) | ({person["heard"]} if person["heard"] != person["name"] else set())
                names[person["name"]] = {"role": person["role"], "source": person["source"], "at": when, "heard": sorted(heard)}
            store[show] = dict(list(names.items())[-KEEP_PER_SHOW:])
            write(path, json.dumps(store, ensure_ascii=False, indent=1))
    except OSError:
        pass


# ---------------------------------------------------------------- the check

SEVERAL = 3                     # sources that spell the name so, when who they are is only loosely said


def accept(person: dict, item: dict) -> tuple[str, str, str]:
    """('confirmed'|'corrected'|'', the spelling, its source) for the model's verdict, after the guards."""
    heard, own = person["name"], person["evidence"]
    text = lambda hit: f"{hit['title']} — {hit['snippet']}"
    once = lambda hits: list({(hit["url"].partition("#")[0].rstrip("/") or text(hit)): hit for hit in hits}.values())     # a page counts once
    holding = lambda name: once(hit for hit in own.values() if stands_in(name, text(hit)))
    right = " ".join(str(item.get("correct") or "").split())
    cited = once(own[e] for e in item.get("evidence") or [] if e in own)
    # "Mira W. Holt" for "Mira Holt", "Theo Marsh" for "Theo": the name as heard is right as far as it goes
    # Only for confirming, never for correcting: "JD Marlow" is "J. D. Marlow", "President Marlow" is Marlow, a president.
    same = lambda name: initials_joined(fold(name))
    title, _, rest = heard.partition(" ")
    plain = rest if rest and fold(title).strip(".") in TITLES else heard
    within = lambda a, b: set(words_of(a)) <= set(words_of(b))
    as_heard = right == heard or (fold(right) != fold(heard) and (within(heard, right) or within(same(plain), same(right))))
    # and another name altogether, from sources that also spell the one heard ("Pebble", "Tobias Marlow")
    known_as = not variant(heard, right) and any(stands_in(heard, text(hit)) for hit in cited)
    if item.get("action") == "keep" or (item.get("action") == "correct" and right and (as_heard or known_as)):
        # cited or not: the model often cites only the longest form
        spelled = once(hit for hit in own.values() if stands_in(same(plain), same(text(hit))))
        who = f"{title if plain != heard else ''} {person['role']} {person['about']}"
        fits = telling(who, plain, STOP)                           # someone else may have the same name
        known = [hit for hit in spelled if fits & telling(text(hit), plain, STOP)]
        if not cited or not spelled or not (known or (len(spelled) >= 2 and " " in plain)):
            return "", "", ""
        return "confirmed", heard, (known or spelled)[0]["url"]
    if item.get("action") == "unsure" and " " in heard:             # sources on the very subject all spell it as heard
        subject = telling(f"{person['role']} {person['about']}", heard)
        agreeing = [hit for hit in holding(heard) if subject & telling(text(hit), heard)]
        return ("confirmed", heard, agreeing[0]["url"]) if len(agreeing) >= SEVERAL else ("", "", "")
    if item.get("action") != "correct":
        return "", "", ""
    spelled = [hit for hit in cited if stands_in(right, text(hit))]
    others = holding(heard) if fold(right) != fold(heard) else []
    written = in_capitals(spelled_in(right, text(spelled[0]))) if spelled else ""
    if not written or not PLAIN_NAME.fullmatch(written) or len(holding(right)) <= len(others):
        return "", "", ""
    names = f"{heard} {right}"
    strict, loose = telling(person["role"], names), telling(person["role"], names, STOP)
    stems = lambda words: {w[:8] for w in words}                   # "representatives", "Representative"
    passage = telling(person.get("said", ""), names)
    by_role = any(strict & telling(text(hit), names) for hit in spelled)
    by_many = not others and len(spelled) >= SEVERAL and any(stems(loose) & stems(telling(text(hit), names, STOP)) for hit in spelled)
    by_words = any(len(passage & telling(text(hit), names)) >= 4 for hit in spelled)       # the very words quoted
    subject = telling(f"{person['role']} {person['about']}", names)
    nearly = difflib.SequenceMatcher(None, fold(heard), fold(right), autojunk=False).ratio() >= 0.9
    by_subject = nearly and not others and len(spelled) >= SEVERAL and any(subject & telling(text(hit), names) for hit in spelled)
    if variant(heard, right):
        sure = by_role or by_many or by_words or by_subject
    else:
        shared = [len(strict & telling(text(hit), names)) for hit in spelled]
        sure = half_heard(heard, right) and not others and sum(n > 0 for n in shared) >= SEVERAL and max(shared) >= 2
    if not sure:
        return "", "", ""
    return "corrected", as_long_as(heard, written), spelled[0]["url"]


def check(names: list[str], transcript: str, own_words: str, known: dict, model, *, wikipedia, wiki_url, web, hosts=()) -> dict:
    """{"people": [{heard, name, status, role, source}], "others": names that are not people,
    "unanswered": names never judged}. own_words: the episode's title and show notes."""
    names, over = names[:MAX_PEOPLE], names[MAX_PEOPLE:]
    blocks = {f"P{n}": f"P{n}: {name}\n  said: {said_about(name, transcript) or 'not found in the transcript'}"
              for n, name in enumerate(names, 1)}
    answers, missing = ask_all(model, blocks, PEOPLE_PROMPT, "kind", {"person", "other"}) if blocks else ({}, [])
    listed = dict(zip(blocks, names))
    people, others = [], []
    for key, name in listed.items():
        item = answers.get(key)
        if item is None:
            continue
        clean = " ".join(str(item.get("name") or "").split())
        office = re.search(r"['’]s\s+(\S+)$", name)                 # "Lantern's CEO" names nobody
        if item.get("kind") != "person" or office and fold(office.group(1)) in VAGUE | RANKS:
            others.append(name)
            continue
        if not clean or not stands_in(clean, name):               # "Commerce Secretary Tobias Marlow": the person in it
            clean = name
        clean = spelled_in(clean, name) or name
        role, about = (" ".join(str(item.get(field) or "").split())[:120] for field in ("role", "about"))
        words = clean.split()
        while len(words) > 1 and fold(words[0]).strip(".") in HONORIFICS:
            words = words[1:]
        titled = next((n for n, w in enumerate(words) if fold(w) not in telling(role, "", STOP)), 0)
        words = words[titled:] if titled >= 2 and fold(words[titled - 1]) in RANKS else words            # "Harbour Minister Rowan"
        clean = " ".join(words)
        if any(clean == host or clean in host.split() for host in hosts):
            continue                                               # the registry spells the hosts
        if all(p["name"] != clean for p in people):
            people.append({"name": clean, "role": role, "about": about, "said": said_about(name, transcript)})
    # A name on its own that is part of a fuller one here is that person ("Holt", "Mira Holt").
    people = [p for p in people if " " in p["name"] or not any(
        p["name"] in (q["name"].split()[0], q["name"].split()[-1]) for q in people if " " in q["name"])]
    done, open_, judged, unjudged = [], [], {}, set()
    settle = lambda person, status, name, source: done.append(
        {"heard": person["name"], "name": name, "status": status, "role": person["role"], "source": source})
    for person in people:
        name, role = person["name"], telling(person["role"], person["name"])
        before = next((right for right, entry in known.items() if name in entry.get("heard", [])
                       and role & telling(entry.get("role", ""))), None)     # someone else may be heard so
        if stands_in(name, own_words):
            settle(person, "confirmed", name, "")                  # the show's own spelling: nothing to look up
        elif name in known:
            settle(person, "confirmed", name, "")                  # not learned anew: this may be a namesake
        elif before:
            settle(person, "corrected", before, known[before].get("source", ""))
        else:
            open_.append(person)
    count = 0

    def gather(person: dict, hits: list[dict]) -> None:
        nonlocal count
        for hit in hits:
            if hit not in person["evidence"].values():
                count += 1
                person["evidence"][f"E{count}"] = hit

    for person in open_:
        name = person["name"]
        person["evidence"] = {}
        gather(person, [{"title": right, "snippet": entry.get("role", ""), "url": entry.get("source", "")}
                        for right, entry in known.items() if variant(name, right)][:2])
        gather(person, [{"title": found, "snippet": "show notes: " + said_about(found, own_words, 1, 120), "url": ""}
                        for found in own_names(name, own_words)])
        gather(person, [{"title": hit.partition(" — ")[0], "snippet": hit.partition(" — ")[2], "url": wiki_url(hit.partition(" — ")[0])}
                        for hit in wikipedia(name, 2)])
        gather(person, web(f"{name} {person['role'] or person['about']}".strip(), 5))
    for attempt in (1, 2):
        if attempt == 2:                                           # by what they do, in case the name led astray
            open_ = [p for p in open_ if telling(p["role"], p["name"])]
            for person in open_:
                gather(person, web(f"{person['role']} {person['name'].split()[0]}", 5))
        blocks = {f"P{n}": f"P{n}: heard as \"{p['name']}\"; the episode says: {p['role'] or 'not who they are'}; "
                           f"named while speaking of: {p['about'] or 'not given'}\n"
                           + "\n".join(f"  {e}: {h['title']} — {h['snippet']}" for e, h in p["evidence"].items())
                  for n, p in enumerate(open_, 1) if p["evidence"]}
        listed_people = {f"P{n}": p for n, p in enumerate(open_, 1)}
        verdicts, silent = ask_all(model, blocks, PEOPLE_VERDICT_PROMPT, "action",
                                   {"keep", "correct", "other", "unsure"}) if blocks else ({}, [])
        unjudged = {listed_people[key]["name"] for key in silent} | (unjudged - {p["name"] for p in open_})
        left = []
        judged.update({p["name"]: verdicts.get(key) for key, p in listed_people.items()})
        for key, person in listed_people.items():
            if (verdicts.get(key) or {}).get("action") == "other":  # its sources show it is not a person after all
                others.append(person["name"])
                continue
            status, name, source = accept(person, verdicts.get(key, {}))
            if status:
                settle(person, status, name, source)
            else:
                left.append(person)
        if attempt == 1:
            open_, unsettled = left, left
        else:
            unsettled = [p for p in unsettled if p["name"] not in others and all(p["name"] != d["heard"] for d in done)]
    for person in unsettled:
        settle(person, "unconfirmed", person["name"], "")
    return {"people": done, "others": others, "unanswered": [listed[key] for key in missing] + over + sorted(unjudged),
            "evidence": {p["name"]: {"verdict": judged.get(p["name"]), **p["evidence"]} for p in people if p.get("evidence")}}


def own_names(name: str, own_words: str) -> list[str]:
    """Spellings in the title and show notes close to the one heard."""
    size, words = len(name.split()), re.findall(r"[\w'’.-]+", own_words)
    runs = (without_possessive(" ".join(words[i:i + size])) for i in range(len(words) - size + 1))
    return list(dict.fromkeys(run for run in runs if run[:1].isupper() and variant(name, run)))[:2]


# ---------------------------------------------------------------- in the note

PROTECTED = re.compile(r"https?://\S+|www\.\S+|\]\([^)\n]*\)"                    # addresses
                       r"|(?m:^\[\^\d+\]: .*$)|(?m:^> \[!info\]- Verification log\n(?:>.*\n?)*)"   # sources, the log
                       r"|(?<![\w*])\*[^*\n]+\*(?![\w*])")                       # the title of a work


def fixes(people: list[dict], said: str = "", hosts: list[str] = ()) -> dict[str, str]:
    """{as written: as it should be}: whole names, then surnames on their own where only one person has them
    and it is no ordinary word of the episode (`said`: "Power" where power is spoken of)."""
    whole = {p["heard"]: p["name"] for p in people if p["status"] == "corrected" and p["heard"] != p["name"]}
    alone = {}
    for wrong, right in whole.items():
        old, new = wrong.split(), right.split()
        shared = [p for p in people if p["heard"] != wrong and p["name"] != right
                  and old[-1] in (p["heard"].split()[-1], p["name"].split()[-1])] or [h for h in hosts if old[-1] in h.split()]
        if len(old) > 1 and len(old) == len(new) and old[-1] != new[-1] and len(old[-1]) > 3 and not shared \
                and not re.search(rf"(?<!\w){re.escape(old[-1].lower())}(?!\w)", said):
            alone[old[-1]] = new[-1]
    return {**whole, **alone}


def respell(text: str, corrections: dict[str, str]) -> str:
    """The text with the corrections made. A surname on its own is left when it is part of another name
    ("Goldman Sachs"). Addresses, the sources' own titles, titles of works and the log stay as they are."""
    parts, at = [], 0
    for kept in PROTECTED.finditer(text):
        parts += [respell_plain(text[at:kept.start()], corrections), kept.group(0)]
        at = kept.end()
    return "".join([*parts, respell_plain(text[at:], corrections)])


def respell_plain(text: str, corrections: dict[str, str]) -> str:
    if not corrections:
        return text
    longest = sorted(corrections, key=len, reverse=True)           # in one go: a correction is never corrected again

    def put(match: re.Match) -> str:
        wrong = match.group(0)
        if " " not in wrong:
            ahead = re.search(r"([\w.'’-]+)[ \t]+$", text[:match.start()])
            word = ahead.group(1).rstrip(".") if ahead else ""
            if word[:1].isupper() and fold(word) not in TITLES | LINKING or re.match(r"[ \t]+[A-Z]\w", text[match.end():]):
                return wrong
        return corrections[wrong]

    return re.sub(rf"(?<![\w/=%@#&?-])(?<!\w\.)(?:{'|'.join(map(re.escape, longest))})(?![\w/=%@-])(?!\.[A-Za-z]{{2,}})", put, text)


def unconfirmed(people: list[dict], shown: str) -> str:
    """The note's section for the names nothing confirmed, of those it still shows; "" when there are none."""
    names = sorted({p["name"] for p in people if p["status"] == "unconfirmed" and stands_in(p["name"], shown)})
    return f"## {HEADING}\n\nSpelled as heard; no source confirmed them: {', '.join(names)}." if names else ""
