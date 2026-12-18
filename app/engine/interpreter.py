"""Flow interpreter (dry-run only).

Loads a flow document (React Flow shape: nodes + edges), schedules execution
with Parallel/Join fork-join concurrency and Loop/Loop End iteration, and
dispatches each node to its runner. Returns a JSON-serializable result with
per-node input/output.
"""
from __future__ import annotations

import copy
import logging
from collections import defaultdict, deque
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from typing import Any, Callable

from app.engine.context import NodeDeps, RunContext
from app.engine.nodes.ai import run_ai, run_chat_bot
from app.engine.nodes.classify import run_classify
from app.engine.nodes.embed_rag import run_embed_rag
from app.engine.nodes.file_sim import run_file_sim
from app.engine.nodes.filter import run_filter
from app.engine.nodes.forward import run_forward_email
from app.engine.nodes.reply_sim import run_reply_sim
from app.engine.nodes.schedule_sim import run_schedule_sim
from app.engine.nodes.summarize import run_summarize
from app.engine.nodes.trigger import run_trigger
from app.engine.tools.registry import resource_node_runner

logger = logging.getLogger(__name__)

NodeRunner = Callable[[str, dict[str, Any], RunContext, NodeDeps], None]

NODE_RUNNERS: dict[str, NodeRunner] = {
    "trigger": run_trigger,
    "filter": run_filter,
    "classify": run_classify,
    "summarize": run_summarize,
    "file": run_file_sim,
    "reply": run_reply_sim,
    "forward_email": run_forward_email,
    "forward": run_forward_email,
    "embed_rag": run_embed_rag,
    "chat_bot": run_chat_bot,
    "ai": run_ai,
    "schedule": run_schedule_sim,
    "llm_model": resource_node_runner("llm_model"),
    "tool_mailbox_search": resource_node_runner("tool_mailbox_search"),
    "tool_get_message": resource_node_runner("tool_get_message"),
    "tool_list_folders": resource_node_runner("tool_list_folders"),
}


def _run_parallel_node(node_id: str, config: dict[str, Any], ctx: RunContext, deps: NodeDeps) -> None:
    count = int(config.get("branchCount") or 2)
    ctx.log(node_id, "parallel", "ok", f"Fork into {count} branch handle(s).")


def _run_join_node(node_id: str, config: dict[str, Any], ctx: RunContext, deps: NodeDeps) -> None:
    ctx.log(node_id, "join", "ok", "Merged parallel branches.")


_SKIP_OUTPUT_KEYS = frozenset({
    "count",
    "bound",
    "tool_ready",
    "forked",
    "merged",
    "done",
    "simulated",
    "usage",
    "loop",
    "loop_run",
    "loop_runs",
    "status",
    "detail",
    "input_messages",
    "merged_messages",
})


def _max_iterations(config: dict[str, Any]) -> int:
    try:
        max_iterations = int(config.get("maxIterations") or 50)
    except (TypeError, ValueError):
        max_iterations = 50
    return max(1, min(max_iterations, 500))


def _as_items(collection: Any) -> list[tuple[str, Any]]:
    if isinstance(collection, dict):
        return [(str(k), v) for k, v in collection.items()]
    if isinstance(collection, list):
        return [(str(i), v) for i, v in enumerate(collection)]
    if collection is None:
        return []
    return [("0", collection)]


def _loop_items(
    config: dict[str, Any],
    ctx: RunContext,
    *,
    loop_id: str,
    incoming: dict[str, list[tuple[str, str | None, str | None]]] | None,
) -> tuple[str, list[tuple[str, Any]]]:
    """Iterate whatever the upstream node sent into this loop."""
    limit = _max_iterations(config)

    if incoming:
        for src, th, _sh in incoming.get(loop_id, []):
            handle = (th or "in").lower()
            if handle not in ("in", ""):
                continue
            out = (ctx.node_io.get(src) or {}).get("output")
            if not isinstance(out, dict):
                continue
            for key, val in out.items():
                if key in _SKIP_OUTPUT_KEYS or not val:
                    continue
                if not isinstance(val, (list, dict)):
                    continue
                live = getattr(ctx, key, None) if isinstance(key, str) else None
                if isinstance(live, dict) and live:
                    return key, list(live.items())[:limit]
                if isinstance(live, list) and live:
                    return key, _as_items(live)[:limit]
                return str(key), _as_items(val)[:limit]

    return "items", []


