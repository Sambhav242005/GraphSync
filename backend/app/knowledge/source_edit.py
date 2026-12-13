"""Read and preview replacements against exact committed graph evidence."""

from collections.abc import Sequence
from dataclasses import dataclass
from difflib import unified_diff
from hashlib import sha256
from io import BytesIO
import json
from pathlib import PurePosixPath
import re
from tokenize import detect_encoding
from typing import Annotated
from uuid import UUID

from pydantic import Field, ValidationError

from app.capabilities.read_source import ReadSourceArgs, SourceError, read_source
from app.cognition.redaction import redact_excerpt
from app.contracts.domain import ContentHash, Contract, Evidence, FactStatus, GraphLayer, Nonnegative, Positive, Snapshot
from app.db import Database, UnitOfWork
from app.ingestion.indexer import _LANGUAGES
from app.ingestion.models import Language
from app.integrations.parsers import parse_python, parse_tree_sitter
from app.projects.service import ProjectError

from .graph import EDGE_PREDICATE, NODE_PREDICATE, GraphService
from .graph_types import IndexGraphRequest, SourceColumns

MAX_SOURCE_BYTES = 65_536
MAX_EXCERPT_BYTES = 16_384
MAX_REPLACEMENT_BYTES = 8_192
MAX_PATCH_BYTES = 32_768


class SourceByteRange(Contract):
    start_byte: Nonnegative
    end_byte: Nonnegative
    start_line: Positive
    end_line: Positive


class GraphSourceView(Contract):
    scope: Snapshot
    evidence: Evidence
    path: str
    range: SourceByteRange
    text: str
    editable: bool


class CitationRequest(IndexGraphRequest):
    evidence_id: UUID
    as_of: UUID | None = None


class GraphEditPreviewRequest(IndexGraphRequest):
    evidence_id: UUID
    expected_content_hash: ContentHash
    replacement: Annotated[str, Field(max_length=MAX_REPLACEMENT_BYTES)]


class SourceSyntax(Contract):
    valid: bool
    language: Language
    message: str | None


class GraphEditPreview(Contract):
    scope: Snapshot
    evidence_id: UUID
    path: str
    range: SourceByteRange
    patch: str
    syntax: SourceSyntax
    preview_hash: ContentHash


@dataclass(frozen=True)
class PreparedEdit:
    preview: GraphEditPreview
    original: bytes
    updated: bytes


@dataclass(frozen=True)
class _Prepared:
    view: GraphSourceView
    raw: bytes
    language: Language


def _current_columns(repos: UnitOfWork, scope: Snapshot, evidence_id: UUID) -> SourceColumns | None:
    matches = [
        record.value for record in repos.graph.citing(scope.id, evidence_id)
        if record.layer == GraphLayer.STRUCTURAL
        and record.predicate in {NODE_PREDICATE, EDGE_PREDICATE}
        and record.status == FactStatus.OBSERVED
        and record.revision == scope.graph_revision
        and evidence_id in record.evidence_ids
    ]
    if not matches:
        raise ProjectError("source_evidence_not_found", "Source evidence was not found in the selected graph", status=404)
    try:
        if any(not isinstance(value, dict) or "columns" not in value for value in matches):
            raise ValueError
        columns = [SourceColumns.model_validate(value["columns"]) if value["columns"] is not None else None
                   for value in matches]
    except ValueError:
        raise ProjectError("source_range_invalid", "The stored source range is invalid") from None
    if any(value != columns[0] for value in columns):
        raise ProjectError("source_range_invalid", "The stored source range is ambiguous")
    return columns[0]


def _byte_range(raw: bytes, evidence: Evidence, columns: SourceColumns | None, language: Language) -> SourceByteRange:
    span = evidence.span
    assert span is not None
    starts, ends = [0], []
    newline = rb"\r\n?|\n" if language == "python" else rb"\r?\n"
    for marker in re.finditer(newline, raw):
        ends.append(marker.start())
        starts.append(marker.end())
    ends.append(len(raw))
    if span.end_line > len(starts):
        raise ProjectError("source_range_invalid", "The evidence points outside its committed source")
    start_row, end_row = span.start_line - 1, span.end_line - 1
    start, end = starts[start_row], ends[end_row]
    if columns is not None:
        bom = 3 if language == "python" and raw.startswith(b"\xef\xbb\xbf") else 0
        start += (bom if start_row == 0 else 0) + columns.start_utf8
        end = starts[end_row] + (bom if end_row == 0 else 0) + columns.end_utf8
        if start > ends[start_row] or end > ends[end_row] or start > end:
            raise ProjectError("source_range_invalid", "The stored source columns exceed their committed lines")
    if end - start > MAX_EXCERPT_BYTES:
        raise ProjectError("source_range_too_large", "The source range exceeds the excerpt limit", status=413)
    return SourceByteRange(start_byte=start, end_byte=end, start_line=span.start_line, end_line=span.end_line)


