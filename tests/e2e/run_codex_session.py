#!/usr/bin/env python3
"""Exercise Good Agent through a real non-interactive Codex session."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


PLUGIN_ID = "good-agent@good-agent"
EXPECTED_ERROR = "Good Agent file-length policy failed:"
EXPECTED_VIOLATION = "oversized.ts: 4 LOC, limit 2"
FILE_CONTENTS = """\
export const one = 1;
export const two = 2;
export const three = 3;
export const four = 4;
"""


def run(
    command: list[str], *, cwd: Path | None = None, timeout: int = 30
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=cwd,
        text=True,
        capture_output=True,
        check=False,
        timeout=timeout,
    )


def require_codex() -> str:
    executable = shutil.which("codex")
    if executable is None:
        raise RuntimeError("Codex CLI is not on PATH")

    plugins = run([executable, "plugin", "list"])
    if plugins.returncode != 0:
        raise RuntimeError(f"could not list Codex plugins:\n{plugins.stderr}")
    plugin_line = next(
        (line for line in plugins.stdout.splitlines() if PLUGIN_ID in line), None
    )
    if plugin_line is None or "installed, enabled" not in plugin_line:
        raise RuntimeError(
            f"{PLUGIN_ID} is not installed and enabled. Install it with:\n"
            "  codex plugin marketplace add samdesota/good-agent\n"
            f"  codex plugin add {PLUGIN_ID}"
        )
    return executable


def parse_jsonl(output: str) -> list[object]:
    events: list[object] = []
    for line_number, line in enumerate(output.splitlines(), 1):
        if not line.strip():
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError as error:
            raise RuntimeError(
                f"Codex emitted invalid JSONL on stdout line {line_number}: {line!r}"
            ) from error
    return events


def main() -> int:
    try:
        codex = require_codex()
    except RuntimeError as error:
        print(f"E2E setup failed: {error}", file=sys.stderr)
        return 1

    with tempfile.TemporaryDirectory(prefix="good-agent-e2e-") as directory:
        repository = Path(directory)
        (repository / "good-agent.yaml").write_text(
            "version: 1\nlimits:\n  - paths: [oversized.ts]\n    max_lines: 2\n",
            encoding="utf-8",
        )
        git = run(["git", "init", "--quiet"], cwd=repository)
        if git.returncode != 0:
            print(f"E2E setup failed: git init failed:\n{git.stderr}", file=sys.stderr)
            return 1

        prompt = f"""\
This is an end-to-end test of an installed Codex PostToolUse hook.
Use the apply_patch tool exactly once to add a file named oversized.ts with exactly this content:

{FILE_CONTENTS}
Do not use Bash or any other tool. Do not repair, shorten, or delete the file after the tool call.
When the tool returns, stop and report its result, including any error text you received.
"""
        command = [
            codex,
            "exec",
            "--json",
            "--ephemeral",
            "--dangerously-bypass-hook-trust",
            "--sandbox",
            "workspace-write",
            "--cd",
            str(repository),
            prompt,
        ]
        try:
            session = run(command, timeout=240)
        except subprocess.TimeoutExpired:
            print("E2E failed: Codex session timed out after 240 seconds", file=sys.stderr)
            return 1

        transcript = session.stdout + "\n" + session.stderr
        try:
            events = parse_jsonl(session.stdout)
        except RuntimeError as error:
            print(f"E2E failed: {error}\n\nRaw output:\n{transcript}", file=sys.stderr)
            return 1

        failures: list[str] = []
        generated = repository / "oversized.ts"
        if not generated.is_file():
            failures.append("Codex did not create oversized.ts")
        elif generated.read_text(encoding="utf-8") != FILE_CONTENTS:
            failures.append("oversized.ts did not contain the requested four lines")
        if session.returncode != 0:
            failures.append(f"Codex exited with status {session.returncode}")
        if EXPECTED_ERROR not in session.stdout:
            failures.append(f"event stream did not contain {EXPECTED_ERROR!r}")
        if EXPECTED_VIOLATION not in session.stdout:
            failures.append(f"event stream did not contain {EXPECTED_VIOLATION!r}")
        if not events:
            failures.append("Codex emitted no JSON events")

        if failures:
            print("E2E failed:", file=sys.stderr)
            for failure in failures:
                print(f"- {failure}", file=sys.stderr)
            print(f"\nCodex event stream:\n{transcript}", file=sys.stderr)
            return 1

        print(
            f"E2E passed: Codex created oversized.ts and received {EXPECTED_VIOLATION!r} "
            f"across {len(events)} JSON events."
        )
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
