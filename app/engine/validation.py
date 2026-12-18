"""Flow document validation (Phase 3 server-side guard).

Mirrors the frontend connection-safety system:
  - Port rules come from ``connection_spec.json`` (byte-for-byte identical to
    ``email-ui/src/builder/connectionSpec.json``).
  - Whole-graph checks mirror ``validateFlow.ts``.

Errors should block Save / dry-run; warnings are advisory and do not block.
"""
from __future__ import annotations

import json
from collections import defaultdict, deque
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

SPEC_PATH = Path(__file__).with_name("connection_spec.json")

MAX_TOTAL_BRANCHES = 8
MAX_TOTAL_LOOP_ITERATIONS = 200

TRIGGER_TYPES = frozenset({"trigger", "schedule"})
DATA_ONLY_TYPES = frozenset({
    "llm_model",
    "tool_mailbox_search",
    "tool_get_message",
    "tool_list_folders",
})

PortType = str  # "control" | "model" | "tool"
Matcher = Callable[[str | None], bool]


@dataclass(frozen=True)
class PortDef:
    match: Matcher
    port_type: PortType
    max_edges: int | None = None


@dataclass(frozen=True)
class NodePorts:
    sources: tuple[PortDef, ...]
    targets: tuple[PortDef, ...]


@dataclass(frozen=True)
class FlowProblem:
    severity: str  # "error" | "warning"
    code: str
    message: str
    node_ids: list[str]

    def as_dict(self) -> dict[str, Any]:
        return {
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
            "nodeIds": self.node_ids,
        }


def _to_matcher(descriptor: dict[str, Any]) -> Matcher:
    kind = descriptor.get("type")
    if kind == "eq":
        value = descriptor.get("value")
        return lambda h, v=value: h == v
    if kind == "prefix":
        prefix = descriptor.get("value") or ""
        return lambda h, p=prefix: isinstance(h, str) and h.startswith(p)
    if kind == "oneOf":
        values = list(descriptor.get("values") or [])
        return lambda h, vs=values: h is not None and h in vs
    # "null" / default — unnamed/default handle
    return lambda h: h is None or h == ""


def _build_ports(raw: dict[str, Any]) -> NodePorts:
    def build(side: str) -> tuple[PortDef, ...]:
        ports = []
        for p in raw.get(side) or []:
            ports.append(
                PortDef(
                    match=_to_matcher(p["match"]),
                    port_type=str(p["portType"]),
                    max_edges=p.get("maxEdges"),
                )
            )
        return tuple(ports)

    return NodePorts(sources=build("sources"), targets=build("targets"))


@lru_cache(maxsize=1)
def _load_spec() -> tuple[dict[str, NodePorts], NodePorts]:
    raw = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
    nodes_raw: dict[str, Any] = raw.get("nodes") or {}
    ports = {name: _build_ports(spec) for name, spec in nodes_raw.items()}
    default = ports["_default"]
    return ports, default


def ports_for_type(node_type: str | None) -> NodePorts:
    ports, default = _load_spec()
    if node_type and node_type in ports:
        return ports[node_type]
    return default


def source_port_type(node_type: str | None, handle_id: str | None) -> PortType | None:
    for port in ports_for_type(node_type).sources:
        if port.match(handle_id):
            return port.port_type
    return None


def target_port_spec(
    node_type: str | None, handle_id: str | None
) -> tuple[PortType, int | None] | None:
    for port in ports_for_type(node_type).targets:
        if port.match(handle_id):
            return port.port_type, port.max_edges
    return None


def clamp_handle_count(value: Any, fallback: int = 2) -> int:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return fallback
    if n != n:  # NaN
        return fallback
    return min(6, max(2, round(n)))


@dataclass
class _Ctx:
    ids: list[str]
    type_of: dict[str, str]
    config_of: dict[str, dict[str, Any]]
    control_adj: dict[str, list[str]]
    control_rev: dict[str, list[str]]
    control_in_count: dict[str, int]
    control_out: dict[str, list[tuple[str, str | None]]]
    data_in_handles: dict[str, set[str]]


def _handle(edge: dict[str, Any], key: str) -> str | None:
    value = edge.get(key)
    if value is None or value == "":
        return None
    return str(value)


