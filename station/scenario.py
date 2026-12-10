#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
规定动作序列执行器：按 samples/scenario.json 的锚点脚本驱动任意具备
`command(dict) -> dict` 接口的台架（进程内 FeedStation 或 HTTP 客户端）。

输出逐步记录（含每步评估的 40/80 格数值与决策），供自测与复现脚本使用。
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLE_PATH = os.path.join(REPO_ROOT, "samples", "scenario.json")


def load_sample(path: str = SAMPLE_PATH) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def script_commands(sample: Dict[str, Any]) -> List[Dict[str, Any]]:
    """从样本的 steps 展开为有序命令列表（S0 reset + 各步 commands/command）。"""
    cmds: List[Dict[str, Any]] = []
    for step in sample["steps"]:
        if step["id"] == "S0-initial":
            cmds.append({"cmd": "reset"})
            continue
        if "commands" in step:
            cmds.extend(step["commands"])
        elif "command" in step:
            cmds.append(step["command"])
    return cmds


def execute_script(station: Any, sample: Dict[str, Any] | None = None,
                   progress=None) -> List[Dict[str, Any]]:
    sample = sample or load_sample()
    records: List[Dict[str, Any]] = []
    for i, cmd in enumerate(script_commands(sample)):
        resp = station.command(cmd)
        rec = {"index": i, "cmd": cmd, "response": resp}
        records.append(rec)
        if progress:
            progress(i, cmd, resp)
    return records


def summarize_trace(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    """从执行记录提取关键决策与细格测量，便于写报告/断言。"""
    out: Dict[str, Any] = {"decisions": [], "fine": {}}
    for rec in records:
        resp = rec["response"]
        out["decisions"].append({
            "index": rec["index"],
            "cmd": rec["cmd"].get("cmd"),
            "accepted": resp.get("accepted"),
            "decision": resp.get("decision"),
            "reason": resp.get("reason"),
            "active_needle": (resp.get("state") or {}).get("active_needle"),
            "feed": (resp.get("state") or {}).get("feed"),
            "columns": (resp.get("state") or {}).get("columns"),
        })
        ev = resp.get("evaluation")
        if ev and ev.get("fine"):
            cols = rec["cmd"].get("columns")
            key = json.dumps(cols, sort_keys=True, ensure_ascii=False) if cols is not None else rec["cmd"].get("cmd")
            out["fine"][key] = ev["fine"]
            out["convergence"] = ev.get("convergence")
            out["criteria"] = ev.get("criteria")
    return out


if __name__ == "__main__":
    # 直接对进程内台架跑一遍并打印轨迹（便于快速复现/排障）。
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from feed_station import FeedStation, SolverClient

    state = os.path.join(REPO_ROOT, "reports", ".dev-station-state.json")
    cache = os.path.join(REPO_ROOT, "reports", ".dev-cache")
    st = FeedStation(state, SolverClient(cache_dir=cache))
    trace = execute_script(st)
    print(json.dumps(summarize_trace(trace), ensure_ascii=False, indent=2))