def _safe_text(repo_root: str, scope: Snapshot, path: str) -> str:
    try:
        checked = ReadSourceArgs(path=path)
    except ValidationError:
        raise ProjectError("source_access_denied", "The source path is protected", status=403) from None
    try:
        return read_source(repo_root, scope.commit_sha, checked.path, MAX_SOURCE_BYTES).text
    except SourceError as error:
        status = {"source_not_found": 404, "source_type_denied": 403, "source_limit_exceeded": 413}.get(error.code, 409)
        raise ProjectError(error.code, "The committed source could not be read safely", status=status) from None
    except (OSError, ValueError):
        raise ProjectError("source_unavailable", "The committed source could not be read") from None


def _syntax(raw: bytes, path: str, language: Language) -> SourceSyntax:
    try:
        raw.decode("utf-8")
        if language == "python":
            encoding, _ = detect_encoding(BytesIO(raw).readline)
            if encoding not in {"utf-8", "utf-8-sig"}:
                return SourceSyntax(valid=False, language=language, message="The preview must preserve UTF-8 source encoding.")
            parse_python(raw, path)
        elif parse_tree_sitter(raw, language).root_node.has_error:
            return SourceSyntax(valid=False, language=language, message="The grammar reported invalid syntax in the resulting file.")
    except SyntaxError as error:
        message = "The grammar reported invalid syntax in the resulting file."
        if isinstance(error.lineno, int) and error.lineno > 0:
            message = f"The grammar reported invalid syntax on line {error.lineno}."
        return SourceSyntax(valid=False, language=language, message=message)
    except (UnicodeError, ValueError, RecursionError, RuntimeError):
        return SourceSyntax(valid=False, language=language, message="The resulting file could not be parsed.")
    return SourceSyntax(valid=True, language=language, message=None)


def _diff_lines(text: str) -> Sequence[str]:
    lines = text.split("\n")
    final = [lines[-1]] if lines[-1] else []
    return [line + "\n" for line in lines[:-1]] + final


def _patch(before: str, after: str, path: str) -> str:
    lines = unified_diff(_diff_lines(before), _diff_lines(after), fromfile=f"a/{path}", tofile=f"b/{path}")
    return "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in lines)


