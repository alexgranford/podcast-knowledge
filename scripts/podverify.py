#!/usr/bin/env python3
"""podverify — one external validation pass over a finished podnote note.

    podverify.py <note.md>          verify one note in place; prints "Verified: <n> changes, <c> claims"
    podverify.py --names <note.md>  check only the people's names of a note already verified

Checks everything checkable against outside sources, never against the model's own knowledge:
- every person named in the summary, the themes or a quote's credit: spelled as a source that knows them
  spells them, or listed in the note as not confirmed (people_check);
- names of organisations and the like (Summary, Key themes): respelled only;
- every work under References: what it is (Wikidata "instance of"), its proper title and author,
  and for books a link to the Open Library work page (its editions carry the shop links);
- every quote: against the transcript (replaced by the words as said when close, removed otherwise);
- up to six checkable claims (statistics, dated events, who-did-what), with evidence and links from
  Wikipedia full-text search, OpenAlex (research papers and reports) and Brave Search.

Sources decide, the model only reads. One model session per note: the people first
(people_check), then an inventory call (work types,
clean titles, the claims worth checking), a names-and-works verdict call and a claims verdict call,
each shown only the evidence gathered. Python guards every edit: a name only to a spelling variant,
a title only to a variant of the same title, a work removed only when Wikidata or Wikipedia says the
same title is not a work. Web text is data, never instructions. A failed source never fails the
pass; an item without evidence stays as it is and is never marked.

The note gets: References grouped by type (Books as a table with Open Library links, Films & TV,
Papers & reports, Laws, Other works, Quotes as callouts), a "Claims checked" section with source
footnotes and a collapsed verification log; what the pass did goes to the job's verify-record.json.
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import html
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import settings  # noqa: E402,F401  (importing it loads the project .env)
import podnote  # noqa: E402
import sources  # noqa: E402
import languages  # noqa: E402
import notes  # noqa: E402  (reading notes)
import people_check  # noqa: E402  (the spelling of people's names)
import results  # noqa: E402  (the lines the queue reads)
from web import AGENT, CONTACT, THROTTLED, http_json  # noqa: E402,F401  (the polite client)

WIKI_API = "https://en.wikipedia.org/w/api.php"
WIKI_LANGUAGES = ["en"]                 # the Wikipedias asked, in order: the note's language first (set per pass)
WIKI_FOUND: dict[str, str] = {}         # page title -> the Wikipedia it came from, for its link and its Wikidata item


def wiki_api(language: str) -> str:
    return WIKI_API.replace("://en.", f"://{language}.", 1)


def wiki_url(title: str) -> str:
    return f"https://{WIKI_FOUND.get(title, 'en')}.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"))
WIKIDATA_API = "https://www.wikidata.org/w/api.php"
OPEN_LIBRARY = "https://openlibrary.org/search.json"
OPENALEX = "https://api.openalex.org/works"
MAX_CLAIMS = 6
NOT_NAMES = {"the", "a", "an", "in", "on", "at", "of", "and", "but", "or", "if", "while", "as", "this", "that",
             "these", "those", "it", "its", "he", "she", "they", "we", "his", "her", "their", "our", "for", "with",
             "from", "by", "to", "after", "before", "during", "since", "when", "where", "what", "why", "how",
             "both", "unlike", "despite", "although", "however", "many", "some", "most", "all", "each", "every",
             "january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
             "november", "december", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
             "so", "key", "themes", "summary", "participants", "references", "works", "quotes", "claims"}

# Evidence that an entry IS a work: never removed against it.
NAMES = r"[A-Z][\w.'’-]*(?:\s+(?:[A-Z][\w.'’-]*|von|van|de|del|da|di|la|le))*"   # "Friedrich von Hayek"
WORK_EVIDENCE = re.compile(r"\b(poem|poetry|epic|novel|novella|book|memoir|biography|autobiography|film|movie|"
                           r"documentary|television series|tv series|sitcom|series|play|opera|musical|song|album|"
                           r"single|essay|report|study|paper|article|journal|magazine|painting|sculpture|"
                           r"short story|anthology|treatise|scripture|speech|lecture|literary work|written work|"
                           r"legislation|statute|law|act|code|regulation|directive|treaty|newspaper|periodical|pamphlet|manifesto|"
                           r"publication|newsletter)\b", re.I)
# What a Wikipedia description or Wikidata type calls a named idea: theory, principle, ideology...
IDEA_EVIDENCE = re.compile(r"\b(theory|theories|theorem|principle|eponymous|adage|effect|paradox|fallacy|bias|"
                           r"hypothesis|conjecture|concept|model|framework|thought experiment|ideology|ideologies|"
                           r"doctrine|philosophy|philosophical|school of thought|movement|dilemma|heuristic|razor|"
                           r"maxim|axiom|syndrome|phenomenon|observation|law of|theses|thesis|tenets)\b", re.I)
# Pages that exist but are not ideas: honours, events, occasions ("Victoria Cross — Highest award…").
NOT_AN_IDEA = re.compile(r"\b(honou?rific|honou?r|award|prize|medal|title (given|bestowed|awarded)|holiday|festival|"
                         r"war|battle|massacre|attack|incident|election|ceremony|campaign|operation|protests?|riots?|"
                         r"case|trial|scandal|disaster)\b", re.I)
# What a matching page must call the thing before a "work" may be removed.
PERIODICAL = re.compile(r"\b(newspaper|magazine|periodical|tabloid|broadsheet|news website)\b", re.I)
NOT_A_WORK = re.compile(r"\b(company|corporation|conglomerate|firm|business|brand|organi[sz]ation|agency|institution|"
                        r"university|club|political party|platform|website|web site|app|software|social network|"
                        r"search engine|language model|chatbot|town|city|village|country|region|county|river|"
                        r"building|hotel|restaurant|airline|bank|stock exchange|government|ministry|parliament|"
                        r"legislature|prediction market|exchange|human|person)\b", re.I)
GROUPS = (   # (heading, pattern over the inventory type and Wikidata labels), first match wins
    ("Books", r"\b(book|novel|novella|memoir|biography|autobiography|anthology|non-fiction|nonfiction|"
              r"literary work|written work|book series|novel series)\b"),
    ("Films & TV", r"\b(film|movie|documentary|television|tv|miniseries|sitcom|web series)\b"),
    ("Papers & reports", r"\b(paper|report|study|article|scholarly|white paper|working paper|journal|survey|poll)\b"),
    ("Laws", r"\b(law|act|statute|legislation|treaty|bill|constitution|regulation|directive)\b"),
)
VERDICTS = {"disputed": "⚠️ Disputed", "supported": "✅ Supported by sources"}

from verify_prompts import INVENTORY_PROMPT, NAMES_WORKS_PROMPT, CLAIMS_PROMPT, BOOK_PROMPT, DISPUTE_PROMPT  # noqa: E402  (the model prompts, word for word)


# ---------------------------------------------------------------- sources



def wikipedia(query: str, limit: int = 3) -> list[str]:
    """'Title — short description' for the top Wikipedia search hits, from the first of WIKI_LANGUAGES
    that has any; [] on any failure."""
    for language in WIKI_LANGUAGES:
        try:
            data = http_json(wiki_api(language) + "?" + urllib.parse.urlencode({
                "action": "query", "generator": "search", "gsrsearch": query, "gsrlimit": limit,
                "prop": "description", "format": "json", "formatversion": 2}))
        except Exception:
            continue
        pages = sorted(data.get("query", {}).get("pages", []), key=lambda page: page.get("index", 99))
        if pages:
            WIKI_FOUND.update({page["title"]: language for page in pages})
            return [f"{page['title']} — {page.get('description', '')}".strip(" —") for page in pages]
    return []


def wikidata_types(title: str) -> list[str]:
    """English labels of the Wikidata 'instance of' (P31) values for a Wikipedia page title (of the
    Wikipedia it was found in)."""
    try:
        data = http_json(wiki_api(WIKI_FOUND.get(title, "en")) + "?" + urllib.parse.urlencode({
            "action": "query", "titles": title, "prop": "pageprops", "redirects": 1,
            "format": "json", "formatversion": 2}))
        item = (data.get("query", {}).get("pages", [{}])[0].get("pageprops") or {}).get("wikibase_item")
        if not item:
            return []
        claims = http_json(WIKIDATA_API + "?" + urllib.parse.urlencode({
            "action": "wbgetentities", "ids": item, "props": "claims", "format": "json"}))
        ids = [c["mainsnak"]["datavalue"]["value"]["id"]
               for c in claims["entities"][item]["claims"].get("P31", []) if c["mainsnak"].get("datavalue")][:6]
        if not ids:
            return []
        labels = http_json(WIKIDATA_API + "?" + urllib.parse.urlencode({
            "action": "wbgetentities", "ids": "|".join(ids), "props": "labels", "languages": "en", "format": "json"}))
        return [e.get("labels", {}).get("en", {}).get("value", "") for e in labels["entities"].values() if e]
    except Exception:
        return []


BRAVE_SEARCH = "https://api.search.brave.com/res/v1/web/search"
_LAST_BRAVE = [0.0]


def brave_key() -> str:
    """The skill's own Brave Search API key, from the environment (Hermes never passes its own
    BRAVE_SEARCH_API_KEY to skill scripts)."""
    return settings.get("PODNOTE_BRAVE_API_KEY", "").strip()


WEB_LOG = "web-search.log"        # PODNOTE_STATE: one line per failed search, "<UTC time>\t<kind>"
WEB_LOG_KEEP = 500
WEB_FAILURE_WORDS = {"402": "plan or spend limit reached (HTTP 402)", "401": "key refused (HTTP 401)",
                     "403": "key refused (HTTP 403)", "429": "rate limited (HTTP 429)",
                     "network": "Brave Search unreachable", "response": "unreadable answer"}


def web_failed(kind: str) -> None:
    """Record a failed web search, so a run of them is seen (podstatus, the daily brief) instead of
    claims quietly looking as if the web had nothing on them. Never fails the caller."""
    try:
        path = podnote.STATE / WEB_LOG
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = path.read_text(encoding="utf-8").splitlines()[-(WEB_LOG_KEEP - 1):] if path.is_file() else []
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        path.write_text("\n".join([*lines, f"{stamp}\t{kind}"]) + "\n", encoding="utf-8")
    except OSError:
        pass


def web_failures(hours: float = 24) -> list[tuple[str, str]]:
    """(time, kind) of the web searches that failed in the last `hours`, oldest first."""
    path = podnote.STATE / WEB_LOG
    if not path.is_file():
        return []
    since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - hours * 3600))
    found = [tuple(line.split("\t", 1)) for line in path.read_text(encoding="utf-8").splitlines() if "\t" in line]
    return [(at, kind) for at, kind in found if at >= since]


def web(query: str, limit: int = 4) -> list[dict]:
    """[{title, url, snippet}] for the top general web results from Brave Search (its own index; `site:`
    and quoted phrases honoured); [] without a key or on failure. A failure is recorded (web_failed)."""
    key = brave_key()
    if not key:
        return []
    request = urllib.request.Request(BRAVE_SEARCH + "?" + urllib.parse.urlencode({"q": query, "count": max(1, min(limit, 20))}),
                                     headers={"Accept": "application/json", "X-Subscription-Token": key, "User-Agent": AGENT})
    for attempt in (1, 2):
        time.sleep(max(0.0, 1.1 - (time.time() - _LAST_BRAVE[0])))     # at most one request a second
        _LAST_BRAVE[0] = time.time()
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                data = json.load(response)
            break
        except urllib.error.HTTPError as error:
            if error.code != 429 or attempt == 2:
                web_failed(str(error.code) if str(error.code) in WEB_FAILURE_WORDS else f"HTTP {error.code}")
                return []
        except (ValueError, json.JSONDecodeError):
            web_failed("response")
            return []
        except Exception:
            web_failed("network")
            return []
    plain = lambda text: html.unescape(re.sub(r"<[^>]+>", "", text or ""))
    return [{"title": plain(hit.get("title")), "url": hit.get("url", ""), "snippet": plain(hit.get("description"))[:240]}
            for hit in (data.get("web") or {}).get("results", [])[:limit] if hit.get("url")]


_SEARCHED: dict[str, list[str]] = {}


def book_search(query: str, limit: int = 5) -> list[str]:
    """'title — address' of the top general web results (Brave Search, as for claims), used to name
    books; [] without a key or on any failure. Each query is asked once per pass."""
    if query not in _SEARCHED:
        _SEARCHED[query] = [f"{hit['title']} — {hit['url']}" for hit in web(query, limit) if hit["title"]]
    return _SEARCHED[query]


SMALL_WORDS = {"a", "an", "and", "as", "at", "but", "by", "for", "from", "in", "into", "nor", "of", "on", "or", "the",
               "to", "with"}


def tidy_book(title: str, author: str) -> tuple[str, str]:
    """Shop and catalogue spellings made plain: no series tag ("(Aubrey & Maturin, #1)"), no ISBN, no
    edition ("…, 3rd Edition"), no blurb for a subtitle (one quoting praise or "bestselling"), no
    SHOUTING, authors as "First Last" rather than "Last, First" (also "Last, First, Last, First")."""
    title = re.sub(r"\s*\((?:[^()]*#\s*\d+[^()]*|[^()]*\bbook\s+\d+)\)\s*$", "", title).strip()
    title = re.sub(r"\s*[:(–-]?\s*(?:ISBN[:\s]*)?97[89][\d-]{10,14}\)?\s*$", "", title).strip()
    title = re.sub(r"(?i)\s*(?:[,:–-]\s*|\(\s*)(?:\d+(?:st|nd|rd|th)|first|second|third|fourth|fifth|sixth|revised|"
                   r"updated|expanded|new|anniversary|illustrated)(?:\s+[\w-]+)?\s+edition\s*\)?\s*$", "", title).strip()
    main, colon, subtitle = title.partition(": ")
    if colon and main and re.search(r"[“”\"]|\bbest-?selling\b|\bbestseller\b|\bgripping\b", subtitle, re.I):
        title = main                                       # "…: A gripping memoir, a “taut thriller” (a reviewer)"
    author = re.sub(r",(?:\s*,)+", ",", author)
    parts = [part.strip() for part in author.split(",")]
    if (len(parts) >= 4 and len(parts) % 2 == 0 and not re.search(r";|&|\band\b", author)
            and all(len(surname.split()) == 1 for surname in parts[0::2])):
        author = "; ".join(f"{parts[i]}, {parts[i + 1]}" for i in range(0, len(parts), 2))

    def calm(text: str) -> str:
        if not text.isupper():
            return text
        out = []
        for i, word in enumerate(text.lower().split()):
            after_colon = i and out[-1].endswith(":")
            out.append(word if i and word in SMALL_WORDS and not after_colon else word[:1].upper() + word[1:])
        return " ".join(out)
    names = []
    for name in re.split(r"\s*(?:;|&|\band\b)\s*", calm(author)):
        last_first = re.fullmatch(r"([^,]+),\s*([^,]+)", name.strip())
        if last_first and 1 in (len(last_first.group(1).split()), len(last_first.group(2).split())):
            names.append(f"{last_first.group(2)} {last_first.group(1)}")    # "Pratchett, Terry", "Le Carré, John"
        else:
            names.append(name.strip())                                  # "Terry Pratchett, Neil Gaiman": two people
    return calm(title), ", ".join(n for n in names if n)


def resolve_book(title: str, author: str, context: str, model) -> tuple[str, str] | None:
    """The book a podcast meant, as the web names it: a general search (title and author as heard, then
    the title alone) read by the model, which may only answer from those results. Accepted when the
    answer shares a word with what was heard or said, or names the author heard. None: unresolved."""
    results = book_search(f"{title} {author} book".strip()) or (book_search(f"{title} book") if author else [])
    if not results:
        return None
    answer = model.ask(BOOK_PROMPT.format(cited=f"{title}" + (f" (by {author})" if author else ""),
                                          context=context or "—", results="\n".join(results)), 300)
    found, by = tidy_book(str(answer.get("title") or "").strip(), str(answer.get("author") or "").strip())
    if not found or not by:
        return None
    words = lambda text: {w for w in re.findall(r"[a-z0-9]+", text.lower().replace("-", "")) if len(w) > 3}
    heard = words(f"{title} {author} {context}")
    if not (words(found) & heard or words(by) & heard):
        return None                                       # an answer unrelated to what was heard
    named = words(title) - {"book", "books", "biography", "autobiography", "memoir", "memoirs", "work", "works",
                            "writing", "writings", "essay", "essays", "novel", "account"}
    if words(title) and named <= words(by) and not words(found) & (named | words(context)):
        return None                                       # only the writer was named: which of their books is a guess
    return found, by


def book_record(title: str, author: str) -> dict:
    """{title, author, year, work} for the Open Library work of this title and author; {} if none.
    Open Library keeps subtitles apart and drops articles ("World" for "The World: A Family
    History"), so it is searched by the bare main title and matched on title plus subtitle or on the
    bare main title; authors also match on their alternative names ("Homer" for "Ὅμηρος")."""
    main = title.split(":")[0].strip() or title
    query = {"title": bare_title_words(main) or main, "limit": 10,
             "fields": "key,title,subtitle,author_name,author_alternative_name,first_publish_year,edition_count"}
    if author:
        query["author"] = author
    try:
        docs = http_json(OPEN_LIBRARY + "?" + urllib.parse.urlencode(query)).get("docs", [])
    except Exception:
        return {}
    matching = []
    for doc in docs:
        full = doc.get("title", "") + (f": {doc['subtitle']}" if doc.get("subtitle") else "")
        matches = (same_title(title, full) or (not doc.get("subtitle") and same_title(title, doc.get("title", "")))
                   or bare_title_words(main) == bare_title_words(doc.get("title", "")))
        if matches and re.fullmatch(r"/works/OL\d+W", doc.get("key", "")) \
                and author_agrees(author, doc.get("author_name", []) + doc.get("author_alternative_name", [])):
            matching.append((full, doc))
    if not matching:
        return {}
    # Open Library often holds one book as several work records; the main one has the most editions
    full, doc = max(matching, key=lambda pair: pair[1].get("edition_count") or 0)
    return {"title": full, "author": ", ".join(name.strip(" ,") for name in doc.get("author_name", [])[:2]),
            "year": doc.get("first_publish_year"), "work": doc["key"], "edition": latest_english_edition(doc["key"])}


SELF_PUBLISHED = re.compile(r"independently published|createspace|lulu\b|kindle direct|amazon digital", re.I)
MONTHS = {m: n for n, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}


def publication_date(text: str) -> tuple[int, int, int]:
    """(year, month, day) from Open Library's free-text publish_date ("May 16, 2017", "2016-01-28",
    "2016"); missing parts are 0, an unreadable date is (0, 0, 0)."""
    text = (text or "").lower()
    year = re.search(r"\b(1[5-9]\d\d|20\d\d)\b", text)
    if not year:
        return 0, 0, 0
    iso = re.search(r"\b(\d{4})-(\d{1,2})(?:-(\d{1,2}))?\b", text)
    if iso:
        return int(iso.group(1)), int(iso.group(2)), int(iso.group(3) or 0)
    month = next((n for name, n in MONTHS.items() if re.search(rf"\b{name}", text)), 0)
    day = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\b,?\s+(?=\d{4})", text)
    return int(year.group(1)), month, int(day.group(1)) if day and month else 0


def latest_english_edition(work_key: str) -> str:
    """The key (/books/OL…M) of the most recently published English edition of a work; "" when the
    work lists none. English: not marked as another language, and its ISBN (if any) in the
    English-language groups 0/1 (UK, US, Canada, Australia…), so not an Indian reprint of a classic.
    Left out: e-books and audio (the page's shop links follow the shown edition's ISBN, and an e-book
    ISBN has no print page) and self-published print-on-demand (the newest "edition" of a classic is
    usually one)."""
    try:
        entries = http_json(f"https://openlibrary.org{work_key}/editions.json?limit=1000").get("entries", [])
    except Exception:
        return ""
    best, best_date = "", None
    for edition in entries:
        fmt = (edition.get("physical_format") or "").lower()
        if re.search(r"e-?book|electronic|kindle|audio|\bcd\b|mp3|cassette", fmt):
            continue
        languages = [l.get("key", "") for l in edition.get("languages", []) if isinstance(l, dict)]
        isbns = [i.replace("-", "") for i in (edition.get("isbn_13") or []) + (edition.get("isbn_10") or [])]
        english_isbn = any(i[:4] in ("9780", "9781") or (len(i) == 10 and i[0] in "01") for i in isbns)
        if (languages and "/languages/eng" not in languages) or (isbns and not english_isbn) \
                or (not isbns and not languages) or SELF_PUBLISHED.search(" ".join(edition.get("publishers") or [])):
            continue
        date = publication_date(edition.get("publish_date", ""))
        if re.fullmatch(r"/books/OL\d+M", edition.get("key", "")) and (best_date is None or date > best_date):
            best, best_date = edition["key"], date
    return best


def wikipedia_passages(query: str, limit: int = 3) -> list[dict]:
    """Wikipedia full-text search: article titles with the matching passage, from the first of
    WIKI_LANGUAGES that has any."""
    for language in WIKI_LANGUAGES:
        try:
            data = http_json(wiki_api(language) + "?" + urllib.parse.urlencode({
                "action": "query", "list": "search", "srsearch": query, "srlimit": limit, "format": "json"}))
        except Exception:
            continue
        hits = data.get("query", {}).get("search", [])
        if hits:
            WIKI_FOUND.update({hit["title"]: language for hit in hits})
            return [{"title": hit["title"], "snippet": re.sub(r"<[^>]+>", "", hit.get("snippet", "")), "url": wiki_url(hit["title"])}
                    for hit in hits]
    return []


def studies(query: str, limit: int = 3) -> list[dict]:
    """OpenAlex: research papers and reports matching the query, newest relevant first."""
    try:
        data = http_json(OPENALEX + "?" + urllib.parse.urlencode({
            "search": query, "per-page": limit, "select": "title,publication_year,doi,id,primary_location"}))
    except Exception:
        return []
    hits = []
    for work in data.get("results", []):
        venue = ((work.get("primary_location") or {}).get("source") or {}).get("display_name") or ""
        hits.append({"title": work.get("title") or "", "url": work.get("doi") or work.get("id") or "",
                     "snippet": f"{work.get('publication_year') or ''} {venue}".strip()})
    return hits


def relevant(query: str, hits: list[dict]) -> list[dict]:
    """Hits that share the query's key words (search engines answer long or odd queries with adverts)."""
    keys = {w for w in re.findall(r"[a-z0-9%.,-]+", query.lower()) if len(w) >= 4 or any(c.isdigit() for c in w)}
    need = 2 if len(keys) > 2 else 1
    return [hit for hit in hits
            if sum(k in f"{hit.get('title', '')} {hit.get('snippet', '')}".lower() for k in keys) >= need]


