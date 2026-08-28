from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import good_agent  # noqa: E402


class ConfigurationTests(unittest.TestCase):
    def test_simple_yaml_supports_block_and_inline_paths(self) -> None:
        parsed = good_agent.parse_simple_yaml(
            """\
version: 1
limits:
  - paths:
      - "src/**/*.ts"
      - 'src/**/*.tsx'
    max_lines: 200
  - paths: [scripts, "tools/**/*.py"]
    max_lines: 300
"""
        )

        self.assertEqual(parsed["version"], 1)
        self.assertEqual(parsed["limits"][0]["paths"], ["src/**/*.ts", "src/**/*.tsx"])
        self.assertEqual(parsed["limits"][1]["paths"], ["scripts", "tools/**/*.py"])

    def test_policy_rejects_paths_outside_repository(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / good_agent.CONFIG_NAME
            config.write_text(
                "version: 1\nlimits:\n  - paths: [../src]\n    max_lines: 2\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(good_agent.ConfigurationError, "cannot leave"):
                good_agent.load_policy(config)

    def test_policy_rejects_unknown_keys(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / good_agent.CONFIG_NAME
            config.write_text(
                "version: 1\nlimits:\n  - paths: [src]\n    max_line: 2\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(good_agent.ConfigurationError, "unknown key"):
                good_agent.load_policy(config)

    def test_policy_splits_included_and_negated_paths(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / good_agent.CONFIG_NAME
            config.write_text(
                'version: 1\nlimits:\n  - paths: ["src/**/*.ts", "!**/*.test.ts"]\n'
                "    max_lines: 500\n",
                encoding="utf-8",
            )
            rule = good_agent.load_policy(config).rules[0]

        self.assertEqual(rule.paths, ("src/**/*.ts",))
        self.assertEqual(rule.excluded_paths, ("**/*.test.ts",))

    def test_policy_requires_an_inclusion_path(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / good_agent.CONFIG_NAME
            config.write_text(
                'version: 1\nlimits:\n  - paths: ["!**/*.test.ts"]\n    max_lines: 500\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(good_agent.ConfigurationError, "non-negated"):
                good_agent.load_policy(config)


class LineCountingTests(unittest.TestCase):
    def _count(self, suffix: str, contents: str) -> int:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / f"example{suffix}"
            path.write_text(contents, encoding="utf-8")
            return good_agent.count_lines(path)

    def test_nonblank_physical_lines_are_counted(self) -> None:
        self.assertEqual(self._count(".py", "one\n\n# comment\ntwo\n"), 3)

    def test_typescript_static_imports_are_ignored(self) -> None:
        contents = """\
import defaultValue from "./default";
import {
  first,
  second,
} from "./values";
import type { Thing } from "./types"
import "./side-effect";

export function run() {
  return first + second;
}
"""
        self.assertEqual(self._count(".ts", contents), 3)

    def test_dynamic_imports_and_import_meta_are_counted(self) -> None:
        contents = """\
const module = await import("./dynamic");
const url = import.meta.url;
"""
        self.assertEqual(self._count(".ts", contents), 2)

    def test_typescript_import_text_inside_comments_is_counted(self) -> None:
        self.assertEqual(self._count(".tsx", "// import x from 'x'\nconst x = 1\n"), 2)

    def test_unfinished_import_does_not_hide_the_rest_of_the_file(self) -> None:
        contents = "import {\nconst first = 1;\nconst second = 2;\n"
        self.assertEqual(self._count(".ts", contents), 3)


class MatchingTests(unittest.TestCase):
    def test_double_star_matches_direct_and_nested_files(self) -> None:
        root = Path("/repo")
        self.assertTrue(good_agent._matches_pattern("src/a.ts", "src/**/*.ts", root))
        self.assertTrue(good_agent._matches_pattern("src/nested/a.ts", "src/**/*.ts", root))
        self.assertFalse(good_agent._matches_pattern("test/a.ts", "src/**/*.ts", root))

    def test_basename_glob_matches_at_any_depth(self) -> None:
        self.assertTrue(good_agent._matches_pattern("src/nested/a.ts", "*.ts", Path("/repo")))

    def test_dot_directory_matches_the_entire_repository(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            self.assertTrue(good_agent._matches_pattern("src/a.ts", ".", Path(directory)))

    def test_invalid_character_class_is_a_configuration_error(self) -> None:
        with self.assertRaises(good_agent.ConfigurationError):
            good_agent._glob_regex("src/[z-a].ts")


class EnforcementTests(unittest.TestCase):
    def test_negated_glob_excludes_colocated_test_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "src").mkdir()
            (root / "src" / "large.ts").write_text("one\ntwo\n", encoding="utf-8")
            (root / "src" / "large.test.ts").write_text("one\ntwo\n", encoding="utf-8")
            config = root / good_agent.CONFIG_NAME
            config.write_text(
                """\
version: 1
limits:
  - paths:
      - "src/**/*.ts"
      - "!**/*.test.ts"
    max_lines: 1
""",
                encoding="utf-8",
            )
            violations = good_agent.check_policy(good_agent.load_policy(config))

        self.assertEqual([violation.path for violation in violations], ["src/large.ts"])

    def test_strictest_matching_limit_wins(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "src").mkdir()
            (root / "src" / "large.ts").write_text(
                "import x from './x';\nconst a = 1;\nconst b = 2;\n",
                encoding="utf-8",
            )
            config = root / good_agent.CONFIG_NAME
            config.write_text(
                """\
version: 1
limits:
  - paths: [src]
    max_lines: 5
  - paths: ["src/**/*.ts"]
    max_lines: 1
""",
                encoding="utf-8",
            )
            violations = good_agent.check_policy(good_agent.load_policy(config))

        self.assertEqual(len(violations), 1)
        self.assertEqual(violations[0].path, "src/large.ts")
        self.assertEqual(violations[0].lines, 2)
        self.assertEqual(violations[0].max_lines, 1)

    def test_hook_returns_two_and_explains_violation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".git").mkdir()
            (root / "large.py").write_text("one\ntwo\n", encoding="utf-8")
            (root / good_agent.CONFIG_NAME).write_text(
                "version: 1\nlimits:\n  - paths: [large.py]\n    max_lines: 1\n",
                encoding="utf-8",
            )
            stderr = StringIO()
            payload = StringIO(json.dumps({"cwd": str(root)}))
            with patch("sys.stdin", payload), redirect_stderr(stderr):
                result = good_agent.hook_command()

        self.assertEqual(result, 2)
        self.assertIn("large.py: 2 LOC, limit 1", stderr.getvalue())

    def test_hook_is_noop_without_configuration(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".git").mkdir()
            payload = StringIO(json.dumps({"cwd": str(root)}))
            with patch("sys.stdin", payload):
                self.assertEqual(good_agent.hook_command(), 0)

    def test_command_line_check(self) -> None:
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "good_agent.py"), "check"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("all configured files satisfy", result.stdout)


if __name__ == "__main__":
    unittest.main()
