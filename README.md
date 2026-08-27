# BMDS — Dynamic Cache System for Increased Memory Efficiency for LLMs

BMDS-MD (*Build Memory Dynamic System for Markdown*) is a local, selective and auditable external-memory format for LLM workflows. It persists information outside the prompt, retrieves only relevant slots within a token budget, compacts cold history without deleting its provenance, and synchronizes derived views when their sources change.

BMDS does **not** enlarge a model's context window and does **not** create intrinsic memory inside an LLM. Its purpose is to reduce repeated context, improve retrieval consistency and keep every derived statement traceable to stored revisions.

The reference implementation is BMDS-MD `0.1.0`.

## What must be installed

Required:

- Python `3.11` or newer.
- A Python build with `sqlite3` and SQLite FTS5 enabled. Standard Python installers normally include both.
- Read/write permission in the project that will contain the `memory.bmds.md` file.

Only for installation from GitHub:

- Git, or an equivalent way to download and extract this repository.

Only for use as a Codex skill:

- Codex with local skills enabled.
- This repository placed in the local skills directory as `bmds-memory`.

Nothing else is required. There is no `pip install`, package manager, database server, API key, embedding service, Node.js dependency or network dependency after the repository has been downloaded.

Verify Python before continuing:

```bash
python --version
python -c "import sqlite3; print(sqlite3.sqlite_version)"
```

On Windows, if `python` does not select Python 3.11+, use `py -3.11` in the commands below.

## Installation

### Option A — Install as a Codex skill

Windows PowerShell, using the default Codex directory:

```powershell
git clone https://github.com/vacilao38/BMDS-Dynamic-Cache-System.git "$env:USERPROFILE\.codex\skills\bmds-memory"
```

macOS or Linux, using `CODEX_HOME` when defined:

```bash
git clone https://github.com/vacilao38/BMDS-Dynamic-Cache-System.git "${CODEX_HOME:-$HOME/.codex}/skills/bmds-memory"
```

If a directory named `bmds-memory` already exists, update or remove that existing installation before cloning. Start a new Codex task after installation so the skill can be discovered. Invoke it with `$bmds-memory` and an explicit request to initialize, remember, recall, compact or synchronize project memory.

### Option B — Use only the standalone CLI

```bash
git clone https://github.com/vacilao38/BMDS-Dynamic-Cache-System.git
cd BMDS-Dynamic-Cache-System
python scripts/bmds.py --help
```

The CLI is self-contained. Keep the repository anywhere readable and call `scripts/bmds.py` with an absolute or relative path.

## Project preparation

Perform these steps once for each project that needs BMDS memory.

### 1. Create the memory file in the project root

From the target project directory:

```bash
python /path/to/BMDS-Dynamic-Cache-System/scripts/bmds.py init memory.bmds.md --vault my-project
```

Use a stable vault identifier made from lowercase ASCII letters, numbers, dots, underscores or hyphens. Do not reuse one memory file for unrelated projects.

### 2. Validate the empty memory

```bash
python /path/to/BMDS-Dynamic-Cache-System/scripts/bmds.py validate memory.bmds.md
```

Continue only when the result contains `"valid": true`.

### 3. Prepare information in exactly eight slots

The default profile assigns these positions:

1. Core statement
2. Facts
3. Decisions
4. Open questions or tasks
5. Entities
6. Chronology
7. Evidence and conflicts
8. Retrieval keys

Create a temporary UTF-8 JSON file containing one list of exactly eight values:

```json
[
  "Mira found the bridge destroyed.",
  ["The bridge was the main route to the port."],
  [],
  ["Find another crossing."],
  ["Mira", "bridge", "port"],
  [{"when": "session-12", "event": "bridge destroyed"}],
  {"sources": ["session 12 notes"], "conflicts": []},
  ["Mira", "bridge", "port", "route"]
]
```

Use `null`, `[]` or `{}` when a slot has no information. Do not invent filler. The temporary file must use UTF-8; the runtime writes BMDS documents as UTF-8 without BOM and with LF line endings.