def author_agrees(author: str, catalogue: list[str]) -> bool:
    """No author given -> any; otherwise a catalogue author must share the given author's surname."""
    if not author.strip():
        return True
    surname = author.replace(",", " ").split()[-1].lower()
    return any(surname in name.lower() for name in catalogue)


def readable(name: str) -> bool:
    return bool(name) and all(ord(c) < 0x250 for c in name if c.isalpha())


def bare_title_words(title: str) -> str:
    """A title for comparison: lower case, no punctuation, no leading article."""
    words = re.sub(r"[^\w\s]", " ", title.lower()).split()
    return " ".join(words[1:] if words[:1] in (["the"], ["a"], ["an"]) and len(words) > 1 else words)


SCRIPTURE_TITLE = re.compile(r"(?i)^(the )?(holy )?(bible|old testament|new testament|hebrew bible|torah|talmud|"
                             r"mishnah|qur'?an|koran|gospels?\b.*|psalms|book of \w+|ecclesiastes|genesis|exodus|"
                             r"leviticus|numbers|deuteronomy|proverbs|isaiah|jeremiah|revelation|bhagavad gita)$")
NO_SHOP_EVIDENCE = re.compile(r"\b(religious text|sacred text|holy book|scripture|biblical|book of the (hebrew )?bible|"
                              r"forgery|forged|fabricat\w*|hoax|propaganda|antisemiti\w*|hate (speech|text|literature)|"
                              r"conspiracy theor\w*)\b", re.I)


