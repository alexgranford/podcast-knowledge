# Changelog

Each release, newest first. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/).

## [6.8.1] - 2027-01-02

See what the skill writes before you install it. Digests made with a local model also come out cleaner.

### Added

- **Examples.** The [examples folder](examples/README.md) has eight notes and three digests on technology, insurance, politics, history and science.
- **What you get.** The README explains each kind of output: episode notes, show digests, topic digests, messages and the list of shows. It links to an example of each part of a note.

### Fixed

- **Digests made with a local model** are cleaned of leftover layout such as "Box:" and HTML tags, and a section no longer repeats its summary when the model puts a label on the same line as the text. The title of a sample digest says what period it covers.
- **Long digests on a Mac with 24 GB.** When the transcripts for one theme need more memory than the model server has, that theme is written from the notes. Before, the whole digest stopped.
- **Digest headings** more often name who makes a claim when it is an opinion, a forecast or a criticism. Before, a heading could state it as fact.
- **Shows with no recorded hosts.** A note no longer lists "Not known" as the host.
- **References.** Working labels such as "[idea]" and "[quote]" no longer appear in the lists. When an episode names a writer but no book, the note no longer picks one of their books at random. Lists of authors no longer have a double comma.
- **Manual.** It no longer mentions `Podcasts.base`, a file that the skill does not create.
- **Model server errors.** When the server reports a failure inside a normal answer, the message now says what it reported.

## [6.8.0] - 2027-01-01

Use podcast-knowledge with more agents and more model servers. Existing oMLX settings still work.

**When updating:** Run `python3 scripts/setup_vad.py` once, with the Python that runs the skill. Until then, transcription stops with the message "VAD runtime readiness/hash validation failed".

### Added

- **More agents.** The manual explains how to install the skill in agents other than Hermes, and how to schedule the queue and followed shows with `cron` or another scheduler. `SKILL.md` explains what to do without a schedule.
- **More model servers.** The skill uses `/v1/audio/transcriptions` for speech and `/v1/chat/completions` for text, on one server or on two. The manual lists the servers tested. With oMLX, the skill still loads and unloads the models.
- **A set-up check.** `scripts/check_setup.py` lists what is ready and what is missing. `--try` also sends each model a short request.
- **Settings outside the skill folder.** `~/.podcast-knowledge/settings.env` is read when the skill folder has no `.env`, so your settings are kept when an installer replaces the folder.
- **`PODNOTE_SERVER_URL` and `PODNOTE_SERVER_KEY`** set the model server for speech, and for text too unless `PODNOTE_BASE_URL` is set. `OMLX_BASE_URL` and `OMLX_SCRIPT_API_KEY` still work.

### Changed

- **Takeaway.** The sentence under the participants now gives one specific idea from the episode. The chat message quotes it.
- **Documentation.** The README is a shorter overview with a link to a real note. The manual starts with installation and everyday use. The architecture and the data model follow.
- **Separate text server.** When `PODNOTE_BASE_URL` is set, that server now handles the source checks as well as the notes.
- **Settings file.** The skill reads its values directly and does not add them to the environment of the programs it starts.
- **Speech-detection folder.** The default is now inside `PODNOTE_STATE`. An existing `/var/lib/podnote/vad-runtime` is still used.

### Fixed

- **Hermes installation.** `hermes skills install alexgranford/podcast-knowledge/` passes the Hermes install scan.
- **Text server address.** An address ending in `/v1` now works.
- **Commands for several shows.** `SKILL.md` quotes them, so the shell keeps the shows together.

## [6.7.2] - 2026-12-21

### Fixed

- **Well-known names were listed as not confirmed** though sources spell them as heard. Every source found now counts, not only those the model cites; "J. D." and "JD" are one name; a title before a surname says who is meant; and a phrase such as "the company's CEO" is not a name. Only confirming changed: a correction needs what it needed before.

## [6.7.1] - 2026-12-21

### Added

- **Every person a note names is checked against outside sources.** Who they are is read from the transcript, then the spelling is looked up in the show notes, Wikipedia and a web search for the name with that role. A correction is made everywhere in the note, the credit of each quote included, and only when the source fits who the person is. The digest reads the same corrections.
- **A name nothing confirms is said to be so,** in a "Names not confirmed" section, instead of looking certain.
- **Confirmed names are remembered per show** (`people.json`), so they are right next time without a search.
- **`podverify.py --names "<note>"`** checks only the people's names of a note already verified.

### Fixed

