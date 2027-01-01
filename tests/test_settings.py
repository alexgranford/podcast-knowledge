#!/usr/bin/env python3
"""The settings loader reads .env.example as documented."""
from __future__ import annotations

import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import settings

EXAMPLE = Path(__file__).resolve().parents[1] / ".env.example"


class SettingsTests(unittest.TestCase):

    def test_the_example_reads_as_documented(self):
        found = settings.parse(EXAMPLE.read_text(encoding="utf-8"))
        self.assertEqual("/path/to/your/notes", found["PODNOTE_ROOT"])           # its inline comment left out
        self.assertEqual("/var/tmp/podnote-state", found["PODNOTE_STATE"])
        for empty in ("PODNOTE_YTDLP", "PODNOTE_BRAVE_API_KEY", "PODNOTE_CONTACT", "PODNOTE_SCRIPT_TAG", "PODNOTE_SERVER_KEY"):
            self.assertEqual("", found[empty], empty)
        self.assertNotIn("PODNOTE_BASE_URL", found)                              # commented out
        self.assertNotIn("OMLX_API_KEY", found)                                  # 6.2: the old name is gone

    def test_quotes_and_hashes(self):
        found = settings.parse('A="x # y"\nB=abc#def\nC=\'q\' # note\nD=url # note\nE=   # empty\n')
        self.assertEqual({"A": "x # y", "B": "abc#def", "C": "q", "D": "url", "E": ""}, found)

    def test_the_environment_wins_and_the_file_s_values_stay_out_of_it(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.dict(settings.FILE, clear=True):
            path = Path(directory) / ".env"
            path.write_text("PODNOTE_INVENTED=file\nPATH=/file\n")
            settings.load(path)
            self.assertEqual("file", settings.get("PODNOTE_INVENTED", "default"))
            self.assertIsNone(os.environ.get("PODNOTE_INVENTED"))                 # a started program does not inherit it
            self.assertNotEqual("/file", settings.get("PATH"))
            self.assertEqual("default", settings.get("PODNOTE_NOT_SET", "default"))

    def test_the_settings_file_survives_an_update_of_the_skill(self):
        with tempfile.TemporaryDirectory() as directory:
            skill, home = Path(directory) / "skill", Path(directory) / "home"
            skill.mkdir()
            self.assertEqual(home / ".podcast-knowledge" / "settings.env", settings.env_file(skill, home))
            (skill / ".env").write_text("")
            self.assertEqual(skill / ".env", settings.env_file(skill, home))          # one beside the skill still wins

    def test_nothing_handles_the_whole_environment(self):
        """Hermes's install scan refuses a skill that does: one setting is read at a time, by name."""
        root = Path(__file__).resolve().parents[1]
        whole = re.compile(r"os\.environ\b(?!\s*\.get\s*\()")
        found = [f"{path.relative_to(root)}:{number}" for folder in ("scripts", "hermes", "tests") for path in sorted((root / folder).rglob("*.py"))
                 for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1) if whole.search(line.split("#")[0])]
        self.assertEqual([], [place for place in found if "test_settings.py" not in place])


if __name__ == "__main__":
    unittest.main()
