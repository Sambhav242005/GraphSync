"""Build a task-sized view of the pinned structural graph. No model sees the repository index."""

from collections import Counter, OrderedDict
from hashlib import sha256
import re
from threading import Lock

from app.ingestion.indexer import IndexLimits, StructuralIndexer
from app.ingestion.incremental import local_import_candidates
from app.knowledge.graph import GraphService
from app.knowledge.graph_projection import project_index
from app.projects.service import ProjectError, ProjectService

from .local import Blocked
from .routing import choose_symbol

LIMITS = IndexLimits(max_files=8000, max_file_bytes=65536, max_total_bytes=48_000_000,
                     max_records_per_file=512)
SOURCE_BYTES = 16_384
CACHE = OrderedDict()
LOCK = Lock()


def branch_index(db, project_id, scope, files):
    # The published graph is limited for display. Reuse its exact observations and
    # project a second, task-specific view including files beyond that cutoff.
    try:
        GraphService(db, ProjectService(db)).index(project_id, scope)
    except ProjectError as error:
        if error.code != "graph_index_unavailable":
            raise Blocked("The graph changed before source selection.") from None
        return None, {}
    with db.read(project_id) as repos:
        snapshot = repos.snapshots.get(scope.snapshot_id)
        project = repos.projects.get()
        if (not snapshot or snapshot.project_id != project_id or snapshot.ref != scope.ref
                or snapshot.commit_sha != scope.commit_sha or snapshot.overlay_hash):
            raise Blocked("Graph revision does not match the worker input.")
        key = project_id, scope.ref
        with LOCK:
            previous = CACHE.get(key)
        if previous is None:
            previous = repos.graph.cached_index(scope.ref)
    paths = frozenset(files)
    if previous and previous.snapshot_id == snapshot.id and previous.omitted_paths == 0 and (
            {f.path for f in previous.files} == paths and previous.snapshot == snapshot):
        count = sum(bool(f.language) for f in previous.files)
        return previous, dict(indexed=count, reused=count)
    try:
        index = StructuralIndexer(project, limits=LIMITS).index(
            snapshot, previous=previous, eligible_paths=paths, max_records=150_000)
    except (OSError, ValueError):
        return None, {}
    prior = {f.path: f for f in previous.files} if previous else {}
    reused = sum(prior.get(f.path) is f for f in index.files if f.language)
    with LOCK:
        CACHE[key] = index
        CACHE.move_to_end(key)
        while len(CACHE) > 2:
            CACHE.popitem(last=False)
    return index, dict(indexed=sum(bool(f.language) for f in index.files), reused=reused)


def terms(text):
    words = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    return set(re.findall("[a-z0-9]{3,}", words.lower())) - {
        "the", "and", "for", "with", "that", "this", "from", "fix", "test", "tests", "add", "use", "new",
        "get", "set", "default", "update", "return", "should", "when", "all", "can", "only", "existing",
    }


def _test(path):
    return bool(re.search(r"(^|/)(__tests__|tests?|test_[^/]*)(/|\.|$)|[._](test|spec)\.", path.lower()))


def _imports(file):
    return set().union(*(local_import_candidates(file, r.target or r.name)
                         for r in file.records if r.kind == "import"))


