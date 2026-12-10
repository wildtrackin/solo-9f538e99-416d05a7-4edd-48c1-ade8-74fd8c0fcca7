#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
配谐切馈台 HTTP 服务（Python 标准库，无第三方依赖）。

启动：
  python3 station/server.py --host 0.0.0.0 --port 8080 \
      --state /var/lib/feed-station/state.json
环境变量：
  STATION_HOST / STATION_PORT / STATION_STATE
  CAVITY_SOLVER_BIN（C++ 求解器路径）
  CAVITY_CACHE_DIR（求解结果缓存目录）

接口：
  GET  /health        存活与版本
  GET  /api/state     读取持久化状态
  POST /api/command   执行状态机命令（JSON，见 samples/scenario.json / README）
  POST /api/evaluate 仅评估给定 columns（不改变状态）
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from feed_station import FeedStation, SolverClient, default_solver_bin  # noqa: E402

VERSION = "feed-station 1.0.0 (GSB solo-baseline-e6ae3a29)"


def build_station(args: argparse.Namespace) -> FeedStation:
    solver = SolverClient(bin_path=args.solver_bin or default_solver_bin(),
                          cache_dir=args.cache_dir)
    return FeedStation(state_path=args.state, solver=solver)


def make_handler(station: FeedStation) -> type:
    class Handler(BaseHTTPRequestHandler):
        server_version = "FeedStation/1.0"

        def log_message(self, fmt, *args):  # 简洁日志到 stderr
            sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), fmt % args))

        def _send_json(self, code: int, obj: dict) -> None:
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path in ("/health", "/api/health"):
                self._send_json(200, {"ok": True, "service": "feed-station",
                                      "version": VERSION,
                                      "state": station.public_state()})
            elif path == "/api/state":
                self._send_json(200, {"ok": True, "state": station.public_state()})
            elif path in ("/", "/index.html"):
                self._send_json(200, {
                    "service": "配谐切馈台", "version": VERSION,
                    "endpoints": ["GET /health", "GET /api/state",
                                  "POST /api/command", "POST /api/evaluate"],
                    "commands": ["reset", "configure", "open_feed", "retract_feed",
                                 "add_column", "move_column", "remove_column",
                                 "evaluate", "get_state"],
                    "sample": "samples/scenario.json"})
            else:
                self._send_json(404, {"ok": False, "error": f"未知路径 {path}"})

        def do_POST(self):  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path not in ("/api/command", "/api/evaluate"):
                self._send_json(404, {"ok": False, "error": f"未知路径 {path}"})
                return
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0 or length > 4 * 1024 * 1024:
                self._send_json(400, {"ok": False, "accepted": False,
                                      "error": "请求体为空或超过 4MiB"})
                return
            raw = self.rfile.read(length)
            try:
                cmd = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as e:
                self._send_json(400, {"ok": False, "accepted": False,
                                      "error": f"请求体不是合法 JSON：{e}"})
                return
            if path == "/api/evaluate":
                cmd = {"cmd": "evaluate", "columns": cmd.get("columns", [])}
            resp = station.command(cmd)
            code = int(resp.pop("http_status", 200) or 200)
            # 规则级驳回仍返回 200（台架执行了命令并给出驳回结论）；协议错误 4xx
            self._send_json(code, resp)

    return Handler


def main() -> int:
    ap = argparse.ArgumentParser(description="配谐切馈台 HTTP 服务")
    ap.add_argument("--host", default=os.environ.get("STATION_HOST", "0.0.0.0"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("STATION_PORT", "8080")))
    ap.add_argument("--state", default=os.environ.get(
        "STATION_STATE", os.path.join(os.getcwd(), ".feed-station-state.json")))
    ap.add_argument("--solver-bin", default=os.environ.get("CAVITY_SOLVER_BIN"))
    ap.add_argument("--cache-dir", default=os.environ.get("CAVITY_CACHE_DIR"))
    args = ap.parse_args()

    station = build_station(args)
    httpd = ThreadingHTTPServer((args.host, args.port), make_handler(station))
    sys.stderr.write(f"[feed-station] {VERSION}\n")
    sys.stderr.write(f"[feed-station] listening on http://{args.host}:{args.port} "
                     f"state={args.state} solver={station.solver.bin}\n")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        sys.stderr.write("\n[feed-station] shutting down\n")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