def _run_loop_node(node_id: str, config: dict[str, Any], ctx: RunContext, deps: NodeDeps) -> None:
    run = ctx.loop_runs[-1] if ctx.loop_runs else {}
    n = int(run.get("iterations") or 0)
    source = str(run.get("source") or "items")
    if n == 0:
        ctx.log(node_id, "loop", "skipped", "No items coming in to iterate.")
        return
    ctx.log(node_id, "loop", "ok", f"Loop over {n} incoming {source} item(s).")


def _narrow_loop_context(
    ictx: RunContext,
    source: str,
    index: int,
    total: int,
    key: str,
    item: Any,
) -> None:
    preview = item
    if isinstance(item, dict):
        preview = {
            k: item.get(k)
            for k in ("id", "subject", "sender_address", "sender_name", "category", "type", "model", "node")
            if k in item
        } or {k: item[k] for k in list(item.keys())[:8]}

    ictx.loop = {
        "index": index,
        "total": total,
        "key": key,
        "item": preview,
        "source": source,
    }

    live = getattr(ictx, source, None) if source.isidentifier() else None
    if isinstance(live, dict):
        setattr(ictx, source, {key: copy.deepcopy(item)})
        if source == "messages":
            if key in ictx.classifications:
                ictx.classifications = {key: copy.deepcopy(ictx.classifications[key])}
            else:
                ictx.classifications = {}
        elif source == "classifications" and key in ictx.messages:
            ictx.messages = {key: copy.deepcopy(ictx.messages[key])}
    elif isinstance(live, list):
        setattr(ictx, source, [copy.deepcopy(item)])
    elif source == "messages" and isinstance(item, dict):
        ictx.messages = {key: copy.deepcopy(item)}
        ictx.classifications = {}



NODE_RUNNERS["parallel"] = _run_parallel_node
NODE_RUNNERS["join"] = _run_join_node
NODE_RUNNERS["loop"] = _run_loop_node


def _split_loop_children(
    children: list[tuple[str, str | None]],
) -> tuple[list[str], list[str]]:
    body_starts: list[str] = []
    done_starts: list[str] = []
    for child, handle in children:
        h = (handle or "").lower()
        if h in ("done", "complete"):
            done_starts.append(child)
        else:
            body_starts.append(child)
    return body_starts, done_starts


def _collect_loop_body(
    start: str,
    loop_id: str,
    by_id: dict[str, dict[str, Any]],
    adj: dict[str, list[tuple[str, str | None]]],
) -> list[str]:
    """Walk body from start until dead-end or an edge back to the loop node."""
    ordered: list[str] = []
    queue: deque[str] = deque([start])
    seen: set[str] = set()
    while queue:
        nid = queue.popleft()
        if nid in seen or nid == loop_id:
            continue
        seen.add(nid)
        if nid not in by_id:
            continue
        ordered.append(nid)
        for nxt, _ in adj.get(nid, []):
            if nxt == loop_id:
                continue
            if nxt not in seen:
                queue.append(nxt)
    return ordered


def _build_graph(
    nodes: list[dict[str, Any]], edges: list[dict[str, Any]]
) -> tuple[
    dict[str, dict[str, Any]],
    dict[str, list[tuple[str, str | None]]],
    dict[str, int],
    dict[str, list[tuple[str, str | None, str | None]]],
]:
    by_id = {str(n.get("id")): n for n in nodes if n.get("id") is not None}
    adj: dict[str, list[tuple[str, str | None]]] = defaultdict(list)
    incoming: dict[str, list[tuple[str, str | None, str | None]]] = defaultdict(list)
    indegree: dict[str, int] = {nid: 0 for nid in by_id}
    for e in edges:
        src, dst = str(e.get("source")), str(e.get("target"))
        if src in by_id and dst in by_id:
            sh = e.get("sourceHandle")
            th = e.get("targetHandle")
            adj[src].append((dst, str(sh) if sh else None))
            incoming[dst].append((src, str(th) if th else None, str(sh) if sh else None))
            indegree[dst] += 1
    return by_id, adj, indegree, incoming


