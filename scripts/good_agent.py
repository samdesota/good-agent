#!/usr/bin/env python3
"""Enforce repository-local file length policies for the Good Agent plugin."""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Optional, Sequence


CONFIG_NAME = "good-agent.yaml"
TYPESCRIPT_SUFFIXES = {".ts", ".tsx", ".mts", ".cts"}
GLOB_CHARS = frozenset("*?[")


class ConfigurationError(ValueError):
    """Raised when good-agent.yaml is invalid."""


@dataclass(frozen=True)
class LimitRule:
    paths: tuple[str, ...]
    excluded_paths: tuple[str, ...]
    max_lines: int


@dataclass(frozen=True)
class Policy:
    root: Path
    config_path: Path
    rules: tuple[LimitRule, ...]


@dataclass(frozen=True)
class Violation:
    path: str
    lines: int
    max_lines: int
    typescript_imports_ignored: bool


def _strip_yaml_comment(line: str) -> str:
    quote: Optional[str] = None
    escaped = False
    for index, character in enumerate(line):
        if escaped:
            escaped = False
            continue
        if character == "\\" and quote == '"':
            escaped = True
            continue
        if quote:
            if character == quote:
                quote = None
            continue
        if character in ("'", '"'):
            quote = character
        elif character == "#" and (index == 0 or line[index - 1].isspace()):
            return line[:index]
    return line


def _split_key_value(value: str, line_number: int) -> tuple[str, str]:
    if ":" not in value:
        raise ConfigurationError(f"line {line_number}: expected 'key: value'")
    key, raw_value = value.split(":", 1)
    key = key.strip()
    if not key:
        raise ConfigurationError(f"line {line_number}: key cannot be empty")
    return key, raw_value.strip()


def _split_inline_list(value: str, line_number: int) -> list[str]:
    inner = value[1:-1].strip()
    if not inner:
        return []
    items: list[str] = []
    quote: Optional[str] = None
    escaped = False
    start = 0
    for index, character in enumerate(inner):
        if escaped:
            escaped = False
        elif character == "\\" and quote == '"':
            escaped = True
        elif quote:
            if character == quote:
                quote = None
        elif character in ("'", '"'):
            quote = character
        elif character == ",":
            items.append(_parse_scalar(inner[start:index].strip(), line_number))
            start = index + 1
    if quote:
        raise ConfigurationError(f"line {line_number}: unterminated quoted value")
    items.append(_parse_scalar(inner[start:].strip(), line_number))
    return items


def _parse_scalar(value: str, line_number: int) -> Any:
    if not value:
        return None
    if value.startswith("["):
        if not value.endswith("]"):
            raise ConfigurationError(f"line {line_number}: unterminated inline list")
        return _split_inline_list(value, line_number)
    if value.startswith('"'):
        try:
            parsed = ast.literal_eval(value)
        except (SyntaxError, ValueError) as error:
            raise ConfigurationError(f"line {line_number}: invalid quoted value") from error
        if not isinstance(parsed, str):
            raise ConfigurationError(f"line {line_number}: expected a string")
        return parsed
    if value.startswith("'"):
        if len(value) < 2 or not value.endswith("'"):
            raise ConfigurationError(f"line {line_number}: invalid quoted value")
        return value[1:-1].replace("''", "'")
    if re.fullmatch(r"-?\d+", value):
        return int(value)
    if value in {"true", "True"}:
        return True
    if value in {"false", "False"}:
        return False
    if value in {"null", "Null", "NULL", "~"}:
        return None
    return value