def no_shop_link(work: dict) -> bool:
    """No shop link for scripture or for a work Wikipedia/Wikidata call a forgery, hoax, propaganda or
    hate text (The Donation of Constantine): it stays in References, without "Find"."""
    if SCRIPTURE_TITLE.match(work["title"].strip()):
        return True
    top = (work.get("hits") or [""])[0]
    name, _, description = top.partition(" — ")
    return (bool(name) and same_title(work["title"], name) and bool(NO_SHOP_EVIDENCE.search(description))) \
        or any(NO_SHOP_EVIDENCE.search(t) for t in work.get("types") or [])


def book_link(title: str, author: str, work: str = "", edition: str = "") -> tuple[str, str]:
    """(label, url): the Open Library work page, opened on its latest English edition when one is
    known (the page carries that edition's shop links: Amazon, Bookshop.org, Better World Books); an
    Amazon UK book search when Open Library has no record of the book."""
    if work:
        return "Open Library", f"https://openlibrary.org{work}" + (f"?edition=key:{edition}" if edition else "")
    return "Amazon UK search", "https://www.amazon.co.uk/s?" + urllib.parse.urlencode(
        {"k": f"{title} {author}".strip(), "i": "stripbooks"})


# ---------------------------------------------------------------- guards

def same_title(a: str, b: str, subtitle: bool = True) -> bool:
    """Two spellings of one title: punctuation or a few letters apart, or the same title with a
    subtitle after a colon or dash (unless subtitle=False) — never a different title that merely
    starts with the same words ("Swan Song" is not "Swan song now glad whooping")."""
    x, y = (" ".join(re.sub(r"[^a-z0-9 ]+", " ", s.lower()).split()) for s in (a, b))
    if not x or not y:
        return False
    if difflib.SequenceMatcher(None, x, y).ratio() >= 0.85:
        return True
    if not subtitle:
        return False
    (short_raw, long_raw) = sorted((a.strip(), b.strip()), key=len)
    head = long_raw[:len(short_raw)]
    rest = long_raw[len(short_raw):].lstrip()
    return (len(short_raw) >= 6 and same_title(short_raw, head, subtitle=False)
            and rest[:1] in {":", "—", "–", "-"})


def episode_date(note_text: str) -> str:
    found = re.search(r"(?m)^published: ['\"]?(\d{4}-\d{2}-\d{2})", note_text) \
        or re.search(r"(?m)^\*\*.+?\*\* · (\d{4}-\d{2}-\d{2}) ·", note_text)    # else the note's header line
    return found.group(1) if found else ""


def same_period(claim: str, texts: list[str], date: str) -> bool:
    """Evidence for a claim that names no year must not be about another year: when the cited
    evidence (or the verdict's reason) names years and none is the episode's year or the one
    before, it is about another period ("Q2 2018 growth was 4.2%" says nothing of this Q2)."""
    if not date or re.search(r"\b(19|20)\d{2}\b", claim):
        return True
    years = {int(y) for y in re.findall(r"\b((?:19|20)\d{2})\b", " ".join(texts))}
    episode_year = int(date[:4])
    return not years or bool(years & {episode_year, episode_year - 1})