def _resolve_bindings(
    node_id: str,
    by_id: dict[str, dict[str, Any]],
    incoming: dict[str, list[tuple[str, str | None, str | None]]],
    ctx: RunContext,
) -> dict[str, Any]:
    bindings: dict[str, Any] = {"tools": []}
    for src, th, _sh in incoming.get(node_id, []):
        src_node = by_id.get(src) or {}
        src_type = str(src_node.get("type") or "")
        src_cfg = ((src_node.get("data") or {}).get("config")) or {}
        handle = (th or "").lower()
        if handle == "model" or src_type == "llm_model":
            bindings["model"] = {"model": src_cfg.get("model"), "type": src_type}
        elif handle == "rag" or src_type == "embed_rag":
            rag = dict(ctx.rag_index or {})
            if src_cfg.get("collectionName"):
                rag.setdefault("collection", src_cfg.get("collectionName"))
                rag.setdefault("collectionName", src_cfg.get("collectionName"))
            bindings["rag"] = rag
        elif handle == "tools" or src_type.startswith("tool_"):
            bindings["tools"].append({"type": src_type, "config": src_cfg})
        elif handle == "messages":
            bindings["messages"] = True
    if ctx.loop is not None:
        bindings["loop"] = ctx.loop
    return bindings


def _roots(by_id: dict[str, dict[str, Any]], indegree: dict[str, int]) -> list[str]:
    roots = [nid for nid, d in indegree.items() if d == 0]
    return sorted(roots, key=lambda nid: 0 if by_id[nid].get("type") == "trigger" else 1)


def _collect_branch(
    start: str,
    by_id: dict[str, dict[str, Any]],
    adj: dict[str, list[tuple[str, str | None]]],
    end_type: str = "join",
) -> tuple[list[str], str | None]:
    """Walk from branch/body root until end_type (exclusive) or dead-end."""
    ordered: list[str] = []
    end_id: str | None = None
    queue: deque[str] = deque([start])
    seen: set[str] = set()
    while queue:
        nid = queue.popleft()
        if nid in seen:
            continue
        seen.add(nid)
        node = by_id.get(nid)
        if not node:
            continue
        if node.get("type") == end_type:
            end_id = nid
            continue
        ordered.append(nid)
        for nxt, _ in adj.get(nid, []):
            nxt_node = by_id.get(nxt)
            if nxt_node and nxt_node.get("type") == end_type:
                end_id = nxt
            else:
                queue.append(nxt)
    return ordered, end_id


def _execute_node(
    node: dict[str, Any],
    ctx: RunContext,
    deps: NodeDeps,
    branch_id: str | None = None,
    by_id: dict[str, dict[str, Any]] | None = None,
    incoming: dict[str, list[tuple[str, str | None, str | None]]] | None = None,
) -> Iterator[tuple[str, dict[str, Any]]]:
    node_id = str(node.get("id"))
    node_type = str(node.get("type") or "")
    config = ((node.get("data") or {}).get("config")) or {}
    runner = NODE_RUNNERS.get(node_type)

    run_deps = deps
    if node_type in ("ai", "chat_bot") and by_id is not None and incoming is not None:
        bindings = _resolve_bindings(node_id, by_id, incoming, ctx)
        run_deps = NodeDeps(
            graph=deps.graph,
            user_id=deps.user_id,
            mailbox_email=deps.mailbox_email,
            owui=deps.owui,
            model=deps.model,
            max_messages=deps.max_messages,
            litellm=deps.litellm,
            litellm_default_model=deps.litellm_default_model,
            litellm_embedding_model=deps.litellm_embedding_model,
            reply_templates=deps.reply_templates,
            classification_templates=deps.classification_templates,
            db=deps.db,
            mailbox_id=deps.mailbox_id,
            owner_email=deps.owner_email,
            bindings=bindings,
        )

    yield ("node_start", {"node_id": node_id, "node_type": node_type, "branch_id": branch_id})
    before = ctx.snapshot_for_type(node_type)
    status = "ok"
    detail = ""

    if runner is None:
        status = "skipped"
        detail = f"Unknown node type '{node_type}'."
        ctx.log(node_id, node_type, status, detail)
    else:
        try:
            runner(node_id, config, ctx, run_deps)
            if ctx.node_log and ctx.node_log[-1].get("node") == node_id:
                status = str(ctx.node_log[-1].get("status") or "ok")
                detail = str(ctx.node_log[-1].get("detail") or "")
            else:
                ctx.log(node_id, node_type, "ok", "Completed.")
                status = "ok"
                detail = "Completed."
        except Exception as e:  # noqa: BLE001
            logger.exception("Node %s (%s) failed", node_id, node_type)
            status = "error"
            detail = str(e)
            ctx.log(node_id, node_type, status, detail)

    io_entry = {
        "input": before,
        "output": ctx.output_for_type(node_type, before),
        "status": status,
        "detail": detail,
    }
    if branch_id:
        io_entry["branch_id"] = branch_id
    ctx.node_io[node_id] = io_entry
    yield ("node_done", {
        "node": node_id,
        "type": node_type,
        "status": status,
        "detail": detail,
        "node_io": io_entry,
        "branch_id": branch_id,
    })