class GraphSourceService:
    def __init__(self, database: Database, graph: GraphService) -> None:
        self._database = database
        self._graph = graph

    def _prepare(self, project_id: UUID, requested: IndexGraphRequest, evidence_id: UUID,
                 *, as_of: UUID | None = None) -> _Prepared:
        with self._database.read(project_id) as repos:
            project, scope = self._graph._scope(repos, requested)
            if as_of:
                published = repos.snapshots.get(as_of)
                if (not published or published.ref != scope.ref or not published.graph_revision
                        or published.state not in ("ready", "partial") or published.overlay_hash):
                    raise ProjectError("unknown_revision", "Select a published revision on this branch.")
                scope = published
            evidence = repos.evidence.get(evidence_id)
            if evidence is None or evidence.snapshot_id != scope.id or evidence.kind != "source" or evidence.span is None:
                raise ProjectError("source_evidence_not_found", "Source evidence was not found in the selected graph", status=404)
            columns = _current_columns(repos, scope, evidence_id)

        path = evidence.span.path
        text = _safe_text(project.repo_root, scope, path)
        raw = text.encode("utf-8")
        if sha256(raw).hexdigest() != evidence.content_hash:
            raise ProjectError("source_hash_changed", "The committed source does not match the indexed evidence")
        language = _LANGUAGES.get(PurePosixPath(path).suffix.casefold())
        if language is None:
            raise ProjectError("source_language_unsupported", "This source language is unavailable for edit preview")
        if language == "python":
            try:
                encoding, _ = detect_encoding(BytesIO(raw).readline)
            except SyntaxError:
                encoding = ""
            if encoding not in {"utf-8", "utf-8-sig"}:
                raise ProjectError("source_encoding_unsupported", "Exact source ranges require UTF-8 input")

        selected = _byte_range(raw, evidence, columns, language)
        try:
            start = len(raw[:selected.start_byte].decode("utf-8"))
            end = start + len(raw[selected.start_byte:selected.end_byte].decode("utf-8"))
        except UnicodeError:
            raise ProjectError("source_range_invalid", "The source range cuts through UTF-8 characters") from None
        masked, redactions = redact_excerpt(text)
        return _Prepared(
            GraphSourceView(scope=scope, evidence=evidence, path=path, range=selected, text=masked[start:end],
                            editable=columns is not None and end > start and not redactions),
            raw, language,
        )

    def assert_current(self, project_id: UUID, requested: IndexGraphRequest, previous: Snapshot) -> None:
        with self._database.read(project_id) as repos:
            _, current = self._graph._scope(repos, requested)
            if current != previous:
                raise ProjectError("snapshot_changed", "The selected graph changed. Refresh the source evidence.")

    def get(self, project_id: UUID, requested: IndexGraphRequest, evidence_id: UUID) -> GraphSourceView:
        source = self._prepare(project_id, requested, evidence_id).view
        self.assert_current(project_id, requested, source.scope)
        return source

    def citation(self, project_id: UUID, requested: IndexGraphRequest, evidence_id: UUID,
                 as_of: UUID | None) -> GraphSourceView:
        source = self._prepare(project_id, requested, evidence_id, as_of=as_of).view
        with self._database.read(project_id) as repos:
            self._graph._scope(repos, requested)
            if repos.snapshots.get(source.scope.id) != source.scope:
                raise ProjectError("snapshot_changed", "The cited revision changed.")
        return source.model_copy(update={"editable": False})

    def preview(self, project_id: UUID, requested: GraphEditPreviewRequest) -> GraphEditPreview:
        return self.prepare_edit(project_id, requested).preview

    def prepare_edit(self, project_id: UUID, requested: GraphEditPreviewRequest) -> PreparedEdit:
        prepared = self._prepare(project_id, requested, requested.evidence_id)
        source = prepared.view
        if requested.expected_content_hash != source.evidence.content_hash:
            raise ProjectError("source_hash_changed", "The source evidence changed. Reload it before previewing.")
        if not source.editable:
            raise ProjectError("source_edit_denied", "A redacted source or inexact range cannot be edited", status=403)
        try:
            replacement = requested.replacement.encode("utf-8")
        except UnicodeEncodeError:
            raise ProjectError("source_encoding_unsupported", "The replacement must be UTF-8", status=422) from None
        if len(replacement) > MAX_REPLACEMENT_BYTES:
            raise ProjectError("source_replacement_too_large", "The replacement exceeds the byte limit", status=413)
        if b"\x00" in replacement:
            raise ProjectError("source_encoding_unsupported", "The replacement must be text", status=422)
        raw = prepared.raw
        updated = raw[:source.range.start_byte] + replacement + raw[source.range.end_byte:]
        if len(updated) > MAX_SOURCE_BYTES:
            raise ProjectError("source_limit_exceeded", "The resulting source exceeds the byte limit", status=413)
        text = updated.decode("utf-8")
        if redact_excerpt(text)[1]:
            raise ProjectError("source_edit_denied", "The resulting source contains sensitive text", status=403)
        patch = _patch(raw.decode("utf-8"), text, source.path)
        if len(patch.encode("utf-8")) > MAX_PATCH_BYTES:
            raise ProjectError("source_patch_too_large", "The diff exceeds the preview limit", status=413)
        syntax = _syntax(updated, source.path, prepared.language)
        preview_identity = {
            "scope": source.scope.model_dump(mode="json"),
            "evidence_id": str(requested.evidence_id),
            "path": source.path,
            "range": source.range.model_dump(mode="json"),
            "patch": patch,
            "syntax": syntax.model_dump(mode="json"),
            "original_hash": source.evidence.content_hash,
            "updated_hash": sha256(updated).hexdigest(),
        }
        canonical = json.dumps(preview_identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        self.assert_current(project_id, requested, source.scope)
        preview = GraphEditPreview(scope=source.scope, evidence_id=requested.evidence_id, path=source.path,
                                   range=source.range, patch=patch, syntax=syntax, preview_hash=sha256(canonical).hexdigest())
        return PreparedEdit(preview=preview, original=raw, updated=updated)