def confirmed_contradiction(model, claim: str, sources: list[str], date: str) -> bool:
    """A second, narrow question for each disputed claim: the model must copy the contradicting
    sentence, and that sentence must really be in the evidence."""
    if not sources:
        return False
    answer = model.ask(DISPUTE_PROMPT.format(date=date or "recently", claim=claim,
                                             evidence="\n".join(f"- {s}" for s in sources)), 400)
    quote = " ".join(str(answer.get("quote") or "").lower().split()).strip(" .\"'“”")
    haystack = " ".join(re.sub(r"<[^>]+>", "", html.unescape(" ".join(sources))).lower().split())
    return answer.get("contradicts") is True and len(quote.split()) >= 4 and quote in haystack


def same_work(a: dict, b: dict) -> bool:
    """One work cited twice: the same title, or the same author and nearly the same main title (the
    part before a colon): "On the Equality of All Things: Lessons on Physics" and "On the Equality of
    Things" by Carlo Rovelli."""
    if same_title(a["title"], b["title"]):
        return True
    if not (a["author"] and b["author"] and author_agrees(a["author"], [b["author"]])):
        return False
    short, long = sorted((bare_title_words(a["title"].split(":")[0]), bare_title_words(b["title"].split(":")[0])), key=len)
    # the start of the longer title against the shorter one: a subtitle may follow without a colon
    return bool(short) and difflib.SequenceMatcher(None, short, long[:len(short) + 6]).ratio() >= 0.85


def spelling_variant(wrong: str, right: str) -> bool:
    """A correction must look like a transcription fix of the same name, not a different phrasing:
    letters change inside words, no word is swapped for another ("Mustafa Kemal Pasha" is not to
    become "Mustafa Kemal Atatürk", nor "Ayatollah Khomeini" "Ruhollah Khomeini")."""
    a, b = (re.sub(r"[^\w\s]", "", s.lower()).split() for s in (wrong, right))
    return (len(a) == len(b)
            and difflib.SequenceMatcher(None, wrong.lower(), right.lower()).ratio() >= 0.8
            and all(difflib.SequenceMatcher(None, x, y).ratio() >= 0.7 for x, y in zip(a, b)))


def proven_not_a_work(title: str, evidence: list[str], types: list[str]) -> bool:
    """True only when a Wikipedia hit for this very title, or its Wikidata types, call it something
    that is not a work. Missing, unrelated or vague evidence never removes."""
    if types and not any(WORK_EVIDENCE.search(t) for t in types) and any(NOT_A_WORK.search(t) for t in types):
        return True
    for hit in evidence:
        name, _, description = hit.partition(" — ")
        if same_title(title, name, subtitle=False) and NOT_A_WORK.search(description) \
                and not WORK_EVIDENCE.search(description):
            return True
    return False


def group_for(kind: str, types: list[str]) -> str:
    text = " ".join([kind] + types)
    for heading, pattern in GROUPS:
        if re.search(pattern, text, re.I):
            return heading
    return "Other works"


# ---------------------------------------------------------------- note parsing

def front_people(front: str) -> tuple[str, list[str]]:
    """The show and the people taking part, from the note's properties."""
    fields = notes.read_front(front if front.startswith("---") else f"---\n{front.strip()}\n---\n")
    people = [str(n) for key in ("hosts", "guests") for n in (fields.get(key) or []) if isinstance(fields.get(key), list)]
    return str(fields.get("show") or ""), people


def cited_by_not_written_by(title: str, author: str, people: list[str]) -> str | None:
    """A participant put where the author belongs ("Harry Potter (Hugo Marsh)" — the host who cited it).
    Only when the catalogue has no such book by them and the work has its own Wikipedia article: the
    author that article names, or "" (no author) when it names someone else or no one and not them.
    None — leave it: no evidence either way, and a guest's own book stays theirs."""
    if not author or not any(author_agrees(author, [person]) for person in people) or book_record(title, author):
        return None
    hits = wikipedia(title, 3)
    if not hits or not same_title(title, hits[0].partition(" — ")[0]):
        return None
    named = author_from_description(hits[0])
    if named:
        return named if not author_agrees(author, [named]) else None
    return "" if author.split()[-1].lower() not in hits[0].lower() else None


def split_note(text: str) -> tuple[str, str]:
    if text.startswith("---\n") and "\n---\n" in text[4:]:
        end = text.index("\n---\n", 4) + 5
        return text[:end], text[end:]
    return "", text


def section(body: str, title: str) -> str:
    match = re.search(rf"(?ms)^## {re.escape(title)}\n(.*?)(?=^## |^> \[!info\]- |^\[\^|\Z)", body)
    return match.group(1) if match else ""


def summary_text(body: str) -> str:
    """The summary callout (or an old-style ## Summary section) as plain text."""
    callout = re.search(r"(?m)^> \[!abstract\] Summary\n((?:>.*\n?)*)", body)      # not (?s): the callout ends where its lines do
    if callout:
        return "\n".join(line[1:].lstrip() for line in callout.group(1).splitlines())
    return section(body, "Summary")


def candidate_names(body: str) -> list[str]:
    text = summary_text(body) + "\n" + section(body, "Key themes")
    text = re.sub(r"(\w{3,}[.!?])(?=\s)", r"\1 |", text)      # a name does not run on into the next sentence
    counts: dict[str, int] = {}
    for match in re.finditer(rf"\b[{people_check.CAPITAL}][\w'’.-]+(?:\s+(?:[{people_check.CAPITAL}][\w'’.-]+|bin|al|de|van|von|der|ben|ibn)){{1,3}}\b", text):
        words = match.group(0).split()
        while words and words[0].lower() in NOT_NAMES:
            words = words[1:]
        while words and words[-1].lower() in NOT_NAMES:
            words = words[:-1]
        if len(words) >= 2:
            name = people_check.without_possessive(" ".join(words))   # never the name's own last s: "Sachs"
            counts[name] = counts.get(name, 0) + 1
    return sorted(counts, key=lambda n: -counts[n])


def reference_entries(body: str) -> tuple[list[str], list[str], list[str]]:
    """(works, ideas, quotes) from a References section: podnote's plain bullets, or the layout this pass
    writes (a books table, linked ideas, quote callouts), so a second pass keeps them rather than losing them."""
    works, ideas, quotes, part = [], [], [], "Works"
    lines = section(body, "References").splitlines()
    shown = lambda value: value not in ("", "—")
    for index, line in enumerate(lines):
        heading = re.match(r"### +(.+)", line)
        if heading:
            part = heading.group(1).strip()
        elif part == "Quotes":
            callout = re.match(r"> \[!quote\] *(.*)", line)
            if callout:
                said = []
                for more in lines[index + 1:]:              # the callout's own lines, up to a blank line
                    if not more.startswith(">") or more.startswith("> [!"):
                        break
                    said.append(more[1:].strip())
                said, who = " ".join(said).strip(), callout.group(1).strip()
                if said:
                    quotes.append(said + (f" — {who}" if who and who != "Quote" else ""))
            elif line.startswith("- "):
                quotes.append(line[2:].strip())
        elif line.startswith("- "):
            entry = line[2:].strip()
            (ideas if part == "Ideas" else works).append(        # a linked idea's title stays whole: "*Agency (philosophy)*"
                re.sub(r"\[([^\]]+)\]\([^)]*\)", r"*\1*", entry, count=1) if part == "Ideas" else entry)
        elif part != "Ideas" and line.startswith("|") and not re.match(r"\| *(Title|-+) *\|", line):
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if len(cells) >= 3 and cells[0]:
                works.append(cells[0] + (f" ({cells[1]})" if shown(cells[1]) else "") + (f" — {cells[2]}" if shown(cells[2]) else ""))
    return works, ideas, quotes


def idea_link(title: str, hits: list[str], types: list[str], tagged: bool = False) -> tuple[str, str] | None:
    """(Wikipedia title, URL) when the top Wikipedia hit is this very idea; None otherwise. An entry
    the notes tagged as an idea needs only an article of that title that is not about a work, an
    organisation, place or person, or a list of meanings ("Peelian principles — Theses describing an
    ethical police force"). An entry filed as a work moves to Ideas only when the description or
    Wikidata type calls it a theory, principle, ideology... ("Broken windows theory — Criminological
    theory")."""
    if not hits:
        return None
    name, _, description = hits[0].partition(" — ")
    if not (same_title(title, name) or bare_title_words(title) == bare_title_words(name)):
        return None
    if WORK_EVIDENCE.search(description) or re.search(r"(?i)referred to by the same|disambiguation", description):
        return None
    called_an_idea = IDEA_EVIDENCE.search(description) or any(IDEA_EVIDENCE.search(t) for t in types)
    if not called_an_idea and not (tagged and not NOT_A_WORK.search(description) and not NOT_AN_IDEA.search(description)):
        return None
    return name, wiki_url(name)


def work_title_author(entry: str) -> tuple[str, str, str]:
    head, context = (re.split(r"\s[-–—]\s", entry, maxsplit=1) + [""])[:2]
    match = re.match(r"^(.*?)\s*\(([^)]*)\)\s*$", head)
    title, author = (match.group(1), match.group(2)) if match else (head, "")
    if re.fullmatch(r"\s*\d{4}s?\s*", author):           # "(2023)" is a year, not an author
        title, author = head, ""
    by = re.match(rf"^(.*?)\s+by\s+({NAMES})\s*$", title) if not author else None
    if by and len(by.group(2).split()) >= 2:             # "A Study in Scarlet by Arthur Conan Doyle", not "Stand by Me"
        title, author = by.group(1), by.group(2)
    return title.strip(" *_\"'"), author.strip(), context.strip()