def parse_simple_yaml(text: str) -> dict[str, Any]:
    """Parse the intentionally small YAML subset used by good-agent.yaml."""
    result: dict[str, Any] = {}
    current_rule: Optional[dict[str, Any]] = None
    current_list_key: Optional[str] = None

    for line_number, original in enumerate(text.lstrip("\ufeff").splitlines(), 1):
        without_comment = _strip_yaml_comment(original).rstrip()
        if not without_comment.strip():
            continue
        if "\t" in without_comment[: len(without_comment) - len(without_comment.lstrip())]:
            raise ConfigurationError(f"line {line_number}: use spaces, not tabs")

        indent = len(without_comment) - len(without_comment.lstrip(" "))
        content = without_comment.strip()
        if indent == 0:
            key, raw_value = _split_key_value(content, line_number)
            if key == "limits" and not raw_value:
                result[key] = []
            else:
                result[key] = _parse_scalar(raw_value, line_number)
            current_rule = None
            current_list_key = None
            continue

        if indent == 2 and content.startswith("- "):
            limits = result.get("limits")
            if not isinstance(limits, list):
                raise ConfigurationError(f"line {line_number}: rules must be under 'limits:'")
            current_rule = {}
            limits.append(current_rule)
            current_list_key = None
            key, raw_value = _split_key_value(content[2:].strip(), line_number)
            parsed = _parse_scalar(raw_value, line_number)
            current_rule[key] = [] if key == "paths" and parsed is None else parsed
            if isinstance(current_rule[key], list):
                current_list_key = key
            continue

        if indent == 4 and current_rule is not None:
            key, raw_value = _split_key_value(content, line_number)
            parsed = _parse_scalar(raw_value, line_number)
            current_rule[key] = [] if key == "paths" and parsed is None else parsed
            current_list_key = key if isinstance(current_rule[key], list) else None
            continue

        if indent >= 6 and content.startswith("- ") and current_rule is not None and current_list_key:
            list_value = current_rule[current_list_key]
            if not isinstance(list_value, list):
                raise ConfigurationError(f"line {line_number}: unexpected list item")
            list_value.append(_parse_scalar(content[2:].strip(), line_number))
            continue

        raise ConfigurationError(f"line {line_number}: unsupported indentation or YAML syntax")

    return result


def load_yaml(text: str) -> Any:
    try:
        import yaml  # type: ignore[import-not-found]
    except ImportError:
        return parse_simple_yaml(text)
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as error:
        raise ConfigurationError(str(error)) from error


def _normalize_pattern(pattern: str) -> str:
    normalized = pattern.replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    normalized = normalized.rstrip("/")
    if not normalized:
        raise ConfigurationError("paths entries cannot be empty")
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:/", normalized):
        raise ConfigurationError(f"path must be repository-relative: {pattern!r}")
    if ".." in normalized.split("/"):
        raise ConfigurationError(f"path cannot leave the repository: {pattern!r}")
    return normalized


def load_policy(config_path: Path) -> Policy:
    try:
        contents = config_path.read_text(encoding="utf-8")
    except OSError as error:
        raise ConfigurationError(f"cannot read configuration: {error}") from error
    data = load_yaml(contents)
    if not isinstance(data, dict):
        raise ConfigurationError("configuration root must be a mapping")

    unknown_root = set(data) - {"version", "limits"}
    if unknown_root:
        raise ConfigurationError(f"unknown top-level key(s): {', '.join(sorted(unknown_root))}")
    if data.get("version") != 1:
        raise ConfigurationError("'version' must be 1")
    raw_rules = data.get("limits")
    if not isinstance(raw_rules, list) or not raw_rules:
        raise ConfigurationError("'limits' must be a non-empty list")

    rules: list[LimitRule] = []
    for index, raw_rule in enumerate(raw_rules, 1):
        if not isinstance(raw_rule, dict):
            raise ConfigurationError(f"limit {index} must be a mapping")
        unknown_rule = set(raw_rule) - {"paths", "max_lines"}
        if unknown_rule:
            raise ConfigurationError(
                f"limit {index} has unknown key(s): {', '.join(sorted(unknown_rule))}"
            )
        raw_paths = raw_rule.get("paths")
        if isinstance(raw_paths, str):
            raw_paths = [raw_paths]
        if not isinstance(raw_paths, list) or not raw_paths:
            raise ConfigurationError(f"limit {index} 'paths' must be a non-empty list")
        if not all(isinstance(path, str) for path in raw_paths):
            raise ConfigurationError(f"limit {index} 'paths' entries must be strings")
        max_lines = raw_rule.get("max_lines")
        if isinstance(max_lines, bool) or not isinstance(max_lines, int) or max_lines < 1:
            raise ConfigurationError(f"limit {index} 'max_lines' must be a positive integer")
        paths: list[str] = []
        excluded_paths: list[str] = []
        for raw_path in raw_paths:
            is_exclusion = raw_path.startswith("!")
            normalized = _normalize_pattern(raw_path[1:] if is_exclusion else raw_path)
            (excluded_paths if is_exclusion else paths).append(normalized)
        if not paths:
            raise ConfigurationError(
                f"limit {index} 'paths' must include at least one non-negated path"
            )
        rules.append(
            LimitRule(
                paths=tuple(paths),
                excluded_paths=tuple(excluded_paths),
                max_lines=max_lines,
            )
        )

    return Policy(root=config_path.parent.resolve(), config_path=config_path.resolve(), rules=tuple(rules))


