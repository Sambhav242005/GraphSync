"""Offline integration checks with actual parser fixtures."""

import ast
import subprocess
from unittest import TestCase
from unittest.mock import patch

from app.integrations.parsers import parse_python, parse_tree_sitter, probe_parsers
from app.integrations.rtk import probe_rtk


class ParserTests(TestCase):
    def test_python_bytes_honor_source_encoding(self) -> None:
        source = "# coding: latin-1\ndef café(): return 1\n".encode("latin-1")
        tree = parse_python(source, "sample.py")
        self.assertIsInstance(tree.body[0], ast.FunctionDef)
        self.assertEqual(tree.body[0].name, "café")
        self.assertEqual(tree.body[0].lineno, 2)

    def test_parser_probes_parse_real_fixtures(self) -> None:
        probes = probe_parsers()
        self.assertEqual(
            [result.dependency for result in probes],
            ["python-ast", "tree-sitter-javascript", "tree-sitter-typescript", "tree-sitter-tsx"],
        )
        self.assertTrue(all(result.state == "available" for result in probes), probes)

    def test_typescript_error_is_reported_by_the_tree(self) -> None:
        tree = parse_tree_sitter(b"const value: = 4", "typescript")
        self.assertTrue(tree.root_node.has_error)


class RtkTests(TestCase):
    @patch("app.integrations.rtk.sys.platform", "win32")
    @patch("app.integrations.rtk.which", return_value=None)
    @patch("app.integrations.rtk.subprocess.run")
    def test_missing_executable_is_unavailable(self, run, _which) -> None:
        self.assertEqual(probe_rtk().state, "unavailable")
        run.assert_not_called()

    @patch("app.integrations.rtk.sys.platform", "win32")
    @patch("app.integrations.rtk.hashlib.file_digest")
    @patch("app.integrations.rtk.which", return_value=__file__)
    @patch("app.integrations.rtk.subprocess.run")
    def test_unknown_executable_does_not_run(self, run, _which, digest) -> None:
        digest.return_value.hexdigest.return_value = "0" * 64
        result = probe_rtk()
        self.assertEqual(result.state, "unavailable")
        self.assertIn("checksum", result.detail)
        run.assert_not_called()

    @patch("app.integrations.rtk.sys.platform", "win32")
    @patch("app.integrations.rtk.hashlib.file_digest")
    @patch("app.integrations.rtk.which", return_value=__file__)
    @patch("app.integrations.rtk.subprocess.run")
    def test_pinned_executable_gets_only_version_arg(self, run, _which, digest) -> None:
        from app.integrations.rtk import WINDOWS_EXECUTABLE_SHA256

        digest.return_value.hexdigest.return_value = WINDOWS_EXECUTABLE_SHA256
        run.return_value = subprocess.CompletedProcess([], 0, "rtk 1.2.0\n", "")
        result = probe_rtk()
        self.assertEqual(result.state, "available")
        self.assertEqual(run.call_args.args[0][1:], ["--version"])