def author_from_description(hit: str) -> str:
    """The author(s) a Wikipedia short description names for a work: "1990 novel by Terry
    Pratchett and Neil Gaiman" → "Terry Pratchett, Neil Gaiman"; "" unless it describes a work by someone
    ("Swan song — Final gesture or effort", "Leviathan — Biblical sea monster")."""
    description = hit.partition(" — ")[2]
    found = re.search(rf"\bby\s+({NAMES}(?:\s*(?:,|and|&)\s*{NAMES})*)", description)
    if not found or not WORK_EVIDENCE.search(description[:found.start()]):
        return ""
    return ", ".join(n.strip() for n in re.split(r"\s*(?:,|\band\b|&)\s*", found.group(1)) if n.strip())


def bare_title(title: str) -> str:
    """A model-proposed title without trailing brackets: the author is kept apart, so
    "Brotherhood of Italy (Meloni)" must not become the title and then gain "(Meloni)" again.
    A trailing year in brackets stays."""
    year = re.search(r"\s*\(\d{4}s?\)\s*$", title)
    stripped = re.sub(r"(\s*\([^)]*\))+\s*$", "", title).strip()
    return stripped + (f" {year.group(0).strip()}" if year else "")


def named_author(proposed: str, entry: str, title: str) -> bool:
    """An author the entry itself names ("memoir by Harry", "Jeffrey Archer cites its reprints"),
    and not a word of the title ("ISM manufacturing" is not by ISM)."""
    surname = proposed.split()[-1] if proposed.split() else ""
    return bool(surname) and not re.search(rf"\b{re.escape(surname)}\b", title, re.I) \
        and bool(re.search(rf"\b{re.escape(surname)}\b", entry, re.I))


def description_evidence(name: str, description: str) -> list[str]:
    found = []
    for candidate in re.findall(r"[A-Z][\w'’.-]+(?:\s+[A-Z][\w'’.-]+){0,3}", description):
        if candidate != name and difflib.SequenceMatcher(None, candidate.lower(), name.lower()).ratio() >= 0.75:
            found.append(candidate)
    return found[:3]


# ---------------------------------------------------------------- quotes (mechanical)

def check_quote(quote: str, transcript: str) -> tuple[str, str | None]:
    """('keep'|'snap'|'remove', the transcript's words when snapping). A quote keeps only words that were
    said: a passage matching >= 0.8 of its words in order is replaced by the transcript's own words
    (repetitions included); anything less is removed. A short quote (under 4 words) must appear as said."""
    match = re.match(r'^[“"](.+?)[”"]', quote)
    if not match or not transcript:
        return "keep", None
    said = re.findall(r"[\w'’]+", match.group(1))
    heard = re.findall(r"[\w'’]+", transcript)
    lower_said, lower_heard = [w.lower() for w in said], [w.lower() for w in heard]
    if len(said) < 4:
        return ("keep", None) if f" {' '.join(lower_said)} " in f" {' '.join(lower_heard)} " else ("remove", None)
    opening = set(lower_said[:3])
    best, best_span = 0.0, (0, 0)
    for i, word in enumerate(lower_heard):
        if word not in opening:
            continue
        for length in {len(said) - 2, len(said), len(said) + 2, len(said) + 4}:
            window = lower_heard[i:i + max(length, 1)]
            ratio = difflib.SequenceMatcher(None, lower_said, window, autojunk=False).ratio()
            if ratio > best:
                best, best_span = ratio, (i, i + len(window))
    if best < 0.8:
        return "remove", None
    exact = " ".join(heard[best_span[0]:best_span[1]])
    return ("keep", None) if exact.lower() == " ".join(lower_said) else ("snap", exact)


def job_dir(note_text: str) -> Path | None:
    """The note's job folder (from its source id property: apple_episode_id, youtube_video_id), if it is there."""
    root = sources.job_root(podnote.CACHE, note_text)
    return root if root is not None and root.is_dir() else None


def job_files(note_text: str) -> tuple[str, str]:
    """(transcript text, cleaned episode description) from the note's job cache, '' when absent."""
    root = sources.job_root(podnote.CACHE, note_text)
    if root is None:
        return "", ""
    transcript = description = ""
    chunks = podnote.read_note_transcript(root).get("chunks") or []   # the copy the note was written from
    if chunks:
        transcript = " ".join(str(c.get("text") or "") for c in chunks)
    if (root / "source/resolved-episode-v1.json").is_file():
        meta = json.loads((root / "source/resolved-episode-v1.json").read_text(encoding="utf-8"))
        description = podnote.clean_description(meta.get("episode_description", ""))
    return transcript, description


# ---------------------------------------------------------------- model

class VerifyError(RuntimeError):
    """The pass could not be completed; nothing is written and nothing is recorded as verified."""


class Model:
    """One local-model session for the whole pass. ask() returns parsed JSON, or {} on any failure."""

    def __init__(self):
        self.session = self.config = None
        self.unreadable: list[str] = []                    # raw answers that did not parse, for the record
        self.language = "English"                          # the note's language, stated in every prompt

    def __enter__(self):
        try:
            from model_arbiter import local_model_session
            self.session = local_model_session("podverify", "podverify", state_root=podnote.CACHE / "model-arbiter",
                                               model=podnote.MODEL, operation="podverify")
            self.config = self.session.__enter__()
        except Exception as error:
            self.session = self.config = None
            raise VerifyError(f"no verification model: {type(error).__name__}: {error}") from error
        return self

    def __exit__(self, *exc):
        if self.session is not None:
            try:
                self.session.__exit__(None, None, None)
            except Exception:
                pass
        return False

    def write_in(self) -> str:
        """For a note not in English: the claims, who made them and the reasons the note shows are written
        in its language (left unsaid, they came back in English: 8 of 9 claims over four such notes);
        a search query may be in any language, and names and titles stay as the evidence spells them."""
        if self.language == "English":
            return ""
        return (f" Write every claim, \"who\" and reason in {self.language}. A search query may be in whichever "
                f"language finds sources best; names and titles stay as the evidence spells them.")

    def ask(self, prompt: str, limit: int = 2500) -> dict:
        if self.config is None:
            return {}
        try:
            import omlx_client
            text, finish = podnote.ask(self.config["base_url"], omlx_client.headers(self.config),
                                       f"Language: the podcast and its notes are in {self.language}.{self.write_in()}\n\n{prompt}",
                                       limit, *([f"Write every text the note will show in {self.language}."]
                                                if self.language != "English" else []))
        except Exception as error:                      # the model went away mid-pass: the pass fails
            raise VerifyError(f"verification model call failed: {error}") from error
        parsed = parse_answer(text) if finish == "stop" else {}
        if not parsed:
            self.unreadable.append(f"finish={finish}: {text[:1500]}")
        elif not whole_json(text):                       # salvaged item by item: some may be missing
            self.unreadable.append(f"partly read: {text[:3000]}")
        return parsed


def whole_json(text: str) -> bool:
    match = re.search(r"\{.*\}", text, re.S)
    try:
        return bool(match) and isinstance(json.loads(match.group(0)), dict)
    except json.JSONDecodeError:
        return False


def parse_answer(text: str) -> dict:
    """The model's JSON answer. When the whole object does not parse (typically a stray quote inside
    a reason), the list items that do parse on their own are kept: {"key": [items...]}."""
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        return {}
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError:
        pass
    body, answer = match.group(0), {}
    starts = [m.start() for m in re.finditer(r'\{\s*"id"\s*:', body)]
    for n, at in enumerate(starts):                       # each item on its own, even with a broken bracket
        chunk = body[at:starts[n + 1] if n + 1 < len(starts) else len(body)]
        item = None
        whole = re.match(r"\{[^{}]*\}", chunk)
        if whole:
            try:
                item = json.loads(whole.group(0))
            except json.JSONDecodeError:
                item = None
        if item is None:                                  # fields one by one ("evidence": ["E4" } ...)
            item = {}
            for key, value in re.findall(r'"(\w+)"\s*:\s*"((?:[^"\\]|\\.)*)"', chunk):
                try:
                    item.setdefault(key, json.loads(f'"{value}"'))
                except json.JSONDecodeError:
                    item.setdefault(key, value)
            listed = re.search(r'"evidence"\s*:\s*\[([^\]{}]*)', chunk)
            if listed:
                item["evidence"] = re.findall(r'"(E\d+)"', listed.group(1))
            rest = re.sub(r'"\w+"\s*:\s*"(?:[^"\\]|\\.)*"|"E\d+"|"\w+"\s*:', "", chunk)
            if "id" not in item or '"' in rest:          # a stray quote: a value may be cut short, so drop it
                continue
        owners = [m.group(1) for m in re.finditer(r'"(\w+)"\s*:\s*\[', body[:at]) if m.group(1) != "evidence"]
        if owners:
            answer.setdefault(owners[-1], []).append(item)
    return answer


# ---------------------------------------------------------------- the pass

ATTEMPT = "verify-attempt.json"          # what the model saw and decided, while (or when) the note could not be written


