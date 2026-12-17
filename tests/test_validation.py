"""Unit tests for Phase 3 flow connection-safety validation."""
from __future__ import annotations

import json
from pathlib import Path

from app.engine.validation import (
    SPEC_PATH,
    source_port_type,
    target_port_spec,
    validate_flow,
    validation_errors,
)


def _node(nid: str, ntype: str, config: dict | None = None) -> dict:
    return {"id": nid, "type": ntype, "data": {"config": config or {}}}


def _edge(source: str, target: str, source_handle=None, target_handle=None) -> dict:
    e = {"source": source, "target": target}
    if source_handle is not None:
        e["sourceHandle"] = source_handle
    if target_handle is not None:
        e["targetHandle"] = target_handle
    return e


def test_spec_file_exists_and_has_default():
    raw = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
    assert raw["version"] == 1
    assert "_default" in raw["nodes"]
    assert "ai" in raw["nodes"]


def test_spec_mirrors_frontend_byte_for_byte():
    """Guard against drift vs email-ui connectionSpec.json when both are present."""
    ui_path = Path.home() / "email-ui" / "src" / "builder" / "connectionSpec.json"
    alt = Path("/tmp/email-ui/src/builder/connectionSpec.json")
    for candidate in (ui_path, alt):
        if candidate.is_file():
            assert SPEC_PATH.read_bytes() == candidate.read_bytes()
            return


def test_port_lookup_from_spec():
    assert source_port_type("trigger", None) == "control"
    assert target_port_spec("trigger", None) is None
    assert source_port_type("ai", "out") == "control"
    assert target_port_spec("ai", "model") == ("model", 1)
    assert source_port_type("llm_model", "model") == "model"
    assert source_port_type("parallel", "branch-0") == "control"
    assert source_port_type("parallel", "out") is None
    assert target_port_spec("join", "in-0") == ("control", 1)


def test_valid_linear_flow_is_clean():
    doc = {
        "nodes": [
            _node("t", "trigger"),
            _node("c", "classify"),
            _node("f", "file"),
        ],
        "edges": [_edge("t", "c"), _edge("c", "f")],
    }
    assert validation_errors(doc) == []


def test_illegal_tool_into_classify():
    doc = {
        "nodes": [
            _node("tool", "tool_mailbox_search"),
            _node("c", "classify"),
        ],
        "edges": [_edge("tool", "c", source_handle="tools")],
    }
    errors = validation_errors(doc)
    assert any(p.code == "illegal_edge" for p in errors)


def test_parallel_without_join_is_error():
    doc = {
        "nodes": [
            _node("t", "trigger"),
            _node("p", "parallel", {"branchCount": 2}),
            _node("c", "classify"),
        ],
        "edges": [
            _edge("t", "p", target_handle="in"),
            _edge("p", "c", source_handle="branch-0"),
        ],
    }
    errors = validation_errors(doc)
    assert any(p.code == "parallel_no_join" for p in errors)


def test_balanced_parallel_join_ok():
    doc = {
        "nodes": [
            _node("t", "trigger"),
            _node("p", "parallel", {"branchCount": 2}),
            _node("a", "classify"),
            _node("b", "summarize"),
            _node("j", "join"),
        ],
        "edges": [
            _edge("t", "p", target_handle="in"),
            _edge("p", "a", source_handle="branch-0"),
            _edge("p", "b", source_handle="branch-1"),
            _edge("a", "j", target_handle="in-0"),
            _edge("b", "j", target_handle="in-1"),
        ],
    }
    assert validation_errors(doc) == []


def test_cardinality_overflow_on_ai_model():
    doc = {
        "nodes": [
            _node("t", "trigger"),
            _node("ai", "ai"),
            _node("m1", "llm_model"),
            _node("m2", "llm_model"),
        ],
        "edges": [
            _edge("t", "ai", target_handle="in"),
            _edge("m1", "ai", source_handle="model", target_handle="model"),
            _edge("m2", "ai", source_handle="model", target_handle="model"),
        ],
    }
    errors = validation_errors(doc)
    assert any(p.code == "cardinality" for p in errors)


def test_warnings_do_not_block():
    doc = {
        "nodes": [_node("c", "classify")],
        "edges": [],
    }
    problems = validate_flow(doc)
    assert any(p.code == "no_trigger" and p.severity == "warning" for p in problems)
    assert validation_errors(doc) == []