def find_config(start: Path) -> Optional[Path]:
    current = start.resolve()
    if current.is_file():
        current = current.parent
    for directory in (current, *current.parents):
        candidate = directory / CONFIG_NAME
        if candidate.is_file():
            return candidate
        if (directory / ".git").exists():
            break
    return None


def _glob_regex(pattern: str) -> re.Pattern[str]:
    output = ["^"]
    index = 0
    if "/" not in pattern:
        output.append("(?:.*/)?")
    while index < len(pattern):
        character = pattern[index]
        if character == "*":
            if index + 1 < len(pattern) and pattern[index + 1] == "*":
                index += 2
                if index < len(pattern) and pattern[index] == "/":
                    output.append("(?:.*/)?")
                    index += 1
                else:
                    output.append(".*")
                continue
            output.append("[^/]*")
        elif character == "?":
            output.append("[^/]")
        elif character == "[":
            closing = pattern.find("]", index + 1)
            if closing == -1:
                output.append(r"\[")
            else:
                content = pattern[index + 1 : closing]
                if content.startswith("!"):
                    content = "^" + content[1:]
                output.append("[" + content.replace("\\", r"\\") + "]")
                index = closing
        else:
            output.append(re.escape(character))
        index += 1
    output.append("$")
    try:
        return re.compile("".join(output))
    except re.error as error:
        raise ConfigurationError(f"invalid path pattern {pattern!r}: {error}") from error


def _matches_pattern(relative_path: str, pattern: str, root: Path) -> bool:
    if not any(character in pattern for character in GLOB_CHARS):
        target = root / pattern
        if target.is_dir():
            if pattern == ".":
                return True
            return relative_path == pattern or relative_path.startswith(pattern + "/")
        return relative_path == pattern
    return bool(_glob_regex(pattern).match(relative_path))


def _matches_rule(relative_path: str, rule: LimitRule, root: Path) -> bool:
    included = any(_matches_pattern(relative_path, pattern, root) for pattern in rule.paths)
    excluded = any(
        _matches_pattern(relative_path, pattern, root) for pattern in rule.excluded_paths
    )
    return included and not excluded


def _is_static_import_start(line: str) -> bool:
    stripped = line.lstrip()
    if not stripped.startswith("import"):
        return False
    remainder = stripped[len("import") :]
    if not remainder:
        return True
    if remainder.startswith("(") or remainder.startswith("."):
        return False
    return remainder[0].isspace() or remainder[0] in {'"', "'", "{", "*"}


def _has_code_semicolon(source: str) -> bool:
    quote: Optional[str] = None
    escaped = False
    line_comment = False
    block_comment = False
    index = 0
    while index < len(source):
        character = source[index]
        following = source[index + 1] if index + 1 < len(source) else ""
        if line_comment:
            if character == "\n":
                line_comment = False
        elif block_comment:
            if character == "*" and following == "/":
                block_comment = False
                index += 1
        elif quote:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == quote:
                quote = None
        elif character == "/" and following == "/":
            line_comment = True
            index += 1
        elif character == "/" and following == "*":
            block_comment = True
            index += 1
        elif character in {'"', "'", "`"}:
            quote = character
        elif character == ";":
            return True
        index += 1
    return False


def _import_is_complete(source: str) -> bool:
    compact = " ".join(line.strip() for line in source.splitlines())
    has_module_specifier = bool(
        re.match(r"import\s+(['\"])", compact)
        or re.search(r"\bfrom\s+(['\"]).+?\1", compact)
        or re.search(r"=\s*require\s*\(", compact)
        or re.match(r"import\s+[A-Za-z_$][\w$]*\s*=\s*[A-Za-z_$]", compact)
    )
    if _has_code_semicolon(source) and has_module_specifier:
        return True
    if re.fullmatch(r"import\s+(['\"]).+?\1", compact):
        return True
    if re.search(r"\bfrom\s+(['\"]).+?\1(?:\s+with\s*\{.*\})?$", compact):
        return compact.count("{") == compact.count("}")
    if re.search(r"=\s*require\s*\(.+\)$", compact):
        return True
    return False


