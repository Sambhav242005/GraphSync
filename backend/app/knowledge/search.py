"""Snapshot-bound structural search with optional Gemini embedding reranking."""

from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass
import math
import os
import re
import sqlite3
from typing import Annotated, Literal
import unicodedata
from uuid import UUID

from pydantic import Field, StringConstraints

from app.cognition.redaction import redact_excerpt
from app.contracts.domain import Contract, Snapshot

from .graph import GraphService
from .graph_types import GraphNode, IndexGraphRequest

MODEL = "gemini-embedding-2"
DIMENSIONS = 768
_HOSTED_CANDIDATES = 16
_TOKEN_LIMIT = 32
_STOP = frozenset("a an and are by can do does find for how i in is of on or show the to what where which with".split())
_CONCEPTS = (
    ("auth", "authenticate", "authentication", "authorization", "login", "signin", "sign", "session"),
    ("branch", "checkout", "ref", "revision", "snapshot", "worktree"),
    ("approve", "approved", "approval", "review", "verify", "verified", "verification"),
    ("call", "dependency", "dependencies", "invoke", "import", "uses"),
    ("persist", "store", "storage", "database", "sqlite"),
    ("find", "index", "query", "retrieve", "retrieval", "search"),
)

LocalMethod = Literal["fts5", "term_overlap"]
HostedState = Literal["not_requested", "disabled", "unconfigured", "unavailable", "used", "failed", "no_candidates"]


class GraphSearchRequest(IndexGraphRequest):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]
    limit: Annotated[int, Field(strict=True, ge=1, le=20)] = 8
    hosted: Annotated[bool, Field(strict=True)] = False


class SearchHit(Contract):
    node: GraphNode
    score: Annotated[float, Field(allow_inf_nan=False)]
    matched_terms: tuple[str, ...]


class HostedSearch(Contract):
    state: HostedState
    model: str | None = None
    request_count: int = 0


class GraphSearchView(Contract):
    scope: Snapshot
    hits: tuple[SearchHit, ...]
    mode: Literal["local", "hybrid"]
    local_method: LocalMethod
    hosted: HostedSearch
    truncated: bool


@dataclass(frozen=True)
class EmbeddingBatch:
    status: HostedSearch
    vectors: Sequence[Sequence[float]] = ()


def _tokens(value: str) -> tuple[str, ...]:
    # Split code identifiers and filesystem paths before matching human words.
    value = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])|(?<=[a-z0-9])(?=[A-Z])", " ", value)
    value = "".join(
        character for character in unicodedata.normalize("NFKD", value.casefold())
        if not unicodedata.combining(character)
    )
    return tuple(word for word in re.findall(r"[^\W_]+", value) if word not in _STOP and len(word) > 1)


