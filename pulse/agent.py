"""The Product-Pulse agent, as a LangGraph state graph.

    load_history ─▶ health_check ─▶ evaluate ─▶ report ─┬─▶ notify ─▶ END
                                                         └──────────▶ END   (nothing to send)
"""

from __future__ import annotations

import asyncio
from typing import Any, TypedDict

from langgraph.graph import END, StateGraph

from . import history, notify, report
from .checks import CheckResult, check_all, now_iso
from .config import Config


class PulseState(TypedDict, total=False):
    config: Config
    send_alerts: bool
    previous: dict[str, dict]       # last recorded check per project
    results: list[CheckResult]
    changes: list[dict]             # status changes since the last run
    overall: str
    label: str
    report_content: str             # the Markdown report (same key as v0)
    outputs: dict[str, str]
    notifications: list[str]
    generated_at: str


def load_history_node(state: PulseState) -> dict[str, Any]:
    cfg = state["config"]
    rows = history.load(cfg.output_dir / "history.jsonl")
    return {"previous": history.last_status(rows)}


def health_check_node(state: PulseState) -> dict[str, Any]:
    results = asyncio.run(check_all(state["config"]))
    return {"results": results, "generated_at": now_iso()}


def evaluate_node(state: PulseState) -> dict[str, Any]:
    prev, changes = state.get("previous", {}), []
    for r in state["results"]:
        before = prev.get(r.project, {}).get("status")
        if before and before != r.status:
            changes.append({"project": r.project, "ts": r.checked_at, "from": before, "to": r.status, "summary": r.summary})
    overall, label = report.overall_label(state["results"])
    return {"changes": changes, "overall": overall, "label": label}


def report_node(state: PulseState) -> dict[str, Any]:
    cfg, results = state["config"], state["results"]
    rows = history.append(cfg.output_dir / "history.jsonl", results, cfg.history_days)
    outputs = report.write_all(cfg, results, rows, state["changes"], state["generated_at"])
    with open(outputs["report"], encoding="utf-8") as f:
        md = f.read()
    return {"outputs": outputs, "report_content": md}


def should_notify(state: PulseState) -> str:
    cfg = state["config"]
    if not state.get("send_alerts", True) or cfg.notify.on == "never":
        return "skip"
    if cfg.notify.on == "always" or state["changes"]:
        return "notify"
    return "skip"


def notify_node(state: PulseState) -> dict[str, Any]:
    cfg = state["config"]
    import json

    with open(state["outputs"]["json"], encoding="utf-8") as f:
        data = json.load(f)
    sent = notify.send(cfg, state["results"], state["changes"], data)
    return {"notifications": sent or ["No alert channels configured"]}


def build_graph():
    g = StateGraph(PulseState)
    g.add_node("load_history", load_history_node)
    g.add_node("health", health_check_node)
    g.add_node("evaluate", evaluate_node)
    g.add_node("reporter", report_node)
    g.add_node("notify", notify_node)
    g.set_entry_point("load_history")
    g.add_edge("load_history", "health")
    g.add_edge("health", "evaluate")
    g.add_edge("evaluate", "reporter")
    g.add_conditional_edges("reporter", should_notify, {"notify": "notify", "skip": END})
    g.add_edge("notify", END)
    return g.compile()


app = build_graph()


def run(cfg: Config, send_alerts: bool = True) -> PulseState:
    return app.invoke({"config": cfg, "send_alerts": send_alerts})