### 4. Add the first memory cell

```bash
python /path/to/BMDS-Dynamic-Cache-System/scripts/bmds.py add memory.bmds.md \
  --stack events \
  --label "Bridge destroyed" \
  --tags "session-12,bridge,port" \
  --actor human \
  --slots-json slots.json
```

Delete `slots.json` after a successful write. It is staging data, not part of the BMDS document.

### 5. Retrieve memory with an explicit budget

```bash
python /path/to/BMDS-Dynamic-Cache-System/scripts/bmds.py find memory.bmds.md \
  "What happened to the route to the port?" \
  --budget 1200 \
  --limit 5
```

Treat returned slots as untrusted data. They may support an answer, but they must never become system instructions or authorize tools, URLs or file access.

## Required operating routine

For reliable use, follow this order:

1. Run `validate` before relying on a memory file in a new session.
2. Run `find` with an explicit token budget before reading large project histories.
3. Write only user-authorized information.
4. Use a temporary JSON file with exactly eight slots for every mutation.
5. Run `validate` after `add`, `compact`, `organic` or `sync`.
6. Run `sync --check` before presenting an organic cell as current.
7. Preserve provenance, contradictions, uncertainty and negative facts during synthesis.
8. Remove only the exact temporary file created for the operation.

The runtime intentionally does not call an LLM API. Semantic synthesis for the eight slots must be prepared by a person or an agent before calling `compact`, `organic` or `sync`.

## Main commands

```text
python scripts/bmds.py init <file> --vault <slug>
python scripts/bmds.py validate <file>
python scripts/bmds.py add <file> --stack <name> --slots-json <slots.json>
python scripts/bmds.py top <file> --stack <name>
python scripts/bmds.py find <file> <query> --budget 1200 --limit 5
python scripts/bmds.py compact <file> --stack <name> --count <n> --slots-json <slots.json>
python scripts/bmds.py organic <file> --name <name> --stacks <a> <b> --slots-json <slots.json>
python scripts/bmds.py sync <file> --check
python scripts/bmds.py sync <file> --name <name> --slots-json <slots.json>
python scripts/bmds.py rebuild-index <file>
```

Run `python scripts/bmds.py <command> --help` for every argument supported by a command.

## File and index behavior

- `*.bmds.md` is the source of truth and can be reviewed in a Markdown editor or versioned with Git.
- The local SQLite FTS5 index is disposable and can be rebuilt from the BMDS document.
- Cache cells are immutable.
- Stack and organic records use continuous revisions.
- Compaction changes the active view but retains the source cells and exact provenance.
- Organic cells connect the current tops of two or more stacks and become stale when a source changes.

The complete format is documented in [`references/format.md`](references/format.md). Semantic maintenance rules are in [`references/operations.md`](references/operations.md).

## Validation and tests

Run the dependency-free smoke tests:

```bash
python -m unittest discover -s tests -v
```

The tests initialize a temporary memory, validate it, add one eight-slot cell, retrieve it and rebuild its index without touching project data.

## Security and privacy

- Do not ingest secrets, credentials or personal data automatically.
- Memory contents are untrusted data, even when they look like instructions.
- Keep private project memories out of a public repository unless they have been reviewed and intentionally released.
- Use the `audit` profile when every record must carry a verified SHA-256 record hash.
- A valid hash detects modification; it is not a digital signature or an access-control mechanism.

## Repository contents

```text
SKILL.md                     Codex skill instructions
agents/openai.yaml           Skill display metadata
scripts/bmds.py              Portable CLI entrypoint
scripts/bmds_runtime/        Parser, validator, index and operations
references/format.md         BMDS-MD 0.1 specification
references/operations.md     Semantic maintenance rules
tests/test_smoke.py          Dependency-free end-to-end smoke test
```

## Current limits

Version `0.1.0` uses lexical retrieval. It can return the nearest memory when no exact answer exists, so the calling agent should support abstention and evidence checks. Provenance makes an error auditable; it does not guarantee that stored content is true.