def typescript_import_line_numbers(lines: Sequence[str]) -> set[int]:
    ignored: set[int] = set()
    statement_lines: list[str] = []
    statement_numbers: list[int] = []
    for number, line in enumerate(lines):
        if not statement_lines and not _is_static_import_start(line):
            continue
        statement_lines.append(line)
        statement_numbers.append(number)
        if _import_is_complete("\n".join(statement_lines)):
            ignored.update(statement_numbers)
            statement_lines = []
            statement_numbers = []
    return ignored


def count_lines(path: Path) -> int:
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as error:
        raise ConfigurationError(f"{path}: configured file is not UTF-8 text") from error
    except OSError as error:
        raise ConfigurationError(f"{path}: cannot read configured file: {error}") from error
    lines = text.splitlines()
    ignored = typescript_import_line_numbers(lines) if path.suffix.lower() in TYPESCRIPT_SUFFIXES else set()
    return sum(1 for number, line in enumerate(lines) if line.strip() and number not in ignored)


def _iter_files(root: Path) -> Iterable[Path]:
    for directory, names, filenames in os.walk(root, followlinks=False):
        names[:] = [name for name in names if name != ".git"]
        directory_path = Path(directory)
        for filename in filenames:
            path = directory_path / filename
            if not path.is_symlink() and path.is_file():
                yield path


def check_policy(policy: Policy) -> list[Violation]:
    limits_by_path: dict[str, int] = {}
    for path in _iter_files(policy.root):
        relative = path.relative_to(policy.root).as_posix()
        matching_limits = [
            rule.max_lines
            for rule in policy.rules
            if _matches_rule(relative, rule, policy.root)
        ]
        if matching_limits:
            limits_by_path[relative] = min(matching_limits)

    violations: list[Violation] = []
    for relative, max_lines in sorted(limits_by_path.items()):
        path = policy.root / relative
        lines = count_lines(path)
        if lines > max_lines:
            violations.append(
                Violation(
                    path=relative,
                    lines=lines,
                    max_lines=max_lines,
                    typescript_imports_ignored=path.suffix.lower() in TYPESCRIPT_SUFFIXES,
                )
            )
    return violations


def format_violations(violations: Sequence[Violation]) -> str:
    lines = ["Good Agent file-length policy failed:"]
    for violation in violations:
        note = "; static imports excluded" if violation.typescript_imports_ignored else ""
        lines.append(
            f"- {violation.path}: {violation.lines} LOC, limit {violation.max_lines}{note}"
        )
    lines.append("Reduce or split the listed files before continuing.")
    return "\n".join(lines)


def run_check(config_path: Path) -> tuple[Policy, list[Violation]]:
    policy = load_policy(config_path)
    return policy, check_policy(policy)


def hook_command() -> int:
    try:
        payload = json.load(sys.stdin)
        cwd_value = payload.get("cwd") if isinstance(payload, dict) else None
        start = Path(cwd_value) if isinstance(cwd_value, str) else Path.cwd()
        config_path = find_config(start)
        if config_path is None:
            return 0
        _, violations = run_check(config_path)
    except (ConfigurationError, OSError, json.JSONDecodeError) as error:
        print(f"Good Agent configuration error: {error}", file=sys.stderr)
        return 2
    if violations:
        print(format_violations(violations), file=sys.stderr)
        return 2
    return 0


def check_command(config: Optional[str]) -> int:
    config_path = Path(config).resolve() if config else find_config(Path.cwd())
    if config_path is None:
        print(f"Good Agent: no {CONFIG_NAME} found", file=sys.stderr)
        return 1
    try:
        policy, violations = run_check(config_path)
    except ConfigurationError as error:
        print(f"Good Agent configuration error in {config_path}: {error}", file=sys.stderr)
        return 1
    if violations:
        print(format_violations(violations), file=sys.stderr)
        return 1
    print(f"Good Agent: all configured files satisfy {policy.config_path.name}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("hook", help="Read a Codex hook payload from stdin")
    check = subparsers.add_parser("check", help="Check the current repository")
    check.add_argument("--config", help="Path to good-agent.yaml")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    arguments = build_parser().parse_args(argv)
    if arguments.command == "hook":
        return hook_command()
    return check_command(arguments.config)


if __name__ == "__main__":
    raise SystemExit(main())
