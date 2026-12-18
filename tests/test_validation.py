"""Unit tests for Phase 3 flow connection-safety validation."""
from __future__ import annotations

import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import pytest
from fastapi import HTTPException

from app.engine.context import NodeDeps, RunContext
from app.engine.interpreter import NODE_RUNNERS, run_flow
from app.engine.nodes.forward import (
    format_forward_payload,
    run_forward_email,
    validate_destination_address,
)
from app.engine.validation import (
    SPEC_PATH,
    raise_if_invalid,
    source_port_type,
    target_port_spec,
    validate_flow,
    validation_errors,
)
from core.graph.client import GraphHttpError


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


class DummyGraphResponse:
    def __init__(self, status: int, data: bytes):
        self.status = status
        self.data = data


class MockGraphClient:
    def __init__(self, status: int = 202, body: bytes = b"{}"):
        self.status = status
        self.body = body
        self.calls: list[dict] = []

    def request(self, method: str, endpoint: str, body: str | None = None, **kwargs):
        self.calls.append({"method": method, "endpoint": endpoint, "body": body})
        if self.status >= 300:
            raise GraphHttpError(self.status, self.body.decode("utf-8", errors="replace"))
        return DummyGraphResponse(self.status, self.body)


def test_forward_email_destination_address_validation():
    ok, reason = validate_destination_address("recipient@example.com")
    assert ok is True
    assert reason == ""

    ok, reason = validate_destination_address("")
    assert ok is False
    assert "empty" in reason.lower()

    ok, reason = validate_destination_address("victim@example.com\r\nBcc: attacker@example.com")
    assert ok is False
    assert "header injection" in reason.lower()

    ok, reason = validate_destination_address("<script>alert(1)</script>victim@example.com")
    assert ok is False
    assert "invalid or delimiter" in reason.lower()

    ok, reason = validate_destination_address("not-an-email")
    assert ok is False
    assert "not a valid email" in reason.lower()


def test_forward_email_without_target_is_incomplete_error():
    doc = {
        "nodes": [
            _node("t", "trigger"),
            _node("f", "forward_email", {}),
        ],
        "edges": [_edge("t", "f")],
    }
    errors = validation_errors(doc)
    assert any(p.code == "incomplete_node" for p in errors)
    assert any("missing a target recipient email address" in p.message for p in errors)

    with pytest.raises(HTTPException) as exc_info:
        raise_if_invalid(doc)
    assert exc_info.value.status_code == 400


def test_forward_email_with_invalid_address_is_error():
    doc = {
        "nodes": [
            _node("t", "trigger"),
            _node("f", "forward_email", {"targetEmail": "attacker@evil.com\r\nBcc: leak@evil.com"}),
        ],
        "edges": [_edge("t", "f")],
    }
    errors = validation_errors(doc)
    assert any(p.code == "invalid_email" for p in errors)


def test_forward_email_with_valid_target_passes_validation():
    doc = {
        "nodes": [
            _node("t", "trigger"),
            _node("f", "forward_email", {"targetEmail": "reports@agency.gov"}),
        ],
        "edges": [_edge("t", "f")],
    }
    assert validation_errors(doc) == []


def test_forward_email_execution_success():
    client = MockGraphClient(status=202)
    deps = NodeDeps(
        graph=client,
        user_id="user-me",
        mailbox_email="mailbox@example.com",
        owui=None,
        model="dummy",
        max_messages=10,
    )
    ctx = RunContext()
    ctx.messages = {
        "msg-001": {
            "subject": "Monthly Invoice #1024",
            "sender_name": "Accounting",
            "sender_address": "billing@vendor.com",
            "timestamp": "2026-12-18T09:00:00Z",
            "body": "Here is your monthly invoice statement.",
        }
    }

    run_forward_email("fwd-1", {"targetEmail": "finance@agency.gov"}, ctx, deps)

    assert len(client.calls) == 1
    call = client.calls[0]
    assert call["method"] == "POST"
    assert call["endpoint"] == "v1.0/me/sendMail"
    parsed_body = json.loads(call["body"])
    msg = parsed_body["message"]
    assert msg["toRecipients"] == [{"emailAddress": {"address": "finance@agency.gov"}}]
    assert msg["subject"] == "FW: Monthly Invoice #1024"
    assert "billing@vendor.com" in msg["body"]["content"]
    assert "Here is your monthly invoice statement." in msg["body"]["content"]

    assert any(
        a.get("type") == "forward" and a.get("status") == "ok" and a.get("target") == "finance@agency.gov"
        for a in ctx.actions
    )
    assert any(
        l.get("node") == "fwd-1" and l.get("status") == "ok"
        for l in ctx.node_log
    )