def _run_sequence(
    node_ids: list[str],
    by_id: dict[str, dict[str, Any]],
    adj: dict[str, list[tuple[str, str | None]]],
    ctx: RunContext,
    deps: NodeDeps,
    branch_id: str | None = None,
    incoming: dict[str, list[tuple[str, str | None, str | None]]] | None = None,
) -> Iterator[tuple[str, dict[str, Any]]]:
    i = 0
    while i < len(node_ids):
        nid = node_ids[i]
        node = by_id[nid]
        node_type = str(node.get("type") or "")

        if node_type == "parallel":
            yield from _execute_node(node, ctx, deps, branch_id, by_id, incoming)
            children = adj.get(nid, [])
            branch_specs: list[tuple[str, list[str], str | None]] = []
            join_id: str | None = None
            for idx, (child, handle) in enumerate(children):
                bid = handle or f"branch-{idx}"
                ordered, found_join = _collect_branch(child, by_id, adj, end_type="join")
                if found_join:
                    join_id = found_join
                branch_specs.append((bid, ordered, found_join))

            ctx.parallel_forks.append({
                "parallel_node_id": nid,
                "branch_ids": [b[0] for b in branch_specs],
                "join_node_id": join_id,
            })

            if branch_specs:
                event_q: Queue[tuple[str, Any]] = Queue()
                branch_order = [b[0] for b in branch_specs]

                def _run_branch(spec: tuple[str, list[str], str | None]) -> None:
                    bid, ordered, _ = spec
                    bctx = ctx.clone()
                    try:
                        for event, payload in _run_sequence(
                            ordered, by_id, adj, bctx, deps, bid, incoming
                        ):
                            event_q.put(("event", event, payload))
                        event_q.put(("done", bid, bctx))
                    except Exception as exc:  # noqa: BLE001
                        event_q.put(("error", bid, exc))

                with ThreadPoolExecutor(max_workers=max(1, len(branch_specs))) as pool:
                    futures = [pool.submit(_run_branch, spec) for spec in branch_specs]
                    finished = 0
                    branch_contexts: list[tuple[str, RunContext]] = []
                    while finished < len(branch_specs):
                        kind, a, b = event_q.get()
                        if kind == "event":
                            yield (a, b)
                        elif kind == "done":
                            branch_contexts.append((a, b))
                            finished += 1
                        elif kind == "error":
                            for fut in futures:
                                fut.cancel()
                            raise b
                    for fut in futures:
                        fut.result()

                branch_contexts.sort(key=lambda r: branch_order.index(r[0]))
                for _, bctx in branch_contexts:
                    ctx.merge_from(bctx)

            if join_id:
                yield from _execute_node(by_id[join_id], ctx, deps, branch_id, by_id, incoming)
                remaining = [x for x in node_ids[i + 1:] if x != join_id and x not in {
                    n for _, ordered, _ in branch_specs for n in ordered
                }]
                if remaining:
                    yield from _run_sequence(remaining, by_id, adj, ctx, deps, branch_id, incoming)
                return

            i += 1
            continue

        if node_type == "loop":
            config = ((node.get("data") or {}).get("config")) or {}
            children = adj.get(nid, [])
            body_starts, _done_starts = _split_loop_children(children)
            body_ordered: list[str] = []
            seen_body: set[str] = set()
            for start in body_starts:
                for bn in _collect_loop_body(start, nid, by_id, adj):
                    if bn not in seen_body:
                        seen_body.add(bn)
                        body_ordered.append(bn)

            source, items = _loop_items(config, ctx, loop_id=nid, incoming=incoming)
            ctx.loop_runs.append({
                "loop_node_id": nid,
                "source": source,
                "iterations": len(items),
            })
            yield from _execute_node(node, ctx, deps, branch_id, by_id, incoming)

            total = len(items)
            for idx, (key, item) in enumerate(items):
                ictx = ctx.clone()
                ictx.chat_responses = []
                ictx.actions = []
                ictx.tool_invocations = []
                _narrow_loop_context(ictx, source, idx, total, key, item)
                iter_id = f"iter-{idx}"
                if body_ordered:
                    yield from _run_sequence(
                        body_ordered, by_id, adj, ictx, deps, iter_id, incoming
                    )
                ctx.merge_from(ictx)

            i += 1
            continue

        if node_type == "join":
            yield from _execute_node(node, ctx, deps, branch_id, by_id, incoming)
            i += 1
            continue

        yield from _execute_node(node, ctx, deps, branch_id, by_id, incoming)
        i += 1


