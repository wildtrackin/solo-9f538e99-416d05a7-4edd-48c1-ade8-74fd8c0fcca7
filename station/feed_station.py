#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
配谐切馈台 —— 核心状态机与规则引擎（仅 Python 标准库）。

职责：
  * 通过子进程调用台架 C++ 求解库 `cavity-solve`（同一核心也编译为
    libcavity_bench.so 的 C ABI），对每个候选配置计算 40 / 80 两阶格；
  * 按题目规则执行：几何合法性、40/80 λ 相对差 ≤1% 收敛门、细格判定、
    开馈准则（λ1≤Λ、λ2−λ1≥Δ、κ≥κ0 取大者、同值选 A）、
    在馈留用/切换规则、驳回保旧态；
  * 状态原子持久化到 JSON，重启后可读。

本模块既可被 HTTP 服务 server.py 调用，也可被自测/场景脚本直接 import。
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# 题目常量（默认限；可由状态文件/构造参数覆盖）
# ---------------------------------------------------------------------------
DEFAULT_LIMITS: Dict[str, float] = {"Lambda": 10.0, "Delta": 12.0, "kappa0": 0.35}
NEEDLE_POS: Dict[str, List[float]] = {"A": [0.15, 0.5], "B": [0.85, 0.5]}
GRIDS: Tuple[int, int] = (40, 80)
REL_LAMBDA_GATE = 0.01          # 40/80 阶格 λ 相对差 ≤ 1%
SCHEME = "fem-q1-lump"          # 与题给锚点一致的 Q1 有限元+集中质量台架格式
COLUMN_HALF = 0.1               # 边长 0.2
EPS_MIN_EXCLUSIVE = 1.0
EPS_MAX_INCLUSIVE = 12.0
MAX_COLUMNS = 2


def repo_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def default_solver_bin() -> str:
    return os.environ.get("CAVITY_SOLVER_BIN") or os.path.join(
        repo_root(), "solver", "build", "cavity-solve"
    )


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# 几何 / 合法性校验（与 C++ 库 validateConfig 同一规则，站侧前置拦截）
# ---------------------------------------------------------------------------
def _point_in_square(c: Dict[str, Any], x: float, y: float, strict: bool = False) -> bool:
    h = float(c.get("half", COLUMN_HALF))
    x0, x1 = float(c["cx"]) - h, float(c["cx"]) + h
    y0, y1 = float(c["cy"]) - h, float(c["cy"]) + h
    if strict:
        return x0 < x < x1 and y0 < y < y1
    return x0 <= x <= x1 and y0 <= y <= y1


def coerce_column(c: Dict[str, Any]) -> Dict[str, Any]:
    """接受 cx/cy/eps 以及题目表述常用的 x/y/epsilon/side 别名。"""
    if not isinstance(c, dict):
        return c
    out = dict(c)
    if "cx" not in out and "x" in out:
        out["cx"] = out["x"]
    if "cy" not in out and "y" in out:
        out["cy"] = out["y"]
    if "eps" not in out and "epsilon" in out:
        out["eps"] = out["epsilon"]
    if "half" not in out and "side" in out:
        try:
            out["half"] = float(out["side"]) / 2.0
        except (TypeError, ValueError):
            pass
    return out


def coerce_columns(columns: Any) -> Any:
    return [coerce_column(c) for c in columns] if isinstance(columns, list) else columns


