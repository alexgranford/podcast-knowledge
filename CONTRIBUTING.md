# Contributing

## Set-up

```bash
python3 -m venv .venv && . .venv/bin/activate
python3 -m pip install -r requirements-dev.txt
python3 scripts/setup_vad.py      # optional: without it the transcription tests are skipped
python3 -m pytest -q tests
```

## Rules for a change

- **Tests run offline.** Replace every network request, model answer and message with test data. The fixtures in `tests/conftest.py` give each test its own state, cache and notes folders.
- **Test data is invented.** Do not include real names, phone numbers, chat ids, credentials or followed shows.
- **The skill must install in Claude Code, Codex, Cursor and Hermes.** Keep features that only one agent offers optional. Hermes scans every file when it installs a skill, tests included. Its scan does not accept code that handles the whole environment or names a secrets file by its path.
- **One change per pull request.** Include a test that fails without the change.
- **Documentation changes with the code.** Update the README, `docs/MANUAL.md` (including its data model) and `SKILL.md` where the change affects them, and add it to `CHANGELOG.md` under Unreleased.

## Reporting

- **Bugs and ideas:** open an issue and describe how to reproduce it. Remove personal data first.
- **Security problems:** see [SECURITY.md](SECURITY.md).
