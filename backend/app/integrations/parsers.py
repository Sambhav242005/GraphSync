"""Native parser entry points shared by dependency checks and indexing."""

import ast
from functools import cache
from importlib.metadata import version
from platform import python_version
from typing import Literal

import tree_sitter_javascript
import tree_sitter_typescript
from tree_sitter import Language, Parser, Tree

from .health import Probe

Grammar = Literal["javascript", "typescript", "tsx"]


def parse_python(source: str | bytes, filename: str = "<unknown>") -> ast.Module:
    # Passing the original bytes lets CPython honor PEP 263 encoding declarations.
    return ast.parse(source, filename)


@cache
def language_for(grammar: Grammar) -> Language:
    factories = {
        "javascript": tree_sitter_javascript.language,
        "typescript": tree_sitter_typescript.language_typescript,
        "tsx": tree_sitter_typescript.language_tsx,
    }
    return Language(factories[grammar]())


def parse_tree_sitter(source: bytes, grammar: Grammar) -> Tree:
    return Parser(language_for(grammar)).parse(source)


def probe_parsers() -> tuple[Probe, ...]:
    python_tree = parse_python(b"def sample(): return 1\n")
    python_ok = isinstance(python_tree.body[0], ast.FunctionDef)
    results = [
        Probe("python-ast", "available" if python_ok else "unavailable",
              "Parsed a function definition.", python_version())
    ]
    samples: tuple[tuple[Grammar, bytes, str], ...] = (
        ("javascript", b"export function sample() { return 1; }", "tree-sitter-javascript"),
        ("typescript", b"export const sample: number = 1;", "tree-sitter-typescript"),
        ("tsx", b"export const sample = <span>1</span>;", "tree-sitter-typescript"),
    )
    for grammar, sample, package in samples:
        try:
            tree = parse_tree_sitter(sample, grammar)
            parsed = not tree.root_node.has_error and tree.root_node.child_count > 0
            results.append(
                Probe(f"tree-sitter-{grammar}", "available" if parsed else "unavailable",
                      "Parsed a fixture." if parsed else "The grammar reported parse errors.",
                      f"{version('tree-sitter')} / {version(package)}")
            )
        except (RuntimeError, ValueError):
            results.append(Probe(f"tree-sitter-{grammar}", "unavailable", "The grammar could not load."))
    return tuple(results)