def _linear_order(
    by_id: dict[str, dict[str, Any]],
    adj: dict[str, list[tuple[str, str | None]]],
    indegree: dict[str, int],
) -> list[str]:
    """Outer schedule: sequential + parallel/loop; skip branch/body interiors and ends."""
    deg = dict(indegree)
    queue: deque[str] = deque(_roots(by_id, indegree))
    ordered: list[str] = []
    seen: set[str] = set()
    skip: set[str] = set()

    while queue:
        nid = queue.popleft()
        if nid in seen or nid in skip:
            continue
        seen.add(nid)
        node = by_id[nid]
        ordered.append(nid)

        if node.get("type") == "parallel":
            join_id: str | None = None
            for child, _ in adj.get(nid, []):
                branch_nodes, found_join = _collect_branch(child, by_id, adj, end_type="join")
                skip.update(branch_nodes)
                if found_join:
                    join_id = found_join
                    skip.add(found_join)
            if join_id:
                for nxt, _ in adj.get(join_id, []):
                    if nxt not in skip:
                        deg[nxt] = max(0, deg.get(nxt, 1) - 1)
                        if deg[nxt] <= 0:
                            queue.append(nxt)
            continue

        if node.get("type") == "loop":
            children = adj.get(nid, [])
            body_starts, done_starts = _split_loop_children(children)
            for start in body_starts:
                skip.update(_collect_loop_body(start, nid, by_id, adj))
            for child in done_starts:
                if child not in skip:
                    deg[child] = max(0, deg.get(child, 1) - 1)
                    if deg[child] <= 0:
                        queue.append(child)
            continue

        for nxt, _ in adj.get(nid, []):
            if nxt in skip:
                continue
            deg[nxt] -= 1
            if deg[nxt] <= 0:
                queue.append(nxt)

    for nid in by_id:
        if nid not in seen and nid not in skip:
            ordered.append(nid)
    return ordered


def _build_result(ctx: RunContext) -> dict[str, Any]:
    return {
        "message_count": len(ctx.messages),
        "messages": [
            {
                "id": mid,
                "subject": row.get("subject") or "",
                "from": row.get("sender_name") or row.get("sender_address") or "",
                "received_at": row.get("timestamp") or "",
                "category": (ctx.classifications.get(mid) or {}).get("category"),
                "confidence": (ctx.classifications.get(mid) or {}).get("confidence"),
                "rationale": (ctx.classifications.get(mid) or {}).get("rationale"),
            }
            for mid, row in ctx.messages.items()
        ],
        "digest": ctx.digest,
        "rag_index": ctx.rag_index,
        "chat_responses": ctx.chat_responses,
        "schedule": ctx.schedule,
        "actions": ctx.actions,
        "node_log": ctx.node_log,
        "node_io": ctx.node_io,
        "parallel": {"forks": ctx.parallel_forks} if ctx.parallel_forks else None,
        "loop": {"runs": ctx.loop_runs} if ctx.loop_runs else None,
        "tool_invocations": ctx.tool_invocations,
    }


def run_flow_events(document: dict[str, Any], deps: NodeDeps) -> Iterator[tuple[str, dict[str, Any]]]:
    nodes = document.get("nodes") or []
    edges = document.get("edges") or []
    ctx = RunContext()
    by_id, adj, indegree, incoming = _build_graph(nodes, edges)
    order = _linear_order(by_id, adj, indegree)

    yield "run_start", {"node_count": len(by_id), "mailbox_email": deps.mailbox_email}

    for event, payload in _run_sequence(order, by_id, adj, ctx, deps, None, incoming):
        yield event, payload

    yield "complete", {"dry_run": True, "result": _build_result(ctx)}


def run_flow(document: dict[str, Any], deps: NodeDeps) -> dict[str, Any]:
    result: dict[str, Any] | None = None
    for event, payload in run_flow_events(document, deps):
        if event == "complete":
            result = payload["result"]
    if result is None:
        raise RuntimeError("Flow produced no result.")
    return result