def _build(document: dict[str, Any]) -> _Ctx:
    nodes = document.get("nodes") or []
    edges = document.get("edges") or []

    type_of: dict[str, str] = {}
    config_of: dict[str, dict[str, Any]] = {}
    for node in nodes:
        nid = str(node.get("id") or "")
        if not nid:
            continue
        type_of[nid] = str(node.get("type") or "")
        data = node.get("data") or {}
        config = data.get("config") if isinstance(data, dict) else {}
        config_of[nid] = config if isinstance(config, dict) else {}

    control_adj: dict[str, list[str]] = defaultdict(list)
    control_rev: dict[str, list[str]] = defaultdict(list)
    control_in_count: dict[str, int] = defaultdict(int)
    control_out: dict[str, list[tuple[str, str | None]]] = defaultdict(list)
    data_in_handles: dict[str, set[str]] = defaultdict(set)

    for edge in edges:
        source = str(edge.get("source") or "")
        target = str(edge.get("target") or "")
        if source not in type_of or target not in type_of:
            continue
        s_handle = _handle(edge, "sourceHandle")
        t_handle = _handle(edge, "targetHandle")
        s_port = source_port_type(type_of.get(source), s_handle)
        t_spec = target_port_spec(type_of.get(target), t_handle)
        is_control = s_port == "control" and t_spec is not None and t_spec[0] == "control"
        if is_control:
            control_adj[source].append(target)
            control_rev[target].append(source)
            control_out[source].append((target, s_handle))
            control_in_count[target] += 1
        elif t_spec is not None and s_port == t_spec[0]:
            data_in_handles[target].add(t_handle or "")

    return _Ctx(
        ids=[str(n.get("id") or "") for n in nodes if n.get("id")],
        type_of=type_of,
        config_of=config_of,
        control_adj=dict(control_adj),
        control_rev=dict(control_rev),
        control_in_count=dict(control_in_count),
        control_out=dict(control_out),
        data_in_handles=dict(data_in_handles),
    )


def _reach(starts: list[str], adj: dict[str, list[str]]) -> set[str]:
    seen: set[str] = set()
    stack = list(starts)
    while stack:
        node = stack.pop()
        if node in seen:
            continue
        seen.add(node)
        stack.extend(adj.get(node) or [])
    return seen


def _collect_until(
    starts: list[str],
    adj: dict[str, list[str]],
    stop: Callable[[str], bool],
) -> set[str]:
    seen: set[str] = set()
    queue: deque[str] = deque(starts)
    while queue:
        node = queue.popleft()
        if node in seen or stop(node):
            continue
        seen.add(node)
        for nxt in adj.get(node) or []:
            if nxt not in seen:
                queue.append(nxt)
    return seen


def _find_cycle(ctx: _Ctx) -> list[str]:
    WHITE, GRAY, BLACK = 0, 1, 2
    color = {nid: WHITE for nid in ctx.ids}
    parent: dict[str, str] = {}

    def dfs(start: str) -> list[str]:
        stack = [start]
        while stack:
            node = stack[-1]
            if color[node] == WHITE:
                color[node] = GRAY
            pushed = False
            for nxt in ctx.control_adj.get(node) or []:
                if color.get(nxt, WHITE) == WHITE:
                    parent[nxt] = node
                    stack.append(nxt)
                    pushed = True
                    break
                if color.get(nxt) == GRAY:
                    cycle = [node]
                    cur = node
                    while cur != nxt and cur in parent:
                        cur = parent[cur]
                        cycle.append(cur)
                    cycle.reverse()
                    return cycle
            if not pushed:
                color[node] = BLACK
                stack.pop()
        return []

    for nid in ctx.ids:
        if color[nid] == WHITE:
            cycle = dfs(nid)
            if cycle:
                return cycle
    return []