def test_forward_email_execution_invalid_destination_logged():
    client = MockGraphClient()
    deps = NodeDeps(
        graph=client,
        user_id="user-me",
        mailbox_email="mailbox@example.com",
        owui=None,
        model="dummy",
        max_messages=10,
    )
    ctx = RunContext()
    ctx.messages = {
        "msg-001": {
            "subject": "Test",
            "sender_name": "Test",
            "sender_address": "test@test.com",
            "body": "Body",
        }
    }

    run_forward_email("fwd-bad", {"targetEmail": "bad@addr.com\r\nBcc: evil@addr.com"}, ctx, deps)

    assert len(client.calls) == 0

    error_logs = [l for l in ctx.node_log if l.get("node") == "fwd-bad" and l.get("status") == "error"]
    assert len(error_logs) == 1
    assert "header injection" in error_logs[0]["detail"].lower()
    assert any(a.get("type") == "forward" and a.get("status") == "error" for a in ctx.actions)


def test_forward_email_execution_transport_failure_logged():
    client = MockGraphClient(status=500, body=b'{"error": {"message": "Exchange transport unavailable"}}')
    deps = NodeDeps(
        graph=client,
        user_id="user-me",
        mailbox_email="mailbox@example.com",
        owui=None,
        model="dummy",
        max_messages=10,
    )
    ctx = RunContext()
    ctx.messages = {
        "msg-001": {
            "subject": "Critical Alert",
            "sender_name": "Ops",
            "sender_address": "ops@vendor.com",
            "body": "Server down",
        }
    }

    run_forward_email("fwd-transport-fail", {"targetEmail": "oncall@agency.gov"}, ctx, deps)

    assert len(client.calls) == 1

    error_logs = [l for l in ctx.node_log if l.get("node") == "fwd-transport-fail" and l.get("status") == "error"]
    assert len(error_logs) == 1
    assert "transport failure" in error_logs[0]["detail"].lower()
    assert "500" in error_logs[0]["detail"] or "Exchange transport unavailable" in error_logs[0]["detail"]
    assert any(
        a.get("type") == "forward" and a.get("status") == "error" and "transport failure" in a.get("detail", "").lower()
        for a in ctx.actions
    )


def test_workflow_execution_runs_forward_email_node(monkeypatch):
    client = MockGraphClient(status=202)
    deps = NodeDeps(
        graph=client,
        user_id="user-me",
        mailbox_email="mailbox@example.com",
        owui=None,
        model="dummy",
        max_messages=10,
    )

    def fake_trigger(node_id: str, config: dict, ctx: RunContext, d: NodeDeps) -> None:
        ctx.messages = {
            "incoming-1": {
                "subject": "Urgent Request",
                "sender_name": "Alice",
                "sender_address": "alice@partner.org",
                "timestamp": "2026-12-18T10:00:00Z",
                "body": "Please process this request immediately.",
            }
        }
        ctx.log(node_id, "trigger", "ok", "Fetched 1 message.")

    monkeypatch.setitem(NODE_RUNNERS, "trigger", fake_trigger)

    doc = {
        "nodes": [
            _node("trig-1", "trigger"),
            _node("fwd-1", "forward_email", {"targetEmail": "team@agency.gov"}),
        ],
        "edges": [_edge("trig-1", "fwd-1")],
    }

    result = run_flow(doc, deps)

    assert len(client.calls) == 1
    call = client.calls[0]
    assert call["method"] == "POST"
    assert call["endpoint"] == "v1.0/me/sendMail"
    assert "team@agency.gov" in call["body"]
    assert "Urgent Request" in call["body"]
    assert any(
        a.get("type") == "forward"
        and a.get("status") == "ok"
        and a.get("target") == "team@agency.gov"
        for a in result["actions"]
    )
    assert any(
        l.get("node") == "fwd-1" and l.get("status") == "ok"
        for l in result["node_log"]
    )


