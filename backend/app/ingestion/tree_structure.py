"""Structural observations from the JavaScript and TypeScript grammars."""

from collections.abc import Iterator
from pathlib import PurePosixPath

from tree_sitter import Node

from ..contracts.domain import SourceSpan
from ..integrations.parsers import Grammar, parse_tree_sitter
from .models import RecordKind, StructuralRecord

_DEFINITIONS = {
    "function_declaration", "generator_function_declaration", "class_declaration", "abstract_class_declaration",
    "interface_declaration", "type_alias_declaration", "enum_declaration", "method_definition",
    "variable_declarator",
}
_HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}
_HTTP_EXPORTS = {method.upper() for method in _HTTP_METHODS}
_TEST_CALLS = {"test", "it", "describe", "test.only", "it.only", "test.skip", "it.skip"}


def _text(node: Node | None, limit: int = 512) -> str | None:
    if node is None or node.end_byte - node.start_byte > limit:
        return None
    return node.text.decode("utf-8")


def _literal(node: Node | None) -> str | None:
    value = _text(node) if node is not None and node.type == "string" else None
    return value[1:-1] if value else None


def _record(path: str, node: Node, kind: RecordKind, name: str, **fields) -> StructuralRecord:
    start, end = node.start_point, node.end_point
    return StructuralRecord(
        kind=kind, name=name, span=SourceSpan(path=path, start_line=start.row + 1,
                                            end_line=end.row + 1, symbol=name),
        start_column_utf8=start.column, end_column_utf8=end.column, **fields,
    )


_FUNCTIONS = {"function_declaration", "function_expression", "arrow_function", "method_definition",
              "generator_function_declaration", "generator_function"}


def _identifier(node):
    return _text(node, 120) if node is not None and node.type in {"identifier", "type_identifier"} else None


def _behavior(node):
    if node.type == "variable_declarator":
        node = node.child_by_field_name("value")
    if node is None or node.type not in _FUNCTIONS:
        return {}
    inputs = []
    params = node.child_by_field_name("parameters")
    for param in params.named_children if params else [node.child_by_field_name("parameter")]:
        if param is not None:
            name = _identifier(param.child_by_field_name("pattern") or param.child_by_field_name("left") or param)
            if name:
                inputs.append(name)
    body = node.child_by_field_name("body")
    outputs, failures = [], []
    if body and body.type != "statement_block":
        outputs.append(f"returns an expression at line {body.start_point.row + 1}")
    pending = [body] if body else []
    while pending:
        item = pending.pop()
        if item.type in _FUNCTIONS or item.type == "class_declaration":
            continue
        line = item.start_point.row + 1
        if item.type in {"return_statement", "throw_statement"}:
            child = item.named_children[0] if item.named_child_count else None
            name = _identifier(child)
            if child is not None and child.type == "binary_expression":
                left = _identifier(child.child_by_field_name("left"))
                right = _identifier(child.child_by_field_name("right"))
                op = _text(child.child_by_field_name("operator"), 3)
                if left and right and op in {"+", "-", "*", "/", "%", "**", "===", "!==", ">", "<"}:
                    name = f"{left} {op} {right}"
            if child is not None and child.type in {"new_expression", "call_expression"}:
                target = _identifier(child.child_by_field_name("constructor") or child.child_by_field_name("function"))
                name = target + "()" if target else None
            if item.type == "throw_statement":
                failures.append(f"throws {name or 'an error'} at line {line}")
            else:
                outputs.append(f"returns {name or ('a value' if child else 'undefined')} at line {line}")
        elif item.type == "catch_clause":
            failures.append(f"catches an error at line {line}")
        pending.extend(reversed(item.named_children))
    return dict(inputs=inputs[:24], outputs=outputs[:12], failures=failures[:12])


def tree_records(source: bytes, path: str, grammar: Grammar) -> Iterator[StructuralRecord]:
    source.decode("utf-8")
    tree = parse_tree_sitter(source, grammar)
    if tree.root_node.has_error:
        raise SyntaxError("Tree-sitter found an incomplete or invalid syntax tree")
    file = PurePosixPath(path)
    parts = file.parts[:-1]
    route_path = None
    if file.stem == "route" and "app" in parts:
        segments = parts[parts.index("app") + 1:]
        if all(not segment.startswith(("@", "(")) for segment in segments):
            route_path = "/" + "/".join(segments)
    pending: list[tuple[Node, str | None]] = [(tree.root_node, None)]
    while pending:
        node, scope = pending.pop()
        container = scope
        if node.type in _DEFINITIONS:
            name = _text(node.child_by_field_name("name"))
            if name:
                qualified_name = f"{container}.{name}" if container else name
                scope = qualified_name
                yield _record(path, node, "definition", qualified_name, container=container, **_behavior(node))
                parent = node.parent
                if route_path is not None and name in _HTTP_EXPORTS and parent and (
                    parent.type == "export_statement" or parent.type == "lexical_declaration" and
                    parent.parent is not None and parent.parent.type == "export_statement"
                ):
                    yield _record(path, node, "route", f"{name} {route_path}",
                                  container=container, target=qualified_name, resolution="heuristic")
        elif node.type in {"import_statement", "export_statement"}:
            target = _literal(node.child_by_field_name("source"))
            declaration = node.child_by_field_name("declaration")
            name = _text(declaration.child_by_field_name("name")) if declaration is not None else None
            labels = [
                _text(item.child_by_field_name("alias") or item.child_by_field_name("name"))
                for group in node.named_children if group.type == "export_clause"
                for item in group.named_children if item.type == "export_specifier"
            ]
            if declaration is not None and declaration.type in {"lexical_declaration", "variable_declaration"}:
                labels.extend(
                    _text(item.child_by_field_name("name"))
                    for item in declaration.named_children if item.type == "variable_declarator"
                )
            for label in filter(None, labels or [target or name or ("export" if node.type == "export_statement" else "import")]):
                yield _record(path, node, "import" if node.type == "import_statement" else "export",
                              label, container=container, target=target,
                              resolution="unresolved" if target else "observed")
        elif node.type in {"jsx_opening_element", "jsx_self_closing_element"}:
            target = _text(node.child_by_field_name("name"))
            if target and target[0].isupper():
                yield _record(path, node, "render", target, container=container, target=target, resolution="unresolved")
        elif node.type == "call_expression":
            function = node.child_by_field_name("function")
            target = _text(function) if function is not None and function.type in {"identifier", "member_expression"} else None
            yield _record(path, node, "call", target or "<dynamic>", container=container,
                          target=target, resolution="unresolved")
            arguments = node.child_by_field_name("arguments")
            first = _literal(arguments.named_child(0)) if arguments is not None and arguments.named_child_count else None
            if target in _TEST_CALLS and first:
                yield _record(path, node, "test", first, container=container, target=target, resolution="heuristic")
            method = target.rpartition(".")[2] if target and "." in target else ""
            if method in _HTTP_METHODS and first and first.startswith("/"):
                yield _record(path, node, "route", f"{method.upper()} {first}", container=container,
                              target=target, resolution="heuristic")
        pending.extend((child, scope) for child in reversed(node.named_children))