def validate_columns(columns: List[Dict[str, Any]]) -> Optional[str]:
    """返回 None 表示合法；否则返回中文驳回原因。"""
    columns = coerce_columns(columns)
    if not isinstance(columns, list):
        return "配置非法：columns 必须是数组"
    if len(columns) > MAX_COLUMNS:
        return f"柱数量非法：腔内最多放置 {MAX_COLUMNS} 根方柱（收到 {len(columns)} 根）"
    for k, c in enumerate(columns):
        tag = f"第{k + 1}根柱"
        try:
            cx, cy, eps = float(c["cx"]), float(c["cy"]), float(c["eps"])
        except (KeyError, TypeError, ValueError):
            return f"{tag}参数缺失或非数值：需要 cx, cy, eps"
        h = float(c.get("half", COLUMN_HALF))
        if abs(h - COLUMN_HALF) > 1e-9:
            return f"{tag}边长非法：固定为 0.2（半边长 0.1）"
        if not (EPS_MIN_EXCLUSIVE < eps <= EPS_MAX_INCLUSIVE):
            return f"{tag}介电常数非法：ε 必须满足 1 < ε ≤ 12（收到 {eps:g}）"
        if cx - h < -1e-12 or cx + h > 1.0 + 1e-12 or cy - h < -1e-12 or cy + h > 1.0 + 1e-12:
            return f"{tag}中心({cx:g},{cy:g})非法：边长 0.2 的方柱须完整位于 [0,1]² 内（中心∈[0.1,0.9]）"
        for name, (nx, ny) in NEEDLE_POS.items():
            if _point_in_square(c, nx, ny):
                return f"{tag}位形非法：方柱不得包含馈电针 {name}({nx:g},{ny:g})"
    for a in range(len(columns)):
        for b in range(a + 1, len(columns)):
            ca, cb = columns[a], columns[b]
            ha = float(ca.get("half", COLUMN_HALF)); hb = float(cb.get("half", COLUMN_HALF))
            ox = min(float(ca["cx"]) + ha, float(cb["cx"]) + hb) - max(float(ca["cx"]) - ha, float(cb["cx"]) - hb)
            oy = min(float(ca["cy"]) + ha, float(cb["cy"]) + hb) - max(float(ca["cy"]) - ha, float(cb["cy"]) - hb)
            if ox > 1e-9 and oy > 1e-9:
                return f"柱位非法：第{a + 1}根与第{b + 1}根方柱正面积重叠"
    return None