- **A name ending in s lost it** before it was looked up ("Rhodes" as "Rhode"), so it was checked wrongly and its correction never matched the note.
- **An empty or partial answer counted as a check.** Names and works the model leaves out are asked about again, and names that still could not be checked are listed in the verification log.
- **Quote credits never received a name's correction.** They were read before the names were corrected.
- **The summary was read to the end of the note,** so names and claims were also taken from the reference list and the footnotes.

## [6.7.0] - 2026-12-21

### Added

- **Vocabulary check.** After transcription and before the note, `asr/vocab-check-v1.json` reports how the transcript spells the names the episode is likely to say: `matched`, `suspect` (close in spelling and sound), `conflict` (close to two names) or `not_observed`, with where each suspect is. Its glossary is the names context, plus names the show notes give once and the title's proper nouns, plus approved spellings from `names.txt` and the show's name fixes. A check that fails never stops an episode. `scripts/vocab_check.py <job folder>` prints the latest check's proposals.
- **Misspelled names are fixed before the note is written.** A misspelling safe to correct is fixed in the copy the note is written from; the transcript itself never changes. Safe means an approved rule's known wrong spelling, or, in English, a person's full name or a show name of two or more words, capitalised, word for word, at least one word other than "The" or "of" exact and the rest close in spelling and sound or very close in spelling, and nowhere spelled right in the episode. The copy is kept with the written note (`asr/transcript-note-<fingerprint>.json`, named in `note-record.json`), and the fact check and the digest read quotes from it; a re-make that fails before its note is written leaves the note and its copy as they were. Your `names.txt` and name-fix rules still apply to the note's text as before. Other eligible suspects ("malaria" for Malacca, a surname alone) may be given to the note model, at most eight per part, with the part of the transcript they occur in, as a name they may be, for the model to use only where the passage is about that name. A note written before 6.7 is not rewritten.

### Changed

- **The names context ends with the show's own short name** (the title before any tagline, at most three words), so a coined name such as a show's own is spelled as the show spells it. It is kept even when the registry has learned it as one of the show's advertisers. A show with no reliable names now gets a context of its name alone, so a window with little speech may be asked twice (the read-back check's "too few words"), as named shows' windows already were.

### Fixed

- **Too few words for the speech is caught in every answer.** A speech model can drop the speech and return a sentence for a whole window; this was caught only in answers asked with the names hint, so a model that takes no hint (Cohere) was never checked. Every answer, with the hint or without, is now measured against the speech VAD found in its audio (under 40 words per minute of speech, from half a minute of speech; characters counted for scripts without spaces) and a short one is asked for again in pieces, as for a loop. The answer is kept whole whenever the pieces are no better (fewer words, a loop, missed speech, a failed cut), so shortage never stops an episode; a piece still short at the smallest size is kept and counted in the window's record. None of 1,017 saved windows (slowest 91 words per minute of speech) would have been caught.
- **An answer left on disk by a crash is checked before it is kept.** The speech model's answer is written before the loop and read-back checks run; an interrupted attempt's answer was accepted unchecked. Now it is checked against the context that answer was asked with (recorded before each request, `raw/*.prompts.json`), and one that fails, or whose context was not recorded (an attempt begun before 6.7), is asked for again within the same attempt, so it never uses up the window's attempts.

## [6.6.0] - 2026-12-21

### Added

- **ASR profiles: the speech model is chosen per language, and per show.** `references/current/asr-profiles-v1.json` declares the speech models (their languages, how each is told the language, whether it takes a names hint, whether it gives word times) and the profiles that use them. The default, `qwen`, transcribes exactly as before. `cohere` uses Cohere Transcribe 2, which takes no hint and is told the language as a code. A show's setting wins over the language's default, and its setting for one language over its setting for all of them: `podshows.py asr <show> = <profile> [for <language>]`, or `= default` to clear it. `podshows.py asr <show>` shows the choice and why, without transcribing anything.
- **A profile that cannot take the episode's language stops it with a message.** It is never sent to another model instead.
- **A transcription finishes with the profile it began with** (`asr/asr-profile-v1.json`, written when it starts). A changed setting applies to the next episode, or to this one with `--retranscribe`; a non-default profile is part of every window's identity. Transcriptions begun before 6.6 finish as they were asked then.

### Changed

- **The names hint's record says what happened.** A window's `asr_hint` is `sent` (was `used`), `none` when no name was reliable, `not sent: <why>` when the model takes no hint, or `dropped: <why>`. `sent` means the request carried the names and the answer passed the echo and loop checks, not that the model used them.
- `omlx_request.py` takes `--word-timestamps` (sent only when a profile asks for word times).

