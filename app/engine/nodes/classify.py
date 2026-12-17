"""Classify node: LLM categorization into a category set (real OWUI call)."""
from __future__ import annotations

import logging
import re
from typing import Any

from core.llm.batching import build_rules_and_json_payload_prompt, chunk_dict_items
from core.llm.parse import parse_llm_json_object
from app.engine.context import NodeDeps, RunContext

logger = logging.getLogger(__name__)

_CLASSIFY_BATCH_SIZE = 6
_CLASSIFY_BODY_CHARS = 2000


def _coerce_categories(raw: Any) -> list[str]:
    """Accept a list or a newline/comma-separated string (from the UI textarea)."""
    if isinstance(raw, str):
        parts = re.split(r"[\r\n,]+", raw)
    elif isinstance(raw, (list, tuple)):
        parts = [str(c) for c in raw]
    else:
        parts = []
    return [p.strip() for p in parts if p and p.strip()]


def _resolve_categories(config: dict[str, Any], deps: NodeDeps) -> tuple[list[str], str]:
    category_set = str(config.get("categorySet") or "").lower()

    if category_set == "template":
        template_id = str(config.get("templateId") or "").strip()
        tpl = deps.classification_templates.get(template_id) or {}
        categories = _coerce_categories(tpl.get("categories"))
        rules = str(tpl.get("rules") or "").strip()
    else:
        categories = _coerce_categories(config.get("categories"))
        rules = str(config.get("rules") or "").strip()

    if not categories:
        categories = ["OTHER"]
    if not rules:
        rules = (
            "Classify each email into exactly ONE of the ALLOWED categories. "
            "Return a single JSON object keyed by message id; each value has "
            '"category", "subject", "from", "received_at", "rationale", "confidence".'
        )
    return categories, rules


def _batch_for_prompt(messages: dict[str, dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for mid, row in messages.items():
        body = row.get("body") or ""
        out[mid] = {
            "subject": row.get("subject") or "",
            "sender_name": row.get("sender_name") or "",
            "sender_address": row.get("sender_address") or "",
            "timestamp": row.get("timestamp") or "",
            "body": body[:_CLASSIFY_BODY_CHARS],
            "attachments": row.get("attachments") or [],
        }
    return out


def run_classify(node_id: str, config: dict[str, Any], ctx: RunContext, deps: NodeDeps) -> None:
    if not ctx.messages:
        ctx.log(node_id, "classify", "skipped", "No messages to classify.")
        return

    categories, rules = _resolve_categories(config, deps)
    allowed = "\n".join(f"- {c!r}" for c in categories)
    rules_block = f"{rules}\n\nALLOWED categories (use one verbatim):\n{allowed}"

    batch_input = _batch_for_prompt(ctx.messages)
    results: dict[str, dict[str, Any]] = {}
    errors = 0
    for chunk in chunk_dict_items(batch_input, _CLASSIFY_BATCH_SIZE):
        prompt = build_rules_and_json_payload_prompt(rules_block, chunk)
        try:
            raw = deps.owui.chat_model(deps.model, prompt)
            parsed = parse_llm_json_object(raw)
        except Exception as e:  # noqa: BLE001 - one bad batch should not kill the run
            errors += 1
            logger.warning("classify batch failed: %s", e)
            continue
        for mid, obj in parsed.items():
            if isinstance(obj, dict):
                results[mid] = obj

    valid = set(categories)
    for mid, row in ctx.messages.items():
        obj = results.get(mid) or {}
        category = str(obj.get("category") or "").strip()
        if category not in valid:
            category = "OTHER" if "OTHER" in valid else (categories[-1] if categories else "OTHER")
        ctx.classifications[mid] = {
            "category": category,
            "subject": obj.get("subject") or row.get("subject") or "",
            "from": obj.get("from") or row.get("sender_address") or "",
            "received_at": obj.get("received_at") or row.get("timestamp") or "",
            "rationale": obj.get("rationale") or "",
            "confidence": obj.get("confidence"),
        }

    detail = f"Classified {len(ctx.classifications)} message(s) into {len(valid)} categories."
    if errors:
        detail += f" ({errors} batch error(s).)"
    ctx.log(node_id, "classify", "ok", detail)