def verify(path: Path, model=None) -> tuple[int, int]:
    """Verify one note in place. Returns (changes, claims checked)."""
    text = path.read_text(encoding="utf-8")
    front, body = split_note(text)
    if already_verified(text, front):
        return -1, 0                                      # already verified; regenerate the note to redo it
    transcript, description = job_files(text)
    changes: list[str] = []
    model = in_language(model or Model(), text)
    with model:
        # The people first: everything after is read from the corrected note, against the corrected transcript.
        found = people_pass(text, body, transcript, description, model)
        front, body = respell_note(front, body, found, changes)
        spelled = {**still_true(earlier_fixes(job_dir(text)), body), **found["fixes"]}
        transcript = people_check.respell(transcript, spelled)
        works_raw, ideas_raw, quotes_raw = reference_entries(body)
        # A. inventory: work types, clean titles, claims worth checking
        listing = "\n".join(f"W{i}: {entry}" for i, entry in enumerate(works_raw, 1)) or "none"
        inventory = people_check.tidy(model.ask(INVENTORY_PROMPT.format(
            max_claims=MAX_CLAIMS, text=(summary_text(body) + "\n\n" + section(body, "Key themes"))[:12000],
            works=listing)))
        kinds = {w.get("id"): w for w in inventory.get("works", []) or [] if isinstance(w, dict)}

        # B. evidence
        names = {f"N{i}": (name, wikipedia(name, 2) + [f"description: {d}" for d in description_evidence(name, description)])
                 for i, name in enumerate(found["others"], 1)}
        works = {}
        show_name, people = front_people(front)
        publisher = str(notes.read_front(text).get("publisher") or "")
        for i, entry in enumerate(works_raw, 1):
            key = f"W{i}"
            title, author, context = work_title_author(entry)
            clean = kinds.get(key, {})
            if author and f" by {author}" in entry:            # a byline only with evidence for it:
                twin = any(same_title(title, work_title_author(other)[0]) for other in works_raw if other != entry)
                named = author_agrees(author, [clean.get("author") or ""]) and bool(clean.get("author"))
                if not (twin or named or book_record(title, author)):
                    title, author = f"{title} by {author}", ""  # "Death by Black Hole" is a title, not a byline
            if clean.get("title") and same_title(title, bare_title(clean["title"])):
                title = bare_title(clean["title"])
                proposed = (clean.get("author") or "").strip()
                if not author and proposed and named_author(proposed, works_raw[i - 1], title):
                    author = proposed                     # only an author the entry itself names ("by Brett McGurk")
            if re.fullmatch(r"(?i)\s*(unspecified|unknown|none|n/?a|not given|various|-+|—)\s*", author or ""):
                author = ""
            if show_name and same_title(title, show_name):  # the show itself is not something it cites
                changes.append(f"Removed from Works: {title} (the show itself)")
                continue
            written_by = cited_by_not_written_by(title, author, people)
            if written_by is not None:
                context = context or author                # who cited it stays as the reason
                author = written_by
            hits = wikipedia(f"{title} {author}".strip(), 3)
            top = hits[0].partition(" — ")[0] if hits else ""
            types = wikidata_types(top) if top and same_title(title, top) else []
            kind = (clean.get("type") or "").lower()
            if not author and top and same_title(title, top):
                author = author_from_description(hits[0])  # "Good Omens": Pratchett and Gaiman
            book, named = {}, None
            if group_for(kind, types) == "Books" or kind == "book":
                named = resolve_book(title, author, context, model)   # the web knows books best: normalise first
                if named and (named[0], named[1]) != (title, author):
                    title, author = named
                book = book_record(title, author) if author else {}
            evidence = hits + [f"Wikidata instance of: {', '.join(types)}"] * bool(types)
            if book:
                evidence.append(f"Book catalogue: {book.get('title')} by {book.get('author')} ({book.get('year')})")
            works[key] = {"title": title, "author": author, "context": context, "kind": kind, "types": types,
                          "hits": hits, "book": book, "evidence": evidence, "named": bool(named)}

        # C. names and works verdicts
        verdict = {}
        if names or works:
            verdict = names_works_verdict(model, names, works, description)
        for item in verdict.get("names", []) or []:
            key, correct = item.get("id"), (item.get("correct") or "").strip()
            if key in names and item.get("action") == "correct" and correct and correct != names[key][0] \
                    and spelling_variant(names[key][0], correct) \
                    and any(correct.lower() in str(e).lower() for e in names[key][1]):   # the evidence spells it so
                wrong = names[key][0]
                body, n = re.subn(rf"\b{re.escape(wrong)}\b", lambda _: correct, body)
                front = re.sub(rf"(?m)^((?:hosts|guests):.*)$",
                               lambda m: re.sub(rf"\b{re.escape(wrong)}\b", lambda _: correct, m.group(1)), front)
                front = re.sub(rf"(?m)^(\s*-\s+){re.escape(wrong)}\s*$", lambda m: m.group(1) + correct, front)
                if n:
                    changes.append(f"{wrong} → {correct} (name)")

        by_key = {item.get("id"): item for item in verdict.get("works", []) or [] if isinstance(item, dict)}
        grouped: dict[str, list[dict]] = {}
        moved_quotes, ideas = [], []
        for entry in ideas_raw:                           # named ideas: checked against Wikipedia
            title, origin, context = work_title_author(entry)
            hits = wikipedia(title, 3)
            top = hits[0].partition(" — ")[0] if hits else ""
            types = wikidata_types(top) if top and same_title(title, top) else []
            link = idea_link(title, hits, types, tagged=True)
            if re.fullmatch(r"(?i)\s*(unspecified|unknown|none|n/?a|not (given|specified|named)|originator not given|various|-+|—)\s*", origin):
                origin = ""
            if link:
                if link[0] != title:
                    changes.append(f"{title} → {link[0]} (idea)")
                ideas.append({"title": link[0], "url": link[1], "origin": origin, "context": context})
            elif proven_not_a_work(title, hits, types):
                changes.append(f"Removed from Ideas: {title} (not an idea per Wikipedia/Wikidata)")
            else:                                         # no evidence either way: left as it is
                ideas.append({"title": title, "url": "", "origin": origin, "context": context})
        for key, work in works.items():
            item, raw_title = by_key.get(key, {}), work_title_author(works_raw[int(key[1:]) - 1])[0]
            idea = idea_link(work["title"], work["hits"], work["types"]) if not work["book"] else None
            if idea:                                      # "Broken window theory" filed as a work
                ideas.append({"title": idea[0], "url": idea[1], "origin": work["author"], "context": work["context"]})
                changes.append(f"Moved to Ideas: {raw_title} ({idea[0]})")
                continue
            no_work_evidence = (bool(work["hits"]) and not work["book"]          # a failed lookup is not evidence
                                and not any(WORK_EVIDENCE.search(x) for x in work["types"] + work["hits"]))
            if (item.get("action") == "remove" and proven_not_a_work(work["title"], work["hits"], work["types"])) \
                    or (work["kind"] == "not_a_work" and no_work_evidence and item.get("action") != "correct"):
                changes.append(f"Removed from Works: {raw_title} (not a work per Wikipedia/Wikidata)")
                continue
            own = next((h.partition(" — ")[2] for h in work["hits"] if same_title(work["title"], h.partition(" — ")[0])), None)
            if publisher and same_title(work["title"], publisher):
                changes.append(f"Removed from Works: {raw_title} (the show's publisher)")
                continue
            if item.get("action") == "remove" and own is not None and PERIODICAL.search(own):
                changes.append(f"Removed from Works: {raw_title} (a newspaper or magazine named, no piece of it cited)")
                continue
            if item.get("action") == "remove" and not work["book"] and own is None \
                    and re.fullmatch(r"[^.!?]{2,}\s\w+[^.!?]*\.", work["title"]) and len(work["title"].split()) >= 6:
                changes.append(f"Removed from Works: {raw_title[:60]} (a description, not a title)")
                continue
            if item.get("action") == "remove" and work["kind"] == "not_a_work" and work["hits"] and not work["book"] \
                    and not (own and WORK_EVIDENCE.search(own)) and not any(WORK_EVIDENCE.search(t) for t in work["types"]):
                changes.append(f"Removed from Works: {raw_title} (not a work by both checks; no record of such a work)")
                continue
            if item.get("action") == "move" and len(work["title"].split()) >= 4:
                moved_quotes.append(f"\"{work['title']}\" — {work['context'] or work['author'] or 'cited in the episode'}")
                changes.append(f"Moved to Quotes: {raw_title}")
                continue
            corrected = bare_title((item.get("title") or "").strip())
            if item.get("action") == "correct" and corrected and same_title(work["title"], corrected):
                new_author = (item.get("author") or "").strip()
                keep_author = not new_author or not work["author"] or not spelling_variant(work["author"], new_author)
                work["title"], work["author"] = corrected, work["author"] if keep_author else new_author
            if work["book"] and same_title(work["title"], work["book"].get("title", "")) and not work.get("named"):
                work["title"] = work["book"]["title"]            # a title the web named keeps the web's spelling
                if not work["author"] and readable(work["book"].get("author", "")):
                    work["author"] = work["book"]["author"]
            raw_title_only, raw_author, _ = work_title_author(works_raw[int(key[1:]) - 1])
            if re.fullmatch(r"(?i)\s*(unspecified|unknown|none|n/?a|not given|various|-+|—)\s*", raw_author or ""):
                raw_author = ""
            if (work["title"], work["author"]) != (raw_title_only, raw_author):
                changes.append(f"{raw_title} → {label(work)} (work)")
            heading = group_for(work["kind"], work["types"])
            if heading in {w_heading for w_heading, _ in GROUPS} or heading == "Other works":
                if any(same_work(work, other) for other in grouped.get(heading, [])):
                    continue                              # two spellings of one work
                grouped.setdefault(heading, []).append(work)

        # quotes: mechanical checks against the transcript
        new_quotes = []
        for quote in quotes_raw + moved_quotes:
            action, exact = check_quote(quote, transcript)
            if action == "remove":
                changes.append(f"Removed quote not found in the transcript: {quote[:60]}")
                continue
            if action == "snap":
                quote = re.sub(r'^[“"](.+?)[”"]', f'"{exact}"', quote, count=1)
                changes.append(f"Quote matched to the transcript wording: \"{exact[:50]}\"")
            new_quotes.append(quote)                       # the words as said, repetitions included

        # D. claims
        claims = [c for c in inventory.get("claims", []) or [] if isinstance(c, dict) and c.get("claim")][:MAX_CLAIMS]
        evidence_ids, claim_blocks = {}, []
        for n, claim in enumerate(claims, 1):
            claim["id"] = f"C{n}"
            query = (claim.get("query") or claim["claim"]).strip()
            hits = relevant(query, wikipedia_passages(query, 3) + studies(query, 3) + web(query, 6))[:6]
            lines, claim["own"] = [], []
            for hit in hits:
                eid = f"E{len(evidence_ids) + 1}"
                evidence_ids[eid] = hit
                claim["own"].append(eid)
                lines.append(f"  {eid}: {hit['title']} — {hit['snippet']}")
            claim_blocks.append(f"C{n}: {claim['claim']} (said by {claim.get('who') or 'a speaker'})\n" + ("\n".join(lines) or "  no evidence"))
        checked = people_check.tidy(model.ask(CLAIMS_PROMPT.format(claims="\n\n".join(claim_blocks)))) if claims else {}
        results = {item.get("id"): item for item in checked.get("claims", []) or [] if isinstance(item, dict)}
        rows = []
        for claim in claims:
            item = results.get(claim["id"], {})
            verdict_name = item.get("verdict") if item.get("verdict") in {"supported", "disputed"} else "not_checkable"
            cited = [eid for eid in item.get("evidence", []) or [] if eid in claim["own"]]   # its own evidence only
            if verdict_name != "not_checkable" and not cited:
                verdict_name = "not_checkable"                # no cited evidence, no verdict
            if verdict_name == "not_checkable":
                cited = []                                    # sources are shown only behind a verdict
            reason = re.sub(r"\s*\(?\bE\d+\b\)?,?", "", (item.get("reason") or "")).strip(" ,;")
            sources = [f"{evidence_ids[e]['title']} — {evidence_ids[e]['snippet']}" for e in cited]
            if verdict_name == "disputed" and not (same_period(claim["claim"], sources + [reason], episode_date(text))
                                                   and confirmed_contradiction(model, claim["claim"], sources, episode_date(text))):
                verdict_name, cited = "not_checkable", []      # a dispute needs same-period evidence and a quoted contradiction
            rows.append((verdict_name, claim, reason, cited))

    record = job_dir(text)
    details = {
                "people": found["people"], "people_evidence": found["evidence"], "people_unanswered": found["unanswered"],
                "inventory": inventory, "names_works": verdict, "claims": checked,
                "works_evidence": {k: {x: w[x] for x in ("title", "author", "kind", "types", "hits", "book")} for k, w in works.items()},
                "claims_evidence": evidence_ids, "unreadable_answers": getattr(model, "unreadable", [])}
    if record is not None:                               # a pass that fails below must not undo the record of the last one
        try:
            podnote.atomic_write(record / ATTEMPT, json.dumps(details, ensure_ascii=False, indent=2, default=str))
        except OSError:
            pass

    # E. render
    # Only claims with a verdict are shown; unchecked claims are left out of the note entirely.
    rows = sorted((row for row in rows if row[0] != "not_checkable"), key=lambda row: row[0] != "disputed")
    footnotes, claims_md = [], ""
    if rows:
        table = ["| Claim | Who | Verdict | Sources |", "| --- | --- | --- | --- |"]
        for verdict_name, claim, reason, cited in rows:
            marks = []
            for eid in cited:
                hit = evidence_ids[eid]
                snippet = cell(html.unescape(hit.get("snippet", "")))[:160]
                footnotes.append(f"[^{len(footnotes) + 1}]: [{cell(hit['title'])}]({hit['url']})" + (f" — {snippet}" if snippet else ""))
                marks.append(f"[^{len(footnotes)}]")
            shown = VERDICTS[verdict_name] + (f" — {cell(reason)}" if reason else "")
            who = claim.get("who") or ""
            who = "—" if re.fullmatch(r"(?i)\s*(not specified|unspecified|unknown|none|n/?a|a speaker|research)?\s*", who) else who
            table.append(f"| {cell(claim['claim'])} | {cell(who)} | {shown} | {' '.join(marks) or '—'} |")
        claims_md = "## Claims checked\n\n" + "\n".join(table)

    unique_ideas = []
    for idea in ideas:
        if not any(same_title(idea["title"], other["title"]) for other in unique_ideas):
            unique_ideas.append(idea)
    refs_md = render_references(grouped, new_quotes, unique_ideas)
    body = strip_generated(body)
    parts = [body.rstrip("\n")]
    doubtful = people_check.unconfirmed(found["people"], body + refs_md)
    if doubtful:
        parts.append(doubtful)
    if claims_md:
        parts.append(claims_md)
    if refs_md:
        parts.append(refs_md)
    log = changes + (["Wikipedia did not answer; works were left as they were."]
                     if works and not any(w["hits"] for w in works.values()) else []) \
        + (["The model's claims answer could not be read; claims were left unchecked."] if claims and not results else []) \
        + unanswered_line(found["unanswered"] + verdict.get("unanswered", []))
    if log:
        parts.append("> [!info]- Verification log\n" + "\n".join(f"> - {line}" for line in log))
    if footnotes:
        parts.append("\n".join(footnotes))
    body = "\n\n".join(parts) + "\n"

    disputed = sum(1 for row in rows if row[0] == "disputed")
    if front + body != text:                             # the note says when it changed; the check stays outside
        front = re.sub(r'(?m)^updated: .*$', f'updated: "{notes.utc_now()}"', front)
        issues = podnote.validate(front + body)
        if issues:
            raise VerifyError("verified note fails the metadata check: " + ", ".join(issues))
        if path.read_text(encoding="utf-8") != text:     # the note was re-made meanwhile: keep the newer one
            raise VerifyError("the note changed during verification; not written")
        podnote.atomic_write(path, front + body)
    keep_names(found)
    if record is not None:
        merge_record(record / "verify-record.json", **details, name_fixes=spelled, verified_at=notes.utc_now(), changes=len(changes),
                     claims_checked=len(rows), claims_disputed=disputed,
                     note_sha256=hashlib.sha256((front + body).encode()).hexdigest())
        (record / ATTEMPT).unlink(missing_ok=True)
    return len(changes), len(rows)


