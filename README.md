<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/banner-dark.png">
    <img src="docs/images/banner-light.png" alt="A podcast link sent to an agent becomes a structured note with a summary, themes and checked claims" width="920">
  </picture>
</p>

<h1 align="center">podcast-knowledge</h1>

<p align="center"><b>Follow a podcast. Get a Markdown note for every new episode.</b></p>

<p align="center">
  A skill for AI agents. It turns Apple Podcasts and YouTube episodes into notes with the main arguments, the people,<br>
  the books and ideas they mention, and sources for the key claims. The models run on your own Mac.
</p>

<p align="center">
  <a href="#see-a-real-episode">See a real note</a> ·
  <a href="#get-started">Get started</a> ·
  <a href="#what-you-need">What you need</a> ·
  <a href="docs/MANUAL.md">Manual</a> ·
  <a href="CHANGELOG.md">Changelog</a>
</p>

```bash
npx skills add alexgranford/podcast-knowledge
```

<p align="center"><sub>MIT · For agents that read <code>SKILL.md</code>: Claude Code, Codex, Cursor, Hermes and others · Apple Silicon</sub></p>

## See a real episode

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/demo-dark.gif">
    <img src="docs/images/demo-light.gif" alt="A link is sent to the agent; later a message arrives with the takeaway and themes; the note opens; the show is followed" width="760">
  </picture>
  <br><sub>The skill's own messages and note. The wait is cut and the theme list shortened.</sub>
</p>

An hour of *The Rest Is Science* became this note in 7 minutes: who took part, a one-line takeaway, the themes with who said what, the claims checked with their sources, and links to what was mentioned.

**[Read the whole note](docs/example-note.md)**, exactly as the skill wrote it.

## Get started

**1. Install the skill** in your agent:

| your agent | install |
| --- | --- |
| Claude Code, Codex, Cursor and others | `npx skills add alexgranford/podcast-knowledge` |
| Hermes | `hermes skills install alexgranford/podcast-knowledge/` (with the last `/`) |
| no agent | `git clone https://github.com/alexgranford/podcast-knowledge.git`, then the [manual](docs/MANUAL.md#installation) |

**2. Let the agent set it up.** Paste this to it:

```text
Set up the podcast-knowledge skill. Read its README and docs/MANUAL.md, "Installation", and run
scripts/check_setup.py to see what is missing. Fix one thing at a time and ask before you install
anything. I will put any keys in the settings file myself: tell me which and where. When
check_setup.py --try says "Ready for the first note", make one from the link I send you.
```

**3. Ask in plain words:**

- *"Make a note of this episode: `<Apple Podcasts or YouTube link>`"*
- *"Follow this show"*
- *"Queue the episodes of `<show>` with `<word>` in the title this year"*

## What you need

- **A Mac with Apple Silicon.** 24 GB of memory is the recommended minimum: enough for Gemma 4 26B, which writes the notes, and Qwen3-ASR 1.7B, which transcribes.
- **Python 3.11 or newer, and `ffmpeg`.** The scripts can run on that Mac or on another computer that is always on.
- **A model server** for speech and one for text. One can do both:

| server | speech | text | notes |
| --- | :---: | :---: | --- |
| [oMLX](https://github.com/jundot/omlx) | ✅ | ✅ | recommended: the skill loads and unloads the models for you |
| [Rapid-MLX](https://github.com/raullenchai/Rapid-MLX) | ✅ | ✅ | |
| [mlx-serve](https://github.com/ddalcu/mlx-serve) | ✅ | ✅ | by its documentation; not run yet |
| [mlx-audio](https://github.com/Blaizzy/mlx-audio) | ✅ | | pair it with a text server |
| [Ollama](https://ollama.com) | | ✅ | raise its context length |
| [mlx-lm](https://github.com/ml-explore/mlx-lm) | | ✅ | |

Another server with the same two requests, `/v1/audio/transcriptions` and `/v1/chat/completions`, may well work, and a hosted service can write the notes. [How each was tested, and its settings](docs/MANUAL.md#model-servers).

Optional: `yt-dlp` for YouTube, and a Brave Search key to check more claims.

## How it works

1. **Send an episode or follow a show.** New releases of a followed show join the queue by themselves; clips under five minutes are skipped.
2. **Your Mac transcribes it.** In the episode's own language; if that is unclear, you are asked.
3. **The text model writes the note.** A second pass then checks names, books, quotes and the main claims against outside sources.
4. **You keep a file.** One Markdown note per episode, one folder per show, and a short message with the takeaway and themes.

A stopped run continues where it was, and a failed one is tried again when that can help.

## Your agent and the schedule

The agent understands what you ask and runs the scripts. The scripts do the work, so a note is the same whichever agent you use.

| | how |
| --- | --- |
| **One episode** | ask any agent, or run one command |
| **Followed shows** | two scheduled jobs, in `cron`, `launchd` or your agent's own scheduler: [set-up](docs/MANUAL.md#with-any-agent) |
| **Messages in WhatsApp, Telegram and other chats** | built in with [Hermes](https://hermes-agent.nousresearch.com); elsewhere a job prints its message for your agent or scheduler to pass on |

Daily use so far is with Hermes. The queue, a note and a followed show were also run with no agent at all, and the installer was tried for Claude Code, Codex and Cursor. If something does not fit your agent, [tell us](https://github.com/alexgranford/podcast-knowledge/issues).

## Build your library

- **A weekly digest** of what your chosen shows argued, by theme, on the days you pick.
- **Quiet shows:** notes without a message for each episode.
- **Names that stay right:** the skill learns each show's hosts, and you can correct a name once for all later notes.
- **Made for Obsidian,** with properties and a table of every episode, and it works in any folder.
- **Family and friends** can follow shows from their own chat, with Hermes; you stay in control.

## What leaves your Mac

- **Stays,** when both model servers are your own: audio, transcripts and the writing of the notes.
- **Goes out:** requests to Apple or YouTube for the episode; the names, titles and claims being checked, to Wikipedia, Wikidata, Open Library, OpenAlex and, with a key, Brave Search; and the message, if it goes to a chat app.
- **Depends on your agent:** if its own model is hosted, that model sees what you ask, what the scripts answer and any note you have it read. A model server elsewhere receives what it works on.

## What to trust

- **Who said what is worked out from the text.** There is no speaker recognition, and fast exchanges go wrong: [12 of 17 were right, 2 wrong, 3 left open](docs/MANUAL.md#who-said-what) in a small check.
- **A checked claim** shows what the sources found that day say about it. Only the main claims are checked, and another run can find other sources and reach another verdict, so follow the links where it matters.
- **A note is a reading aid, not a record.** It can miss a point or get one wrong, and it has no timestamps.

## Help

[Manual](docs/MANUAL.md) · [Troubleshooting](docs/MANUAL.md#limitations-and-failure-modes) · [Issues](https://github.com/alexgranford/podcast-knowledge/issues) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

MIT licence. The bundled Silero speech-detection model is MIT-licensed by the [Silero Team](assets/silero-vad/6.2.1/LICENSE).
