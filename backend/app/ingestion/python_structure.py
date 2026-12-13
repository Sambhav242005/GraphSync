"""Structural observations from Python's AST."""

import ast
from collections.abc import Iterator

from ..contracts.domain import SourceSpan
from ..integrations.parsers import parse_python
from .models import RecordKind, StructuralRecord

_HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "trace", "route"}
_DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def _dotted(node: ast.AST) -> str | None:
    parts = []
    while isinstance(node, ast.Attribute) and len(parts) < 20:
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        return ".".join([node.id, *reversed(parts)])
    return None


def _record(path: str, node, kind: RecordKind, name: str, **fields) -> StructuralRecord:
    return StructuralRecord(
        kind=kind, name=name, span=SourceSpan(path=path, start_line=node.lineno,
                                            end_line=node.end_lineno, symbol=name),
        start_column_utf8=node.col_offset, end_column_utf8=node.end_col_offset, **fields,
    )


def _behavior(node):
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return {}
    args = node.args
    inputs = [a.arg for a in (*args.posonlyargs, *args.args, args.vararg, *args.kwonlyargs, args.kwarg)
              if a and a.arg not in {"self", "cls"}]
    outputs, failures = [], []
    pending = list(reversed(node.body))
    while pending:
        item = pending.pop()
        if isinstance(item, (*_DEFINITIONS, ast.Lambda)):
            continue
        if isinstance(item, (ast.Return, ast.Yield, ast.YieldFrom)):
            value = item.value
            kind = "returns" if isinstance(item, ast.Return) else "yields"
            result = _dotted(value.func) if isinstance(value, ast.Call) else _dotted(value)
            if result and isinstance(value, ast.Call):
                result += "()"
            if isinstance(value, ast.BinOp) and isinstance(value.left, ast.Name) and isinstance(value.right, ast.Name):
                operator = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/", ast.FloorDiv: "//",
                            ast.Mod: "%", ast.Pow: "**"}.get(type(value.op))
                if operator:
                    result = f"{value.left.id} {operator} {value.right.id}"
            outputs.append(f"{kind} {result or ('a value' if value else 'None')} at line {item.lineno}")
        elif isinstance(item, ast.Raise):
            name = _dotted(item.exc.func if isinstance(item.exc, ast.Call) else item.exc)
            failures.append(f"raises {name or 'an exception'} at line {item.lineno}")
        elif isinstance(item, ast.ExceptHandler):
            failures.append(f"handles {_dotted(item.type) or 'an exception'} at line {item.lineno}")
        elif isinstance(item, ast.Assert):
            failures.append(f"checks an assertion at line {item.lineno}")
        pending.extend(reversed(list(ast.iter_child_nodes(item))))
    return dict(inputs=inputs[:24], outputs=outputs[:12], failures=failures[:12])


def python_records(source: bytes, path: str) -> Iterator[StructuralRecord]:
    tree = parse_python(source, path)
    pending: list[tuple[ast.AST, str | None]] = [(tree, None)]
    while pending:
        node, scope = pending.pop()
        container = scope
        if isinstance(node, _DEFINITIONS):
            name = f"{container}.{node.name}" if container else node.name
            scope = name
            yield _record(path, node, "definition", name, container=container, **_behavior(node))
            if node.name.startswith("test_") or isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
                yield _record(path, node, "test", name, container=container, resolution="heuristic")
            for decorator in node.decorator_list:
                if not isinstance(decorator, ast.Call) or not isinstance(decorator.func, ast.Attribute):
                    continue
                method = decorator.func.attr.casefold()
                route = decorator.args[0] if decorator.args else next(
                    (argument.value for argument in decorator.keywords if argument.arg in {"path", "rule"}), None,
                )
                if method in _HTTP_METHODS and isinstance(route, ast.Constant) and (
                    isinstance(route.value, str) and route.value.startswith("/")
                ):
                    yield _record(path, decorator, "route", f"{method.upper()} {route.value}",
                                  container=container, target=name, resolution="heuristic")
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            module = "." * node.level + (node.module or "") if isinstance(node, ast.ImportFrom) else ""
            for alias in node.names:
                delimiter = "." if module and not module.endswith(".") else ""
                target = f"{module}{delimiter}{alias.name}"
                yield _record(path, alias, "import", alias.asname or alias.name, container=container,
                              target=target, resolution="unresolved")
        elif isinstance(node, ast.Call):
            target = _dotted(node.func)
            yield _record(path, node, "call", target or "<dynamic>", container=container,
                          target=target, resolution="unresolved")
        elif not scope and isinstance(node, ast.Assign) and isinstance(node.value, (ast.List, ast.Tuple)) and any(
            isinstance(target, ast.Name) and target.id == "__all__" for target in node.targets
        ):
            for item in node.value.elts:
                if isinstance(item, ast.Constant) and isinstance(item.value, str):
                    yield _record(path, item, "export", item.value, target=item.value)
        pending.extend((child, scope) for child in reversed(list(ast.iter_child_nodes(node))))
