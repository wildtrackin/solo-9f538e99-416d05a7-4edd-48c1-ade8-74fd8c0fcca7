#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
对已启动的切馈台（HTTP）执行规定动作序列并打印轨迹。
用法：python3 scripts/scenario_client.py [base_url] [--out trace.json]
默认 base_url=http://127.0.0.1:8080（Docker Compose 映射后可用
http://127.0.0.1:18080）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
import urllib.error

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO_ROOT, "station"))

from scenario import execute_script, summarize_trace, load_sample  # noqa: E402


class HttpStation:
    def __init__(self, base_url: str, timeout: int = 240):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def command(self, cmd: dict) -> dict:
        data = json.dumps(cmd, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            self.base_url + "/api/command", data=data,
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            try:
                return json.loads(body)
            except json.JSONDecodeError:
                return {"ok": False, "accepted": False, "error": f"HTTP {e.code}: {body}"}


def wait_health(base_url: str, tries: int = 60, delay: float = 1.0) -> None:
    import time
    last = None
    for _ in range(tries):
        try:
            with urllib.request.urlopen(base_url + "/health", timeout=5) as r:
                if r.status == 200:
                    return
        except Exception as e:  # noqa: BLE001
            last = e
        time.sleep(delay)
    raise RuntimeError(f"台架健康检查失败：{last}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("base_url", nargs="?", default=os.environ.get("STATION_URL", "http://127.0.0.1:8080"))
    ap.add_argument("--out", default=None, help="轨迹 JSON 输出路径")
    args = ap.parse_args()

    wait_health(args.base_url)
    station = HttpStation(args.base_url)
    trace = execute_script(station, load_sample())
    summary = summarize_trace(trace)
    text = json.dumps(summary, ensure_ascii=False, indent=2)
    print(text)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump({"trace": trace, "summary": summary}, f, ensure_ascii=False, indent=2)
    # 以 S4 驳回且保旧态为成功判据之一
    last_cfg = [r for r in trace if r["cmd"].get("cmd") == "configure"][-1]
    ok = (last_cfg["response"].get("accepted") is False and
          (last_cfg["response"].get("state") or {}).get("active_needle") == "A")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
