"""Scheduler node (SIMULATED): describe when this flow *would* run automatically.

No background job is registered in the demo - the plan gates real scheduling
behind a later phase. This records the schedule so the UI can show it.
"""
from __future__ import annotations

from typing import Any

from app.engine.context import NodeDeps, RunContext

_FREQUENCIES = {"every_15_min", "hourly", "daily", "weekly"}


def _describe(frequency: str, time: str, day_of_week: str) -> str:
    if frequency == "every_15_min":
        return "every 15 minutes"
    if frequency == "hourly":
        return "hourly"
    if frequency == "weekly":
        return f"weekly on {day_of_week} at {time}"
    return f"daily at {time}"


def run_schedule_sim(node_id: str, config: dict[str, Any], ctx: RunContext, deps: NodeDeps) -> None:
    frequency = str(config.get("frequency") or "daily").strip().lower()
    if frequency not in _FREQUENCIES:
        frequency = "daily"
    time = str(config.get("time") or "08:00").strip() or "08:00"
    day_of_week = str(config.get("dayOfWeek") or "Monday").strip() or "Monday"

    description = _describe(frequency, time, day_of_week)
    ctx.schedule = {
        "frequency": frequency,
        "time": time if frequency in ("daily", "weekly") else None,
        "day_of_week": day_of_week if frequency == "weekly" else None,
        "description": description,
        "simulated": True,
    }
    ctx.log(node_id, "schedule", "ok", f"Would run this flow {description} (simulated).")
