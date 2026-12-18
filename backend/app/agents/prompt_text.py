"""Plain text for model input. Transport, response schemas and local receipts stay typed."""

import re


def _label(value):
    return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace("\r", "\\r")


def _lines(value, indent=""):
    if isinstance(value, dict):
        for key, item in value.items():
            if item is None or item == "" or item == () or item == [] or item == {}:
                continue
            yield from _field(indent, _label(key) + ":", item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _field(indent, "-", item)


def _field(indent, name, value):
    if isinstance(value, (dict, list, tuple)):
        yield indent + name
        yield from _lines(value, indent + "  ")
    elif isinstance(value, str) and ("\n" in value or "\r" in value or value.strip() != value):
        yield from _block(indent + name, value)
    else:
        yield f"{indent}{name} {value}"


def _block(header, content):
    # A source line cannot end its own block. Preserve original whitespace and line breaks.
    width = max((len(match[0]) for match in re.finditer(r"`{3,}", content)), default=2) + 1
    fence = "`" * width
    yield header
    yield fence
    yield content
    yield fence


def prompt_text(context):
    """Keep raw file bodies readable and avoid repeating controller-only receipt metadata."""
    fields = dict(context)
    files = fields.pop("files", {})
    spans = fields.pop("spans", {})
    skills = fields.pop("skills", {})
    messages = fields.pop("messages", ())
    # Reuse the existing authenticated thread's task and capabilities. Keep
    # operator decisions and knowledge deltas, even on a source-free repair.
    continuation = fields.pop("continuation", False)
    if continuation:
        fields.pop("task", None)
        fields.pop("added_paths", None)
    if "knowledge" in fields:
        knowledge = {key: value for key, value in fields["knowledge"].items()
                     if key not in {"revision", "base"}}
        # A full file is stronger than the inferred summary of its earlier revision.
        # Keep identity for removals. The complete citations stay in the controller receipt.
        if files and knowledge.get("changed"):
            knowledge["changed"] = [
                {"id": item["id"], "path": item["path"]}
                if item.get("kind") == "semantic" and item.get("path") in files else item
                for item in knowledge["changed"]
            ]
        if continuation and not (knowledge.get("changed") or knowledge.get("removed")):
            fields.pop("knowledge")
        else:
            fields["knowledge"] = knowledge
    # Put stable task inputs before volatile snapshot IDs, decisions and
    # diagnostics. Never pad the prefix or share a thread between tasks.
    worker = "routing_hint" in fields and "turns_left" in fields
    tail = {}
    if worker:
        tail = {k: fields.pop(k) for k in ("turns_left", "knowledge", "operator_decision", "feedback")
                if k in fields}
    lines = list(_lines(fields))
    for path, skill in skills.items():
        lines.extend(_block("Advisory skill " + _label(path), skill["text"]))
    for path, content in files.items():
        ranges = ", ".join(f"{a}-{b}" for a, b in spans.get(path, ()))
        location = f" (lines {ranges})" if ranges else ""
        lines.extend(_block("File " + _label(path) + location, content))
    lines.extend(_lines(tail))
    if messages:
        lines.extend(_field("", "messages:", messages))
    return "\n".join(lines)