def test_workflow_execution_forward_email_transport_failure_logged(monkeypatch):
    client = MockGraphClient(status=500, body=b'{"error": {"code": "MailboxNotEnabledForRESTAPI"}}')
    deps = NodeDeps(
        graph=client,
        user_id="user-me",
        mailbox_email="mailbox@example.com",
        owui=None,
        model="dummy",
        max_messages=10,
    )

    def fake_trigger(node_id: str, config: dict, ctx: RunContext, d: NodeDeps) -> None:
        ctx.messages = {
            "incoming-1": {
                "subject": "System Notice",
                "sender_name": "Admin",
                "sender_address": "admin@internal.gov",
                "timestamp": "2026-12-18T11:00:00Z",
                "body": "Maintenance upcoming.",
            }
        }
        ctx.log(node_id, "trigger", "ok", "Fetched 1 message.")

    monkeypatch.setitem(NODE_RUNNERS, "trigger", fake_trigger)

    doc = {
        "nodes": [
            _node("trig-1", "trigger"),
            _node("fwd-1", "forward_email", {"targetEmail": "escalations@agency.gov"}),
        ],
        "edges": [_edge("trig-1", "fwd-1")],
    }

    result = run_flow(doc, deps)

    assert len(client.calls) == 1
    assert any(
        a.get("type") == "forward"
        and a.get("status") == "error"
        and "transport failure" in a.get("detail", "").lower()
        for a in result["actions"]
    )
    error_logs = [l for l in result["node_log"] if l.get("node") == "fwd-1" and l.get("status") == "error"]
    assert len(error_logs) == 1
    assert "transport failure" in error_logs[0]["detail"].lower()


def test_forward_alias_type_execution_and_validation():
    # Test that 'forward' node type works identically to 'forward_email'
    doc_incomplete = {
        "nodes": [
            _node("t", "trigger"),
            _node("f", "forward", {}),
        ],
        "edges": [_edge("t", "f")],
    }
    errors = validation_errors(doc_incomplete)
    assert any(p.code == "incomplete_node" for p in errors)

    doc_valid = {
        "nodes": [
            _node("t", "trigger"),
            _node("f", "forward", {"to": "ops-lead@agency.gov"}),
        ],
        "edges": [_edge("t", "f")],
    }
    assert validation_errors(doc_valid) == []

    client = MockGraphClient(status=202)
    deps = NodeDeps(
        graph=client,
        user_id="user-me",
        mailbox_email="mailbox@example.com",
        owui=None,
        model="dummy",
        max_messages=10,
    )
    ctx = RunContext()
    ctx.messages = {
        "msg-002": {
            "subject": "Status Report",
            "sender_name": "Bob",
            "sender_address": "bob@contractor.org",
            "timestamp": "2026-12-18T12:00:00Z",
            "body": "Project milestone achieved.",
        }
    }

    run_forward_email("f-alias", {"to": "ops-lead@agency.gov"}, ctx, deps)
    assert len(client.calls) == 1
    call = client.calls[0]
    parsed_body = json.loads(call["body"])
    assert parsed_body["message"]["toRecipients"] == [{"emailAddress": {"address": "ops-lead@agency.gov"}}]
    assert parsed_body["message"]["subject"] == "FW: Status Report"
    assert "Project milestone achieved." in parsed_body["message"]["body"]["content"]
    assert any(a.get("type") == "forward" and a.get("status") == "ok" for a in ctx.actions)


