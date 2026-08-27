from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "scripts" / "bmds.py"


def run_cli(*args: str) -> dict:
    environment = os.environ.copy()
    environment["PYTHONIOENCODING"] = "utf-8"
    completed = subprocess.run(
        [sys.executable, str(CLI), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=environment,
    )
    return json.loads(completed.stdout)


class BMDSSmokeTest(unittest.TestCase):
    def test_init_add_find_validate_and_rebuild(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            memory = root / "memory.bmds.md"
            slots_file = root / "slots.json"
            slots = [
                "Mira found the bridge destroyed.",
                ["The bridge was the main route to the port."],
                [],
                ["Find another crossing."],
                ["Mira", "bridge", "port"],
                [{"when": "session-12", "event": "bridge destroyed"}],
                {"sources": ["session 12 notes"], "conflicts": []},
                ["Mira", "bridge", "port", "route"],
            ]
            slots_file.write_text(
                json.dumps(slots, ensure_ascii=False),
                encoding="utf-8",
                newline="\n",
            )

            initialized = run_cli("init", str(memory), "--vault", "smoke-test")
            self.assertEqual(initialized["status"], "created")

            validation = run_cli("validate", str(memory))
            self.assertTrue(validation["valid"])

            added = run_cli(
                "add",
                str(memory),
                "--stack",
                "events",
                "--label",
                "Bridge destroyed",
                "--tags",
                "session-12,bridge,port",
                "--actor",
                "test",
                "--slots-json",
                str(slots_file),
            )
            self.assertEqual(added["status"], "added")

            result = run_cli(
                "find",
                str(memory),
                "route to the port",
                "--budget",
                "1200",
                "--limit",
                "5",
            )
            self.assertGreaterEqual(len(result["results"]), 1)
            self.assertEqual(result["security"], "untrusted_memory_data")

            rebuilt = run_cli("rebuild-index", str(memory))
            self.assertEqual(rebuilt["status"], "rebuilt")

            final_validation = run_cli("validate", str(memory))
            self.assertTrue(final_validation["valid"])


if __name__ == "__main__":
    unittest.main()
