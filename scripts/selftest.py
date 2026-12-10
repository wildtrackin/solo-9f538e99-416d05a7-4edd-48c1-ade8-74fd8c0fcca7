#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
GSB 射频腔配谐切馈台 —— 一键自测 / 复现脚本。

职责：
  1. 构建 C++ 台架求解库（cavity-solve / libcavity_bench.so）；
  2. 直接调用 C++ 求解器，核对题给锚点（含公差 ±0.03 / ±0.1 / ±6e-3）、
     40/80 阶格 λ 相对差 ≤1%、求解器峰值 RSS < 32 MiB；
  3. 以进程内状态机执行 samples/scenario.json 的完整规定序列，
     校验开馈选 B、移 0.45 留 B（A=0.483/B=0.372）、移 0.35 切 A、
     添 0.65 因模距 8.16<Δ=12 驳回并保旧态；
  4. 启动 HTTP 切馈台，跑同一序列，并重启进程验证状态可读；
  5. 非法配置电池（超柱数/ε 越界/越界/重叠/含针）全部驳回；
  6. 把必要验证结果写入 <repo>/reports/validation-report.{json,md}。

输出目录：
  --outdir DIR   指定私有临时工作目录（逐例输出、缓存、HTTP 状态等）；
  缺省时用 mktemp 风格目录 /tmp/solo-check.XXXXXXXX，并在结束后清理
  （--keep 保留；显式传入 --outdir 时默认保留该目录）。
  --report-dir  指定报告目录，默认 <repo>/reports。
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import resource
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import datetime

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "station"))

from feed_station import FeedStation, SolverClient  # noqa: E402
from scenario import execute_script, summarize_trace, load_sample  # noqa: E402

SAMPLE = load_sample()
TOL = SAMPLE["tolerances"]
LIMITS = SAMPLE["limits"]
C65 = {"cx": 0.65, "cy": 0.5, "eps": 9.0}
C45 = {"cx": 0.45, "cy": 0.5, "eps": 9.0}
C35 = {"cx": 0.35, "cy": 0.5, "eps": 9.0}
C65B = {"cx": 0.65, "cy": 0.5, "eps": 9.0}

CHECKS: list[dict] = []
ARTIFACTS: dict = {}


def check(name: str, ok: bool, detail: str, *, expected=None, actual=None,
          tol=None, group: str = "general") -> bool:
    rec = {"group": group, "name": name, "pass": bool(ok), "detail": detail,
           "expected": expected, "actual": actual, "tol": tol}
    CHECKS.append(rec)
    flag = "PASS" if ok else "FAIL"
    print(f"[{flag}] ({group}) {name} — {detail}", flush=True)
    return bool(ok)


def free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


def run_cli(cfg: dict, bin_path: str, timeout: int = 240) -> dict:
    proc = subprocess.run([bin_path], input=json.dumps(cfg), text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=timeout, cwd=REPO)
    if proc.returncode != 0:
        raise RuntimeError(f"cavity-solve 退出 {proc.returncode}: {proc.stderr}\n{proc.stdout}")
    return json.loads(proc.stdout)


def wait_http(base: str, timeout_s: float = 40.0) -> None:
    t0 = time.time()
    last = None
    while time.time() - t0 < timeout_s:
        try:
            with urllib.request.urlopen(base + "/health", timeout=5) as r:
                if r.status == 200:
                    return
        except Exception as e:  # noqa: BLE001
            last = e
        time.sleep(0.5)
    raise RuntimeError(f"HTTP 台架未就绪: {last}")