## [6.5.2] - 2026-12-19

### Fixed

- **A failed web search is no longer silent.** When Brave Search refuses (a plan or spend limit, a refused key, rate limiting) or cannot be reached, the validation pass records it in `PODNOTE_STATE/web-search.log` (time and kind only; never the query). `podstatus.py` shows the failures of the last 24 hours and lists them under `--problems`, so claims checked without web evidence are no longer mistaken for claims the web had nothing on. Without a key, `podstatus.py` says web search is off.

## [6.5.1] - 2026-12-19

Fixes from an independent review of 6.5.0. No new settings. On upgrade, delete `themes.md` and `summary.md` in any job folder still waiting for a retry: 6.5.0 may have made them from an incomplete transcript.

### Fixed

- **A group's tags are checked when they are set.** `group <name> --tags` refuses a tag the digest's note could not carry (spelling, a tag given twice, one missing from the notes folder's tag list); a tag YAML would read as a number or a yes/no (`2025`, `no`) is written quoted. Before, a bad tag was saved and every digest of that group then failed to save its note, falling back to the chat.
- **A digest folder or knowledge folder that has moved outside the notes folder no longer stops the digest.** The explanations are left out, or the whole digest goes to the chat, as the manual says; before, the digest was tried again and given up.
- **One person's messages go out in the order they were queued.** When a send failed, later parts of a digest could arrive before the earlier part. A message held for a later time (a digest kept for the group's next day) does not hold up the others.
- **`.env` lines written as `export NAME=value` are read.**
- **A second validation pass keeps the References.** Running `podverify.py` again on a verified note (by hand, or after the job's files were cleared) dropped its quotes and its books table; it now reads the layout it wrote.
- **Cantonese (`yue`) and Filipino (`fil`) notes pass the note check.** Three-letter language codes are allowed. A notes folder with its own podcast profile must allow them too (`"pattern": "[a-z]{2,3}"`).
- A model's name correction is never read as a substitution pattern.
- A model name that YAML would misread is quoted in the digest note's front matter.
- **A note is never finished from themes made while a part was missing.** When one part's model call failed, the themes and summary made from the incomplete notes were cached, and the retry then wrote a "complete" note without that part. They are now cached only from complete parts.
- **Re-making a note already in the library is the admin's.** A member's `podqueue.py add <link> --force` still makes the other source's copy of an episode, but no longer overwrites an existing note.
- **A second validation pass keeps a linked idea's title whole** ("Agency (philosophy)" stayed one title), and a quote with a " - " inside it keeps its speaker.
- Names-file rules tagged with a three-letter language code (`[yue]`) are read; a fix's text is never read as a substitution pattern; a rewritten note keeps its file permissions; the install check covers the modules the monitor loads; a damaged verification retry entry no longer stops `podstatus`.
- **An episode ending in a few minutes of music or silence is transcribed** (when speech detection finds no speech there). A window with no speech in it (most often the last) failed the episode for good; it is now left out of the transcript and never sent to the speech model. An episode with no speech anywhere stops with a clear message.
- **A model server that fails mid-transcription is retried later**, as the manual says (a dropped connection, a server error, busy), resuming where it stopped. Once the same part has failed on both its tries, the failure is final rather than a later try transcribing the whole episode again (before, a server that stayed down could set that off).
- **YouTube refusing the stream again after a fresh link is retried later**, as the manual says (an outdated yt-dlp looks like this).
- **A quote's own dashes are kept.** A quote with " - " inside is no longer cut short or dropped as too short when the note is made, and a quote with no speaker is never split.

## [6.5.0] - 2026-12-17

### Added

- **Each digest group has its own schedule.** `poddigest.py group <name> --days mon-fri --time 07:00 --skip sat,sun`: the days it is due, the time (London), and days on which it is never written, tried again or sent by the queue, even late. Unset, a group is due on Mondays at 07:00 and skips no day, as before.
  - A late digest is still written until the next one is due. A day to skip ends that, and its episodes go into the next digest.
  - A digest finished after midnight on a day to skip goes out on the first day that is not. Sending is unchanged: a message already handed over on an open day is tried again as before, whatever the day.
- `poddigest.py group` says which of its shows are not switched on for the digest yet, and `status` gives each group's schedule.

### Changed

- **Every digest belongs to a group.** A show put in a digest without a group gets one of its own, named after it. There is no general digest any more.
- A digest with more than one day a week is headed by its day ("Thursday 17 December 2026") instead of "week to".
- `poddigest.py preview` needs `--group` or `--shows`.

### Upgrade

- Digest groups carry on as they were.
- Shows in the general digest (those without a group) are in none until they have a group. `poddigest.py status` names them. Give them one together with `poddigest.py group <name> --shows "<show>; <show>"`, or each its own with `podshows.py themes <show> = on`.

## [6.4.0] - 2026-12-15

### Added

- **Digest groups.** `poddigest.py group <name> --shows "<show>; <show>"` gives a set of shows a digest of its own, with its own note, message, progress and retries. Shows in no group share one, as before.
- **Plain-English explanations.** A group can name a folder of your own reference notes (`--knowledge`). Each theme then ends with a box that explains the idea behind it from those notes, with links to them.
  - Only the local text model reads the folder, and only when its server is on this machine or the local network. Hermes' main model is never given the folder or the explanations.
  - An explanation that retells the episode, misses the theme's subject, or says what the notes do not is left out. It never holds a digest up.
- **A link that opens the note in Obsidian** (`PODNOTE_OPEN_URL`, `PODNOTE_VAULT`), through a small page in `docs/open/`. Without the settings the message names the note's path.
- `poddigest.py preview` takes `--group`, and `--save` to keep the note as a sample.

### Changed

- **The digest is now a note**, in `_Digests` in the podcasts folder, and the chat gets its headlines. If the note cannot be saved, the chat gets the whole digest.
- **Each theme opens with its point.** A box gives the main point and key figures in one paragraph; the text goes on from it without repeating it, with bullets where several things stand side by side.

### Upgrade

- Nothing is needed: an existing digest carries on where it was, and its next issue is a note. Groups, explanations and the link are off until you set them.

## [6.3.0] - 2026-12-15

### Added

- **A weekly themes digest.** On Mondays from 07:00 London time the queue sends one read on what the week's episodes argued, for the shows the admin chose (`podshows.py themes <show>; <show> = on`).
  - The themes are planned from the notes, then each is written from its own episodes' transcripts. Episodes that answer the same question differently are set against each other.
  - Links, episode lists and "across n shows" come from the code. A note not yet checked is marked as unverified.
  - One episode is enough, a week without any sends nothing, and no episode is covered twice. A missed Monday is caught up; a failure is retried, then reported.
  - `poddigest.py preview` prints one without saving or sending anything.
- **Quiet shows.** `podshows.py quiet <show>; <show> = on` stops the message for each finished episode, for the admin only. Notes are still made, other people still get theirs, and failures are still reported.
- **`PODNOTE_DIGEST_MODEL=hermes`** writes the digest with the main model set in Hermes: a plain request without tools or memory. The local model takes over when it fails. Unset, the local model writes it. If Hermes' main model is hosted, the digest's notes and transcripts are sent to it.

### Changed

- A note whose validation pass was given up now says "Not verified" in its verification log, until a later check succeeds.

### Upgrade

- Nothing to do: both settings are off until you turn them on. The store gains one table by itself; an earlier version ignores it.

## [6.2.0] - 2026-11-23

### Changed

- **The model server key is `OMLX_SCRIPT_API_KEY`.** Hermes 0.23.2 keeps the keys its own settings use (its speech and vision settings use `OMLX_API_KEY`) away from scripts, so the queue could no longer reach the model server. The skill now reads only `OMLX_SCRIPT_API_KEY`; an oMLX API-only sub-key is enough for everything it does (models, speech, text, loading and unloading).
- **Upgrade:** add `OMLX_SCRIPT_API_KEY` to your `.env` (an oMLX sub-key, or the same value as before). The old name is not read, and there is no fallback to it; without the new one the run stops with `OMLX_SCRIPT_API_KEY is not configured`.

## [6.1.2] - 2026-11-09

### Fixed

- **Loops that survive the first cuts.** 6.1.1 cut a looping window in two and each half once more, then stopped the episode. One real window still looped in a 69-second stretch that both of its halves transcribed cleanly, so the cut now continues while a stretch is at least a minute long (pieces of about 30 seconds at the finest). The episode stops, with no looped text kept, only when a stretch under a minute still loops.

## [6.1.1] - 2026-11-09

### Fixed

- **Repetition loops.** The speech model can get stuck and write one word or one paragraph over and over; a 15-minute window came back as 8,000 words of "no no no", and the check that accepts a window by its time coverage let it through. Every answer is now measured for repeated passages. A looping answer with a context is asked for again without it; one that loops without it is cut in two at a pause and each half is transcribed alone, which gave a clean transcript on the window that triggered this. A quarter of a window that still loops stops the episode, and no looped text is kept.
- On a sample of 845 saved windows the check flagged the 11 loops (62% to 100% repeated) and nothing else (the next highest was 2%).
- **Not redone.** Episodes already made keep their text; see the manual for how to transcribe one again.

## [6.1.0] - 2026-11-08

### Changed

- **Speech recognition is told the episode's names only.** Each window's context is now the hosts', guests' and organisations' names, separated by spaces. The labels, titles and description it carried before are gone.
  - Guests and organisations come from the show notes only when the title names them too or the notes do twice. Chapter headings, sponsor copy, links and a phrase named once are left out.
  - With no reliable name, a window is sent without context.
- **One retry, without context.** A window whose answer reads the names out first, is too short or mostly repeats them is transcribed once more without context. The second, shorter context is gone.
- **Read-out check.** It looks for the context said word for word at the start of the answer. Speech naming the same people in its own words is kept.

### Why

- With the earlier context, about a quarter of windows were read back and needed up to three requests.
- On a 10-window comparison, names only fixed a few spellings, made one worse, and left most text as it was without context. Existing transcripts are not redone.

## [6.0.1] - 2026-11-04

### Fixed

- **Empty listings.** A feed or YouTube listing served empty at a show's first read no longer makes the next read queue the whole back catalogue. An empty listing now counts as unreadable.
- **Settings file.** `.env.example` reads as documented. Inline comments are no longer part of the values.
- **User list.** A `users.json` that cannot be read is never written over. Readers send nothing until it is fixed.
- **Unknown chat callers.** A chat session that does not say who is asking gets no access.
- **Admin-only jobs.** Only the admin, cron or a shell runs the queue worker and the show monitor, or reads the weekly digest.
- **Streams tab seen late.** When a channel's Streams tab is read for the first time after the watch began, streams released since then are queued.
- **Same title, two episodes.** Two episodes of one source with the same title are both made. Two equal-title candidates leave a twin match in doubt, so the episode is made.
- **The admin's message.** The admin's copy of a finished note goes through the outbox and is retried like everyone else's. A set-up with no delivery address for the admin still gets it as cron output.
- **Smaller fixes:**
  - a GUID shared by two feed entries is settled by the audio URL;
  - `done.txt` is written only after the finishing transaction commits;
  - a follow notice is sent before the show table is redrawn;
  - a failed yt-dlp rollback is reported as failed;
  - setting up a new store is done by one process at a time.

### Changed

- **README.** The privacy, language and crash-safety claims say what holds. The installation uses a venv and creates the state folder.
- **CI** tests Python 3.11 and 3.12.
- **LICENSE** holds the MIT text only. The bundled model's licence stays in `assets/silero-vad/`.

## [6.0.0] - 2026-11-03

YouTube as a second source, every episode in its own language, several people on one installation, and crash-safe bookkeeping.

[Unreleased]: https://github.com/alexgranford/podcast-knowledge/compare/v6.8.1...HEAD
[6.8.1]: https://github.com/alexgranford/podcast-knowledge/compare/v6.8.0...v6.8.1
[6.8.0]: https://github.com/alexgranford/podcast-knowledge/compare/v6.7.2...v6.8.0
[6.5.0]: https://github.com/alexgranford/podcast-knowledge/compare/v6.4.0...v6.5.0
[6.4.0]: https://github.com/alexgranford/podcast-knowledge/compare/v6.3.0...v6.4.0
[6.3.0]: https://github.com/alexgranford/podcast-knowledge/compare/v6.2.0...v6.3.0
[6.2.0]: https://github.com/alexgranford/podcast-knowledge/compare/v6.1.2...v6.2.0
[6.1.2]: https://github.com/alexgranford/podcast-knowledge/compare/v6.1.1...v6.1.2
[6.1.1]: https://github.com/alexgranford/podcast-knowledge/compare/v6.1.0...v6.1.1
[6.1.0]: https://github.com/alexgranford/podcast-knowledge/compare/v6.0.1...v6.1.0
[6.0.1]: https://github.com/alexgranford/podcast-knowledge/compare/v6.0.0...v6.0.1
[6.0.0]: https://github.com/alexgranford/podcast-knowledge/releases/tag/v6.0.0
