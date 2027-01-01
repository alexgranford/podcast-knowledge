# Maintaining an installation

For the agent, when the user asks about a failure, the queue's state or a change to the skill itself. Admin only. `<python>` and `<skill-dir>` are as in `SKILL.md`.

## Reviews and comparisons

For a read-only review of a proposed ingestion-source extension, follow
`references/pipeline-extension-review.md`. Do not install dependencies, alter configuration, or run a live
media download during review unless the user explicitly authorizes implementation or a smoke test.

For a requested comparison of text models, follow `references/model-comparison.md`: reuse an existing
transcript when available; for a genuinely new episode, transcribe once and give every model that same
transcript. Isolate notes and registry, share the model arbiter, and judge complete note production separately
from short-passage quality. A diagnostic prompt variant is a benchmark experiment, not a retry of a production
episode.

Match the language of the current request in benchmark reviews and other prose replies; do not carry over
a language requested for a different task. When turning a private benchmark into a public post,
remove episode/show identities, topic-specific claims and private workflow paths; compare model
quality in generic terms and disclose comparable synthesis-only timings, not a full run that
includes acquisition/ASR against a model-only run. For a bare episode link, still return exactly
the queue line.

## Why an episode failed

- "Why did this episode fail?" → Find its link or job id in `failed.txt`, `done.txt`, `queue-state.json` (the store's export)
  and `podqueue.py list`; inspect the job's source record and any partial audio, then trace the failure
  through the source connector, the downloader, the retry decision (podnote's `RETRY: later` or final `RETRY: no` line, or a
  timeout) and `plain_reason`. Do not infer a feed outage from the user-facing summary. For a YouTube
  download failure, tell resolving from transfer: a redirect to anything but the same stream, a refused
  signed link, a size mismatch. A fresh resolve plus a one-byte range request can show whether it works
  now without downloading the episode; never print signed stream links. Say separately what failed then,
  what works now, whether it is still queued and whether a retry will happen. Do not requeue, rerun
  podnote or patch code on a diagnostic request alone.

## Whether the queue recovered

- "Status?" / "Did the queue recover after a restart?" → Check `podstatus.py`, `podqueue.py list`, the target's `queue-state.json`, `done.txt` and `failed.txt`, its job's transcript/note/verification records, the `podcast-queue` cron's enabled state and next tick, and live `podqueue.py run`/`podnote.py` processes. Distinguish a saved partial job from a completed and verified note. A cron `last_status` can still show the interrupted run after the next tick starts; verify the new process or a later completed tick before declaring recovery or failure. Do not rerun a queued item merely to check status.

## Why a monitored episode was not processed

- "Why wasn't this monitored episode processed?" → Check `podqueue.py list`, `queue-state.json`,
  `monitor-state.json` (show's `seen`, `pending`, `held`, `last_error`, `failing_since`), the job directory, and running
  podcast processes and recent monitor-cron outputs. Resolve the show feed and inspect its RSS
  title, GUID, enclosure, date and duration; probe Apple the way the monitor does
  (`podfetch.apple_episode_hints`: both windows, both storefronts, asked fresh). A plain lookup address
  can be a CDN copy up to a day old (check `X-Cache` and `Cache-Control`), so a fixed URL that lacks the
  episode proves nothing. Compare Apple `episodeGuid`
  **and** `episodeUrl` with the RSS GUID and enclosure: the same indexed episode can have a
  different GUID, so GUID-only absence is not proof it is unavailable. Resolve a candidate Apple
  link with `podfetch.py` read-only to confirm the matching method and playable enclosure. Distinguish
  feed retrieval, Apple indexing, monitor matching, queueing and ASR; say which stage is evidenced,
  and label a lookup omission as unresolved rather than a permanent provider failure.
- Before planning a monitor fix, inspect the relevant merged changes and compare the repository
  implementation with the *installed script the scheduled wrapper invokes*. A previously merged
  fix can still be absent at runtime; distinguish deployment drift from an unfixed design fault
  before proposing another patch. Verify both source and tests in the installed copy after any
  authorized deployment, not only repository CI.
- When fixing monitor discovery, use the shared Apple lookup (`podfetch.apple_episode_hints`) and the resolver's episode
  identity logic rather than duplicating a GUID-only matcher: exact GUID, then enclosure URL,
  then corroborated title/date/duration with ambiguity rejection and one-to-one mapping. A
  similar title alone is not identity, and query limits can return different catalogue subsets.
  Distinguish feed failure, Apple lookup failure, indexed-but-unmatched, and confirmed match;
  never turn a failed lookup into an empty catalogue or a definitive absence claim. After a
  bounded wait, notify once that an episode is *unresolved* but leave it eligible for automatic
  late matching: marking it `seen` solely because a timer elapsed permanently suppresses recovery.
  Test mismatched GUIDs with identical enclosures, smaller-window omissions, collisions,
  genuinely absent episodes, lookup failures, late indexing and exactly-once queueing. Recover
  previously skipped items only after checking feed/Apple identity and queue/done/library state;
  do not reset an entire show's history. Run the full suite before a PR, then verify repository,
  installed-file and already-running-process states separately.

## Pause the queue and stop an active run

Pausing, resuming and stopping the queue, and the model changes below, are the admin's: for a member, say
that the admin looks after it.

1. List scheduled jobs and pause **only** the `podcast-queue` job first; a pause prevents new ticks but does not terminate an already running script. Leave `podcast-monitor` alone unless the user also asks to stop discovery: monitoring may still append new links, but the paused queue will not process them.
2. Inspect the exact `podqueue.py run` process and its `podnote.py`/`podverify.py` descendants (PID, PPID and process group). Stop the identified parent and its owned child process group with SIGTERM; wait for exit, using SIGKILL only for surviving owned processes. Never use `pkill` or target unrelated model clients. Stopping the parent first prevents the interrupted child from being recorded as an ordinary failed attempt.
3. Read back the cron's paused state, surviving podcast PIDs, queue entries, model status and arbiter lease. Preserve the queue and its retry metadata. If interruption leaves a model or lease, reconcile **only after** all participating processes have exited and the shared lock is free; an asynchronous unload may finish after the child exits, so recheck status before retrying a timed-out cleanup rather than deleting a lock/lease file. Report that pause stops processing, not discovery.

## Resume a paused queue

List the scheduled jobs, resume only `podcast-queue`, and read back its enabled state and next tick. Check
whether `podqueue.py run` is already active before triggering a manual tick: the scheduler may start it
at once, and a second `run` is skipped as already running. Confirm the queue and the model server without
disturbing a running episode; a started worker is not a finished episode.

## Model residency and oMLX lifecycle changes

1. Before recommending a load/unload change, inspect the installed `scripts/model_arbiter.py` (`_switch_exact`, `local_model_session`, `asr_model_session`, `reconcile`), its callers in `podnote.py`, `podverify.py` and `podqueue.py`, and the live authenticated `/admin/api/global-settings` and `/v1/models/status`. Distinguish the server's request-concurrency limit from its loaded-model or memory policy: one concurrent request does not mean one resident model.
2. Trace ASR windows → note synthesis → verification → next episode. Identify which transitions reuse the same model and which must switch; the shared arbiter lock serializes *participating* clients and `_switch_exact` unloads other models before loading the requested one. Do not assume unrelated oMLX clients hold that lock or that oMLX itself unloads a prior model on every new request.
3. If asked to retain models between stages, distinguish *one resident model at most* from merely limiting concurrent requests: retain only the verified requested model on normal text-session exit, clear the lease, and unload any different resident model with status confirmation **before** loading the next one under the shared lock. Preserve timeout/crash recovery and test same-model reuse, text-to-ASR switching, async unload confirmation, interrupted sessions and reconciliation. Report idle-memory cost; do not promise that retention solves a separate generation error without reproducing its cause. Do not implement a proposed lifecycle change after the user withdraws it.

## What stays out of podnote

Do not reintroduce inside podnote: claim extraction, fact-checking, semantic validators, or model
repair calls. The one repeat call it makes is deliberate: an answer in another language than the
note's is asked for again (`LANGUAGE_RETRIES`); keep it. Queueing, show monitoring and the validation pass live outside podnote's single run.
The one check inside it is the note check, run before every write: the notes folder's own metadata
validator if it has one (`_meta/tools/metadata_contract.py`), else the skill's basic check
(`scripts/notecheck.py`); a note it rejects is not written.