def http_get(path: str, base: str) -> dict:
    with urllib.request.urlopen(base + path, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


class HttpStation:
    def __init__(self, base: str):
        self.base = base.rstrip("/")

    def command(self, cmd: dict) -> dict:
        data = json.dumps(cmd, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(self.base + "/api/command", data=data,
                                      headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=300) as r:
            return json.loads(r.read().decode("utf-8"))


# ---------------------------------------------------------------------------
def build_all(bin_path: str) -> None:
    print("== 1/6 构建 C++ 台架 ==", flush=True)
    proc = subprocess.run(["make", "-C", REPO, "all"], text=True,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600)
    ARTIFACTS["make_tail"] = "\n".join(proc.stdout.splitlines()[-12:])
    if proc.returncode != 0:
        print(proc.stdout[-4000:])
        raise RuntimeError("make all 失败")
    check("build-cli", os.path.exists(bin_path) and os.access(bin_path, os.X_OK),
          f"CLI 存在且可执行：{bin_path}", group="build")
    so = os.path.join(REPO, "solver", "build", "libcavity_bench.so")
    check("build-lib", os.path.exists(so), f"共享库存在：{so}", group="build")
    probe = os.path.join(REPO, "solver", "build", "probe")
    check("build-probe", os.path.exists(probe), "锚点比对工具 probe 已构建", group="build")
    abi = os.path.join(REPO, "solver", "build", "abi-demo")
    abi_ok = os.path.exists(abi)
    abi_out = ""
    if abi_ok:
        p = subprocess.run([abi], text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
        abi_out = p.stdout
        abi_ok = p.returncode == 0 and '"ok":true' in p.stdout and "cavity-bench" in p.stdout
    check("build-abi-demo", abi_ok,
          "C ABI 示例 abi-demo 构建并调用 libcavity_bench.so 成功" if abi_ok
          else f"abi-demo 失败：{abi_out[-300:]}", group="build")


def anchor_checks(outdir: str, bin_path: str) -> dict:
    print("== 2/6 题给锚点数值核对（直接调用 C++ 求解库，40/80 格）==", flush=True)
    cdir = os.path.join(outdir, "cases")
    os.makedirs(cdir, exist_ok=True)
    results = {}

    def case(key, cfg):
        r = run_cli(cfg, bin_path)
        with open(os.path.join(cdir, key + ".json"), "w", encoding="utf-8") as f:
            json.dump({"config": cfg, "result": r}, f, ensure_ascii=False, indent=2)
        results[key] = r
        return r

    r65_80 = case("c1_x0.65_N80", {"N": 80, "columns": [C65]})
    r65_40 = case("c1_x0.65_N40", {"N": 40, "columns": [C65]})
    r45_80 = case("c2_x0.45_N80", {"N": 80, "columns": [C45]})
    r35_80 = case("c3_x0.35_N80", {"N": 80, "columns": [C35]})
    r2_80 = case("c4_two_N80", {"N": 80, "columns": [C35, C65B]})

    # S1 锚点（公差顺序 λ1 ±0.03、gap ±0.1、κ ±6e-3）
    check("S1-lambda1", abs(r65_80["lambda1"] - 7.99) <= TOL["lambda1"],
          f"λ1={r65_80['lambda1']:.4f} vs 参考 7.99（±{TOL['lambda1']}）",
          expected=7.99, actual=r65_80["lambda1"], tol=TOL["lambda1"], group="anchors")
    check("S1-gap", abs(r65_80["gap"] - 24.6) <= TOL["gap"],
          f"λ2−λ1={r65_80['gap']:.4f} vs 参考 24.6（±{TOL['gap']}）",
          expected=24.6, actual=r65_80["gap"], tol=TOL["gap"], group="anchors")
    check("S1-kappaB", abs(r65_80["kappaB"] - 0.678) <= TOL["kappa"],
          f"κB={r65_80['kappaB']:.5f} vs 参考 0.678（±{TOL['kappa']}）；κA={r65_80['kappaA']:.4f}",
          expected=0.678, actual=r65_80["kappaB"], tol=TOL["kappa"], group="anchors")

    # 40/80 收敛门
    rel = abs(r65_80["lambda1"] - r65_40["lambda1"]) / abs(r65_80["lambda1"])
    check("grid-convergence-40-80", rel <= 0.01,
          f"λ1(N40)={r65_40['lambda1']:.4f} λ1(N80)={r65_80['lambda1']:.4f} 相对差={rel:.3%} ≤1%",
          expected=0.01, actual=rel, tol=None, group="grids")

    # S2 锚点：0.45 处 A=0.483、B=0.372
    check("S2-kappaA", abs(r45_80["kappaA"] - 0.483) <= TOL["kappa"],
          f"κA={r45_80['kappaA']:.5f} vs 参考 0.483（±{TOL['kappa']}）",
          expected=0.483, actual=r45_80["kappaA"], tol=TOL["kappa"], group="anchors")
    check("S2-kappaB", abs(r45_80["kappaB"] - 0.372) <= TOL["kappa"],
          f"κB={r45_80['kappaB']:.5f} vs 参考 0.372（±{TOL['kappa']}）",
          expected=0.372, actual=r45_80["kappaB"], tol=TOL["kappa"], group="anchors")
    check("S2-B-still-qualifies", r45_80["kappaB"] >= LIMITS["kappa0"],
          f"0.45 处在用针 B κ={r45_80['kappaB']:.4f} ≥ κ0={LIMITS['kappa0']:g} → 留用 B",
          actual=r45_80["kappaB"], expected=LIMITS["kappa0"], group="decisions")

    # S3：0.35 处 B 失配、A 达标
    check("S3-B-mismatch", r35_80["kappaB"] < LIMITS["kappa0"],
          f"0.35 处 B κ={r35_80['kappaB']:.4f} < κ0={LIMITS['kappa0']:g}（失配）",
          actual=r35_80["kappaB"], expected=LIMITS["kappa0"], group="decisions")
    check("S3-A-qualifies", r35_80["kappaA"] >= LIMITS["kappa0"],
          f"0.35 处备针 A κ={r35_80['kappaA']:.4f} ≥ κ0 → 切 A",
          actual=r35_80["kappaA"], expected=LIMITS["kappa0"], group="decisions")

    # S4：双柱模距 8.16（题面驳回依据），< Δ=12；λ1 仍 ≤ Λ
    check("S4-gap-anchor", abs(r2_80["gap"] - 8.16) <= TOL["gap"],
          f"双柱模距={r2_80['gap']:.4f} vs 题面 8.16（±{TOL['gap']}）；λ1={r2_80['lambda1']:.4f}",
          expected=8.16, actual=r2_80["gap"], tol=TOL["gap"], group="anchors")
    check("S4-gap-below-Delta", r2_80["gap"] < LIMITS["Delta"],
          f"双柱模距 {r2_80['gap']:.3f} < Δ={LIMITS['Delta']:g} → 混模驳回成立",
          actual=r2_80["gap"], expected=LIMITS["Delta"], group="decisions")
    check("S4-lambda1-within-Lambda", r2_80["lambda1"] <= LIMITS["Lambda"],
          f"双柱 λ1={r2_80['lambda1']:.4f} ≤ Λ={LIMITS['Lambda']:g}（驳回仅因模距）",
          actual=r2_80["lambda1"], expected=LIMITS["Lambda"], group="decisions")

    # 内存门：CLI 进程 VmHWM 峰值 < 32 MiB（32768 KiB），并用 wait4 rusage 独立复测
    max_rss = max(int(r.get("rss_kb", 0)) for r in results.values())
    w4_rss, w4_json_rss = measure_solver_rss(bin_path, {"N": 80, "columns": [C35, C65B]})
    mem_ok = max_rss < 32768 and w4_rss < 32768
    check("memory-32MiB", mem_ok,
          f"C++ 求解器峰值 RSS：/proc VmHWM max={max_rss} KiB（≈{max_rss/1024:.1f} MiB）；"
          f"wait4 ru_maxrss={w4_rss} KiB（JSON rss_kb={w4_json_rss}）；门限 32768 KiB / 32 MiB",
          expected=32768, actual=max(max_rss, w4_rss), group="memory")
    ARTIFACTS["anchor_results"] = results
    ARTIFACTS["max_rss_kb"] = max_rss
    ARTIFACTS["wait4_maxrss_kb"] = w4_rss
    return results


def measure_solver_rss(bin_path: str, cfg: dict) -> tuple[int, int]:
    """用 os.wait4 取得单个求解器子进程的 ru_maxrss（KiB），独立于进程自报。"""
    import os as _os
    out = tempfile.TemporaryFile(mode="w+b")
    err = tempfile.TemporaryFile(mode="w+b")
    p = subprocess.Popen([bin_path], stdin=subprocess.PIPE, stdout=out, stderr=err)
    p.stdin.write(json.dumps(cfg).encode("utf-8"))
    p.stdin.close()
    _, status, ru = _os.wait4(p.pid, 0)
    code = _os.waitstatus_to_exitcode(status)
    out.seek(0)
    try:
        data = json.loads(out.read().decode("utf-8"))
    except Exception:
        data = {}
    err.seek(0)
    if code != 0:
        raise RuntimeError(f"内存复测求解器退出 {code}: {err.read().decode('utf-8', 'replace')[:500]}")
    return int(ru.ru_maxrss), int(data.get("rss_kb", 0))


def assert_scenario_records(records: list, tag: str) -> dict:
    """对一次场景执行（进程内或 HTTP）做关键决策断言，返回摘要。"""
    summ = summarize_trace(records)
    open_resp = [r["response"] for r in records if r["cmd"].get("cmd") == "open_feed"][0]
    cfg_resps = [r["response"] for r in records if r["cmd"].get("cmd") == "configure"]
    r_cfg1, r_cfg2, r_cfg3, r_cfg4 = cfg_resps[0], cfg_resps[1], cfg_resps[2], cfg_resps[3]

    check(f"{tag}-S1-config-stored", r_cfg1["accepted"] and
          r_cfg1["decision"] == "stored-direct",
          f"0.65 退馈态合法改配直存（decision={r_cfg1['decision']}）", group="scenario")
    st_open = open_resp.get("state", {})
    ev_open = open_resp.get("evaluation", {}).get("fine", {})
    check(f"{tag}-S1-open-B", open_resp["accepted"] and st_open.get("feed") == "on" and
          st_open.get("active_needle") == "B",
          f"开馈成功并投 B：feed={st_open.get('feed')} needle={st_open.get('active_needle')} "
          f"κB={ev_open.get('kappaB'):.4f} λ1={ev_open.get('lambda1'):.3f} gap={ev_open.get('gap'):.3f}",
          group="scenario")
    check(f"{tag}-S1-open-numbers",
          abs(ev_open.get("lambda1", 0) - 7.99) <= TOL["lambda1"] and
          abs(ev_open.get("gap", 0) - 24.6) <= TOL["gap"] and
          abs(ev_open.get("kappaB", 0) - 0.678) <= TOL["kappa"],
          "开馈评估数值在锚点公差内", group="scenario")

    st2 = r_cfg2.get("state", {})
    ev2 = r_cfg2.get("evaluation", {}).get("fine", {})
    check(f"{tag}-S2-keep-B", r_cfg2["accepted"] and r_cfg2["decision"] == "keep-current" and
          st2.get("active_needle") == "B",
          f"移 0.45 留 B（decision={r_cfg2['decision']}）；κB={ev2.get('kappaB'):.4f} κA={ev2.get('kappaA'):.4f}",
          group="scenario")
    check(f"{tag}-S2-numbers",
          abs(ev2.get("kappaA", 0) - 0.483) <= TOL["kappa"] and
          abs(ev2.get("kappaB", 0) - 0.372) <= TOL["kappa"],
          f"0.45 锚点 κA=0.483/κB=0.372 命中公差", group="scenario")

    st3 = r_cfg3.get("state", {})
    check(f"{tag}-S3-switch-A", r_cfg3["accepted"] and r_cfg3["decision"] == "switch" and
          st3.get("active_needle") == "A",
          f"移 0.35 切 A（decision={r_cfg3['decision']}）；{r_cfg3.get('reason','')}",
          group="scenario")

    st4 = r_cfg4.get("state", {})
    ev4 = r_cfg4.get("evaluation", {}).get("fine", {})
    preserved_cols = st4.get("columns")
    check(f"{tag}-S4-rejected", (not r_cfg4["accepted"]) and
          r_cfg4["decision"].startswith("reject"),
          f"添 0.65 被驳回（decision={r_cfg4['decision']}）：{r_cfg4.get('reason')}",
          group="scenario")
    check(f"{tag}-S4-preserve-state",
          st4.get("feed") == "on" and st4.get("active_needle") == "A" and
          len(preserved_cols or []) == 1 and
          abs(preserved_cols[0]["cx"] - 0.35) < 1e-9 and
          abs(preserved_cols[0]["cy"] - 0.5) < 1e-9 and
          abs(preserved_cols[0]["eps"] - 9.0) < 1e-9,
          f"驳回保旧态：columns={preserved_cols} feed={st4.get('feed')} needle={st4.get('active_needle')}",
          group="scenario")
    check(f"{tag}-S4-gap-8.16", abs(ev4.get("gap", 0) - 8.16) <= TOL["gap"],
          f"驳回依据细格模距 gap={ev4.get('gap'):.4f} ≈ 8.16（±{TOL['gap']}）",
          group="scenario")
    return summ


def inprocess_phase(outdir: str, bin_path: str) -> list:
    print("== 3/6 进程内状态机完整序列 ==", flush=True)
    state_path = os.path.join(outdir, "station-state.json")
    cache_dir = os.path.join(outdir, "cache-inproc")
    station = FeedStation(state_path, SolverClient(bin_path=bin_path, cache_dir=cache_dir))
    records = execute_script(station)
    with open(os.path.join(outdir, "trace-inproc.json"), "w", encoding="utf-8") as f:
        json.dump(records, f, ensure_ascii=False, indent=2)
    assert_scenario_records(records, "inproc")

    # 重启可读：用同一状态文件新建台架实例
    station2 = FeedStation(state_path, SolverClient(bin_path=bin_path, cache_dir=cache_dir))
    st = station2.public_state()
    check("inproc-restart-readable",
          st["feed"] == "on" and st["active_needle"] == "A" and
          len(st["columns"]) == 1 and abs(st["columns"][0]["cx"] - 0.35) < 1e-9 and
          len(station2.state.get("history", [])) == 6,
          f"重建实例后状态可读：feed={st['feed']} needle={st['active_needle']} "
          f"cols={st['columns']} history={len(station2.state.get('history', []))}",
          group="persistence")
    return records


def illegal_phase(outdir: str, bin_path: str) -> None:
    print("== 4/6 非法配置电池（必须全部驳回且不改状态）==", flush=True)
    state_path = os.path.join(outdir, "illegal-state.json")
    station = FeedStation(state_path,
                          SolverClient(bin_path=bin_path, cache_dir=os.path.join(outdir, "cache-illegal")))
    station.command({"cmd": "reset"})
    for case in SAMPLE["illegal_cases"]:
        resp = station.command({"cmd": "configure", "columns": case["columns"]})
        ok = (not resp.get("accepted")) and resp.get("decision") in (
            "illegal", "reject", "reject-criteria", "reject-mismatch",
            "reject-out-of-tolerance")
        check("illegal:" + case["name"], ok,
              f"期望驳回；实际 accepted={resp.get('accepted')} decision={resp.get('decision')} "
              f"reason={resp.get('reason')}", group="illegal")
    st = station.public_state()
    check("illegal-state-unchanged", st["columns"] == [] and st["feed"] == "retracted",
          f"全部非法命令后状态保持初态：{st['columns']} {st['feed']}", group="illegal")


def alias_phase(outdir: str, bin_path: str) -> None:
    print("== 4b/6 字段别名兼容（x/y/epsilon/side）==", flush=True)
    state_path = os.path.join(outdir, "alias-state.json")
    station = FeedStation(state_path,
                           SolverClient(bin_path=bin_path, cache_dir=os.path.join(outdir, "cache-alias")))
    station.command({"cmd": "reset"})
    # 题目用“中心 x,y”表述；接口同时接受 x/y/epsilon 别名与 side 全长。
    resp = station.command({"cmd": "configure", "columns": [
        {"x": 0.65, "y": 0.5, "epsilon": 9.0, "side": 0.2}]})
    cols = (resp.get("state") or {}).get("columns")
    ok = (resp.get("accepted") and resp.get("decision") == "stored-direct" and
          cols == [{"cx": 0.65, "cy": 0.5, "eps": 9.0}])
    check("alias-xy-epsilon-side", ok,
          f"别名归一化后持久化：{cols}（accepted={resp.get('accepted')}, {resp.get('decision')}）",
          group="api-compat")


@contextlib.contextmanager
def spawn_server(outdir: str, bin_path: str, tag: str, state_path: str | None = None):
    port = free_port()
    if state_path is None:
        state_path = os.path.join(outdir, f"http-state-{tag}.json")
    cache_dir = os.path.join(outdir, f"cache-http-{tag}")
    log = open(os.path.join(outdir, f"server-{tag}.log"), "w", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, os.path.join(REPO, "station", "server.py"),
         "--host", "127.0.0.1", "--port", str(port),
         "--state", state_path, "--cache-dir", cache_dir,
         "--solver-bin", bin_path],
        stdout=log, stderr=subprocess.STDOUT, cwd=REPO)
    base = f"http://127.0.0.1:{port}"
    try:
        wait_http(base)
        yield base, state_path, proc
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)
        log.close()


def http_phase(outdir: str, bin_path: str) -> None:
    print("== 5/6 HTTP 切馈台序列 + 重启可读性 ==", flush=True)
    # 两次启动必须复用同一个状态文件，才能验证“重启可读”。
    shared_state = os.path.join(outdir, "http-state-shared.json")
    with spawn_server(outdir, bin_path, "run1", state_path=shared_state) as (base, state_path, proc):
        http_station = HttpStation(base)
        records = execute_script(http_station)
        with open(os.path.join(outdir, "trace-http.json"), "w", encoding="utf-8") as f:
            json.dump(records, f, ensure_ascii=False, indent=2)
        assert_scenario_records(records, "http")
        health = http_get("/health", base)
        check("http-health", health.get("ok") is True and "feed-station" in health.get("service", ""),
              f"GET /health → {health.get('service')} {health.get('version')}", group="http")

    # 重启：用同一状态文件再启一个进程（不同端口/缓存目录）
    with spawn_server(outdir, bin_path, "run2", state_path=shared_state) as (base2, state_path2, proc2):
        check("http-restart-same-statefile",
              os.path.exists(state_path) and os.path.abspath(state_path) == os.path.abspath(state_path2),
              f"复用同一状态文件：{state_path}", group="persistence")
        st = http_get("/api/state", base2)["state"]
        check("http-restart-readable",
              st["feed"] == "on" and st["active_needle"] == "A" and
              len(st["columns"]) == 1 and abs(st["columns"][0]["cx"] - 0.35) < 1e-9,
              f"HTTP 重启后状态：feed={st['feed']} needle={st['active_needle']} columns={st['columns']}",
              group="persistence")


def deliverable_checks() -> None:
    print("== 6/6 交付物与 Compose 约定 ==", flush=True)
    required = [
        "docker-compose.yml", "Dockerfile", "Makefile", "README.md",
        ".dockerignore", ".gitignore",
        "solver/cavity_bench.h", "solver/cavity_bench.cpp",
        "solver/cavity_solve_cli.cpp", "solver/abi_demo.c", "solver/probe.cpp",
        "station/server.py",
        "station/feed_station.py", "station/scenario.py",
        "scripts/selftest.py", "scripts/scenario_client.py", "scripts/reproduce.sh",
        "samples/scenario.json",
    ]
    for rel in required:
        p = os.path.join(REPO, rel)
        check("deliverable:" + rel, os.path.exists(p) and os.path.getsize(p) > 0,
              f"存在且非空：{rel}", group="deliverable")
    docker = shutil.which("docker")
    if docker:
        p = subprocess.run(["docker", "compose", "-f", os.path.join(REPO, "docker-compose.yml"),
                            "config", "-q"], text=True, capture_output=True, timeout=60)
        check("docker-compose-config", p.returncode == 0,
              "docker compose config 校验通过" if p.returncode == 0
              else f"docker compose config 失败：{p.stderr[-500:]}", group="deliverable")
    else:
        print("[SKIP] docker CLI 不存在于本自测环境；Compose 文件在交付仓中由目标环境执行", flush=True)
        ARTIFACTS["docker_skipped"] = True


def write_reports(report_dir: str, outdir: str, auto_outdir: bool, keep: bool) -> str:
    os.makedirs(report_dir, exist_ok=True)
    passed = sum(1 for c in CHECKS if c["pass"])
    failed = sum(1 for c in CHECKS if not c["pass"])
    report = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "task_id": SAMPLE["task_id"],
        "repo": REPO,
        "outdir": outdir,
        "summary": {"total": len(CHECKS), "passed": passed, "failed": failed,
                    "success": failed == 0},
        "limits": LIMITS,
        "tolerances": TOL,
        "anchor_results": ARTIFACTS.get("anchor_results"),
        "max_rss_kb": ARTIFACTS.get("max_rss_kb"),
        "checks": CHECKS,
        "notes": ["题面 8.16 为双柱构型细格模距 λ2-λ1（混模），非 λ1；该构型 λ1≈6.02。",
                  "默认离散：Q1 双线性有限元 + 行和集中质量，N=40/80；决策用 N=80。"],
    }
    jpath = os.path.join(report_dir, "validation-report.json")
    with open(jpath, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    lines = [
        "# 配谐切馈台 — 自测验证报告",
        "",
        f"- 生成时间：{report['generated_at']}",
        f"- 任务：`{SAMPLE['task_id']}`",
        f"- 结果：**{passed}/{len(CHECKS)} 通过**" + ("，全部通过 ✅" if failed == 0 else f"，{failed} 项失败 ❌"),
        f"- 限：Λ={LIMITS['Lambda']}, Δ={LIMITS['Delta']}, κ₀={LIMITS['kappa0']}；"
        f"公差：λ₁ ±{TOL['lambda1']}，模距 ±{TOL['gap']}，κ ±{TOL['kappa']}",
        f"- C++ 求解器 N=80 峰值 RSS：{ARTIFACTS.get('max_rss_kb')} KiB（限制 32768 KiB / 32 MiB）",
        "",
        "## 题给锚点复现（细格 N=80，Q1-FEM 集中质量）",
        "",
        "| 工况 | 量 | 参考 | 实测 | 公差 | 结论 |",
        "|---|---|---:|---:|---:|---|",
    ]
    anchor_rows = [c for c in CHECKS if c["group"] == "anchors"]
    for c in anchor_rows:
        act = c["actual"]
        act_s = f"{act:.5f}" if isinstance(act, float) else str(act)
        tol_s = f"±{c['tol']}" if c.get("tol") is not None else "-"
        lines.append(f"| {c['name']} | {c['name'].split('-',1)[-1]} | {c['expected']} | {act_s} | {tol_s} | "
                     f"{'✅' if c['pass'] else '❌'} |")
    lines += ["", "## 全部检查项", "",
              "| 组 | 检查 | 结果 | 说明 |", "|---|---|---|---|"]
    for c in CHECKS:
        detail = c["detail"].replace("|", "\\|")
        lines.append(f"| {c['group']} | {c['name']} | {'PASS' if c['pass'] else 'FAIL'} | {detail} |")
    lines += ["", "## 复现方式", "",
              "```bash",
              "make -C /workspace all",
              "python3 /workspace/scripts/selftest.py            # 默认私有临时目录，结束清理",
              "python3 /workspace/scripts/selftest.py --outdir /tmp/solo-check-run --keep",
              "# Docker Compose 启动切馈台：",
              "docker compose -f /workspace/docker-compose.yml up --build",
              "python3 /workspace/scripts/scenario_client.py http://127.0.0.1:18080",
              "```", ""]
    mpath = os.path.join(report_dir, "validation-report.md")
    with open(mpath, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    # 规范轨迹副本留在 reports（必要验证结果按项目约定留在工作区）
    for name in ("trace-inproc.json", "trace-http.json"):
        src = os.path.join(outdir, name)
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(report_dir, name))
    print(f"\n报告已写入：{jpath}\n          {mpath}", flush=True)
    return jpath


def main() -> int:
    ap = argparse.ArgumentParser(description="配谐切馈台自测")
    ap.add_argument("--outdir", default=None,
                    help="私有输出目录；缺省用 mktemp -d /tmp/solo-check.XXXXXXXX")
    ap.add_argument("--keep", action="store_true", help="保留默认临时输出目录")
    ap.add_argument("--report-dir", default=os.path.join(REPO, "reports"))
    ap.add_argument("--skip-build", action="store_true")
    args = ap.parse_args()

    auto_outdir = args.outdir is None
    outdir = args.outdir or tempfile.mkdtemp(prefix="solo-check.")
    os.makedirs(outdir, exist_ok=True)
    print(f"[selftest] outdir={outdir}（auto={auto_outdir}, keep={args.keep}）", flush=True)

    bin_path = os.path.join(REPO, "solver", "build", "cavity-solve")
    try:
        if not args.skip_build:
            build_all(bin_path)
        elif not os.path.exists(bin_path):
            build_all(bin_path)
        anchor_checks(outdir, bin_path)
        inprocess_phase(outdir, bin_path)
        illegal_phase(outdir, bin_path)
        alias_phase(outdir, bin_path)
        http_phase(outdir, bin_path)
        deliverable_checks()
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("selftest-fatal", False, f"自测异常中断：{type(e).__name__}: {e}", group="system")
    finally:
        try:
            write_reports(args.report_dir, outdir, auto_outdir, args.keep)
        except Exception as e:  # noqa: BLE001
            print(f"[selftest] 写报告失败：{e}", file=sys.stderr)
        if auto_outdir and not args.keep:
            shutil.rmtree(outdir, ignore_errors=True)
            print(f"[selftest] 已清理临时目录 {outdir}", flush=True)

    failed = sum(1 for c in CHECKS if not c["pass"])
    print(f"\n[selftest] 总计 {len(CHECKS)} 项，失败 {failed} 项。", flush=True)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
