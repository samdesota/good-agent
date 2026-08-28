---
name: setup-good-agent
description: Configure or update a repository-root good-agent.yaml with source-file LOC limits. Use when a user asks to set up Good Agent, limit files by language or path, apply maximum file lengths such as 500 LOC, or needs the Good Agent configuration schema.
---

# Setup Good Agent

Create a focused `good-agent.yaml` that governs the source files the user intends without sweeping in tests, generated output, dependencies, or configuration files unless requested.

## Workflow

1. Find the repository root and inspect its tracked or visible files with `rg --files`. Read an existing `good-agent.yaml` before changing it.
2. Identify the relevant source roots from the repository layout. Prefer roots such as `src/`, `app/`, `lib/`, `server/`, `client/`, `apps/*/src/`, and `packages/*/src/` only when they exist or clearly match the project structure.
3. Translate each requested language into explicit extension globs. Do not use brace expansion or extglob syntax.
4. Add negated paths for tests, generated files, or other exclusions the user requests, especially when those files are colocated with source files.
5. Create or update the repository-root configuration using the schema below. Preserve unrelated existing limits. Remove or replace stale overlapping rules when they would impose a stricter limit than the user's new request.
6. Verify the written file and summarize the paths and limits selected. If the hook reports existing violations, report them; do not refactor source files unless the user also asked for that work.

## Schema

Use only this shape:

```yaml
version: 1

limits:
  - paths:
      - "src/**/*.ts"
      - "src/**/*.tsx"
      - "src/**/*.js"
      - "src/**/*.jsx"
      - "!**/*.test.ts"
      - "!**/*.test.tsx"
      - "!**/*.test.js"
      - "!**/*.test.jsx"
    max_lines: 500
```

- `version` must be the integer `1`.
- `limits` must be a non-empty list.
- `paths` must contain one or more repository-relative files, directories, or glob patterns.
- `max_lines` must be a positive integer.
- Multiple matching rules are allowed; the lowest matching limit wins.
- Supported glob features are `*`, `**`, `?`, and character classes. Do not emit `{ts,tsx}` or other brace expansion.
- Prefix a path with `!` to exclude its matches from that rule. Each rule needs at least one non-negated path. Negations are order-independent and do not affect other rules.
- Prefer quoted glob strings.
- Keep every path inside the repository; do not use absolute paths or `..`.

Good Agent counts nonblank physical lines. For `.ts`, `.tsx`, `.mts`, and `.cts` files, static import declarations are excluded. Comments on nonblank lines count.

## Language mappings

Use explicit patterns for the requested source roots:

- TypeScript: `*.ts`, `*.tsx`, `*.mts`, `*.cts`
- JavaScript: `*.js`, `*.jsx`, `*.mjs`, `*.cjs`
- Python: `*.py`
- Go: `*.go`
- Rust: `*.rs`
- Java: `*.java`
- Kotlin: `*.kt`, `*.kts`
- Ruby: `*.rb`
- PHP: `*.php`
- C#: `*.cs`
- C/C++: `*.c`, `*.h`, `*.cc`, `*.cpp`, `*.cxx`, `*.hpp`

For a request such as “limit TS/JS source files in this repo to 500 LOC,” inspect the repository and emit separate patterns for the relevant source roots and TypeScript/JavaScript extensions. Use negated patterns when tests or generated files are colocated under those roots; otherwise keep inclusion patterns narrowly scoped.