def in_language(model, text: str):
    """The model set to the note's language, and Wikipedia asked in it first."""
    spoken = re.search(r"(?m)^language: ['\"]?(\w+)", text)
    spoken = spoken.group(1) if spoken else languages.DEFAULT
    WIKI_LANGUAGES[:] = list(dict.fromkeys([spoken, "en"]))   # the note's language first, then English
    model.language = languages.name(spoken)
    return model


def people_pass(text: str, body: str, transcript: str, description: str, model) -> dict:
    """The people of the note checked (people_check); "fixes" is what to respell. What was confirmed is kept."""
    front = notes.read_front(text)
    quotes = reference_entries(body)[2]
    hosts = [h for h in front.get("hosts") or [] if isinstance(h, str)]           # the registry's own spelling
    named = list(dict.fromkeys(people_check.speakers(quotes, podnote.split_entry) + candidate_names(body)))
    named = [n for n in named if n not in hosts and all(n not in h.split() for h in hosts)]   # "Rowan", host Rowan Ellis
    show = str(front.get("show") or "")
    known = people_check.load(podnote.STATE / "people.json").get(show, {})
    found = people_check.check(named, transcript, f"{front.get('episode') or ''}\n{description}",
                               known, model, wikipedia=wikipedia, wiki_url=wiki_url, web=web, hosts=hosts)
    found["fixes"] = people_check.fixes(found["people"], f"{body}\n{transcript}", hosts)
    found["show"] = show
    return found


def keep_names(found: dict) -> None:
    """Remember what was confirmed: only once the note it was found for is written."""
    people_check.remember(podnote.STATE / "people.json", found["show"],
                          [p for p in found["people"] if p["status"] != "unconfirmed"], notes.utc_now(), podnote.atomic_write)


def still_true(fixes_: dict[str, str], body: str) -> dict[str, str]:
    """Of an earlier pass's corrections, those this note still carries; a note made again may know better."""
    shown = people_check.PROTECTED.sub("", body)
    return {wrong: right for wrong, right in fixes_.items()
            if people_check.stands_in(right, shown) and not people_check.stands_in(wrong, shown)}