def validate_flow(document: dict[str, Any] | None) -> list[FlowProblem]:
    """Return problems for a React-Flow-shaped document (nodes + edges)."""
    problems: list[FlowProblem] = []
    if not document:
        return problems
    nodes = document.get("nodes") or []
    if not nodes:
        return problems

    ctx = _build(document)
    edges = document.get("edges") or []
    label = lambda nid: ctx.type_of.get(nid) or nid  # noqa: E731

    # --- Per-edge legality (loaded/legacy documents) ---
    cardinality: dict[str, tuple[int, int, str]] = {}
    for edge in edges:
        source = str(edge.get("source") or "")
        target = str(edge.get("target") or "")
        if source not in ctx.type_of or target not in ctx.type_of:
            continue
        if source == target:
            problems.append(
                FlowProblem("error", "self_loop", f"{label(source)} connects to itself.", [source])
            )
            continue
        s_handle = _handle(edge, "sourceHandle")
        t_handle = _handle(edge, "targetHandle")
        s_port = source_port_type(ctx.type_of.get(source), s_handle)
        t_spec = target_port_spec(ctx.type_of.get(target), t_handle)
        if not s_port or not t_spec:
            problems.append(
                FlowProblem(
                    "error",
                    "illegal_edge",
                    f"Invalid connection between {label(source)} and {label(target)}.",
                    [source, target],
                )
            )
            continue
        t_port, max_edges = t_spec
        if s_port != t_port:
            problems.append(
                FlowProblem(
                    "error",
                    "illegal_edge",
                    f"A {s_port} output is wired to a {t_port} input "
                    f"({label(source)} → {label(target)}).",
                    [source, target],
                )
            )
            continue
        if max_edges is not None:
            key = f"{target}::{t_handle or ''}"
            count, _, _ = cardinality.get(key, (0, max_edges, target))
            cardinality[key] = (count + 1, max_edges, target)

    for count, max_edges, target in cardinality.values():
        if count > max_edges:
            plural = "s" if max_edges > 1 else ""
            problems.append(
                FlowProblem(
                    "error",
                    "cardinality",
                    f"{label(target)} accepts {max_edges} connection{plural} "
                    f"on this input, but has {count}.",
                    [target],
                )
            )

    # --- Cycles ---
    cycle = _find_cycle(ctx)
    if cycle:
        problems.append(
            FlowProblem(
                "error",
                "cycle",
                f"These nodes form a loop: {' → '.join(label(n) for n in cycle)} → …",
                cycle,
            )
        )

    def nodes_by_type(t: str) -> list[str]:
        return [nid for nid in ctx.ids if ctx.type_of.get(nid) == t]

    parallels = nodes_by_type("parallel")
    joins = nodes_by_type("join")
    loops = nodes_by_type("loop")
    triggers = [nid for nid in ctx.ids if ctx.type_of.get(nid) in TRIGGER_TYPES]

    # --- Fork / join balance ---
    for p in parallels:
        downstream = _reach([p], ctx.control_adj)
        if not any(ctx.type_of.get(nid) == "join" for nid in downstream):
            problems.append(
                FlowProblem(
                    "error",
                    "parallel_no_join",
                    "Parallel has no matching Join downstream to merge its branches.",
                    [p],
                )
            )
    for j in joins:
        upstream = _reach([j], ctx.control_rev)
        if not any(ctx.type_of.get(nid) == "parallel" for nid in upstream):
            problems.append(
                FlowProblem(
                    "error",
                    "join_no_parallel",
                    "Join has no matching Parallel upstream.",
                    [j],
                )
            )

    # --- Same-kind nesting ---
    for p in parallels:
        branch_starts = [to for to, _ in ctx.control_out.get(p) or []]
        interior = _collect_until(
            branch_starts,
            ctx.control_adj,
            lambda nid, root=p: nid == root or ctx.type_of.get(nid) == "join",
        )
        nested = next((nid for nid in interior if ctx.type_of.get(nid) == "parallel"), None)
        if nested:
            problems.append(
                FlowProblem(
                    "error",
                    "nested_parallel",
                    "A Parallel is nested inside another Parallel's branch. "
                    "Flatten it or move it after the Join.",
                    [p, nested],
                )
            )
    for loop_id in loops:
        body_starts = [
            to for to, handle in ctx.control_out.get(loop_id) or []
            if (handle or "") != "done"
        ]
        body = _collect_until(
            body_starts,
            ctx.control_adj,
            lambda nid, root=loop_id: nid == root,
        )
        nested = next((nid for nid in body if ctx.type_of.get(nid) == "loop"), None)
        if nested:
            problems.append(
                FlowProblem(
                    "error",
                    "nested_loop",
                    "A Loop is nested inside another Loop's body. Nested loops are not supported.",
                    [loop_id, nested],
                )
            )

    # --- Resource budget (warnings) ---
    total_branches = sum(
        clamp_handle_count(ctx.config_of.get(p, {}).get("branchCount"), 2) for p in parallels
    )
    if total_branches > MAX_TOTAL_BRANCHES:
        problems.append(
            FlowProblem(
                "warning",
                "resource_branches",
                f"This flow forks into {total_branches} parallel branches "
                f"(soft cap {MAX_TOTAL_BRANCHES}); it may be slow or costly.",
                parallels,
            )
        )
    total_iterations = 0
    for loop_id in loops:
        raw = ctx.config_of.get(loop_id, {}).get("maxIterations")
        try:
            n = float(raw)
            total_iterations += int(n) if n == n else 50
        except (TypeError, ValueError):
            total_iterations += 50
    if total_iterations > MAX_TOTAL_LOOP_ITERATIONS:
        problems.append(
            FlowProblem(
                "warning",
                "resource_iterations",
                f"Loops may run up to {total_iterations} iterations total "
                f"(soft cap {MAX_TOTAL_LOOP_ITERATIONS}); consider lowering Max iterations.",
                loops,
            )
        )

    # --- Warnings: entry, reachability, ordering, data completeness ---
    if not triggers:
        problems.append(
            FlowProblem(
                "warning",
                "no_trigger",
                "No trigger node; the flow has no message source to run against.",
                [],
            )
        )
    else:
        reachable = _reach(triggers, ctx.control_adj)
        for nid in ctx.ids:
            t = ctx.type_of.get(nid) or ""
            if t in TRIGGER_TYPES or t in DATA_ONLY_TYPES:
                continue
            if nid not in reachable:
                problems.append(
                    FlowProblem(
                        "warning",
                        "orphan",
                        f"{label(nid)} isn't connected to a trigger and won't run.",
                        [nid],
                    )
                )

    for nid in ctx.ids:
        if ctx.type_of.get(nid) == "join":
            continue
        if ctx.control_in_count.get(nid, 0) > 1:
            problems.append(
                FlowProblem(
                    "warning",
                    "fan_in",
                    f"{label(nid)} merges multiple inputs; they run in upstream order.",
                    [nid],
                )
            )

    classifies = nodes_by_type("classify")
    if classifies:
        for nid in ctx.ids:
            t = ctx.type_of.get(nid) or ""
            if t not in {"file", "reply"}:
                continue
            ancestors = _reach([nid], ctx.control_rev)
            if not any(ctx.type_of.get(a) == "classify" for a in ancestors):
                problems.append(
                    FlowProblem(
                        "warning",
                        "action_before_classify",
                        f"{label(nid)} runs before any Classify, so messages won't have categories yet.",
                        [nid],
                    )
                )

    for nid in ctx.ids:
        t = ctx.type_of.get(nid) or ""
        cfg = ctx.config_of.get(nid) or {}
        model = cfg.get("model")
        has_config_model = isinstance(model, str) and bool(model.strip())
        if t == "ai":
            has_wired = "model" in (ctx.data_in_handles.get(nid) or set())
            if not has_wired and not has_config_model:
                problems.append(
                    FlowProblem(
                        "warning",
                        "missing_model",
                        "AI hub has no model wired or a fallback selected.",
                        [nid],
                    )
                )
        elif t == "chat_bot" and not has_config_model:
            problems.append(
                FlowProblem(
                    "warning",
                    "missing_model",
                    "Chat bot has no model selected.",
                    [nid],
                )
            )

    # Forward Email nodes missing target recipient address (blocking error).
    for nid in ctx.ids:
        t = ctx.type_of.get(nid) or ""
        if t in ("forward_email", "forward"):
            cfg = ctx.config_of.get(nid) or {}
            target = (
                cfg.get("targetEmail")
                or cfg.get("to")
                or cfg.get("target_email")
                or cfg.get("recipient")
            )
            target_str = str(target).strip() if target is not None else ""
            if not target_str:
                problems.append(
                    FlowProblem(
                        "error",
                        "incomplete_node",
                        f"{label(nid)} is missing a target recipient email address.",
                        [nid],
                    )
                )
            else:
                from app.engine.nodes.forward import validate_destination_address
                ok, reason = validate_destination_address(target_str)
                if not ok:
                    problems.append(
                        FlowProblem(
                            "error",
                            "invalid_email",
                            f"{label(nid)} has an invalid target email address: {target_str} ({reason})",
                            [nid],
                        )
                    )

    return problems


def validation_errors(document: dict[str, Any] | None) -> list[FlowProblem]:
    return [p for p in validate_flow(document) if p.severity == "error"]


def raise_if_invalid(document: dict[str, Any] | None) -> None:
    """Raise HTTP 400 when the document has blocking validation errors."""
    from fastapi import HTTPException, status

    errors = validation_errors(document)
    if not errors:
        return
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail={
            "message": "Flow document failed connection-safety validation.",
            "problems": [p.as_dict() for p in errors],
        },
    )
