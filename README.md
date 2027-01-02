<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/banner-dark.png">
    <img src="docs/images/banner-light.png" alt="A podcast link sent to an agent becomes a note with a summary, themes and checked claims" width="920">
  </picture>
</p>

# podcast-knowledge

**Follow a podcast. Get a Markdown note for every new episode.**

podcast-knowledge is an agent skill for Apple Podcasts and YouTube. Each note records the main arguments and who made them, the books and ideas mentioned, and sources for the key claims. The models that transcribe and write run on your own Mac.

```bash
npx skills add alexgranford/podcast-knowledge -g
```

This command works with agents that support [Agent Skills](https://agentskills.io), such as Claude Code, Codex and Cursor. [Hermes](https://hermes-agent.nousresearch.com) has [its own command](#install).

[What you get](#what-you-get) · [Examples](#examples) · [How it works](#how-it-works) · [Requirements](#requirements) · [Install](#install) · [Schedules](#schedules-and-messages) · [Limits](#limits) · [Privacy](#privacy) · [Manual](docs/MANUAL.md)

## What you get

The skill saves notes, digests and a list of your shows in your own folder. They are Markdown files, which open in any text editor.

| output | what it gives you | when | example |
| --- | --- | --- | --- |
| **Episode note** | one episode: a summary, the arguments and who made them, checked claims, and the books, ideas and quotes | you send a link, or a show you follow has a new episode | [The death of Captain Cook](examples/notes/history-captain-cook.md) |
| **Show digest** | one show over a period: what its episodes argued, by theme | on the days you choose, or as a preview when you ask | [The Reinsurance Podcast, December 2026](examples/digests/channel-the-reinsurance-podcast.md) |
| **Topic digest** | several shows on one subject, in one note arranged by theme | on the days you choose, or as a preview when you ask | [Insurance and reinsurance](examples/digests/topic-insurance.md) |
| **Message** | the takeaway and themes of a new note, or the headlines of a digest | the note or digest is ready | [the recording below](#examples) |
| **List of shows** | every show you follow or have notes from, with its hosts, how many episodes you have notes for and the latest of them | kept up to date in `Shows.md` | |

A digest is written from episodes that already have notes. You choose its shows and its days; the default is every Monday. Notes for new episodes and regular digests need [the scheduled jobs](#schedules-and-messages). Messages in a chat app also need Hermes.

### Inside an episode note

| part | what it tells you | see one |
| --- | --- | --- |
| **Summary** | who took part, the main takeaway in one sentence, and a short paragraph on the episode | [Why we like staring into fire](examples/notes/science-staring-into-fire.md#why-do-we-like-staring-into-fire) |
| **Key themes** | the arguments, grouped by subject, with the person who made each one where the transcript shows it | [Was Cook taken for a god?](examples/notes/history-captain-cook.md#the-divinity-debate-in-hawaii) |
| **Claims checked** | up to six factual claims, marked as supported or disputed, with links to the sources. Claims without enough evidence are left out | [A disputed figure about AI datasets](examples/notes/technology-open-source-ai.md#claims-checked) |
| **References** | the books, films, papers and ideas mentioned, why they came up, and quotes from the episode | [The books behind a Napoleon interview](examples/notes/history-napoleon.md#books) |

### Inside a digest

Each theme has a heading that states the point, a short summary, and the reasoning and disagreements behind it, with links to the episodes. A list of the episodes comes last. [See one theme](examples/digests/topic-ai-and-work.md#the-debate-over-ai-agent-utility-jarvis-like-revolution-or-expensive-niche).

## Examples

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/demo-dark.gif">
    <img src="docs/images/demo-light.gif" alt="A link is sent to the agent; a message arrives with the takeaway and themes; the note opens; the show is followed" width="760">
  </picture>
</p>

This 57-minute episode of *The Rest Is Science* took about 7 minutes from link to checked note. The recording skips the wait and shortens the list of themes. [Read the full note](examples/notes/science-staring-into-fire.md).

**Episode notes**

| subject | note | episode | what to look at |
| --- | --- | --- | --- |
| Technology | **[Hugging Face's CEO on open-source AI](examples/notes/technology-open-source-ai.md)** | [All-In, 54 min](https://podcasts.apple.com/gb/podcast/id1502871393?i=1000809182331) | a claim the note marks as disputed: the guest says science datasets grew fivefold in a year, and his company's report says that new ones rose by about 80%. The two may not measure the same thing |
| Technology | **[How AI is changing jobs](examples/notes/technology-ai-and-jobs.md)** | [Nate B. Jones, 17 min](https://podcasts.apple.com/gb/podcast/id1877109372?i=1000805098992) | three statistics checked against published surveys, reports and news, with links |
| Insurance | **[Preparing for a $170bn catastrophe year](examples/notes/insurance-catastrophe-losses.md)** | [The Reinsurance Podcast, 11 min](https://podcasts.apple.com/gb/podcast/id1609086676?i=1000792028052) | a short trade interview whose main figure matches the published report |
| Politics | **[American liberty, with Os Guinness](examples/notes/politics-american-liberty.md)** | [John Anderson, 1h 05m](https://podcasts.apple.com/gb/podcast/id1370741457?i=1000800192312) | one person's argument, kept as theirs |
| Politics | **[Is Britain moving back towards Europe?](examples/notes/politics-britain-and-europe.md)** | [TRIGGERnometry, 12 min](https://podcasts.apple.com/gb/podcast/id1375568988?i=1000805054495) | claims about a bill, with links to the bill and its explanatory notes |
| History | **[The death of Captain Cook](examples/notes/history-captain-cook.md)** | [The Rest Is History, 1h 16m](https://podcasts.apple.com/gb/podcast/id1537788786?i=1000802944463) | two anthropologists who disagree about how Hawaiians saw Cook |
| History | **[Napoleon, with Andrew Roberts](examples/notes/history-napoleon.md)** | [TRIGGERnometry, 2h 02m](https://podcasts.apple.com/gb/podcast/id1375568988?i=1000793701968) | a two-hour interview, with the books it mentions |
| Science | **[Why we like staring into fire](examples/notes/science-staring-into-fire.md)** | [The Rest Is Science, 57 min](https://podcasts.apple.com/us/podcast/id1853007888?i=1000791914284) | the note in the recording above |

**Digests**

| kind | digest | covers | what to look at |
| --- | --- | --- | --- |
| One show | **[The Reinsurance Podcast, December 2026](examples/digests/channel-the-reinsurance-podcast.md)** | 5 episodes in a month | a month of one show in seven themes, each linked to its episode |
| Topic | **[Insurance and reinsurance](examples/digests/topic-insurance.md)** | 11 episodes of 6 shows in 30 days | themes from AI and reinsurance capital to aviation and space, with a label on the one that draws on two shows |
| Topic | **[AI and work](examples/digests/topic-ai-and-work.md)** | 8 episodes of 2 shows in 5 days | a working week of daily shows, including where speakers disagree |

These were made by Gemma 4 26B on a Mac, and their wording has not been edited. They contain the speakers' opinions and some mistakes. [About the examples](examples/README.md#read-them-with-care) says what to watch for.

## How it works

1. **Transcribe.** The speech model transcribes the audio in the episode's own language. You are asked if the language is unclear.
2. **Write.** The text model reads the transcript in parts, then writes the themes and the summary.
3. **Save.** You get one Markdown file per episode, in a folder for the show. The files open in any editor and have properties for Obsidian.
4. **Check.** A second pass compares quotes with the transcript and looks up names, books and up to six claims in outside sources. It corrects the note and links the evidence it found.

Progress is saved at each step, so an interrupted episode continues from where it stopped.

## Requirements

- **A Mac with Apple Silicon.** 24 GB of memory is the recommended minimum. It runs Gemma 4 26B, which writes the notes, and Qwen3-ASR 1.7B, which transcribes.
- **Python 3.11 or newer, and `ffmpeg`,** on the computer that runs the scripts. So far the scripts have been tested on Linux, with a Mac on the same network serving the models. Running the scripts on the Mac itself has not been tested yet.
- **A model server.** This is a program that runs the models and answers requests from the scripts. You can use one server for speech and text, or one for each. These were tested:

| server | speech | text | tested with |
| --- | :---: | :---: | --- |
| [oMLX](https://github.com/jundot/omlx) (recommended) | ✅ | ✅ | complete episodes, in daily use |
| [Rapid-MLX](https://github.com/raullenchai/Rapid-MLX) | ✅ | ✅ | single requests |
| [mlx-audio](https://github.com/Blaizzy/mlx-audio) | ✅ | | single requests |
| [Ollama](https://ollama.com) | | ✅ | single requests |
| [mlx-lm](https://github.com/ml-explore/mlx-lm) | | ✅ | single requests |

With oMLX, the skill also loads and unloads the models. The manual has [the settings for each server](docs/MANUAL.md#model-servers) and explains how to use a hosted service for the text.

**Optional:** `yt-dlp` with Node.js or Deno for YouTube, and a [Brave Search](https://brave.com/search/api/) key to find more evidence.

## Install

**1. Add the skill to your agent.** Run the command at the top of this page. It needs Node.js 22.20 or newer and asks which agents to use. It installs the instructions and the scripts; step 2 sets up the rest. Two cases use another route:

- **Hermes:** run `hermes skills install alexgranford/podcast-knowledge/`, including the final `/`.
- **No agent:** clone this repository and follow the [manual](docs/MANUAL.md#installation).

**2. Ask the agent to set it up.** Paste this:

```text
Set up the podcast-knowledge skill. Read its README and docs/MANUAL.md, "Installation", and run
scripts/check_setup.py to see what is missing. Fix one thing at a time and ask before you install
anything. Tell me which keys are needed and where they go. I will add them to the settings file
myself. When check_setup.py --try says "Ready for the first note", make one from the link I send you.
```

**3. Use it in plain words.**

| you say | what happens |
| --- | --- |
| "Make a note of this episode: `<link>`" | the note is saved in your notes folder, and the agent tells you where |
| "Follow this show: `<link>`" | each new episode gets a note, once the [schedule](#schedules-and-messages) is set up |
| "Queue the episodes of `<show>` with `<word>` in the title this year" | up to 10 matching episodes are queued; if there are more, you choose |
| "The hosts of `<show>` are `<A>` and `<B>`" | later notes use these names |
| "Put `<show>` in my digest" | you get a weekly note on what its episodes argued, by theme; this also needs the schedule |

To update later, follow [Updating](docs/MANUAL.md#updating) in the manual.

## Schedules and messages

| to get | you need |
| --- | --- |
| a note for one episode | an agent, or a shell |
| notes for the shows you follow | two scheduled jobs in `cron`, `launchd` or your agent's scheduler ([set-up](docs/MANUAL.md#with-any-agent)) |
| messages in WhatsApp, Telegram and other chats | [Hermes](docs/MANUAL.md#with-hermes) |
| shows shared with family and friends, each in their own chat | Hermes |

The skill is in daily use with Hermes. Installation was tested for Claude Code, Codex and Cursor, and the scheduled jobs were tested without an agent. If something does not work with your agent, please [open an issue](https://github.com/alexgranford/podcast-knowledge/issues).

## Limits

- **Speakers** are worked out from the transcript, because the skill cannot tell voices apart. In a small check of 17 attributions, [12 were right, 2 were wrong and 3 were left open](docs/MANUAL.md#who-said-what).
- **Claims** are checked against the sources found that day. Only the main claims are checked, and a second run can reach a different verdict. Follow the links where it matters.
- **Notes** can miss or misstate a point, and have no timestamps.
- **Followed shows** start with new releases. Earlier episodes are not added, and anything under five minutes is skipped.

## Privacy

| data | where it goes |
| --- | --- |
| audio and transcripts | your model servers |
| requests for shows and episodes | Apple, YouTube and the podcast's own host |
| names, titles and claims being checked | Wikipedia, Wikidata, Open Library and OpenAlex; also Brave Search if you add a key |
| your requests, the scripts' replies and any note you ask the agent to read | your agent's model, which may be hosted |

Notes are saved in your own folder. Audio is deleted after transcription, and transcripts are kept for 30 days after their last use. If you choose a hosted service for the text or the digests, it receives what it works on, transcripts included.

## Help and contributing

[Troubleshooting](docs/MANUAL.md#limitations-and-failure-modes) · [Issues](https://github.com/alexgranford/podcast-knowledge/issues) · [Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

[MIT licence](LICENSE). The bundled speech-detection model is by the [Silero Team](assets/silero-vad/6.2.1/LICENSE) and also uses the MIT licence.