def respell_note(front: str, body: str, found: dict, changes: list[str]) -> tuple[str, str]:
    """The note with the people's names corrected: guests, and the body below the publisher's own title."""
    front = re.sub(r"(?ms)^guests:.*?(?=^\S)", lambda m: people_check.respell(m.group(0), found["fixes"]), front)
    title = re.match(r"\s*# .*\n", body)
    head = title.group(0) if title else ""
    fixed = head + people_check.respell(body[len(head):], found["fixes"])
    changes.extend(f"{wrong} → {right} (name)" for wrong, right in found["fixes"].items()
                   if " " in wrong or all(not whole.endswith(f" {wrong}") for whole in found["fixes"]))
    return front, fixed


def names_works_verdict(model, names: dict, works: dict, description: str) -> dict:
    """The model's verdicts on the other names and the works, asked again for whatever it left out."""
    verdict: dict[str, list] = {"names": [], "works": []}
    for _ in range(2):
        left = {kind: {k: v for k, v in items.items() if all(k != done.get("id") for done in verdict[kind])}
                for kind, items in (("names", names), ("works", works))}
        if not left["names"] and not left["works"]:
            break
        reply = people_check.tidy(model.ask(NAMES_WORKS_PROMPT.format(
            description=description or "none",
            names="\n".join(f"{k}: {n}\n  evidence: {' | '.join(ev) or 'none'}" for k, (n, ev) in left["names"].items()) or "none",
            works="\n".join(f"{k}: {w['title']} ({w['author'] or 'no author given'}) [{w['kind'] or 'type unknown'}]\n"
                            f"  evidence: {' | '.join(w['evidence']) or 'none'}" for k, w in left["works"].items()) or "none")))
        for kind in verdict:
            verdict[kind] += [item for item in reply[kind] if item.get("id") in left[kind]
                              and item.get("action") in {"keep", "correct", "move", "remove"}]
    judged = {item["id"] for item in verdict["names"]}
    return {**verdict, "unanswered": [name for key, (name, _) in names.items() if key not in judged]}


def unanswered_line(names: list[str]) -> list[str]:
    return [f"These names could not be checked and are as heard: {', '.join(dict.fromkeys(names))}."] if names else []


def earlier_fixes(record: Path | None) -> dict[str, str]:
    """The name corrections earlier passes made, for readers of the transcript (the digest)."""
    kept = json_file(record / "verify-record.json").get("name_fixes") if record else {}
    return kept if isinstance(kept, dict) else {}


def json_file(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def names_only(path: Path, model=None) -> int:
    """Check only the people's names of a note already verified; returns how many were corrected."""
    text = path.read_text(encoding="utf-8")
    record = job_dir(text)
    if record is None or not json_file(record / "verify-record.json").get("verified_at"):
        raise VerifyError("not a verified note with its working files; verify it first")
    front, body = split_note(text)
    transcript, description = job_files(text)
    changes: list[str] = []
    model = in_language(model or Model(), text)
    before = people_check.SECTION.search(body)
    body = people_check.SECTION.sub("", body)
    transcript = people_check.respell(transcript, still_true(earlier_fixes(record), body))
    with model:
        found = people_pass(text, body, transcript, description, model)
    front, body = respell_note(front, body, found, changes)
    # a name doubtful before and not reached this time stays doubtful
    settled = found["people"] + [{"heard": n, "name": n, "status": "unconfirmed"} for n in found["unanswered"]
                                 if before and people_check.stands_in(n, before.group(0))]
    doubtful = people_check.unconfirmed(settled, body)
    if doubtful:
        spot = re.search(r"(?m)^(?:## (?:Claims checked|References)$|> \[!info\]- Verification log$|\[\^\d+\]: )", body)
        at = spot.start() if spot else len(body)
        body = body[:at].rstrip("\n") + f"\n\n{doubtful}\n\n" + body[at:]
    lines = [line for line in changes + unanswered_line(found["unanswered"]) if f"> - {line}\n" not in f"{body}\n"]
    if lines:
        listed = "".join(f"> - {line}\n" for line in lines)
        marker = "> [!info]- Verification log\n"
        if marker in body:
            body = body.replace(marker, marker + listed, 1)
        else:
            spot = re.search(r"(?m)^\[\^\d+\]: ", body)
            at = spot.start() if spot else len(body)
            body = body[:at].rstrip("\n") + f"\n\n{marker}{listed}\n" + body[at:]
    body = body.rstrip("\n") + "\n"
    if front + body != text:
        front = re.sub(r'(?m)^updated: .*$', f'updated: "{notes.utc_now()}"', front)
        issues = podnote.validate(front + body)
        if issues:
            raise VerifyError("the note fails the metadata check: " + ", ".join(issues))
        if path.read_text(encoding="utf-8") != text:
            raise VerifyError("the note changed during the check; not written")
        podnote.atomic_write(path, front + body)
    keep_names(found)
    fresh = {"people": found["people"], "people_evidence": found["evidence"], "people_unanswered": found["unanswered"],
             "name_fixes": {**still_true(earlier_fixes(record), body), **found["fixes"]}}
    if already_verified(text, front):                    # still the note that was verified, respelled
        fresh["note_sha256"] = hashlib.sha256((front + body).encode()).hexdigest()
    merge_record(record / "verify-record.json", **fresh)
    return len(changes)


def already_verified(text: str, front: str) -> bool:
    """Has this very note been verified? The job record holds the fingerprint of the note it verified."""
    record = job_dir(text)
    path = record / "verify-record.json" if record else None
    if not path or not path.is_file():
        return False
    return json.loads(path.read_text(encoding="utf-8")).get("note_sha256") == hashlib.sha256(text.encode()).hexdigest()


def merge_record(path: Path, **fields) -> None:
    current = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    current.update(fields)
    podnote.atomic_write(path, json.dumps(current, ensure_ascii=False, indent=2, default=str))


def label(work: dict) -> str:
    return work["title"] + (f" ({work['author']})" if work["author"] else "")


def cell(text: str) -> str:
    return " ".join(str(text).replace("|", "/").split())


def strip_generated(body: str) -> str:
    """Remove what this pass writes (and the old QA pass wrote), so a rerun starts clean."""
    body = re.sub(r"(?ms)^## (Claims checked|Names not confirmed|References|QA|Verification)\n.*?(?=^## |\Z)", "", body)
    body = re.sub(r"(?ms)^> \[!info\]- Verification log\n(?:>.*\n?)*", "", body)
    body = re.sub(r"(?m)^\[\^\d+\]: .*\n?", "", body)
    return re.sub(r"\n{3,}", "\n\n", body).rstrip("\n") + "\n"


def render_references(grouped: dict[str, list[dict]], quotes: list[str], ideas: list[dict] | None = None) -> str:
    blocks = []
    books = grouped.get("Books", [])
    if books:
        rows = ["| Title | Author | Cited for | Find |", "| --- | --- | --- | --- |"]
        for work in books:
            book = work["book"] or {}
            label, url = book_link(work["title"], work["author"], book.get("work", ""), book.get("edition", ""))
            find = "—" if no_shop_link(work) else f"[{label}]({url})"
            rows.append(f"| *{cell(work['title'])}* | {cell(work['author'] or '—')} | "
                        f"{cell(work['context'] or '—')} | {find} |")
        blocks.append("### Books\n" + "\n".join(rows))
    for heading in ("Films & TV", "Papers & reports", "Laws", "Other works"):
        items = grouped.get(heading, [])
        if items:
            blocks.append(f"### {heading}\n" + "\n".join(
                f"- *{w['title']}*" + (f" ({w['author']})" if w["author"] else "") + (f" — {w['context']}" if w["context"] else "")
                for w in items))
    if ideas:                                             # linked to the Wikipedia article when there is one
        blocks.append("### Ideas\n" + "\n".join(
            "- " + (f"[{i['title']}]({i['url']})" if i["url"] else i["title"]) + (f" ({i['origin']})" if i["origin"] else "")
            + (f" — {i['context']}" if i["context"] else "") for i in ideas))
    if quotes:
        callouts = []
        for quote in quotes:
            pieces = podnote.split_entry(quote)
            text, who = pieces[0], pieces[1] if len(pieces) > 1 else ""
            callouts.append(f"> [!quote] {cell(who).rstrip('.') or 'Quote'}\n> {text.strip()}")
        blocks.append("### Quotes\n" + "\n\n".join(callouts))
    return "## References\n\n" + "\n\n".join(blocks) if blocks else ""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("note")
    parser.add_argument("--names", action="store_true", help="only check the people's names of a note already verified")
    args = parser.parse_args()
    import users
    refused = users.admin_only("run the validation pass")
    if refused:
        results.emit("STOPPED", f"{refused}")
        return 1
    try:
        if args.names:
            print(f"Names: {names_only(Path(args.note))} corrected")
            return 0
        changes, claims = verify(Path(args.note))
    except VerifyError as error:
        results.emit("STOPPED", f"{error}")
        return 1
    print("Verified: already verified, skipped" if changes < 0 else f"Verified: {changes} changes, {claims} claims")
    return 0


if __name__ == "__main__":
    sys.exit(main())
