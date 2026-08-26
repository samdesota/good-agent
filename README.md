# Good Agent

Good Agent is an installable Codex plugin that enforces repository-specific file length limits. Install the plugin once, then add a `good-agent.yaml` file to each repository where you want the policy enabled. Repositories without that file are unaffected.

The plugin runs after Codex uses `apply_patch` or Bash. If a configured file exceeds its limit, the hook returns blocking feedback as a tool error so the agent can split or shorten the file. Because this is a `PostToolUse` check, it reports a violation after the write; it does not undo the write.

## Configuration

Create `good-agent.yaml` at the repository root:

```yaml
version: 1

limits:
  - paths:
      - "src/**/*.ts"
      - "src/**/*.tsx"
    max_lines: 300

  - paths:
      - scripts
      - "tools/**/*.py"
    max_lines: 500
```

Each limit contains:

- `paths`: one or more repository-relative files, directories, or glob patterns. Directories are checked recursively. Globs support `*`, `**`, `?`, and character classes.
- `max_lines`: the largest allowed effective LOC count. When several rules match a file, the lowest limit wins.

Effective LOC is the number of nonblank physical lines. For TypeScript files (`.ts`, `.tsx`, `.mts`, and `.cts`), static import declarations do not count. Multiline imports, `import type`, and side-effect imports are excluded; dynamic `import()` expressions and `import.meta` still count. Comments count when they occupy a nonblank line.

Paths must remain inside the repository. Symlinks are not followed, `.git` is skipped, and configured text files must be UTF-8.

Good Agent uses PyYAML when it is already available. It also includes a dependency-free parser for the documented configuration shape, so installing an extra package is not required.

## Install from GitHub

Add the GitHub repository as a Codex marketplace, then install the plugin from that marketplace:

```sh
codex plugin marketplace add samdesota/good-agent
codex plugin add good-agent@good-agent
```

Restart Codex, start a new task, and use `/hooks` to review and trust the Good Agent hook. Plugin hooks do not run until their current definition is trusted.

The hook automatically finds the nearest `good-agent.yaml` from the active working directory, stopping at the Git root. You do not copy the plugin into every governed repository; only the YAML policy belongs there.

To pick up a newer release, refresh the Git marketplace and reinstall the plugin:

```sh
codex plugin marketplace upgrade good-agent
codex plugin add good-agent@good-agent
```

Start a new task after upgrading so Codex loads the updated plugin and hook definition.

## Run manually or in CI

You can invoke the same checker outside the hook:

```sh
python3 /path/to/good-agent/scripts/good_agent.py check
```

Use `--config /path/to/good-agent.yaml` when running outside the target repository. A clean check exits `0`; a policy or configuration failure exits `1`. In hook mode, failures exit `2` so Codex receives blocking feedback.

## Development

Run the test suite:

```sh
python3 -m unittest discover -s tests -v
```

Run the end-to-end test against a real non-interactive Codex session:

```sh
python3 tests/e2e/run_codex_session.py
```

The E2E test requires an authenticated Codex CLI and an installed, enabled
`good-agent@good-agent` plugin. It creates a temporary Git repository, asks Codex
to add a four-line TypeScript file under a two-line limit, and verifies that the
Codex JSON event stream contains the Good Agent `PostToolUse` error. It passes
`--dangerously-bypass-hook-trust` because the repository and hook are controlled
test fixtures; normal interactive use should review the hook with `/hooks`.

Validate the plugin manifest with the `plugin-creator` validator before packaging a release.