def normalize_columns(columns: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """规范化为仅含 cx/cy/eps（half 固定）的持久化形式。"""
    columns = coerce_columns(columns)
    out = []
    for c in columns:
        out.append({"cx": round(float(c["cx"]), 10), "cy": round(float(c["cy"]), 10),
                    "eps": float(c["eps"])})
    return out


# ---------------------------------------------------------------------------
# C++ 台架求解客户端（子进程 + 内容缓存）
# ---------------------------------------------------------------------------
class SolverClient:
    def __init__(self, bin_path: Optional[str] = None, cache_dir: Optional[str] = None,
                 timeout: int = 180):
        self.bin = bin_path or default_solver_bin()
        self.cache_dir = cache_dir
        self.timeout = timeout
        self._cache_lock = threading.Lock()
        if self.cache_dir:
            os.makedirs(self.cache_dir, exist_ok=True)

    def _cache_path(self, key: str) -> Optional[str]:
        return os.path.join(self.cache_dir, f"{key}.json") if self.cache_dir else None

    def solve(self, columns: List[Dict[str, Any]], N: int,
              scheme: str = SCHEME, boundary: str = "inclusive") -> Dict[str, Any]:
        cfg = {"N": int(N), "scheme": scheme, "boundary": boundary,
               "columns": normalize_columns(columns)}
        key = hashlib.sha256(
            json.dumps(cfg, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()[:20]
        cp = self._cache_path(key)
        if cp:
            with self._cache_lock:
                if os.path.exists(cp):
                    try:
                        with open(cp, "r", encoding="utf-8") as f:
                            return json.load(f)
                    except (OSError, json.JSONDecodeError):
                        pass
        if not os.path.exists(self.bin):
            raise RuntimeError(f"找不到 C++ 台架求解器：{self.bin}（请先 make，或设置 CAVITY_SOLVER_BIN）")
        t0 = time.time()
        proc = subprocess.run(
            [self.bin], input=json.dumps(cfg), text=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=self.timeout,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"求解器退出码 {proc.returncode}: {proc.stderr.strip() or proc.stdout.strip()}")
        try:
            result = json.loads(proc.stdout)
        except json.JSONDecodeError as e:
            raise RuntimeError(f"求解器输出非 JSON：{e}; stdout={proc.stdout[:200]}")
        if not result.get("ok"):
            raise RuntimeError(f"求解器报错：{result.get('error')}")
        result["_wall_s"] = round(time.time() - t0, 3)
        if cp:
            tmp = cp + ".tmp"
            with self._cache_lock:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(result, f, ensure_ascii=False)
                os.replace(tmp, cp)
        return result


# ---------------------------------------------------------------------------
# 评估：40/80 两阶格 + 收敛门 + 细格判据 + 针选择
# ---------------------------------------------------------------------------
def evaluate_config(columns: List[Dict[str, Any]], solver: SolverClient,
                    limits: Dict[str, float], grids: Tuple[int, int] = GRIDS,
                    scheme: str = SCHEME) -> Dict[str, Any]:
    coarse_n, fine_n = grids
    r_coarse = solver.solve(columns, coarse_n, scheme=scheme)
    r_fine = solver.solve(columns, fine_n, scheme=scheme)
    lc, lf = float(r_coarse["lambda1"]), float(r_fine["lambda1"])
    rel_diff = abs(lf - lc) / max(abs(lf), 1e-300)
    conv_pass = rel_diff <= REL_LAMBDA_GATE

    lam1 = float(r_fine["lambda1"]); lam2 = float(r_fine["lambda2"])
    gap = float(r_fine["gap"])
    kA = float(r_fine["kappaA"]); kB = float(r_fine["kappaB"])
    k0 = float(limits["kappa0"])
    lam_ok = lam1 <= float(limits["Lambda"]) + 1e-12
    gap_ok = gap >= float(limits["Delta"]) - 1e-12

    kappas = {"A": kA, "B": kB}
    # 达标针集合；选 κ 最大者，严格大于才替换 → 同值保留先遍历的 A（同选 A）
    qualifying = [n for n in ("A", "B") if kappas[n] >= k0 - 1e-12]
    best = None
    best_k = -1.0
    for n in ("A", "B"):
        if kappas[n] >= k0 - 1e-12 and kappas[n] > best_k + 1e-12:
            best, best_k = n, kappas[n]

    return {
        "grids": {str(coarse_n): r_coarse, str(fine_n): r_fine},
        "grid_pair": [coarse_n, fine_n],
        "convergence": {"rel_lambda1_diff": rel_diff, "gate": REL_LAMBDA_GATE, "pass": conv_pass},
        "fine": {
            "N": fine_n, "scheme": scheme,
            "lambda1": lam1, "lambda2": lam2, "gap": gap,
            "kappaA": kA, "kappaB": kB,
            "rss_kb": r_fine.get("rss_kb"),
            "residual1": r_fine.get("residual1"), "residual2": r_fine.get("residual2"),
        },
        "criteria": {
            "lambda1_ok": lam_ok,
            "gap_ok": gap_ok,
            "all_feed_criteria_pass": bool(lam_ok and gap_ok and conv_pass),
            "limits": dict(limits),
        },
        "needles": {"kappa": kappas, "kappa0": k0,
                    "qualifying": qualifying, "best": best},
    }


def open_selection(ev: Dict[str, Any]) -> Optional[str]:
    """开馈选针：κ≥κ0 中取大者，同值选 A。"""
    return ev["needles"]["best"] if ev["criteria"]["all_feed_criteria_pass"] else None


def retention_decision(ev: Dict[str, Any], current: Optional[str]) -> Tuple[str, Optional[str], str]:
    """
    在馈改配后的留用/切换规则。
    返回 (action, needle, reason)；action ∈ keep|switch|mismatch-reject。
    """
    k = ev["needles"]["kappa"]; k0 = ev["needles"]["kappa0"]
    if current in ("A", "B") and k[current] >= k0 - 1e-12:
        return "keep", current, f"在用针 {current} 的 κ={k[current]:.4f} ≥ κ0={k0:g}，留用"
    best = ev["needles"]["best"]
    if best is not None:
        return "switch", best, (f"在用针 {current} κ="
                                f"{k.get(current, float('nan')):.4f} < κ0={k0:g}，"
                                f"切到达标备针 {best}（κ={k[best]:.4f}）")
    return "mismatch-reject", None, "失配：A/B 两针 κ 均低于 κ0，无达标备针"


# ---------------------------------------------------------------------------
# 持久化状态机
# ---------------------------------------------------------------------------
class FeedStation:
    def __init__(self, state_path: str, solver: Optional[SolverClient] = None,
                 limits: Optional[Dict[str, float]] = None):
        self.state_path = state_path
        self.solver = solver or SolverClient(
            cache_dir=os.path.join(os.path.dirname(os.path.abspath(state_path)) or ".", "solver-cache")
        )
        self.limits = dict(limits or DEFAULT_LIMITS)
        self._lock = threading.RLock()
        self.state = self._load()

    # ---- 持久化 -----------------------------------------------------------
    def _fresh(self) -> Dict[str, Any]:
        return {
            "version": 1,
            "task_id": "solo-baseline-e6ae3a29-2d91-4c11-bd06-b304bb5fb179",
            "limits": dict(self.limits),
            "needles": {k: list(v) for k, v in NEEDLE_POS.items()},
            "columns": [],
            "feed": "retracted",          # retracted（退馈待机）| on（开馈）
            "active_needle": None,        # "A" | "B" | None
            "seq": 0,
            "created_at": now_iso(),
            "updated_at": now_iso(),
            "history": [],
        }

    def _load(self) -> Dict[str, Any]:
        if not self.state_path or not os.path.exists(self.state_path):
            return self._fresh()
        try:
            with open(self.state_path, "r", encoding="utf-8") as f:
                st = json.load(f)
            # 基本完整性检查；损坏则以新状态启动（但保留坏文件以便排查）
            for key in ("columns", "feed", "active_needle", "seq", "history"):
                if key not in st:
                    raise ValueError(f"状态文件缺字段 {key}")
            st.setdefault("limits", dict(self.limits))
            st.setdefault("needles", {k: list(v) for k, v in NEEDLE_POS.items()})
            return st
        except Exception as e:
            bad = self.state_path + ".corrupt"
            try:
                os.replace(self.state_path, bad)
            except OSError:
                pass
            fresh = self._fresh()
            fresh["load_warning"] = f"状态文件不可读，已备份为 {bad} 并重建：{e}"
            return fresh

    def _save_locked(self) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(self.state_path)), exist_ok=True)
        tmp = self.state_path + f".tmp.{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.state, f, ensure_ascii=False, indent=2, sort_keys=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.state_path)

    def public_state(self) -> Dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps({k: self.state[k] for k in (
                "version", "task_id", "limits", "needles", "columns",
                "feed", "active_needle", "seq", "created_at", "updated_at")},
                ensure_ascii=False))

    # ---- 命令入口 ---------------------------------------------------------
    def command(self, cmd: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(cmd, dict) or "cmd" not in cmd:
            return {"ok": False, "accepted": False, "http_status": 400,
                    "decision": "bad-request", "reason": "命令必须是含 cmd 字段的 JSON 对象"}
        with self._lock:
            self.state["seq"] = int(self.state.get("seq", 0)) + 1
            seq = self.state["seq"]
            entry: Dict[str, Any] = {"seq": seq, "ts": now_iso(), "cmd": cmd}
            try:
                resp = self._apply(cmd)
            except Exception as e:  # 求解器/IO 异常：保守驳回，保旧态
                resp = {"ok": True, "accepted": False, "decision": "error-reject",
                        "reason": f"台架执行异常，已驳回并保旧态：{type(e).__name__}: {e}"}
            resp["seq"] = seq
            resp["state"] = self.public_state()
            entry["result"] = {k: v for k, v in resp.items() if k != "state"}
            hist = self.state.setdefault("history", [])
            hist.append(entry)
            if len(hist) > 500:
                del hist[:-500]
            self.state["updated_at"] = now_iso()
            try:
                self._save_locked()
            except Exception as e:
                resp["persist_warning"] = f"状态持久化失败：{e}"
            return resp

    # ---- 规则实现 ---------------------------------------------------------
    def _eval(self, columns: List[Dict[str, Any]]) -> Dict[str, Any]:
        return evaluate_config(columns, self.solver, self.state["limits"])

    def _reject(self, reason: str, decision: str = "reject",
                ev: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        r = {"ok": True, "accepted": False, "decision": decision, "reason": reason}
        if ev is not None:
            r["evaluation"] = ev
        return r

    def _accept(self, decision: str, reason: str, *, columns: Optional[List[Dict[str, Any]]] = None,
                feed: Optional[str] = None, needle: Optional[str] = None,
                ev: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if columns is not None:
            self.state["columns"] = normalize_columns(columns)
        if feed is not None:
            self.state["feed"] = feed
        if needle is not None or feed == "retracted":
            self.state["active_needle"] = needle
        r = {"ok": True, "accepted": True, "decision": decision, "reason": reason}
        if ev is not None:
            r["evaluation"] = ev
        return r

    def _apply(self, cmd: Dict[str, Any]) -> Dict[str, Any]:
        name = cmd["cmd"]

        if name == "reset":
            self.state["columns"] = []
            self.state["feed"] = "retracted"
            self.state["active_needle"] = None
            return self._accept("reset", "已复位：无柱、退馈待机（初始态）",
                                columns=[], feed="retracted", needle=None)

        if name in ("retract_feed", "standby", "retract"):
            self.state["feed"] = "retracted"
            self.state["active_needle"] = None
            return self._accept("retract", "已退馈，进入待机；柱配置保留并可读",
                                feed="retracted", needle=None)

        if name == "get_state":
            return {"ok": True, "accepted": True, "decision": "state",
                    "reason": "当前状态"}

        if name == "evaluate":
            cols = cmd.get("columns", self.state["columns"])
            err = validate_columns(cols)
            if err:
                return self._reject(err, decision="illegal")
            ev = self._eval(cols)
            return {"ok": True, "accepted": True, "decision": "evaluation",
                    "reason": "仅评估，不改状态", "evaluation": ev}

        # ---- 配置类命令 ----
        if name == "configure":
            desired = cmd.get("columns")
            if desired is None:
                return self._reject("configure 缺少 columns 字段", decision="bad-request")
            err = validate_columns(desired)
            if err:
                return self._reject(err, decision="illegal")
            desired = normalize_columns(desired)
            return self._apply_config_change(desired)

        if name in ("add_column", "place"):
            col = cmd.get("column") or cmd.get("columns")
            if isinstance(col, list):
                col = col[0] if col else None
            if col is None:
                return self._reject("add_column 缺少 column", decision="bad-request")
            desired = list(self.state["columns"]) + [col]
            err = validate_columns(desired)
            if err:
                return self._reject(err, decision="illegal")
            return self._apply_config_change(normalize_columns(desired))

        if name == "move_column":
            idx = int(cmd.get("index", 0))
            col = cmd.get("column")
            if col is None:
                return self._reject("move_column 缺少 column", decision="bad-request")
            cur = list(self.state["columns"])
            if not (0 <= idx < len(cur)):
                return self._reject(f"move_column 下标越界：{idx}（当前 {len(cur)} 根柱）",
                                    decision="illegal")
            desired = list(cur); desired[idx] = col
            err = validate_columns(desired)
            if err:
                return self._reject(err, decision="illegal")
            return self._apply_config_change(normalize_columns(desired))

        if name == "remove_column":
            idx = int(cmd.get("index", 0))
            cur = list(self.state["columns"])
            if not (0 <= idx < len(cur)):
                return self._reject(f"remove_column 下标越界：{idx}", decision="illegal")
            desired = cur[:idx] + cur[idx + 1:]
            return self._apply_config_change(normalize_columns(desired))

        if name == "open_feed":
            return self._apply_open_feed()

        return self._reject(f"未知命令：{name}", decision="unknown-command")

    def _apply_config_change(self, desired: List[Dict[str, Any]]) -> Dict[str, Any]:
        """配置变更：退馈态合法即直存；在馈态须过细格准则与留用/切换规则，否则保旧态。"""
        ev = self._eval(desired)
        if self.state["feed"] == "retracted":
            # 初态/待机：几何合法的改配直接存储；收敛门仅作观测预警。
            reason = "退馈待机态：合法改配已直接存储"
            if not ev["convergence"]["pass"]:
                reason += f"；警告：40/80 λ 相对差 {ev['convergence']['rel_lambda1_diff']:.3%} 超 1%"
            return self._accept("stored-direct", reason, columns=desired, ev=ev)

        # 在馈态：按细格判据审查新配置
        if not ev["convergence"]["pass"]:
            return self._reject(
                f"超差驳回：40/80 阶格 λ1 相对差 "
                f"{ev['convergence']['rel_lambda1_diff']:.3%} > 1%，按细格判不可信；保旧态",
                decision="reject-out-of-tolerance", ev=ev)
        c = ev["criteria"]
        if not c["lambda1_ok"]:
            return self._reject(
                f"驳回保旧态：细格 λ1={ev['fine']['lambda1']:.4f} > Λ={self.state['limits']['Lambda']:g}",
                ev=ev)
        if not c["gap_ok"]:
            return self._reject(
                f"驳回保旧态：细格模距 λ2−λ1={ev['fine']['gap']:.4f} < Δ={self.state['limits']['Delta']:g}"
                f"（双柱/混模风险；λ1={ev['fine']['lambda1']:.4f}）",
                decision="reject-criteria", ev=ev)
        action, needle, reason = retention_decision(ev, self.state.get("active_needle"))
        if action == "mismatch-reject":
            return self._reject("失配驳回：" + reason + "；保旧态",
                                decision="reject-mismatch", ev=ev)
        if action == "keep":
            return self._accept("keep-current", reason + "；新配置已存，馈电与原针不变",
                                columns=desired, feed="on", needle=needle, ev=ev)
        return self._accept("switch", reason + "；新配置已存，馈电保持，切至 " + str(needle),
                           columns=desired, feed="on", needle=needle, ev=ev)

    def _apply_open_feed(self) -> Dict[str, Any]:
        cols = self.state["columns"]
        if self.state["feed"] == "on" and self.state.get("active_needle"):
            return self._accept("open-idempotent",
                                f"馈电已在 {self.state['active_needle']} 针上，无需重复开馈",
                                ev=None)
        err = validate_columns(cols)
        if err:
            return self._reject("无法开馈：当前配置非法：" + err, decision="illegal")
        ev = self._eval(cols)
        if not ev["convergence"]["pass"]:
            return self._reject(
                f"超差驳回开馈：40/80 λ1 相对差 {ev['convergence']['rel_lambda1_diff']:.3%} > 1%",
                decision="reject-out-of-tolerance", ev=ev)
        c = ev["criteria"]
        if not c["lambda1_ok"]:
            return self._reject(
                f"开馈驳回：λ1={ev['fine']['lambda1']:.4f} > Λ={self.state['limits']['Lambda']:g}",
                decision="reject-criteria", ev=ev)
        if not c["gap_ok"]:
            return self._reject(
                f"开馈驳回：模距 λ2−λ1={ev['fine']['gap']:.4f} < Δ={self.state['limits']['Delta']:g}",
                decision="reject-criteria", ev=ev)
        best = open_selection(ev)
        if best is None:
            return self._reject(
                f"开馈失配：无针 κ≥κ0={self.state['limits']['kappa0']:g}"
                f"（κA={ev['fine']['kappaA']:.4f}, κB={ev['fine']['kappaB']:.4f}）",
                decision="reject-mismatch", ev=ev)
        tie_note = ""
        ks = ev["needles"]["kappa"]
        if abs(ks["A"] - ks["B"]) <= 1e-9 and ks["A"] >= ev["needles"]["kappa0"] - 1e-12:
            tie_note = "（A/B 并列取 A）"
        return self._accept(
            "open-select",
            f"开馈：λ1={ev['fine']['lambda1']:.3f}≤Λ，模距={ev['fine']['gap']:.3f}≥Δ，"
            f"投 κ 最大达标针 {best}（κA={ks['A']:.3f}, κB={ks['B']:.3f}）{tie_note}",
            feed="on", needle=best, ev=ev)
