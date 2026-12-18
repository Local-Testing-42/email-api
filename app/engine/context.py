"""Shared run context + node dependencies for the dry-run engine."""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any

from sqlmodel import Session

from core.graph.client import GraphClient
from core.litellm.client import LiteLLMClient
from core.owui.client import OwuiCompletions


@dataclass
class NodeDeps:
    graph: GraphClient
    user_id: str
    mailbox_email: str
    owui: OwuiCompletions
    model: str
    max_messages: int
    litellm: LiteLLMClient | None = None
    litellm_default_model: str = ""
    litellm_embedding_model: str = ""
    reply_templates: dict[str, dict[str, str]] = field(default_factory=dict)
    classification_templates: dict[str, dict[str, str]] = field(default_factory=dict)
    db: Session | None = None
    mailbox_id: int | None = None
    owner_email: str = ""
    bindings: dict[str, Any] = field(default_factory=dict)


@dataclass
class RunContext:
    messages: dict[str, dict[str, Any]] = field(default_factory=dict)
    classifications: dict[str, dict[str, Any]] = field(default_factory=dict)
    digest: str | None = None
    rag_index: dict[str, Any] | None = None
    chat_responses: list[dict[str, Any]] = field(default_factory=list)
    schedule: dict[str, Any] | None = None
    actions: list[dict[str, Any]] = field(default_factory=list)
    node_log: list[dict[str, Any]] = field(default_factory=list)
    node_io: dict[str, dict[str, Any]] = field(default_factory=dict)
    parallel_forks: list[dict[str, Any]] = field(default_factory=list)
    tool_invocations: list[dict[str, Any]] = field(default_factory=list)
    loop: dict[str, Any] | None = None
    loop_runs: list[dict[str, Any]] = field(default_factory=list)

    def log(self, node_id: str, node_type: str, status: str, detail: str) -> None:
        self.node_log.append(
            {"node": node_id, "type": node_type, "status": status, "detail": detail}
        )

    def clone(self) -> RunContext:
        return RunContext(
            messages=copy.deepcopy(self.messages),
            classifications=copy.deepcopy(self.classifications),
            digest=self.digest,
            rag_index=copy.deepcopy(self.rag_index),
            chat_responses=copy.deepcopy(self.chat_responses),
            schedule=copy.deepcopy(self.schedule),
            actions=copy.deepcopy(self.actions),
            node_log=[],
            node_io={},
            parallel_forks=[],
            tool_invocations=[],
            loop=None,
            loop_runs=[],
        )

    def merge_from(self, other: RunContext) -> None:
        for mid, row in other.messages.items():
            if mid not in self.messages:
                self.messages[mid] = row
        for mid, row in other.classifications.items():
            self.classifications[mid] = row
        if self.digest is None and other.digest is not None:
            self.digest = other.digest
        if self.rag_index is None and other.rag_index is not None:
            self.rag_index = other.rag_index
        if self.schedule is None and other.schedule is not None:
            self.schedule = other.schedule
        self.chat_responses.extend(other.chat_responses)
        self.actions.extend(other.actions)
        self.node_log.extend(other.node_log)
        self.node_io.update(other.node_io)
        self.parallel_forks.extend(other.parallel_forks)
        self.tool_invocations.extend(other.tool_invocations)
        self.loop_runs.extend(other.loop_runs)
        if other.loop is not None:
            self.loop = other.loop

    def snapshot_for_type(self, node_type: str) -> dict[str, Any]:
        if node_type in ("trigger", "schedule"):
            return {"messages": len(self.messages)}
        if node_type == "filter":
            return {"messages": _msg_summary(self.messages)}
        if node_type in ("classify", "summarize", "file", "embed_rag", "forward", "forward_email"):
            return {"messages": _msg_summary(self.messages)}
        if node_type == "reply":
            return {
                "messages": _msg_summary(self.messages),
                "classifications": list(self.classifications.keys()),
            }
        if node_type in ("chat_bot", "ai"):
            return {
                "messages": _msg_summary(self.messages),
                "digest": self.digest,
                "rag_index": self.rag_index,
            }
        if node_type in ("llm_model", "tool_mailbox_search", "tool_get_message", "tool_list_folders"):
            return {"resource": node_type}
        if node_type == "parallel":
            return {"messages": len(self.messages)}
        if node_type == "join":
            return {"messages": len(self.messages)}
        if node_type == "loop":
            return {
                "messages": len(self.messages),
                "classifications": len(self.classifications),
                "actions": len(self.actions),
                "chat_responses": len(self.chat_responses),
            }
        return {"messages": len(self.messages)}

    def output_for_type(self, node_type: str, before: dict[str, Any]) -> dict[str, Any]:
        if node_type == "trigger":
            return {"messages": _msg_summary(self.messages), "count": len(self.messages)}
        if node_type == "filter":
            return {"messages": _msg_summary(self.messages), "count": len(self.messages)}
        if node_type == "classify":
            return {"classifications": copy.deepcopy(self.classifications)}
        if node_type == "summarize":
            return {"digest": self.digest}
        if node_type in ("file", "reply", "forward", "forward_email"):
            recent = [a for a in self.actions if a.get("type") in ("file", "reply", "forward", "forward_email")]
            return {"actions": recent[-20:]}
        if node_type == "embed_rag":
            return {"rag_index": self.rag_index}
        if node_type in ("chat_bot", "ai"):
            responses = self.chat_responses[-3:]
            usage = None
            if responses:
                usage = responses[-1].get("usage")
            return {
                "chat_responses": responses,
                "tool_invocations": self.tool_invocations[-10:],
                "usage": usage,
            }
        if node_type == "llm_model":
            return {"bound": True}
        if node_type.startswith("tool_"):
            return {"tool_ready": True}
        if node_type == "schedule":
            return {"schedule": self.schedule}
        if node_type == "parallel":
            return {"forked": True, "input_messages": before.get("messages")}
        if node_type == "join":
            return {"merged_messages": len(self.messages), "merged": True}
        if node_type == "loop":
            run = self.loop_runs[-1] if self.loop_runs else None
            return {
                "loop_run": run,
                "messages": len(self.messages),
                "done": True,
            }
        return {}


def _msg_summary(messages: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for mid, row in list(messages.items())[:30]:
        out.append({
            "id": mid,
            "subject": row.get("subject") or "",
            "from": row.get("sender_name") or row.get("sender_address") or "",
        })
    return out
