"""Filter node: narrow the in-flight message set by sender/subject/body.

Comma-separated terms within a field match as OR; across fields the match
mode decides whether a message must satisfy all criteria or any of them.
"""
from __future__ import annotations

from typing import Any, Callable

from app.engine.context import NodeDeps, RunContext

Row = dict[str, Any]


def _terms(raw: Any) -> list[str]:
    return [t.strip().lower() for t in str(raw or "").split(",") if t.strip()]


def _contains_any(text: str, terms: list[str]) -> bool:
    lowered = text.lower()
    return any(t in lowered for t in terms)


def run_filter(node_id: str, config: dict[str, Any], ctx: RunContext, deps: NodeDeps) -> None:
    senders = _terms(config.get("fromContains"))
    subject_terms = _terms(config.get("subjectKeywords"))
    body_terms = _terms(config.get("bodyKeywords"))
    attachments = str(config.get("hasAttachments") or "any").strip().lower()
    match_mode = str(config.get("matchMode") or "all").strip().lower()
    action = str(config.get("action") or "keep").strip().lower()

    checks: list[Callable[[Row], bool]] = []
    described: list[str] = []
    if senders:
        checks.append(
            lambda row: _contains_any(
                f"{row.get('sender_address') or ''} {row.get('sender_name') or ''}", senders
            )
        )
        described.append(f"from ~ {', '.join(senders)}")
    if subject_terms:
        checks.append(lambda row: _contains_any(str(row.get("subject") or ""), subject_terms))
        described.append(f"subject ~ {', '.join(subject_terms)}")
    if body_terms:
        checks.append(lambda row: _contains_any(str(row.get("body") or ""), body_terms))
        described.append(f"body ~ {', '.join(body_terms)}")
    if attachments in ("yes", "no"):
        wanted = attachments == "yes"
        checks.append(lambda row: bool(row.get("has_attachments")) == wanted)
        described.append(f"attachments = {attachments}")

    if not checks:
        ctx.log(
            node_id, "filter", "skipped",
            "No filter criteria configured; all messages passed through.",
        )
        return

    def matches(row: Row) -> bool:
        if match_mode == "any":
            return any(check(row) for check in checks)
        return all(check(row) for check in checks)

    before = len(ctx.messages)
    if action == "exclude":
        kept = {mid: row for mid, row in ctx.messages.items() if not matches(row)}
    else:
        kept = {mid: row for mid, row in ctx.messages.items() if matches(row)}
    ctx.messages = kept

    verb = "Excluded" if action == "exclude" else "Kept"
    mode_note = " or ".join(described) if match_mode == "any" else " and ".join(described)
    ctx.log(
        node_id, "filter", "ok",
        f"{verb} matches of [{mode_note}]: {len(kept)} of {before} message(s) remain.",
    )
