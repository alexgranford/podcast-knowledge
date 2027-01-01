# podcast-knowledge manual

How to install, run and maintain podcast-knowledge. The [README](../README.md) gives an overview and an example.

**Three terms used below:**

- **Window** — about 15 minutes of audio, transcribed in one request.
- **Validation pass** — the second pass over a saved note. It checks quotes against the transcript, and names, works and claims against outside sources.
- **Themes digest** — one note on what several episodes argued, by theme.

**Contents:** [Prerequisites](#prerequisites) · [Installation](#installation) · [Usage](#usage) · [Configuration](#configuration) · [Models](#models) · [How it works](#how-it-works) · [Architecture](#architecture) · [Data definitions](#data-definitions) · [Testing and validation](#testing-and-validation) · [Limitations and failure modes](#limitations-and-failure-modes) · [Repository layout](#repository-layout)

## Prerequisites

| need | what | notes |
| --- | --- | --- |
| required | a Mac with Apple Silicon for the reference models | see [The reference models](#the-reference-models) |
| required | Python 3.11+ and `ffmpeg` (with `ffprobe`) | on the machine that runs the scripts |
| required | a model server for speech and one for text, or one for both | see [Model servers](#model-servers) |
| required | a notes folder, a state folder and a cache folder | the cache holds about 0.5–1 MB of text per episode; audio only while it is transcribed |
| required | network access to Apple Podcasts | for the catalogue, the feeds and the audio |
| for YouTube | [yt-dlp](https://github.com/yt-dlp/yt-dlp) in its own venv, with Node.js or Deno | see [YouTube](#youtube) |
| optional | an agent that supports [Agent Skills](https://agentskills.io), and a scheduler | for requests in plain words, the queue and followed shows. See [With any agent](#with-any-agent) and [With Hermes](#with-hermes) |
| optional | a [Brave Search API](https://brave.com/search/api/) key | for web evidence on claims and the real names of cited books |
| optional | access to Wikipedia, Wikidata, Open Library and OpenAlex | without it the validation pass checks less; notes are still written |
| optional | a metadata standard of your own in the notes folder | see [Notes: format and checks](#notes-format-and-checks) |

| file | what it installs | where |
| --- | --- | --- |
| `requirements.txt` | `requests`, `jsonschema`, `PyYAML` | the Python that runs the scripts |
| `requirements-vad.txt` | `onnxruntime`, `numpy` | the speech-detection venv; `scripts/setup_vad.py` installs it |
| `requirements-dev.txt` | the above plus `pytest` | only for running the tests |

## Installation

Run these on the computer that will run the scripts. To use the skill through an agent, start with [With any agent](#with-any-agent) or [With Hermes](#with-hermes).

1. **Code and packages.**

   ```bash
   git clone https://github.com/alexgranford/podcast-knowledge.git && cd podcast-knowledge
   python3 -m venv .venv && . .venv/bin/activate   # its own Python packages; run the scripts with this venv
   python3 -m pip install -r requirements.txt
   ffmpeg -version                                # must work; install ffmpeg first if it does not
   ```

2. **Model server.** A model server is a program that runs a model and answers requests over HTTP. Start one and note its address. [Model servers](#model-servers) lists the ones tested.
   - Use `http://` only for this computer or your local network. Any other address needs `https://`.
3. **Settings** (see [Configuration](#configuration)).

   ```bash
   cp .env.example .env && chmod 600 .env          # then set PODNOTE_ROOT, PODNOTE_STATE and PODNOTE_SERVER_URL in it
   mkdir -p /var/tmp/podnote-state                 # the folder you set as PODNOTE_STATE
   cp names.example.txt /var/tmp/podnote-state/names.txt   # optional: your own fixes for misheard names
   ```

4. **Speech-detection runtime:** `python3 scripts/setup_vad.py`.
   - Installs `requirements-vad.txt` into its own venv and self-tests the bundled Silero model.
   - Writes `READY.json` with checksums of the model, `scripts/podcast_vad.py`, the window policy and the installed versions.
   - Transcription checks this record before every job. If an update changed one of these, the job stops with "VAD runtime readiness/hash validation failed". Run the script again.
5. **For YouTube:** yt-dlp in a venv of its own, and `PODNOTE_YTDLP` pointing at it.

   ```bash
   python3 -m venv /path/to/yt-dlp && /path/to/yt-dlp/bin/pip install "yt-dlp[default]"
   # .env: PODNOTE_YTDLP=/path/to/yt-dlp/bin/yt-dlp
   ```

6. **Check the set-up:** `python3 scripts/check_setup.py` lists what is still missing. It changes none of your files. With `--try` it also sends each model a short request. The first one can take minutes while the server downloads or loads the model. The check does not process an episode, test the scheduled jobs or use the Brave Search key.

### With any agent

The agent reads `SKILL.md`, finds the right script for your request, runs it and tells you the result. This command adds the skill for your user account. It was tested for Claude Code, Codex and Cursor, and the installer supports many other agents:

```bash
npx skills add alexgranford/podcast-knowledge -g
```

For an agent the installer does not list, copy this repository into the agent's skills folder.

1. **Keep your own files outside the skill folder.** The installer replaces that folder at each update.

   ```bash
   mkdir -p ~/.podcast-knowledge && chmod 700 ~/.podcast-knowledge
   python3 -m venv ~/.podcast-knowledge/venv
   SKILL=~/.agents/skills/podcast-knowledge                 # change this if your agent keeps skills elsewhere
   ~/.podcast-knowledge/venv/bin/pip install -r "$SKILL/requirements.txt"
   cp "$SKILL/.env.example" ~/.podcast-knowledge/settings.env
   chmod 600 ~/.podcast-knowledge/settings.env
   ```

   Start the model server (step 2 above) and fill in `settings.env`. The skill reads this file when its own folder has no `.env`. Then run `cd "$SKILL"` and follow steps 4 to 6 above, with `~/.podcast-knowledge/venv/bin/python` in place of `python3`.
2. **For single episodes, you are ready.** The agent makes the note and checks it while you wait.
3. **For a queue and followed shows, schedule two jobs,** with `cron`, `launchd` or the agent's own scheduler. For `cron`:

   ```bash
   */5 * * * *  ~/.podcast-knowledge/venv/bin/python ~/.agents/skills/podcast-knowledge/scripts/podqueue.py run
   7,37 * * * * ~/.podcast-knowledge/venv/bin/python ~/.agents/skills/podcast-knowledge/scripts/podmonitor.py
   ```

   - `cron` uses a short `PATH`. If `ffmpeg` is not found, add a `PATH=` line.
   - The first job makes at most one note per run. It also writes the themes digests when they are due.
   - The second job looks for new episodes of the shows you follow.
   - A job prints a message when a note is ready or has failed. Otherwise it prints nothing. `cron` can e-mail the message to you, and an agent's scheduler can pass it on.
   - Tell your agent that the queue is scheduled. It then queues a link instead of making the note at once.
4. **Optional weekly jobs:** `podshows.py digest` reports changes to your shows. `ytdlp_update.py` keeps yt-dlp up to date if you use YouTube.

Two features need Hermes: messages sent directly to a chat app, and other people following shows from their own chat.

### With Hermes

[Hermes](https://hermes-agent.nousresearch.com) takes links from chat, runs the scheduled jobs and sends the messages.

1. **Install the skill:**

   ```bash
   hermes skills install alexgranford/podcast-knowledge/      # the / at the end is needed
   ```

   Hermes installs the skill in `~/.hermes/skills/podcast-knowledge/`. Run the commands below from that folder.

   - Hermes shows its security scan and asks you before it installs. You can also copy this folder into the Hermes skills folder yourself, for example `~/.hermes/skills/media/podcast-knowledge/` (in Docker `/opt/data/skills/…`).
   - Install `requirements.txt` into the Python that Hermes uses to run tools. In the Docker image this is `/opt/hermes/.venv`.
   - In Docker, add the packages and `ffmpeg` to the image so that a rebuild keeps them.
2. **Settings** go in the Hermes `.env`. The skill folder needs none. Hermes reads the file again for every cron run, so you do not need to restart it.
3. **Speech-detection runtime:** build it once, with the same Python (`scripts/setup_vad.py`).
4. **Wrappers:** copy `hermes/` to `~/.hermes/scripts/` (in Docker `/opt/data/scripts/`). Check each one with `--check`, which prints the script and the Python it would use, and runs nothing:

   ```bash
   python3 ~/.hermes/scripts/podcast-queue.py --check
   ```

5. **Cron jobs:** each job runs a script without a model and sends its output to `<channel>`: `telegram`, `discord`, `signal`, `origin`, or `platform:chat_id` for WhatsApp. A job with no output sends nothing.

   ```bash
   hermes cron create "*/5 * * * *" --name podcast-queue --script podcast-queue.py --no-agent --deliver <channel>
   hermes cron create "7,37 * * * *" --name podcast-monitor --script podcast-monitor.py --no-agent --deliver <channel>
   hermes cron create "15 7 * * 1" --name podcast-shows-digest --script podcast-shows-digest.py --no-agent --deliver <channel>
   hermes cron create "40 5 * * 0" --name yt-dlp-update --script yt-dlp-update.py --no-agent --deliver <channel>   # with YouTube
   ```

6. **First link:** send one to Hermes. The agent queues it and replies with one line that names the language. A message follows when the note is ready or has failed.

**How the wrappers find things:**

- **The skill** — under `~/.hermes/skills/`, or `PODNOTE_SKILL_DIR`.
- **The Python** — `PODNOTE_PYTHON`, else `/opt/hermes/.venv` in the Docker image. Hermes may start cron scripts in an environment of its own, which does not have the skill's packages.
- **The notes folder** — must be mounted into the container when Hermes runs in Docker.

### Your first note

With the model server running and the settings filled in:

1. **Make a note.**

   ```bash
   python3 scripts/podnote.py "https://podcasts.apple.com/us/podcast/the-rest-is-science/id1853007888?i=1000791914284"
   ```

   On the 24 GB Mac used for the measurements, transcription ran at about eleven times real time: an hour of audio took five to six minutes. Writing the note takes a few minutes more. The command ends with:

   ```
   NOTE: <PODNOTE_ROOT>/Podcasts/<Show>/<date> - <Episode>.md
   STATUS: complete
   ```

2. **Check it against outside sources.**

   ```bash
   python3 scripts/podverify.py "<the note path printed after NOTE:>"
   ```

3. **Automate it.** Schedule the queue [with any agent](#with-any-agent) or [with Hermes](#with-hermes).

### Updating

An update leaves your settings, `names.txt`, the queue, the show registry and the notes as they are, if you keep them outside the skill folder.

1. **Get the new version,** the way you installed it:

   ```bash
   npx skills update podcast-knowledge -g                          # installed with npx skills
   hermes skills update podcast-knowledge                          # installed with Hermes
   git pull                                                        # a clone
   ```

2. **Update the packages and the speech-detection runtime,** with the Python that runs the scripts:

   ```bash
   python3 -m pip install -r requirements.txt
   python3 scripts/setup_vad.py
   python3 scripts/check_setup.py
   ```

Also:

- **Your own files in a clone** — `.env` is git-ignored and stays.
- **From a version without the queue's database** — the first run moves the queue and requests into it and keeps the old files as `*.before-store`.
- **Hermes wrappers** — copy `hermes/` again when one has changed.
- **After upgrading Hermes** — run `scripts/check_hermes.py`.
- **A copy you deploy yourself** — run its tests, then confirm that the scheduled job uses it:

  ```bash
  python3 scripts/check_install.py --installed <installed-skill-dir> --wrapper <hermes-scripts-dir>/podcast-monitor.py
  ```

  A nonzero exit means that the scheduled job runs different code. The check compares the monitor, queue, registry and source modules, and runs the wrapper with `--check` to confirm that it starts the installed monitor.

## Usage

### One episode: `podnote.py`

```bash
scripts/podnote.py "<episode-url>"                      # full run: an Apple Podcasts episode or a YouTube video
scripts/podnote.py "<url>" --language <language>        # the episode's language, when it is not clear
scripts/podnote.py --job-dir <dir> --force              # re-make the note from a saved transcript (admin only in a chat)
scripts/podnote.py --job-dir <dir> --force --model X    # the same, on a different model
scripts/podnote.py "<url>" --force --retranscribe       # transcribe again (the earlier transcript set aside)
```

**What it prints** (the contract the queue reads, `scripts/results.py`):

| line | meaning |
| --- | --- |
| `NOTE: <path>` | the note written |
| `STATUS: complete` | written, or already up to date; the only case with exit code 0 |
| `STOPPED: <reason>` | no note written; the old one stays; no traceback |
| `RETRY: later` | a later try may succeed |
| `RETRY: no` | final. Transcription failed after some windows were kept, and another try would transcribe the whole episode again. Do not retry it by hand |
| `EXISTS: <note>` | the episode already has this note |

### The queue

`podnote.py` makes the note for one episode per run. Scheduled jobs manage the queue, check finished notes and look for new episodes. The scheduler itself needs no agent or model. The names below are those of the [Hermes jobs](#with-hermes). Any scheduler can run the same programs.

| program | scheduled job | what it does |
| --- | --- | --- |
| `scripts/podqueue.py` | `podcast-queue`, every 5 min | runs podnote on the next queued link, then the validation pass; one episode per tick; a chat message per finished or failed episode, silence otherwise |
| `scripts/podmonitor.py` | `podcast-monitor`, at :07 and :37 | checks the followed shows on Apple and YouTube for new episodes and queues them |
| `scripts/podshows.py digest` | `podcast-shows-digest`, Mondays 07:15 | weekly summary of show registry changes (silent when there are none) |
| `scripts/ytdlp_update.py` | `yt-dlp-update`, Sundays 05:40 | upgrades and tests yt-dlp, rolling back a broken release |
| `scripts/podverify.py` | called by the queue | validates names, works, quotes and key claims against external sources |
| `scripts/poddigest.py` | called by the queue, on each group's days from its time | the themes digests: what the latest episodes argued, for the shows you chose (see [The themes digest](#the-themes-digest)) |

**Commands:**

| command | what it does |
| --- | --- |
| `podqueue.py add <url> [--language L] [--force]` | checks a link; answers in one line: queued with its language, already queued or in the library (either source), or a language question |
| `podqueue.py list` | the queue, and any messages waiting to go out |
| `podqueue.py remove <position\|link>`, `move <position\|link> <to>` | the admin changes the queue |
| `podqueue.py export` | writes the store back as the files an earlier version reads, for a rollback |
| `podshows.py quiet "<show>[; <show>]" = on\|off` | the admin: no message for each finished episode of these shows; failures are still reported |
| `podshows.py themes "<show>[; <show>]" = on\|off` | the admin: these shows go into their group's themes digest, from now on; one without a group gets its own |
| `poddigest.py group <name> [--shows "<show>; <show>"] [--days mon-fri] [--time 07:00] [--skip sat,sun] [--knowledge <folder>] [--reader <text>] [--tags <tag, tag>] [--folder <folder>]` | the admin: makes or changes a group of shows with a digest of its own; only what is given changes, and `''` clears a setting |
| `poddigest.py preview [--until DATE] [--days N] (--shows "<show>; <show>" \| --group <name>) [--save]` | writes a themes digest and prints its message and its note; sends nothing, and saves nothing unless `--save` (a note marked as a sample) |
| `poddigest.py status` | which shows each digest covers, when it is due, where its notes go, and where it got to |

**How it behaves:**

- **Safe against crashes** — admitting an episode and recording who asked is one database transaction. Finishing an episode and writing its messages is another, so a crash cannot lose either.
- **Messages** — sent one at a time, after the episode is recorded as finished. A failed send is tried again after 5, 15, 60 and 180 minutes, then given up and listed by `podstatus.py`. In rare cases a message arrives twice. Without a delivery address for the admin, their message is the job's output.
- **Retries** — the queue tries again 1, 3, 6 and 12 hours after the first failure, and reports the failure if the last try fails too. This applies to:
  - Apple not listing the episode yet;
  - a server or network error;
  - audio not yet served for an episode under a day old;
  - YouTube's bot check, or a premiere;
  - the model server unreachable, or failing during transcription. If the same part of the episode fails twice, the failure is final and is reported at once.

  Anything else (a removed video, a bad link, an incomplete note) is reported at once, and the old note stays. Retries send no message.
- **Long episodes** — one run lasts at most 40 minutes, because some schedulers, including Hermes, limit a script to one hour. An episode of more than about four hours therefore takes several runs. The next run continues from the saved work, up to six times, and this does not count as a failure.
- **Validation retries** — a failed validation pass is tried again after 1, 3, 6 and 12 hours, when the queue has nothing due. A retry that is six hours late goes ahead of the queue. After the last try the note's verification log says "Not verified". A later check that succeeds replaces that line.
- **Files** — `queue.txt` and `queue-state.json` are read-only exports of the store; `done.txt` and `failed.txt` are logs.
- **Cache** — each episode's folder (`PODNOTE_CACHE/jobs/podcast-<id>/` or `youtube-<id>/`) keeps the transcript, part notes and records. The audio is deleted when the transcript is complete, and the folder after `PODNOTE_KEEP_DAYS` days without use. The clean-up runs at most once a day and never touches queued episodes or notes.

### Shows and monitoring

**The show registry** (`podshows.py`, `PODNOTE_STATE/shows.json`):

- **Holds** every show ever processed, keyed by its Apple show id, or `yt:<channel id>` for a show only on YouTube.
- **Keeps** facts about the show only: folder, publisher, feed, sources, language, its own [ASR profile](#speech-models-asr-profiles) if any, Wikidata item, followers, hosts, name fixes, advertisers. Episodes are the notes in the show's folder.
- **Corrections** go through your agent: "hosts of X are A, B", "follow X", "X is in <language>", "link X = <channel link>".
- **Logged** in `shows-changes.log` and summarised in the weekly digest; `Shows.md` in the podcasts folder is a generated, read-only overview.

**The list of hosts is kept up to date from evidence.** No approval is needed:

| evidence | effect |
| --- | --- |
| you (locked: automatic changes leave it alone), the feed's `podcast:person` host tags, Wikidata's presenter, a full name in the show's title ("Signals with Omar Haddad"), a feed author who is a person | a host at once |
| the notes listing someone as host, or a self-introduction or sign-off ("Thanks for listening. I'm Iris Fleming") | a host after three episodes |
| share of recent episodes (the last 20, or 30 days if longer) | about half or more: regular host; 10–50%: recurring co-host |
| a regular host missing from 8 recent episodes for 60 days, or a co-host missing for three of their usual gaps | former, with an end date; nobody is deleted, older episodes keep their hosts |
| a name the validation pass corrects in two episodes | that show's name fix |
| advertisers named in show notes | kept per show for 90 days and named in the part-note prompt |

**Monitoring** covers the shows someone follows.

| | Apple | YouTube |
| --- | --- | --- |
| reads | the RSS feed, for episodes not seen before | the podcast playlist, Videos and Streams tabs (the newest 15 each) |
| resolves | each episode to Apple's catalogue: by GUID, then enclosure URL, then title, date and duration together; ambiguity rejected | only new videos; a stream still running or a premiere waits until it has ended |
| asks | the newest 10 and newest 100 in both storefronts, combined by track id, with a fresh address each time (Apple's CDN otherwise answers from a copy up to a day old) | — |
| not listed yet | pending; after three days you are told once, and it stays eligible | a waiting video is looked up by id even after newer videos push it off the listings |
| a failed read | decides nothing that check; never taken as absence | the same |
| an empty listing | counts as a failed read: a feed served empty for a moment marks nothing as seen | the same |
| coverage | complete for what the feed lists; a publisher may remove older episodes | bounded: absence proves nothing |

**Rules both share** (`podmonitor.Watch`):

- **Back catalogue** — a newly followed show's existing episodes are marked as seen, except those released since the follow.
- **Short items** — anything under five minutes is skipped.
- **Priorities** — a copy from a lower-priority source waits for the higher-priority one (see [One podcast, several sources](#one-podcast-several-sources)); a copy waiting on one source is settled once another source's copy is made.
- **Language** — an episode whose language needs an answer waits, and the admin is asked once.

**Health:**

- **Per source** — when it was last tried and last read.
- **Unread for 48 hours** — reported once, and again only after recovering and failing anew.
- **A fault on one show** — reported once; the pass goes on to the others.
- **Overlap** — a pass that finds another still running does nothing; state is saved after each show.
- **At a glance** — `scripts/podstatus.py` (admin): queue, messages waiting, validation retries, web searches that failed in the last 24 hours, sources; `--problems` prints only what needs attention.

### The finished-note message

```
🟢 **<show>: <episode>**
*<participants>*
> <the takeaway, in one sentence>
<the episode's link on Apple Podcasts or YouTube, whichever the note was made from>

**Key themes**
• **<theme>**
   – <the header of each of its points>
```

- **Format** — only the Markdown Telegram and WhatsApp both show: bold, italic, a quote, a bare link.
- **Per platform** — Hermes converts it for Telegram; `notify.py` converts it to WhatsApp's marks (`*bold*`, `_italic_`), because `hermes send` passes WhatsApp text through unchanged.
- **Language** — the message does not name the episode's language.
- **The link** — the note's `source_url`, keeping only the query that names the episode (Apple's `i=`, YouTube's `v=`).
- **A failure** — 🔴, the show and episode, and the reason in plain words.

- **Quiet shows** — a person is sent no 🟢 for a show they made quiet. The note is made as usual, others still get theirs, and 🔴 is never held back.

### The themes digest

A themes digest brings together the main arguments of recent episodes. You can receive it instead of the message for each episode, or as well. The digest is a note; the chat gets its headlines and a link to it.

```
📚 **Podcast themes: week to <date>**

**<a theme, as a claim>**
<its main point, in one sentence>

[Open the digest in Obsidian](<link>)
```

**The note** goes to `_Digests` in the podcasts folder, as `<date> - <group> digest.md`. Each theme has three parts:

- **In short** — a box with one paragraph: the theme's main point and the figures that carry it. Its first sentence is the line in the chat.
- **The text** — goes on from the box without repeating it: the reasoning, the cases, the objections, as bullets where several things stand side by side, with links to the episodes' notes.
- **In plain English** — a box in another colour that explains the idea behind the theme, when the group has a knowledge folder (below).

The episodes, with links, come last. The note has no `source_url`, so `Podcasts.base` does not list it as an episode.

- **Groups** — every digest belongs to one group of shows, which has its own schedule, note and message. A show added to a digest without a group gets a group of its own, named after it.
- **When** — the queue writes the digest on the group's `--days` from its `--time` (London time), before it starts the next episode. The default is Mondays at 07:00. A late digest is written as soon as possible. If the next one is already due, its episodes go into that one.
- **Days to skip** — on a `--skip` day no digest is written, retried or handed over for sending. For weekdays only, use `--days mon-fri --skip sat,sun`; Monday's digest then includes the weekend's episodes.
  - A digest that is unfinished when a skipped day starts is dropped, and its episodes go into the next one.
  - A digest finished after midnight goes out at the group's time on the next day that is not skipped.
  - A message already handed over is still retried for a few hours, whatever the day.
- **What** — every note made before the digest's time since the show was added, and in no earlier digest. One episode is enough; none sends nothing. Above 15 episodes, the rest wait for the next one.
- **Two phases** — the model plans the themes from the notes, where every subject is in view, then writes each theme from its own episodes' transcripts, where the detail is. A transcript already cleaned away (`PODNOTE_KEEP_DAYS`) leaves the notes.
- **What the code decides** — the episode list, the links, "across n shows" and the marks. A digest whose themes cannot be traced to its episodes is refused.
- **Unverified** — a note the validation pass has not finished with goes in, marked "(unverified)". It is not repeated once checked.
- **Which model** — the text model you configured. With `PODNOTE_DIGEST_MODEL=hermes`, the main model set in Hermes writes the digest, and your text model takes over if that fails. The request has no agent, tools or memory, so nothing said in a podcast can make the model act. If the main Hermes model is hosted, it receives the digest's notes and transcripts.
- **Figures** — a sentence with a figure that is nowhere in the material is left out of the summary box.
- **Sending** — the note is saved first; the message goes through the outbox, in the transaction that records the episodes as covered. When the note cannot be saved, or does not meet your folder's rules, the chat gets the whole digest. A note of the same name that is not this digest is never written over.
- **Failures** — tried again 1, 3, 6 and 12 hours after the first; then the admin is told, and the episodes go into the next digest.

**A group, and explanations from your own notes**

```bash
scripts/poddigest.py group Gardening --shows "<show>; <show>" --knowledge "Library/Gardening" \
  --reader "The reader is new to gardening and wants to learn it properly." --tags "gardening"
```

With `--knowledge`, each theme is explained from that folder of reference notes: any Markdown articles, with definitions from a `Glossary.md` (`### term`, then its meaning) if there is one.

- **How** — the model names the ideas a theme rests on that the library teaches, reads up to three articles, and answers one question from them, with the terms the theme uses and links to the articles.
- **What is refused** — an explanation that contains a figure the articles do not give or a dated figure, retells the episode, or is about a different subject from the theme. Each explanation must also pass two checks: every sentence against the articles, then a second opinion from the model's own knowledge. The model may correct it once. A theme without an accepted explanation has no box, and no idea is explained twice in a digest.
- **Check the articles for anything important** — the model that writes the boxes also checks them, so an error can remain. Each box links its articles.
- **Private** — only the local text model reads the folder, and only when its server is on this computer or the local network. The code checks the address. The main Hermes model never receives the folder or the explanations. The finished digest is an ordinary note: if you ask an agent to read it, it goes to that agent's model.
- **Time limit** — explanations get 15 minutes per digest. If they fail, the digest is sent without them.

**The link that opens Obsidian**

Chat apps make only web links tappable, so the message links to a small page that hands over to the app.

- `PODNOTE_OPEN_URL` — the page's address. `docs/open/index.html` is the page: host a copy on any HTTPS site, or use this project's, `https://alexgranford.github.io/podcast-knowledge/open/`.
- `PODNOTE_VAULT` — the vault's name, as Obsidian shows it on the phone. `PODNOTE_ROOT` must be the vault's top folder.
- The vault and the note come after the `#` of the link, which a browser does not send to the page's server. Without both settings the message names the note's path instead.

### Queueing past episodes by title

```bash
scripts/podsearch.py "<show>" "<words>" [--period "this year"] [--all] [--dry-run] [--language L]
```

- **Matching** — title words; case, accents and punctuation ignored; whole words; any script.
- **Period** — "this year", "last 3 months", "2026-09", "since 2026-09-01".
- **How many** — up to 10 queued at once; more are listed, and queued only with `--all`.
- **The show** — its Apple Podcasts link, YouTube channel, handle or playlist link, or its name or key in the registry; a show on both sources is searched on both, each episode listed once.
- **Apple** — the search covers the episodes the show's feed lists.
- **YouTube** — `yt-dlp --flat-playlist` (a 1,650-video channel takes about 15 s) gives English machine-translated titles and no dates, so a show in another language is also read in that language, and each match is looked up for its date (the newest 40 at most).

### The validation pass

The queue runs `podverify.py` after it has saved a note. After a note made by hand, run it yourself. The model reads only the evidence it is shown, and the skill checks that every verdict cites some of it.

**Calls** (one model session):

1. The people: who each one is, then how each name is spelled. Every later step reads the corrected note.
2. Inventory: work types, clean titles, up to six checkable claims with a search query each.
3. Verdicts on the other names (organisations and the like) and the works.
4. Claims verdicts.

If an answer leaves out a name or a work, the model is asked once more. A name that still could not be checked is listed in the note's verification log.

**The people's names (6.7.1, `people_check.py`):** a speech model writes a name as it sounds, so someone quoted once is often misspelled.

- **Who** — every person in the summary, the key themes and the credit of each quote, up to 60 a note, the quoted first. The hosts are left out: the registry spells them. Names in Latin script only.
- **What the episode says they are** — their job, organisation or field, read from the transcript around the name.
- **Evidence** — the title and show notes, the names already confirmed for this show, Wikipedia, and a web search for the name with that role; when that settles nothing, one more search for the role with the first name.
- **Corrected** when all of these hold:
  1. the cited evidence spells the name differently, and that spelling is the more common one there;
  2. the name could have been heard as written: nearly the same letters, or the same consonants;
  3. the evidence fits who the person is. An occupation alone ("historian") is not enough, unless three sources agree;
  4. if one name matches and the other shares only its first letter, three sources and two words of the role agree with it.
- **Where** — the whole note: guests, summary, themes and quote credits. The surname on its own is corrected too, unless someone else in the episode has it or it is an ordinary word there. Web addresses, titles of works and the publisher's own titles stay. The digest uses the same corrections.
- **Not confirmed** — a name that no source settles stays as heard and is listed under "Names not confirmed". This is common for people who are little known.
- **Remembered** — confirmed names are kept per show in `people.json` and need no search next time.
- **One note again** — `podverify.py --names "<note>"` checks only the people's names of a note already verified.

**Evidence:**

| for | sources |
| --- | --- |
| people | the title and show notes; this show's confirmed names; Wikipedia search; Brave Search |
| other names and works | the episode description; Wikipedia search; Wikidata "instance of" |
| books | a Brave web search for the real title and author, then Open Library (latest English print edition), else an Amazon UK search |
| claims | Wikipedia full-text search, OpenAlex, Brave Search |
| quotes | the transcript |

**Guards** (Python, on every edit):

- **Names** change only to a spelling variant; **titles** only to a variant of the same title.
- **Works** are removed only when Wikidata or Wikipedia say the title is not a work.
- **A verdict** needs cited evidence; **a dispute** must also survive a second, narrow question in which the model copies the contradicting sentence, which must really be in the evidence.
- **Other years** — evidence about other years does not count against a claim that names none.
- **Meaning** — a verdict reports what the gathered evidence shows. It does not say the claim is true.
- **Ideas** — named theories, laws and effects are kept and linked when Wikipedia's top hit is that very idea.

**Records and limits:**

- **`verify-record.json`** — everything the model saw and decided; a note already verified is skipped.
- **Wikimedia** — rate-limits by User-Agent, so `PODNOTE_CONTACT` is sent with every call; at most about 65 calls a pass; waits when asked; skips a host that keeps refusing.
- **Brave searches** — one or two for each person not already known, usually 5 to 25 a note for people.
- **Without a Brave key** — names are checked against the show notes and Wikipedia, and claims against Wikipedia and OpenAlex. Books and quotes are checked as well. With a key, every failed search (limit reached, key refused, unreachable) is recorded in `web-search.log` and shown by `podstatus.py`.
- **The key has the skill's own name** (`PODNOTE_BRAVE_API_KEY`), because Hermes does not pass its own keys to skill scripts.

### Several users

One installation can serve an admin, who owns the notes folder, the model server and the settings, and members, for example friends on WhatsApp. Sharing with members needs Hermes.

- **Who can take part** — only people the Hermes gateway lets in, through an allowlist such as `WHATSAPP_ALLOWED_USERS` or an approved pairing. The skill checks this again before every message.

| | admin | member |
| --- | --- | --- |
| queue an episode | yes | up to 10 new episodes a day; asking for one already queued or made does not count; the admin is told |
| follow or unfollow a show | for themselves or for anyone (`follow <show> = Robin, Kit`) | for themselves; the admin is told |
| search a show by title | yes | yes, within the same limit |
| finished-note messages | every note | the shows they follow and the episodes they asked for (one already made is sent at once) |
| make, re-make or verify a note directly, pause the queue | yes | no: their links go through the queue |
| run the queue worker or the show monitor, read the weekly digest of registry changes | yes (and cron) | no |
| make shows quiet, get the themes digests | yes | no |
| failures | all | the episodes they asked for |
| hosts, YouTube links, show language, people | yes | no |

- **Who is asking** — Hermes gives each command the person's session (`HERMES_SESSION_PLATFORM`, `HERMES_SESSION_USER_ID`). A command without a session, from a shell, a cron job or another agent, counts as the admin's. The skill refuses a chat session that does not say who is asking, and never overwrites a `users.json` it cannot read. The scripts enforce the limits with the identity Hermes gives them, so add only people you trust.
- **People** — kept by name in `PODNOTE_STATE/users.json`; managed with `podusers.py` (`list`, `rename`, `block`, `allow`, `limit`, `identity`) or through the agent. A newcomer becomes a member on their first request, and the admin is told.
- **Following** — a show is monitored while it has a follower; the admin can subscribe others (`podshows.py follow <show> = <person>, …`), who are told in their own chat.
- **Delivery** — one message at a time, a few seconds apart on WhatsApp.
- **Language answers** — a member's answer sets a show's language only when it has none.

## Configuration

**Where settings are read:**

- **With Hermes** — the `.env` in Hermes's home folder (in Docker `/opt/data/.env`), handed to the cron jobs. From that file the skill itself reads only the lists of people Hermes lets in (`<PLATFORM>_ALLOWED_USERS`). `SKILL.md` lists the settings Hermes can ask you for. `scripts/check_setup.py` shows which are still missing.
- **With any other agent, or none** — one file, copied from `.env.example`, `chmod 600`: `.env` in the skill folder (git-ignored), else `~/.podcast-knowledge/settings.env`, which an update of the skill leaves alone. `PODNOTE_ENV_FILE` names another. A variable already set in the environment wins over the file. Programs the skill starts receive what is in the environment, and do not receive the file's values.
- **Secrets** (`PODNOTE_SERVER_KEY`, `PODNOTE_API_KEY`, `PODNOTE_BRAVE_API_KEY`) belong only in that file; the state files that name people (`users.json`, `app.sqlite3`) are written with mode 600.

| variable | needed | default | meaning |
| --- | --- | --- | --- |
| `PODNOTE_SERVER_URL` | required | — | the model server for speech, and for text unless `PODNOTE_BASE_URL` is set ([Model servers](#model-servers)). Before 6.8: `OMLX_BASE_URL`, which still works |
| `PODNOTE_SERVER_KEY` | if the server asks | — | its key; for oMLX an API-only sub-key is enough. Before 6.8: `OMLX_SCRIPT_API_KEY`, which still works. `OMLX_API_KEY` is Hermes's own and is never read |
| `PODNOTE_ROOT` | recommended | `~/Notes` | the folder notes go under: any local folder (an Obsidian vault works well) |
| `PODNOTE_CACHE` | recommended | `/var/tmp/podnote` | working folder per episode (transcript, part notes, records) |
| `PODNOTE_STATE` | recommended | `/var/tmp/podnote-state` | the queue's store, show registry, monitor state, logs, locks and the ASR database |
| `PODNOTE_VAD_RUNTIME` | optional | `vad-runtime` in `PODNOTE_STATE` (`/var/lib/podnote/vad-runtime` where that exists) | speech-detection venv and readiness record |
| `PODNOTE_CONTACT` | recommended | — | your e-mail address or URL, sent in the User-Agent to Wikipedia, Open Library and the others, as they ask of automated clients (raises their rate limits) |
| `PODNOTE_YTDLP` | for YouTube | — | the yt-dlp program in its own venv |
| `PODNOTE_MODEL` | recommended | `gemma-4-26B-A4B-it-qat-4bit` | the text model, as its server names it |
| `PODNOTE_BASE_URL`, `PODNOTE_API_KEY` | optional | — | a separate server or hosted service for all text: notes, source checks, digests |
| `PODNOTE_DIGEST_MODEL` | optional | — | `hermes`: the main model set in Hermes writes the themes digest, and your text model takes over if that fails. Unset: your text model writes it |
| `PODNOTE_OPEN_URL`, `PODNOTE_VAULT` | optional | — | the page that opens Obsidian, and your vault's name: both are needed for a link to the digest's note in the chat |
| `PODNOTE_BRAVE_API_KEY` | optional | — | web search (Brave Search API) for claim evidence and the names of cited books |
| `PODNOTE_NOTES_DIR` | optional | `Podcasts` | podcasts folder inside `PODNOTE_ROOT`: one folder per show, plus `Podcasts.base` and `Shows.md` |
| `PODNOTE_KEEP_DAYS` | optional | `30` | days an episode's transcript and working files are kept after their last use |
| `PODNOTE_SCRIPT_TAG` | optional | — | the tag your notes folder gives notes written by scripts (used on `Shows.md`) |
| `PODNOTE_SOURCE_WAIT_HOURS` | optional | `12` | how long a copy from a lower-priority source waits for a higher-priority one |
| `PODNOTE_USER_DAILY_LIMIT` | optional | `10` | episodes a member may queue a day |
| `PODNOTE_SECTION_WORDS` | optional | `1800` | transcript words per part; for experiments |
| `PODNOTE_TEST_RULES` | optional | — | tests only: your notes folder's `_meta` folder, to test against its own metadata standard |

## Models

### Model servers

The skill sends two standard requests: `POST /v1/audio/transcriptions` for speech, which asks for `verbose_json`, and `POST /v1/chat/completions` for text. One server can answer both, or you can use two. First the skill asks for `/v1/models/status`, which only oMLX has, and for `/v1/models` to find the speech model's name.

| setting | what it is |
| --- | --- |
| `PODNOTE_SERVER_URL`, `PODNOTE_SERVER_KEY` | the server for speech, and for text too unless the next pair is set; the key only if the server asks for one |
| `PODNOTE_BASE_URL`, `PODNOTE_API_KEY` | a separate server or hosted service for text: the notes, the source checks and the digests |
| `PODNOTE_MODEL` | the text model, as that server names it |

The addresses may end in `/v1` or not. `OMLX_BASE_URL` and `OMLX_SCRIPT_API_KEY`, the earlier names of the first pair, still work. Set them as a pair: a key is only sent to the address it was set with.

| server | use it for | how far it was tested (January 2027) | settings and limits |
| --- | --- | --- | --- |
| [oMLX](https://github.com/jundot/omlx) | speech and text | whole episodes, daily | the reference. `PODNOTE_MODEL` is the model's folder name |
| [Rapid-MLX](https://github.com/raullenchai/Rapid-MLX) | speech and text | single requests to version 1.2.7 | start it with `--enable-audio`. It takes uploads up to 25 MB, so a long window is sent again as FLAC |
| [mlx-audio](https://github.com/Blaizzy/mlx-audio) | speech | single requests to version 0.6.13 | fetches the speech model by itself. Its server does not pass the names hint to Qwen3-ASR, so the model gets no help spelling names |
| [Ollama](https://ollama.com) | text | single requests to version 0.40.26 | set `OLLAMA_CONTEXT_LENGTH` to 32000 or more: a shorter context cuts off the themes step. Use it for the text only |
| [mlx-lm](https://github.com/ml-explore/mlx-lm) | text | single requests to version 0.32.2 | `PODNOTE_MODEL` is the model it was started with |
| [mlx-serve](https://github.com/ddalcu/mlx-serve) | speech and text | not run yet. The automated tests imitate the answers its documentation describes | needs the Qwen3-ASR model in its folder |

The single requests ran with small test models on a computer without an Apple GPU. They show that the server and the skill understand each other. They do not show speed or the quality of the notes.

**What oMLX adds.** It reports which models are loaded, and loads and unloads them on request. The skill uses this to keep one model in memory at a time and to clear up after a stopped run. Other servers decide themselves when to drop a model. Set a short idle time there, so that the server unloads one model before it loads the other.

**Thinking is switched off,** because it took five times as long without clearly better notes. If `check_setup.py --try` reports that the text model returned no text, the model may be thinking anyway. Check its settings or use another model.

### The reference models

The recommended minimum is an Apple Silicon Mac with 24 GB of memory. It runs these two, and the times in this manual were measured on it:

| role | model | setting |
| --- | --- | --- |
| speech recognition | `Qwen3-ASR-1.7B-8bit` by default; per language or show, an [ASR profile](#speech-models-asr-profiles) | `references/current/asr-profiles-v1.json`, `podshows.py asr` |
| part notes, themes, summary, tags, validation | `gemma-4-26B-A4B-it-qat-4bit`: Google's quantisation-aware-trained 4-bit Gemma 4, a 26B mixture of experts with about 4B active parameters | `PODNOTE_MODEL` |

**Why these two** (only one model is loaded at a time; the text model peaks near 19 GB):

- **QAT over the plain 4-bit build** — on a six-episode comparison, about 1–2 garbled words against 6, and more of each episode kept in its themes, for about 30% more time.
- **Choice of text model** — the smaller models tested did not write good enough notes. This mixture of experts is also about five times faster than a dense 9B model, and more reliable at attributing arguments.
- **Sampling** — Gemma's own defaults (temperature 1.0, top_p 0.95, top_k 64). Presence and frequency penalties distorted repeated words, so neither is used. The comment in `podnote.ask()` records each alternative.
- **Choice of speech model** — it leaves memory for the text model, spells names well when told them, and accepts the episode's language.

### Speech models (ASR profiles)

Which speech model transcribes an episode is chosen per spoken language, and a show can override it,
for all its languages or only one. `references/current/asr-profiles-v1.json` holds:

- **models** — what each model can do: its languages, whether it is told the language by name (`English`) or by code (`en`), whether it takes a names hint, whether it gives word times.
- **profiles** — a model and how it is asked. `qwen` (the default) is Qwen3-ASR with the names hint; `cohere` is Cohere Transcribe 2 (`cohere-transcribe-2.0-8bit`), which takes no hint and needs the language as a code.
- **defaults** — the profile for every language (`global`), and per language (`languages`).

**Who decides, in order:** the show's setting for the episode's language, the show's setting for every
language, the default for that language, the default. The registry holds a show's settings (`asr`
in `shows.json`); set them with `podshows.py asr <show> = <profile> [for <language>]`, clear them with
`= default`, and see the choice without transcribing with `podshows.py asr <show>`.

**What never happens:**

- **No silent swap** — a profile whose model cannot take the episode's language stops the episode with a message saying what to change; it is never sent to another model instead.
- **No mixed transcript** — a transcription that has begun (its window plan or an accepted window exists) finishes with the profile it began with, recorded in the job's `asr/asr-profile-v1.json`; a changed setting applies to the next episode, or to this one with `--retranscribe`. A transcription begun before 6.6 finishes as it was asked then (`qwen`).
- **No setting that refuses the show's own language** — `podshows.py asr <show> = <profile>` is not saved when the show's language would then be refused.
- **No hint a model ignores** — a model that takes no hint is sent none, and each window's record says so (`asr_hint`: `not sent: <why>`). `sent` means the request carried the names and its answer passed the echo and loop checks; it does not prove the model used them.

`OMLX_ASR_MODEL` is only the fallback for a request that names no model; the pipeline always names the profile's.

Before switching a show, run one episode of it with both profiles and compare: on a test of six English
shows, Cohere was 2–3.5 times as fast, and its error rate was about the same on average but better
on some shows and worse on others.

## How it works

### Design choices

A text model reads short passages more reliably than long ones. The skill therefore keeps every model call small, and Python does every step that needs no model.

| design choice | reason |
| --- | --- |
| parts of at most about 1,800 words, split at sentence boundaries, one call each (a final remainder under a quarter of the limit joins the last part, which can reach about 2,250 words) | larger parts were tested and lose detail steadily |
| the note built from the part notes alone: two short calls write the themes, then the summary | each call stays small enough to read carefully |
| any failed call means no note, and the old one stays | a partial note counts as a failure |
| references assembled by Python from the parts' tagged works and quotes, de-duplicated, in episode order | bookkeeping needs no model; titles from transcription are cleaned later by the validation pass |
| the note run makes no judgement on truth and only checks the form of each answer: it is complete, has text and is in the right language | checking claims needs outside sources, so it is a separate validation pass |
| only one kind of answer is asked for again, up to twice: one in the wrong language | the one mechanical check a retry can fix |
| one episode record (`sources.episode`) from every connector | the queue, monitor, search and twin rules work with it; a third source still also touches the registry, the monitor and search |

### Who said what

Automatic transcription has no speaker labels, so attribution comes from the text:

- **The description** — cleaned (links, sponsor reads and calls to action removed; guest introductions and chapter lists kept) and given to every part call and to the summary.
- **Part prompt** — credits a point to a person only when the text shows it is theirs; treats whoever is addressed by name as the listener; never guesses between several hosts.
- **Themes call** — keeps attributions exactly as the part notes give them.
- **Summary** — the hosts who appear in the notes (all of a show's hosts if the notes name none), then the guests from the description.
- **Measured** — on a six-episode test, 17 attributions checked against the transcripts: 12 right, 2 wrong, 3 left unattributed. The errors sit in fast exchanges text alone cannot resolve.

### Names sent to the speech model

- **What is sent** — each speech window carries the episode's names and nothing else, separated by spaces (`Maya Lindqvist Daniel Okafor Ruth Calder`):
  - the hosts (registry, `names.txt` or the feed), when they look like people: a show or publisher is not a host;
  - people the episode's own credits name;
  - guests and organisations the show notes name, when the title names them too or the notes do twice;
  - last, the show's short name, when it has at most three words. This is the title before any tagline: "Starlight" for "Starlight: Two Astronomers on the News". A longer name is not sent, because a host often says it first ("Welcome to …") and the check for read-back names would mistake it for the context.
- **Left out** — labels, the episode title, a long show title or its tagline, the description, links, sponsor copy, chapter headings and a capitalised phrase named once. With no reliable name and no short show name, the window is sent without context.
- **Why names only** — speech models tend to read a longer context back into the transcript. In tests with the show, hosts, title and description, this happened in about a quarter of windows.
- **Effect** — it can fix a rare name's spelling ("Maia" → "Maya"). It can also change a name that was right: a comparison of 10 windows found a few spellings fixed, one made worse, and most text the same as without context.
- **Read back** — a window whose answer opens with the names word for word, has too few words for its length, or mostly repeats the context is transcribed once more without context.
- **Limits:**
  - a names list read out mid-speech, or a context of one name, cannot be told from speech naming those people, and is kept;
  - an answer looping over the names in another order is caught only when it is also too short;
  - another proper name the notes stress (a place, a product, a book) can be included.
- **Record** — each accepted window keeps `asr_hint`: `sent`, `dropped: <why>`, `none` (no reliable name) or `not sent: <why>` (the ASR profile's model takes no hint), followed by `; looped: cut into N pieces` or `; short (<why>): cut into N pieces` when the window had to be cut (below), and `; N still short` when some pieces were still short at the smallest size. Records from before 6.6 say `used` for `sent`, and from before 6.1 can also hold `used (shorter hint)`.

### Vocabulary check

- **What it is** — a check of how the transcript spells the names the episode is likely to mention. It runs after transcription and again just before the note is written. It never changes the transcript, and a failed check never stops an episode. It works with every speech model and matters most for one that takes no names hint.
- **Glossary** — the names sent to the speech model, plus weaker candidates that are only looked for, because a wrong one would mislead the model. Weaker candidates are names the show notes give once, and capitalised words in the title ("Malacca") when the capital is not just title style. Approved spellings come from `names.txt` and the show's registry. They are reported only when the transcript has the right spelling or the known wrong one.
- **Each name is** `matched` (as spelled; a person by full name or surname), `suspect` (something close in spelling and sound: "Ruth Kalder" for Ruth Calder, "malaria" for Malacca), `matched, with suspects`, `conflict` (a word close to two names) or `not_observed` (perhaps never said: not proof of a dropped word). A surname alone counts only when capitalised, and another form of the same word ("India", "Indian", "Jews", "Jewish") never counts.
- **Fixed** — the check corrects a copy of the transcript, and the note is written from that copy. The transcript on disk never changes.
  - **Approved spellings**, in any language written with spaces between words: the known wrong spelling in `names.txt` or the show's name fixes is replaced as written ("We'll" is not "well"). A rule that only adds an accent, an apostrophe or a hyphen ("Zoe => Zoë") applies to the finished note only.
  - **Likely misspellings**, in English only, because names change form with grammar elsewhere: a person's full name or a show name of two or more words, when all of these hold:
    - every word is capitalised, and there are as many words as in the name;
    - at least one word other than "The", "of" and the like matches exactly, and every other word is close in spelling and sound, or very close in spelling ("Ruth Kalder" → Ruth Calder; "Ruth Carter" sounds different and is left alone);
    - the episode never spells the name correctly, because two spellings may be two people.
  - **Around the name**, quotation marks and a possessive are kept as said, unless an approved rule includes the possessive.
- **Suggested to the text model instead of fixed:** a one-word name or a surname alone; a word close to two names; a word where two fixes overlap with different results; a run across punctuation, or joined by a hyphen or slash ("Kalder-Smith"), or with a digit attached; a plural ("the Kalders").
- **Left alone:** a shortened first name ("Josh" for Joshua); another form of the same word, even under an approved rule ("Jewish", "Jews"); a word in a web or mail address; text spelled as another listed name; a name the notes give once, unless it looks like a person's.
- **Kept with the note** — the corrected copy is saved as `asr/transcript-note-<fingerprint>.json` just before the note is written, and the note's record names it (`transcript_sha256`). The validation pass and the digest read quotes from this copy. Copies for earlier notes are removed afterwards. Host self-introductions always come from the original transcript.
- **If something fails** — when the copy cannot be saved, the note is not written. When a re-make fails before its note is written, the existing note, its copy and its record stay, and the record gains only the failure. In the rare case that the note is written but its record is not, the validation pass reads the previous copy until the next successful run.
- **Your own rules** — `names.txt` and the show's name fixes are also applied to the finished note, always. They are your rules, so they apply even where the check did not change the transcript.
- **Suggestions** — every other suspect goes to the text model with the part of the transcript it occurs in, up to eight per part, the most frequent first. For example: "“malaria” may be Malacca. Write the name only where the passage is about it; otherwise keep the word as it is." The model decides from the sentence. A suspect is not suggested when it is in a web address, is a listed name spelled correctly, or runs across two parts.
- **Where** — each suspect is listed with its window, the window's start and end, and a few words around it. A finer time is not available: the supported speech models do not say when a word was spoken.
- **Record** — `asr/vocab-check-v1.json` holds the latest check: each name with its source, status, count and places, the proposed fixes and the suggestions. One summary line goes into the episode's log. `python3 scripts/vocab_check.py <job folder>` prints the record for a person. The published note may have used an earlier check; its kept copy is the reference. An episode transcribed before 6.7 is checked the next time it passes the transcription step.

### Repetition loops

- **What happens** — Qwen3-ASR can get stuck and write one word or one paragraph over and over (a 15-minute window came back as 8,000 words of "no no no"; others looped a paragraph from the middle on). The answer spans the whole window, so the coverage check accepts it.
- **The check** — every answer, with or without a context, is measured: the share of its words inside six-word passages that occur five or more times. At 10% or more it is a loop. Over 845 saved windows the 11 looped ones measured 62% to 100% and no other more than 2%; a stutter, a chorus or a catchphrase stays far below.
- **The remedy** — the same audio loops the same way, so asking again does not help. A looping answer with a context is asked for again without it, as for a read-back. One that loops without it is cut in two at the pause nearest the middle, so no word is cut, and each half is transcribed alone; a half that loops is cut again, and so on down to pieces of about 30 seconds (a 69-second stretch looped where both of its halves did not). The pieces become one answer for the window.
- **Failure** — a stretch under a minute that still loops stops the episode with `the speech model keeps looping on N seconds of audio, at T s in the window, even cut into pieces`; no looped text is kept.

### Answers that are too short

- **What happens** — a speech model can return one sentence for a quarter of an hour of talk (a 14-minute window came back as 14 words). The coverage check cannot see this when one segment spans the window.
- **The check** — the skill compares the words in every answer with the amount of speech that speech detection (VAD) found in the audio. Music and silence do not count. Fewer than 40 words per minute of speech is too short. Audio with less than half a minute of speech is not judged. In scripts without spaces (Chinese, Japanese, Thai…) two characters count as one word. Among more than 950 saved windows the slowest had 91 words per minute, and most had 150 to 220.
- **The remedy** — the window is asked for again without the names. If the answer is still short, the window is cut in two at the pause nearest the middle, and each half is asked for alone. A half that is still short is cut again, down to the same limits as for a loop. A piece with no speech is not sent.
- **When cutting does not help** — the short answer is kept whole if the window is too small to cut, a piece fails, or the pieces together are worse. The record gives the reason (`short (<why>): <reason>, kept whole`). A short answer alone never stops an episode.
- **Still short** — a piece still short at the smallest size is kept as answered and counted in the window's record (`; N still short`) and logged.

### Saved model answers

- **Per job and model** — every model output is kept under `<job>/podnote/<model>/`; a `--job-dir` run with the same model and unchanged inputs uses them again.
- **Redo one call** — delete its file; **redo all** — delete the directory.
- **Stale inputs** — the cache records what it was made from (`inputs.sha256`) and is set aside after a new transcript or a prompt change.
- **Retranscribe** — `--retranscribe` moves `asr/` and `podnote/` into `previous-<time>/`, so no transcript is lost; a transcription begun in one language is not resumed in another.

### Sources

#### Apple Podcasts

- **Lookup** — an episode link (`…/id<show>?i=<episode>`) is looked up in Apple's catalogue, then in the show's RSS feed for the audio.
- **Storefronts** — the US catalogue first, then the link's own; other storefronts lag the US one by hours or days.
- **Retried later** — a new episode Apple has not listed yet; a server error; audio still missing (HTTP 403, 404 or 410) for an episode released less than a day ago, since a host can list an episode minutes before serving the audio.
- **Fails at once** — a feed that is gone, or a show with no public feed.
- **Expired audio link** — refreshed from the feed once.

#### YouTube

- **Links** — watch, youtu.be, shorts, live; www., m. and music. The job folder is `youtube-<video id>`, the note carries `youtube_video_id`, and its header links "▶️ YouTube".
- **Without `PODNOTE_YTDLP`** — YouTube links are refused in plain words when queued.
- **yt-dlp only resolves** — the video id is taken from the link and a canonical watch link built from it, so your link never reaches yt-dlp. It returns the facts (title, channel, upload time, duration, description, chapters, audio language) and one audio-only stream link.
- **No cookies or account** — age-restricted and members-only videos are refused.
- **Clean links** — share and tracking parameters (`si`, `is`, `pp`, `feature`, `utm_…`) are dropped on arrival, for YouTube and Apple alike; the queue, logs and notes hold only `https://www.youtube.com/watch?v=<id>` or `https://podcasts.apple.com/<storefront>/podcast/id<show>?i=<episode>`.
- **Guarded download** — the skill's own downloader fetches 10 MB ranges from `googlevideo.com` only, starting a few seconds after the resolve:
  - every range checked (status, `Content-Range`, running size), and the finished file against the stream's exact size;
  - a redirect followed only when it is the same stream (https, another `*.googlevideo.com` server, the same `/videoplayback` path, video id, format, size and type);
  - anything else refused; the stream link is resolved again once, then the episode is retried later.
- **Own transcript** — the skill transcribes the audio itself and does not use YouTube's captions, so the speech model can be told the episode's names.
- **Keeping current** — the weekly `yt-dlp-update` job upgrades yt-dlp, then resolves a fixed public video and downloads its audio; a failing version is rolled back and the old one retested. A successful test shows that yt-dlp could fetch the test video at that time.
- **Errors** — retried later: a bot check, a premiere not started, a yt-dlp needing an update, an unreachable YouTube. Fails at once: private, removed, members-only, age-restricted.

#### One podcast, several sources

- **One registry entry, one or more sources** — its Apple feed and its YouTube channel. A channel is added with `podshows.py link <show> = <channel or playlist link>`, or automatically when the show's Wikidata item names it (P2397).
- **The whole channel** — its podcast playlist, Videos tab and Streams tab, where many channels put recorded live episodes. Every video counts as an episode, because the skill cannot reliably tell an episode from a special.
- **Length rule** — on every source, anything under five minutes is a trailer or clip and passed over.
- **Priorities** — Apple first by default; `podshows.py priority <show> = youtube, apple` changes it. A lower-priority copy waits (`PODNOTE_SOURCE_WAIT_HOURS`, 12 hours) for the higher-priority one; if it does not turn up, the waiting copy is made, so an episode only on YouTube is made too.
- **A show only on YouTube** — `podshows.py follow <channel link>`, keyed `yt:<channel id>`.

**The same episode on two sources** is recognised against the queue and the library together:

| rule | conditions |
| --- | --- |
| by title | the same show; the same title once case, punctuation and the show's name are set aside; publish times within 48 hours. Equal titles only: "Part 1" and "Part 2" stay two episodes |
| by time (a show that titles its YouTube uploads its own way) | copies from two different sources; exact publish times within 10 minutes; lengths within the larger of 2 minutes or 10%; only one such candidate |
| never | two copies from one source by time alone (a show may release two episodes at once); two copies from one source with different ids; two candidates of one kind (in doubt, both are made: a second note costs less than a lost episode) |
| override | `podqueue.py add <link> --force` |

### Languages

Every episode is processed in one stated language, recorded as `language` on the job and the note (an ISO 639 code; English, `en`, by default).

| stage | what the language does |
| --- | --- |
| speech recognition | given with every window when the speech model supports it, in the form that model takes. Told the wrong language, Qwen3-ASR translates instead of transcribing |
| part notes, themes, summary | named in every prompt, in a system message, and again after the transcript; the note is written in it, quotes keep the words spoken |
| answers that slip | asked for again, up to twice; one cached from an earlier run is redone |
| output limits | raised 1.7× for other languages, whose words take more tokens |
| validation pass | claims, who made them and the reasons written in it; Wikipedia searched in it first, then in English |

**Measured on two non-English episodes:**

- **Prompt only** — Gemma slipped into English on 6 of 43 sections.
- **Re-test of those sections** — the plain prompt slipped on 3 of 12 answers; the reinforced one (system message plus a reminder after the text) on none.
- **Validation pass** — it wrote 8 of 9 claims in English when it was only told the language, so the prompt also asks for the answer in that language.

**Who decides, in order:**

1. The language you give with the link (`podqueue.py add … --language <language>`); it becomes the show's language.
2. The show's confirmed language (`podshows.py language <show> = <language>`).
3. A language detected with confidence, for that episode only: the source's tag (YouTube's audio language, the feed's `<language>`) agrees with the script and common words of the title and description, or, with no tag, the title and description each point to it on their own.
4. English. When the signs point elsewhere but do not settle it, the episode is held and you are asked.

**What you see:**

- **Clearly non-English** — queued, and says so: "Queued (position 1 of 1). Language: <language> (detected: …)".
- **Possibly non-English** — answered with a question and left out of the queue; the monitor holds such an episode and asks once, and the next check after your answer queues it.
- **One episode in another language** — `podnote.py --job-dir <dir> --language <language>` changes that episode only.

**Coverage:**

- **Named to the speech model** — with Qwen3-ASR, the languages in `languages.ASR_LANGUAGES` (the ones it lists); any other ASR profile declares its own languages, and an episode in another is refused, not guessed.
- **Also handled** — Norwegian, Ukrainian, Belarusian and Hebrew, transcribed without naming the language.
- **Self-introductions** ("I'm …") — English only.
- **Sponsor phrases** — English and nine other languages.
- **Shared scripts** — taken as their most common language, unless letters only another uses show.

## Architecture

The parts of the skill, and how one episode moves through them.

### The pieces

```mermaid
flowchart TB
    people(["You and the people you share with"])
    chat["A chat app, or the agent itself"]
    agent["Your agent"]
    subgraph skill["podcast-knowledge"]
        direction TB
        queue["Queue and monitor"]
        store[("Queue store<br/>queue · requests · messages")]
        podnote["Note pipeline"]
        verify["Validation pass"]
    end
    sources["Apple Podcasts · YouTube"]
    models["Model server<br/>Qwen3-ASR · Gemma 4"]
    refs["Wikipedia · Wikidata<br/>Open Library · OpenAlex · Brave"]
    notes[("Notes folder")]

    people --> chat --> agent --> queue
    queue --- store
    queue --> podnote --> verify
    sources --> podnote
    podnote <--> models
    verify <--> models
    verify --> refs
    podnote --> notes
    verify --> notes
    store -. "note ready" .-> agent
```

| component | role | required |
| --- | --- | --- |
| the scripts (this repository) | queue, sources, transcription, synthesis, validation | yes |
| model server | serves the speech-recognition and text models over an HTTP API | yes |
| notes folder | where notes are written; any folder the scripts can write to | yes |
| state and cache folders | the queue's store, show registry, monitor state and logs; transcripts and working files per episode | yes (two folders) |
| speech-detection runtime | Silero VAD in its own small venv, built by `scripts/setup_vad.py`; the model is bundled | yes |
| yt-dlp | resolves YouTube videos (in a venv of its own, with Node.js or Deno) | for YouTube |
| an agent | takes what you ask and runs the scripts; [Hermes](https://hermes-agent.nousresearch.com) also runs the scheduled jobs and sends the messages to chat apps | optional |
| web services | evidence for the validation pass | Wikipedia, Wikidata, Open Library, OpenAlex: no key; Brave Search: optional key |

- **Placement** — the pieces can share one machine or be spread across a network: the agent and scripts on an always-on computer, the model server on the Mac, the notes folder synced to your devices.
- **No GPU for the scripts** — they download audio, cut it and move text.
- **No agent needed** — the scripts run the same from a shell or any scheduler.

### One episode, step by step

```mermaid
flowchart TD
    link["Episode link<br/>Apple Podcasts or YouTube"] --> add{"Queue it?<br/>podqueue add"}
    add -- "already in the library<br/>or queued, from either source" --> skip(["Not queued"])
    add -- "language unclear" --> ask(["Ask the user<br/>which language"])
    add -- "queued, language stated" --> resolve["Resolve and download<br/>source connector"]
    resolve --> asr["Speech recognition<br/>~15-minute windows,<br/>told the language and the names"]
    asr -- "names read back, too few words<br/>or a loop: once more<br/>without them; a loop or too few<br/>words: cut in pieces" --> asr
    asr --> parts["Part notes<br/>~1,800 words each"]
    parts -- "wrong language: ask again" --> parts
    parts --> body["Themes, summary, tags"]
    body --> check{"Note check"}
    check -- "fails" --> keep(["Nothing written;<br/>the old note stays"])
    check -- "passes" --> note[("Note")]
    note --> verify["Validation pass<br/>names · works · quotes · claims"]
    verify --> message(["Chat message"])
```

- **Resumable** — every stage keeps its results on disk; a stopped run (a timeout, the model server gone) resumes where it was, without redoing downloaded audio, transcribed windows or finished part notes.

### Data model

```mermaid
flowchart TB
    person["Person"] -- "follows" --> show["Show"]
    person -- "asks for" --> episode["Episode"]
    person -- "is sent" --> message["Message"]
    show -- "is digested in" --> group["Digest group"]
    show -- "is published on" --> source["Source<br/>Apple · YouTube"]
    show -- "has" --> host["Host"]
    source -- "is watched through" --> watch["Feed watch"]
    show -- "publishes" --> episode
    episode -- "waits as" --> queue["Queue entry"]
    episode -- "is worked in" --> job["Job"]
    episode -- "becomes" --> note["Note"]
    episode -- "is covered by" --> digest["Digest entry"]
    person -- "is sent" --> digest
```

| folder | holds | private |
| --- | --- | --- |
| state (`PODNOTE_STATE`) | people, shows, the queue's store, monitor state, logs, your `names.txt` | yes |
| cache (`PODNOTE_CACHE`) | one working folder per episode, cleaned after `PODNOTE_KEEP_DAYS` | yes |
| notes (`PODNOTE_ROOT`) | the notes: the only output meant to be read | yours |

**Where each entity lives, one of what, and who writes it:**

| entity | stored in | one entry is | written by | kept |
| --- | --- | --- | --- | --- |
| person | `users.json` (mode 600) | one person, by a short name (`robin`) | `podusers.py`, the agent, `users.current` for a newcomer | until removed |
| identity | inside a person | one `platform:id`, normalised (every WhatsApp form becomes the number) | `podusers.py identity` | with the person |
| show | `shows.json` | one show: its Apple show id, or `yt:<channel id>` | `podshows.py` | always (episodes are its notes) |
| source | inside a show | one platform of one show | `podshows.py link`, `priority` | with the show |
| host | inside a show | one person in one role on one show | the registry's evidence rules, or you (locked) | always; former hosts keep an end date |
| queue entry | `app.sqlite3`, table `jobs` | one queued link (the episode's clean link) | `podqueue.py` | until made, failed or removed |
| request | `app.sqlite3`, table `requests` | one time a person asked for an episode | `podqueue.py` | always; nothing prunes it yet |
| message | `app.sqlite3`, table `outbox` | one message to one person | `podqueue.py` | always; nothing prunes it yet |
| digest entry | `app.sqlite3`, table `digested` | one episode covered by one person's themes digest | `poddigest.py` | always; nothing prunes it yet |
| confirmed name | `people.json` | one person a show has named, as a source spells them, with how they were misheard | `podverify.py` | the latest 400 a show |
| digest group | `digests.json` | one set of shows with a digest of its own: name, days, time, days to skip, folder, knowledge folder, reader, tags | `poddigest.py group` | until you remove it |
| feed watch | `monitor-state.json` | one watched feed, playlist or channel: the Apple show id, or `youtube:<playlist or channel id>` | `podmonitor.py` | while the show is followed |
| job | `PODNOTE_CACHE/jobs/<job id>/` | one source copy of an episode: `podcast-<id>` or `youtube-<id>` | `podnote.py`, `podverify.py` | `PODNOTE_KEEP_DAYS` after last use |
| ASR window | `asr-state.sqlite3` | one transcription window of a job | the transcription layer | with the job |
| note | `PODNOTE_ROOT/PODNOTE_NOTES_DIR/<show>/<date> - <title>.md` | one episode; other copies go to `<state>/superseded-notes/` | `podnote.py`, `podverify.py` | yours |
| digest note | `PODNOTE_ROOT/PODNOTE_NOTES_DIR/_Digests/<date> - <group> digest.md` | one group's latest episodes | `poddigest.py` | yours |

- **Phone numbers and chat ids** live only in `users.json`; never in a note, `Shows.md` or a log.

## Data definitions

The [data model](#data-model) shows the entities and where they live; this is every field.

```mermaid
erDiagram
    PERSON ||--|{ IDENTITY : "writes from"
    PERSON }o--o{ SHOW : follows
    PERSON }o--o{ EPISODE : "asks for"
    SHOW ||--o{ HOST : "is hosted by"
    SHOW ||--|{ SOURCE : "is published on"
    SHOW }o--o| DIGEST_GROUP : "is digested in"
    SOURCE ||--o{ FEED_WATCH : "is watched through"
    SHOW ||--o{ EPISODE : publishes
    EPISODE ||--o| QUEUE_ENTRY : "waits as"
    PERSON ||--o{ MESSAGE : "is sent"
    EPISODE ||--o{ DIGEST_ENTRY : "is covered by"
    PERSON ||--o{ DIGEST_ENTRY : "is sent in"
    EPISODE ||--o| JOB : "is worked in"
    EPISODE ||--o| NOTE : "is written as"
    JOB ||--o{ ASR_WINDOW : "is transcribed in"
```

**An episode** is not stored as a record of its own:

- **Identified** by its source's id (`apple_episode_id`, `youtube_video_id`); it exists as its job folder and its note.
- **On both sources** — two source copies, each with its own id and job folder; the second is recognised by the twin rules (a judgement rather than a shared key) and not made again, unless `--force` asks for a second note.
- **In code** — one record, `sources.episode`: `show`, `source`, `title`, `published`, `seconds`, `description`, `language_hint`.

**Person**

| field | meaning |
| --- | --- |
| `name` | shown in every message, notice and log line |
| `role` | `admin`, `member` or `blocked` |
| `identities` | every `platform:id` the person writes from |
| `deliver` | where their messages go (their own chat) |
| `limit_per_day` | episodes they may queue a day; unset means `PODNOTE_USER_DAILY_LIMIT` (10), and 0 means none |
| `added` | when they first asked for something |

**Show**

| field | meaning |
| --- | --- |
| `title`, `folder`, `country`, `publisher`, `feed_url` | what the show is, and its folder in the notes |
| `language` | its confirmed language (an ISO 639 code); unset means English unless an episode says otherwise |
| `asr` | the speech model profile chosen for the show, for every language or for single ones; unset means the default |
| `sources` | its sources, one or more (below), each with a priority |
| `youtube_checked` | when Wikidata was last asked for a channel |
| `wikidata`, `wikidata_presenters` | its Wikidata item and the presenters listed there |
| `followers` | the people who follow it; the show is monitored while there is one |
| `monitor_since` | when monitoring last began (its first follower, or the first again after none); only episodes released since are queued |
| `quiet` | the people who want no message for each finished episode |
| `themes` | whose themes digest it is in, and since when (`{person: time}`) |
| `group` | the digest group it is in (its key); every show in a digest has one |
| `hosts` | its hosts (below) |
| `fixes` | name corrections learned for this show (`wrong → right`) |
| `advertisers` | sponsors named in its show notes, with the date last seen (kept 90 days) |
| `added`, `added_by` | when it entered the registry, and who brought it in |

**Source** (inside a show)

| field | meaning |
| --- | --- |
| `type` | `apple` or `youtube` |
| `priority` | 1 is the highest; a copy from a lower one waits for a higher one |
| `id`, `country` | Apple: the show id (also the registry key) and its storefront |
| `channel`, `playlist`, `handle`, `title` | YouTube: the channel, its podcast playlist (if any), its handle and name |
| `linked_by`, `since` | YouTube: who linked it (you, or Wikidata), and when |

- **No `sources` saved** — read from the key: an Apple show id is its Apple source, a `yt:<channel id>` its YouTube one.

**Host** (inside a show)

| field | meaning |
| --- | --- |
| `name` | as the evidence spells it |
| `role` | `regular`, `co-host`, `former` or `excluded` |
| `status` | `auto` (maintained from evidence) or `locked` (set by you and kept) |
| `sources` | the evidence: you, the feed, Wikidata, the show title, notes, self-introductions |
| `since`, `until`, `last_seen` | when the role began and ended, and the last episode that showed them |

**Queue entry** (the link, its position, and these fields as JSON)

| field | meaning |
| --- | --- |
| `added`, `source` | when, and from where (`chat`, `monitor`, `search`) |
| `language`, `language_source` | the language it will be made in, and who decided (`user`, `show`, `detected`, `default`) |
| `peek` | the episode record as known when it was queued |
| `force` | made even though it looked like a copy already made |
| `attempts`, `first_failure`, `next_try`, `last_reason` | retries for a failure a later try may fix |
| `resumes` | runs a long episode was carried over |

**Request**

| field | meaning |
| --- | --- |
| `at`, `person` | when, and who asked |
| `link` | the clean link the episode is or will be made from; for a copy already queued from the other source, that one's link |
| `joined` | it was already queued or made when they asked, so it does not count toward the daily limit |

- **Recipients** — a finished note goes to the show's followers and everyone who asked; someone asking for one already made is sent its message at once.
- **Lifetime** — a queue entry is temporary; a request is not.

**Message**

| field | meaning |
| --- | --- |
| `person`, `text` | to whom (their key), and what |
| `state` | `pending`, `sending`, `sent`, `skipped` (nowhere to send it, or blocked) or `failed` (given up) |
| `attempts`, `next_try`, `error` | tries so far, when the next is due, what went wrong last |
| `created`, `done` | when it was written and when it was settled |

**Digest entry** (an episode covered by a person's themes digest; one row per person and episode)

| field | meaning |
| --- | --- |
| `person`, `episode` | whose digest (their key), and the episode's job id |
| `slot` | the digest it was covered in: when that was due |

- **Progress** — the last digest done, and any retries, are in the store's `meta` table, one entry per person and group (`themes:<person>:<group>`).

**Digest group** (`digests.json`, keyed by its name in lower case)

| field | meaning |
| --- | --- |
| `name` | as it stands in the note's title and file name |
| `days` | the days it is due, a list (`mon` … `sun`); unset means `[mon]` |
| `time` | the time it is due, London time; unset means `07:00` |
| `skip` | the days it is never written or handed over, even late; unset means none |
| `folder` | where its notes go, from `PODNOTE_ROOT`; unset means `_Digests` in the podcasts folder |
| `knowledge` | the folder of reference notes its themes are explained from; unset means no explanations |
| `reader` | a sentence on who reads it, for the explanations |
| `tags` | the tags of its notes |

**Feed watch**

| field | meaning |
| --- | --- |
| `seen` | episode GUIDs or video ids already handled |
| `pending` | episodes found but not yet resolvable, with when they were first seen |
| `held` | copies waiting for a higher-priority source: `{since, peek}` (an older entry may hold only the time) |
| `tabs` | the YouTube lists read so far (`playlist`, `videos`, `streams`); a new one starts as back catalogue, except videos released since `initialised` |
| `initialised` | when the back catalogue was marked as seen |
| `last_error` | the last failure reading the source, or the queue's answer for an episode it did not take |
| `last_attempt`, `last_success`, `failing_since` | when the source was last tried and last read, and since when it has not been |
| `stale_reported`, `error_reported` | a source unread for 48 hours, or a fault in the monitor on this show, already reported once |
| `unresolved_notified`, `language_asked` | episodes already reported once (unresolved on Apple; language question asked) |

**Job**

| part | what it holds |
| --- | --- |
| `source/resolved-episode-v1.json` | the episode record: source link and id, show, title, `published` and `published_utc`, duration, description, chapters, credits, self-introductions heard, and `language` with `language_source` and `language_hint` |
| `source/episode-audio` | the audio, only until the transcript is complete |
| `asr/` | the speech-detection result, the window plan, every window's raw and accepted answer (with its `asr_hint` outcome), the ordered transcript (`transcript-v1.json`, never changed after it is made), the vocabulary check (`vocab-check-v1.json`, 6.7) and the corrected copy the note was written from (`transcript-note-<fingerprint>.json`, 6.7, only when a name was fixed) |
| `podnote/<model>/` | each model call's output, with `inputs.sha256` so a changed input sets them aside |
| `note-record.json` | what made the note: skill version, model, tags and tag suggestions, `language`, `language_slips`, the note's path and hash, problems |
| `verify-attempt.json` | the same for a pass whose note could not be written; removed by the next that succeeds |
| `verify-record.json` | what the validation pass saw and decided: the people and their evidence, the name corrections, inventory, evidence, verdicts, changes, the note's hash |

**Logs and markers** (state folder)

| file | what it records |
| --- | --- |
| `done.txt`, `failed.txt` | every finished and failed episode: when, link, status or reason |
| `verify-retry.json` | validation passes waiting to be tried again |
| `people.json` | the people's names confirmed so far, per show: role, source, when, and how each was misheard |
| `queue.txt`, `queue-state.json` | read-only exports of the queue in the store |
| `notify.log` | every message to a person: sent, skipped or failed, by name; no address or text |
| `shows-changes.log`, `shows-digest.json` | every registry change, and where the weekly digest got to |
| `cache-cleanup.log`, `cache-cleaned` | the daily cache clean-up |

### Notes: format and checks

**Properties:**

```yaml
origin: agent
model: gemma-4-26B-A4B-it-qat-4bit        # the model of the latest pass
created: "2026-08-24T05:12:09"             # quoted UTC; set once, kept when the note is re-made
updated: "2026-10-08T17:02:41"             # every change, including the validation pass
tags: [science, history]                   # up to five subjects, only from the folder's tag list
```

- **About the episode:** `show`, `episode`, `hosts`, `guests`, `publisher`, `source_url`, `language` and `duration` (in seconds), and `apple_episode_id` or `youtube_video_id`. `published` is in UTC and given only when it differs from `created`.
- **Any local folder** works; in an Obsidian vault the notes, the generated `Podcasts.base` (a table of every episode) and `Shows.md` open as they are.

**The check before every write** (a failing note is not written; the reasons go to `note-record.json`):

| standard | what it checks |
| --- | --- |
| built in (`scripts/notecheck.py`) | readable properties; `created` and `updated` as quoted UTC times; `model` named; tags well spelt; episode fields present and of the right kind |
| your own (all optional, relative to `PODNOTE_ROOT`) | `_meta/tools/metadata_contract.py`: a validator with `parse_note(text)` and `validate_note(text, models, tags, profile=...)` returning `{"code", "field"}` issues · `_meta/model-catalogue.json`: `{"verified_models": [...]}`, the only models that may write notes · `_meta/tag-vocabulary.json`: `{"canonical_tags": [...], "proposed_aliases": {"AI": "ai"}}`, up to five subject tags per note, none without it · `_meta/podcast-metadata-profile.json`: the episode fields to require |

**Rules the notes follow:**

- **Whole or nothing** — if any part fails, nothing is written and the old note stays; a re-make that changes nothing is not written either.
- **Kept on re-make** — `created`, and `published` if the feed no longer gives it.
- **One note per episode** — other copies (older titles, restored files) move to `<state>/superseded-notes/`; a different episode with the same file name gets its id appended.
- **No empty values** — unknown values are left out; processing state stays in the job folder.
- **`Shows.md`** — a script's note: `origin: agent`, the tag `PODNOTE_SCRIPT_TAG`, no `model`; a render that changes nothing leaves it alone.

**`names.txt`** (state folder; yours, git-ignored; text after ` #` is a comment):

```
Ada Lovelase => Ada Lovelace      # fix a misheard name, in every show
!SomeSponsor                     # drop any bullet mentioning this
```

- **Already dropped without a rule** — bullets about sponsors, adverts, promo codes and URLs; a `!` rule is for something that slips through.
- **Per show** — hosts and fixes for one show live in the show registry.
- **Language tags** — `[de] Gote => Goethe` applies only to notes in those languages.
- **Word endings** — `Stem* => Right*` fixes every word starting with the stem and keeps its ending (`[el] Σωκρατ* => Σωκράτ*`).
- **Scripts** — a name written in another script is a different word and needs its own rule.

## Testing and validation

**The test suite** (invented data; no model server or settings needed), from the repository folder:

```bash
python3 -m pip install -r requirements-dev.txt
python3 -m pytest -q tests
```

- **Expected** — no failures; the exact count grows with each release.
- **Skipped tests** — need the speech-detection runtime or `ffmpeg`, and run once those are installed.
- **On every push** — `.github/workflows/tests.yml` runs the suite, including the speech runtime.

**Checks for an installed skill** (none changes anything):

| check | what it confirms |
| --- | --- |
| `scripts/check_install.py --installed <dir> --wrapper <wrapper>` | the cron runtime runs the same code as this checkout, and the wrapper starts it |
| `scripts/check_hermes.py` | after a Hermes upgrade: sending, recognising people and the WhatsApp text path still work as the skill expects |
| `scripts/podstatus.py --problems` | nothing needs attention: no source unread for two days, no message given up, no validation retry overdue, no failed web search in the last day |

## Limitations and failure modes

**Limitations:**

- **Attribution** — no speaker diarization, so fast exchanges are a best guess (see [Who said what](#who-said-what)).
- **Names** — the vocabulary check corrects misspelled names when it is confident. In rare cases it can change a different person's name to a listed name it resembles. The validation pass corrects what outside sources confirm.
- **Quotes** — they stay as transcribed, and the speech model can mishear.
- **Coverage** — the finished note keeps about 80% of the subjects the part notes record; minor tangents drop out.
- **Reversed claims** — in rare cases the text model reverses a claim, so that a person appears to oppose something they proposed. The note has no timestamps. The part notes in the job folder show roughly where each point came from.
- **Cross-source match** — a heuristic; `--force` overrides it.
- **YouTube** — can change at any time; the weekly yt-dlp update narrows the gap but cannot close it, and heavy use from one address could meet more bot checks.
- **oMLX after a crash** — the speech model stays loaded between windows and a finished synthesis session unloads every model; if a run crashes between the two, the queue unloads what it left (`model_arbiter.reconcile()`), but a crashed run started by hand needs that call by hand.
- **Network guard** — addresses from feeds and redirects must be public; anything on the home network (loopback, private, link-local) is refused.

**Network and disk, per episode, roughly:**

| what | volume |
| --- | --- |
| Apple and the feed | 2–6 lookups and the RSS feed (cached per show); the audio once (50–150 MB, deleted after transcription); the monitor makes 4 lookups for a show only while it has a new or pending episode |
| YouTube | 1–2 yt-dlp resolves; the audio once in 10 MB ranges (about 1 MB a minute); monitoring lists each channel's playlist, Videos and Streams once a check and resolves only new videos |
| model server | one ASR call per window (about 15 minutes of audio), then one call per transcript part, themes, summary and tags; then the validation pass, whose number of calls depends on the people, works and claims in the note |
| Brave Search (optional) | about 4 queries for claims and 2–3 for books, plus one or two for each person not already known; at most one a second |
| Wikipedia, Wikidata | at most about 65 calls per validation pass, with a contact address in the User-Agent |
| Open Library, OpenAlex | a few calls per cited book or paper |
| disk | while transcribing, the audio and its windows (a few hundred MB); afterwards about 0.5–1 MB of text per episode, kept `PODNOTE_KEEP_DAYS` days |

**Common errors:**

| symptom | likely cause | what to do |
| --- | --- | --- |
| `STOPPED: … not indexed yet` | Apple has not listed the episode yet | nothing: the queue retries at 1, 3, 6 and 12 hours |
| `STOPPED: model server unreachable …` | the model server is down or asleep, or `PODNOTE_SERVER_URL` is wrong | start the server; the queue retries |
| `STOPPED: YouTube's bot check refused …` / `yt-dlp … needs an update` | YouTube changed or is limiting requests | the queue retries; `scripts/ytdlp_update.py` brings yt-dlp up to date |
| `Not queued: YouTube links are switched off here …` | `PODNOTE_YTDLP` unset or wrong | install yt-dlp (see [YouTube](#youtube)) and set it |
| `Not queued yet: this episode looks <language> …` | the language is not clear enough to guess | send the link again with the language |
| `Already in the library; not queued (from another source …)` | the episode was made from the other source | nothing, or `podqueue.py add <link> --force` if they are different episodes |
| `STOPPED: the transcript was made in <language>, not …` | the language changed after transcription began | `podnote.py <url> --retranscribe --language <language>` |
| `STOPPED: audio download: …; try again later` | the audio server failed or cut the connection | nothing: the queue retries |
| a model stays loaded in oMLX after a crash | a run died between the ASR and text sessions | the queue unloads it; by hand: `model_arbiter.reconcile()` |
| `VAD runtime readiness/hash validation failed` | an update changed the VAD script, model or policy | `python3 scripts/setup_vad.py` |
| `STOPPED: note incomplete: …` | a model call was cut off or failed | run again: finished parts are cached, and the old note stays meanwhile |
| `STOPPED: note fails the metadata check: …` | the notes folder's standard rejects a property | see the listed codes in `notecheck.py` or your `_meta` validator |
| a note was not verified | a source or the model was unavailable | retried automatically; by hand: `scripts/podverify.py "<note>"` |
| an episode sits in the queue | a retry is pending, a long episode is being carried over, or another run holds the lock | `scripts/podqueue.py list` shows when it is due |
| a message never arrived | the send failed and is being retried, or was given up | `scripts/podstatus.py` lists messages waiting and given up; `notify.log` says why |

## Repository layout

```
scripts/podnote.py              the note pipeline: one episode, one run
scripts/sources/                episode sources behind one interface (apple.py, youtube.py), the episode
                                record every part passes (sources.episode) and the twin rules
scripts/results.py              the lines podnote prints for the queue (NOTE, STATUS, STOPPED, RETRY, EXISTS)
scripts/notes.py                reading a note's properties and the notes' UTC form
scripts/web.py                  the polite HTTP client for reference APIs (User-Agent, pauses, Retry-After)
scripts/files.py                the one atomic writer: text, bytes, JSON
scripts/languages.py            episode language: codes, names, detection
scripts/podqueue.py             the queue in front of podnote (scheduled)
scripts/poddigest.py            the themes digests: planned from the notes, written from the transcripts
scripts/explain.py              a digest's plain-English boxes, from your own reference notes (local model only)
scripts/store.py                the queue's SQLite store: jobs, requests, outbox, digest entries
scripts/podmonitor.py           followed shows (Apple and YouTube) -> new episodes -> queue (scheduled)
scripts/podshows.py             show registry: hosts, links, language, followers, fixes, advertisers; Shows.md
scripts/podsearch.py            queue a show's episodes whose titles match a phrase
scripts/podverify.py            external validation of names, works, quotes and claims
scripts/people_check.py         the spelling of every person a note names, against outside sources
scripts/users.py                the people who use the skill, by name, and who is asking
scripts/notify.py               one message to one person through Hermes (only people Hermes lets in)
scripts/podusers.py             the admin's commands for people: list, rename, block, limit, identity
scripts/podstatus.py            read-only health: queue, messages waiting, validation retries, web search, sources
scripts/check_hermes.py         after a Hermes upgrade: does Hermes still offer what users and notify rely on?
scripts/check_install.py        does an installed skill and its cron wrapper match this checkout?
scripts/note_prompts.py         the prompts podnote sends (part notes, themes, summary, tags)
scripts/verify_prompts.py       the prompts the validation pass sends
scripts/notecheck.py            the basic note check (when the notes folder has no standard of its own)
scripts/podfetch.py             Apple Podcasts URL -> RSS -> audio URL
scripts/audio_acquisition.py    bounded download with address guards (whole, or in checked ranges)
scripts/ytdlp_update.py         weekly yt-dlp upgrade, download test and rollback (scheduled)
scripts/podcast_vad.py          Silero VAD command line, run in its own venv
scripts/podcast_asr.py          windowing policy and ASR merge
scripts/podcast_transcription.py  ASR orchestration, resumable per window, names-context checks
scripts/podcast_state.py        SQLite store for ASR progress (+ migrations/)
scripts/model_arbiter.py        exclusive model load; the text session unloads on every exit path
scripts/omlx_client.py          model server configuration, auth and ASR health check
scripts/omlx_text.py            model status and load/unload
scripts/omlx_request.py         one ASR window -> /v1/audio/transcriptions (run as a subprocess)
scripts/asr_profiles.py         which speech model an episode gets (per language and show), and how it is asked
scripts/vocab_check.py          the vocabulary check of a finished transcript, and its name fixes
scripts/contracts.py            JSON schema validation for the ordered transcript
scripts/settings.py             one setting: the environment first, then the settings file
scripts/check_setup.py          what is ready for the first note and what is missing
scripts/setup_vad.py            builds the speech-detection runtime and its readiness record
hermes/                         the Hermes cron wrappers (copy to ~/.hermes/scripts/; --check for a dry start)
references/                     window and state policies, JSON schemas, agent procedures
assets/silero-vad/              the bundled Silero VAD model (MIT)
requirements*.txt               packages: scripts, speech-detection venv, tests
tests/                          the test suite (invented data; no model server needed)
.github/workflows/tests.yml     runs the tests on every push
docs/images/                    the pictures in the README (light and dark)
```