def select(index, files, purpose, planned):
    """Return line ranges in priority order plus a controller-only ranking receipt."""
    if not index:
        return {}, {}
    words = terms(purpose)
    identifiers = Counter(re.findall(r"\w+", purpose.lower()))
    by_path = {f.path: f for f in index.files if f.records and f.path in files
               and f.content_hash == sha256(files[f.path].encode()).hexdigest()}
    matches = []
    for path, file in by_path.items():
        if _test(path):
            continue
        affinity = len(terms(path) & words) + 10 * (path in planned)
        for r in file.records:
            if r.kind != "definition":
                continue
            name = r.name.split(".")[-1]
            exact = len(name) >= 3 and name.lower() in identifiers and bool(terms(name))
            overlap = len(words & terms(name))
            if exact or overlap:
                score = (100 * exact + 4 * overlap + affinity + min(8, 3 * identifiers[name.lower()]))
                matches.append((score, path, r))
    matches.sort(key=lambda m: (-m[0], m[1], m[2].span.start_line))
    if not matches:
        return {}, {}
    choices = [m for m in matches[:12] if m[0] >= matches[0][0] // 2]
    labels = [f"{r.name} in {p}" for _, p, r in choices]
    picked, trace = choose_symbol(purpose, labels)
    trace.update(candidates=len(labels), selected=labels[picked])
    _, path, seed = choices[picked]
    anchor = seed.name.split(".")[-1]
    spans = {}

    def include(p, span):
        pair = [span.start_line, span.end_line]
        if p in spans or len(spans) < 6:
            ranges = spans.setdefault(p, [])
            if pair not in ranges and len(ranges) < 3:
                ranges.append(pair)

    include(path, seed.span)
    # Prioritize observed test calls with a matching import. A spelling
    # match alone cannot disambiguate two modules implementing the same API.
    tests = []
    for p, file in by_path.items():
        if not _test(p) and not any(r.kind == "test" for r in file.records):
            continue
        calls = [r.span.start_line for r in file.records if r.kind == "call"
                 and (r.target or r.name).split(".")[-1] == anchor]
        if not calls:
            continue
        imports = _imports(file)
        related = path in imports or p == path
        if not related and any(other != path and other in imports and rec.name.split(".")[-1] == anchor
                               for _, other, rec in matches):
            continue
        for r in file.records:
            if r.kind == "test" or (_test(p) and r.kind == "definition" and "test" in r.name.lower()):
                if any(r.span.start_line <= line <= r.span.end_line for line in calls):
                    tests.append((not related, r.span.end_line - r.span.start_line, p, r.span))
    ranked_tests = sorted(tests, key=lambda t: t[:3])
    for weak, _, p, span in ranked_tests[:4]:
        if not weak or ranked_tests[0][0]:
            include(p, span)
    test_paths = [p for p in spans if p != path]

    # Project only the relevant part of the same knowledge graph used by
    # Living architecture, so a large unrelated directory cannot evict the seed.
    imports = _imports(by_path[path]) & by_path.keys()
    subset = list(dict.fromkeys([*spans, *sorted(imports)[:12]]))
    graph = project_index(index.model_copy(update={"files": tuple(by_path[p] for p in subset)}))
    nodes = {n.id: n for n in graph.nodes}
    roots = {n.id for n in graph.nodes if n.path == path and n.name == seed.name
             and n.evidence.span.start_line == seed.span.start_line}
    for edge in graph.edges:
        if edge.source_id not in roots or edge.kind not in ("call", "render"):
            continue
        if edge.target_id in nodes:
            node = nodes[edge.target_id]
            include(node.path, node.evidence.span)
        else:
            targets = [n for n in graph.nodes if n.path in imports and n.kind == "definition"
                       and n.name == edge.name.split(".")[-1]]
            if len(targets) == 1:
                include(targets[0].path, targets[0].evidence.span)
    for score, p, r in choices:
        leaf = r.name.split(".")[-1]
        explicit = "_" in leaf or re.search(r"[a-z][A-Z]", leaf)
        if score >= 100 and leaf != anchor and (p in planned or explicit):
            include(p, r.span)
    trace.update(graph_nodes=len(nodes), graph_edges=len(graph.edges), test_paths=test_paths)
    return spans, trace


def windows(text, purpose, ranges=(), limit=8192):
    """Select complete source lines, keeping their actual coordinates for edit validation."""
    lines = text.splitlines(keepends=True)
    if not lines:
        return []
    if not ranges:
        if len(text.encode()) <= min(3072, limit):
            return [[1, len(lines)]]
        words = terms(purpose)
        best = max(range(len(lines)), key=lambda i: len(terms(lines[i]) & words))
        ranges = [[max(1, best - 14), min(len(lines), best + 25)]]
    selected = set()
    for start, end in ranges:
        for n in range(max(1, start), min(len(lines), end) + 1):
            if n in selected:
                continue
            size = len(lines[n-1].encode())
            if size > limit:
                break
            selected.add(n)
            limit -= size
    merged = []
    for n in sorted(selected):
        if merged and merged[-1][1] == n - 1:
            merged[-1][1] = n
        else:
            merged.append([n, n])
    return merged


def chunks(text, ranges):
    lines = text.splitlines(keepends=True)
    return ["".join(lines[a-1:b]) for a, b in ranges]


def excerpts(working, requested, seen, spans, purpose, budget=SOURCE_BYTES):
    shown, visible = {}, {}
    for path in dict.fromkeys(requested):
        text = working[path]
        if seen.get(path) == text:
            continue
        selected = spans.get(path, ())
        # Reserve separator bytes too, so a long first excerpt cannot disappear.
        reserve = max(0, len(selected) - 1) * len("\n… omitted …\n".encode())
        ranges = windows(text, purpose, selected, min(8192, budget) - reserve)
        body = "\n… omitted …\n".join(chunks(text, ranges))
        if body and len(body.encode()) <= budget:
            shown[path] = body
            visible[path] = ranges
            budget -= len(body.encode())
    return shown, visible