def _query_terms(query: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    original = tuple(dict.fromkeys(_tokens(query)))[:_TOKEN_LIMIT]
    concepts = (word for group in _CONCEPTS if set(original).intersection(group) for word in group)
    return original, tuple(dict.fromkeys((*original, *concepts)))[:_TOKEN_LIMIT]


def _node_terms(node: GraphNode) -> tuple[str, str, str]:
    span = node.evidence.span if node.evidence is not None else None
    return (" ".join(_tokens(node.name)), " ".join(_tokens(node.path)),
            " ".join(_tokens(span.symbol or "")) if span else "")


def _fts_scores(aligned: tuple[tuple[str, str, str], ...], terms: tuple[str, ...]) -> dict[int, float]:
    with closing(sqlite3.connect(":memory:")) as index:
        index.execute("CREATE VIRTUAL TABLE symbols USING fts5(name, path, symbol)")
        index.executemany(
            "INSERT INTO symbols(rowid, name, path, symbol) VALUES (?, ?, ?, ?)",
            ((number, *fields) for number, fields in enumerate(aligned, 1)),
        )
        expression = " OR ".join(f'"{term}"' for term in terms)
        return {
            rowid - 1: -score for rowid, score in index.execute(
                "SELECT rowid, bm25(symbols, 6.0, 2.0, 3.0) FROM symbols WHERE symbols MATCH ?",
                (expression,),
            )
        }


def _local(nodes: tuple[GraphNode, ...], original: tuple[str, ...], terms: tuple[str, ...]) -> tuple[list[SearchHit], LocalMethod]:
    if not terms:
        return [], "fts5"
    aligned = tuple(_node_terms(node) for node in nodes)
    try:
        rows = _fts_scores(aligned, terms)
        method: LocalMethod = "fts5"
    except sqlite3.OperationalError:
        rows = {index: 0.0 for index in range(len(nodes))}
        method = "term_overlap"
    maximum = max(rows.values(), default=0) or 1.0
    hits = []
    for index, rank in rows.items():
        name, path, symbol = (set(field.split()) for field in aligned[index])
        matched = tuple(term for term in terms if term in name or term in path or term in symbol)
        if not matched:
            continue
        direct = len(set(original).intersection(matched))
        score = (rank / maximum) + direct + len(set(matched).intersection(name | symbol)) * 0.25
        hits.append(SearchHit(node=nodes[index], score=score, matched_terms=matched))
    return sorted(hits, key=lambda hit: (-hit.score, hit.node.path, hit.node.name, hit.node.id)), method


def _gemini(items: tuple[str, ...]) -> EmbeddingBatch:
    if os.getenv("GRAPHSYNC_ENABLE_GEMINI_EMBEDDINGS") != "1":
        return EmbeddingBatch(HostedSearch(state="disabled"))
    key = os.getenv("GRAPHSYNC_GEMINI_EMBEDDING_API_KEY", "").strip()
    if not key:
        return EmbeddingBatch(HostedSearch(state="unconfigured", model=MODEL))
    try:
        from google import genai
        from google.genai import errors, types
        import httpx2
    except ImportError:
        return EmbeddingBatch(HostedSearch(state="unavailable", model=MODEL))
    options = types.HttpOptions(
        base_url="https://generativelanguage.googleapis.com/", api_version="v1beta", timeout=8_000,
        retry_options=types.HttpRetryOptions(attempts=1),
        client_args={"follow_redirects": False, "trust_env": False},
    )
    try:
        client = genai.Client(api_key=key, enterprise=False, http_options=options)
    except (ImportError, OSError, RuntimeError, ValueError):
        return EmbeddingBatch(HostedSearch(state="unavailable", model=MODEL))
    try:
        with client:
            response = client.models.embed_content(
                model=MODEL, contents=[types.Content(parts=[types.Part(text=item)]) for item in items],
                config=types.EmbedContentConfig(output_dimensionality=DIMENSIONS),
            )
    except (errors.APIError, httpx2.RequestError, OSError, RuntimeError, ValueError):
        return EmbeddingBatch(HostedSearch(state="failed", model=MODEL, request_count=1))
    return EmbeddingBatch(
        HostedSearch(state="used", model=MODEL, request_count=1),
        tuple(embedding.values or () for embedding in response.embeddings or ()),
    )


def _embedding_input(node: GraphNode) -> str:
    name = " ".join(_tokens(redact_excerpt(node.name)[0]))[:160]
    path = " ".join(_tokens(redact_excerpt(node.path.rsplit("/", 1)[-1])[0]))[:100]
    return f"title: {name or 'none'} | text: {node.kind} {path}"


def _normalized(vector: Sequence[float]) -> tuple[float, ...]:
    if len(vector) != DIMENSIONS or any(type(value) not in {float, int} for value in vector):
        raise ValueError("Invalid embedding shape")
    if not all(math.isfinite(value) for value in vector):
        raise ValueError("Invalid embedding values")
    length = math.hypot(*vector)
    if not math.isfinite(length) or length == 0:
        raise ValueError("Invalid embedding magnitude")
    return tuple(value / length for value in vector)


def _rerank(candidates: list[SearchHit], vectors: Sequence[Sequence[float]]) -> list[SearchHit]:
    if len(vectors) != len(candidates) + 1:
        raise ValueError("Embedding response count disagrees with request")
    query, *documents = map(_normalized, vectors)
    maximum = max((hit.score for hit in candidates), default=0) or 1.0
    ranked = []
    for hit, document in zip(candidates, documents, strict=True):
        similarity = max(-1.0, min(1.0, math.fsum(a * b for a, b in zip(query, document, strict=True))))
        if hit.matched_terms or similarity >= 0.35:
            score = 0.75 * similarity + 0.25 * (hit.score / maximum)
            ranked.append(SearchHit(node=hit.node, score=score, matched_terms=hit.matched_terms))
    return sorted(ranked, key=lambda hit: (-hit.score, hit.node.path, hit.node.name, hit.node.id))


class GraphSearchService:
    def __init__(self, graph: GraphService, *, embed: Callable[[tuple[str, ...]], EmbeddingBatch] = _gemini) -> None:
        self._graph = graph
        self._embed = embed

    def search(self, project_id: UUID, request: GraphSearchRequest) -> GraphSearchView:
        graph = self._graph.get(project_id, request)
        query = redact_excerpt(request.query)[0]
        original, terms = _query_terms(query)
        local, method = _local(graph.nodes, original, terms)
        hosted = HostedSearch(state="not_requested")
        hits = local
        if request.hosted:
            hits, hosted = self._hosted(graph.nodes, local, original)
        return GraphSearchView(
            scope=graph.scope, hits=tuple(hits[:request.limit]),
            mode="hybrid" if hosted.state == "used" else "local",
            local_method=method, hosted=hosted, truncated=graph.truncated or len(hits) > request.limit,
        )

    def _hosted(self, nodes: tuple[GraphNode, ...], local: list[SearchHit],
                original: tuple[str, ...]) -> tuple[list[SearchHit], HostedSearch]:
        candidates = [hit for hit in local if hit.node.kind != "file"][:_HOSTED_CANDIDATES]
        if not candidates:
            candidates = [
                SearchHit(node=node, score=0, matched_terms=()) for node in nodes if node.kind != "file"
            ][:_HOSTED_CANDIDATES]
        if not original or not candidates:
            return local, HostedSearch(state="no_candidates")
        items = (
            "task: code retrieval | query: " + " ".join(original)[:256],
            *(_embedding_input(hit.node) for hit in candidates),
        )
        result = self._embed(items)
        if result.status.state != "used":
            return local, result.status
        try:
            ranked = _rerank(candidates, result.vectors)
        except (OverflowError, TypeError, ValueError):
            return local, HostedSearch(state="failed", model=MODEL, request_count=result.status.request_count)
        ids = {hit.node.id for hit in ranked}
        return [*ranked, *(hit for hit in local if hit.node.id not in ids)], result.status
