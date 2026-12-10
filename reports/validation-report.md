# 配谐切馈台 — 自测验证报告

- 生成时间：2026-12-10T17:01:41+00:00
- 任务：`solo-baseline-e6ae3a29-2d91-4c11-bd06-b304bb5fb179`
- 结果：**66/66 通过**，全部通过 ✅
- 限：Λ=10.0, Δ=12.0, κ₀=0.35；公差：λ₁ ±0.03，模距 ±0.1，κ ±0.006
- C++ 求解器 N=80 峰值 RSS：13316 KiB（限制 32768 KiB / 32 MiB）

## 题给锚点复现（细格 N=80，Q1-FEM 集中质量）

| 工况 | 量 | 参考 | 实测 | 公差 | 结论 |
|---|---|---:|---:|---:|---|
| S1-lambda1 | lambda1 | 7.99 | 7.99584 | ±0.03 | ✅ |
| S1-gap | gap | 24.6 | 24.58212 | ±0.1 | ✅ |
| S1-kappaB | kappaB | 0.678 | 0.67818 | ±0.006 | ✅ |
| S2-kappaA | kappaA | 0.483 | 0.48298 | ±0.006 | ✅ |
| S2-kappaB | kappaB | 0.372 | 0.37196 | ±0.006 | ✅ |
| S4-gap-anchor | gap-anchor | 8.16 | 8.16677 | ±0.1 | ✅ |

## 全部检查项

| 组 | 检查 | 结果 | 说明 |
|---|---|---|---|
| build | build-cli | PASS | CLI 存在且可执行：/workspace/solver/build/cavity-solve |
| build | build-lib | PASS | 共享库存在：/workspace/solver/build/libcavity_bench.so |
| build | build-probe | PASS | 锚点比对工具 probe 已构建 |
| build | build-abi-demo | PASS | C ABI 示例 abi-demo 构建并调用 libcavity_bench.so 成功 |
| anchors | S1-lambda1 | PASS | λ1=7.9958 vs 参考 7.99（±0.03） |
| anchors | S1-gap | PASS | λ2−λ1=24.5821 vs 参考 24.6（±0.1） |
| anchors | S1-kappaB | PASS | κB=0.67818 vs 参考 0.678（±0.006）；κA=0.3056 |
| grids | grid-convergence-40-80 | PASS | λ1(N40)=7.9994 λ1(N80)=7.9958 相对差=0.044% ≤1% |
| anchors | S2-kappaA | PASS | κA=0.48298 vs 参考 0.483（±0.006） |
| anchors | S2-kappaB | PASS | κB=0.37196 vs 参考 0.372（±0.006） |
| decisions | S2-B-still-qualifies | PASS | 0.45 处在用针 B κ=0.3720 ≥ κ0=0.35 → 留用 B |
| decisions | S3-B-mismatch | PASS | 0.35 处 B κ=0.3056 < κ0=0.35（失配） |
| decisions | S3-A-qualifies | PASS | 0.35 处备针 A κ=0.6782 ≥ κ0 → 切 A |
| anchors | S4-gap-anchor | PASS | 双柱模距=8.1668 vs 题面 8.16（±0.1）；λ1=6.0192 |
| decisions | S4-gap-below-Delta | PASS | 双柱模距 8.167 < Δ=12 → 混模驳回成立 |
| decisions | S4-lambda1-within-Lambda | PASS | 双柱 λ1=6.0192 ≤ Λ=10（驳回仅因模距） |
| memory | memory-32MiB | PASS | C++ 求解器峰值 RSS：/proc VmHWM max=13316 KiB（≈13.0 MiB）；wait4 ru_maxrss=22784 KiB（JSON rss_kb=13284）；门限 32768 KiB / 32 MiB |
| scenario | inproc-S1-config-stored | PASS | 0.65 退馈态合法改配直存（decision=stored-direct） |
| scenario | inproc-S1-open-B | PASS | 开馈成功并投 B：feed=on needle=B κB=0.6782 λ1=7.996 gap=24.582 |
| scenario | inproc-S1-open-numbers | PASS | 开馈评估数值在锚点公差内 |
| scenario | inproc-S2-keep-B | PASS | 移 0.45 留 B（decision=keep-current）；κB=0.3720 κA=0.4830 |
| scenario | inproc-S2-numbers | PASS | 0.45 锚点 κA=0.483/κB=0.372 命中公差 |
| scenario | inproc-S3-switch-A | PASS | 移 0.35 切 A（decision=switch）；在用针 B κ=0.3056 < κ0=0.35，切到达标备针 A（κ=0.6782）；新配置已存，馈电保持，切至 A |
| scenario | inproc-S4-rejected | PASS | 添 0.65 被驳回（decision=reject-criteria）：驳回保旧态：细格模距 λ2−λ1=8.1668 < Δ=12（双柱/混模风险；λ1=6.0192） |
| scenario | inproc-S4-preserve-state | PASS | 驳回保旧态：columns=[{'cx': 0.35, 'cy': 0.5, 'eps': 9.0}] feed=on needle=A |
| scenario | inproc-S4-gap-8.16 | PASS | 驳回依据细格模距 gap=8.1668 ≈ 8.16（±0.1） |
| persistence | inproc-restart-readable | PASS | 重建实例后状态可读：feed=on needle=A cols=[{'cx': 0.35, 'cy': 0.5, 'eps': 9.0}] history=6 |
| illegal | illegal:three-columns | PASS | 期望驳回；实际 accepted=False decision=illegal reason=柱数量非法：腔内最多放置 2 根方柱（收到 3 根） |
| illegal | illegal:eps-too-high | PASS | 期望驳回；实际 accepted=False decision=illegal reason=第1根柱介电常数非法：ε 必须满足 1 < ε ≤ 12（收到 12.5） |
| illegal | illegal:eps-equals-one | PASS | 期望驳回；实际 accepted=False decision=illegal reason=第1根柱介电常数非法：ε 必须满足 1 < ε ≤ 12（收到 1） |
| illegal | illegal:out-of-cavity-center | PASS | 期望驳回；实际 accepted=False decision=illegal reason=第1根柱中心(0.05,0.5)非法：边长 0.2 的方柱须完整位于 [0,1]² 内（中心∈[0.1,0.9]） |
| illegal | illegal:overlap | PASS | 期望驳回；实际 accepted=False decision=illegal reason=柱位非法：第1根与第2根方柱正面积重叠 |
| illegal | illegal:contains-needle-A | PASS | 期望驳回；实际 accepted=False decision=illegal reason=第1根柱位形非法：方柱不得包含馈电针 A(0.15,0.5) |
| illegal | illegal:contains-needle-B | PASS | 期望驳回；实际 accepted=False decision=illegal reason=第1根柱位形非法：方柱不得包含馈电针 B(0.85,0.5) |
| illegal | illegal-state-unchanged | PASS | 全部非法命令后状态保持初态：[] retracted |
| api-compat | alias-xy-epsilon-side | PASS | 别名归一化后持久化：[{'cx': 0.65, 'cy': 0.5, 'eps': 9.0}]（accepted=True, stored-direct） |
| scenario | http-S1-config-stored | PASS | 0.65 退馈态合法改配直存（decision=stored-direct） |
| scenario | http-S1-open-B | PASS | 开馈成功并投 B：feed=on needle=B κB=0.6782 λ1=7.996 gap=24.582 |
| scenario | http-S1-open-numbers | PASS | 开馈评估数值在锚点公差内 |
| scenario | http-S2-keep-B | PASS | 移 0.45 留 B（decision=keep-current）；κB=0.3720 κA=0.4830 |
| scenario | http-S2-numbers | PASS | 0.45 锚点 κA=0.483/κB=0.372 命中公差 |
| scenario | http-S3-switch-A | PASS | 移 0.35 切 A（decision=switch）；在用针 B κ=0.3056 < κ0=0.35，切到达标备针 A（κ=0.6782）；新配置已存，馈电保持，切至 A |
| scenario | http-S4-rejected | PASS | 添 0.65 被驳回（decision=reject-criteria）：驳回保旧态：细格模距 λ2−λ1=8.1668 < Δ=12（双柱/混模风险；λ1=6.0192） |
| scenario | http-S4-preserve-state | PASS | 驳回保旧态：columns=[{'cx': 0.35, 'cy': 0.5, 'eps': 9.0}] feed=on needle=A |
| scenario | http-S4-gap-8.16 | PASS | 驳回依据细格模距 gap=8.1668 ≈ 8.16（±0.1） |
| http | http-health | PASS | GET /health → feed-station feed-station 1.0.0 (GSB solo-baseline-e6ae3a29) |
| persistence | http-restart-same-statefile | PASS | 复用同一状态文件：/tmp/solo-check.rotinukr/http-state-shared.json |
| persistence | http-restart-readable | PASS | HTTP 重启后状态：feed=on needle=A columns=[{'cx': 0.35, 'cy': 0.5, 'eps': 9.0}] |
| deliverable | deliverable:docker-compose.yml | PASS | 存在且非空：docker-compose.yml |
| deliverable | deliverable:Dockerfile | PASS | 存在且非空：Dockerfile |
| deliverable | deliverable:Makefile | PASS | 存在且非空：Makefile |
| deliverable | deliverable:README.md | PASS | 存在且非空：README.md |
| deliverable | deliverable:.dockerignore | PASS | 存在且非空：.dockerignore |
| deliverable | deliverable:.gitignore | PASS | 存在且非空：.gitignore |
| deliverable | deliverable:solver/cavity_bench.h | PASS | 存在且非空：solver/cavity_bench.h |
| deliverable | deliverable:solver/cavity_bench.cpp | PASS | 存在且非空：solver/cavity_bench.cpp |
| deliverable | deliverable:solver/cavity_solve_cli.cpp | PASS | 存在且非空：solver/cavity_solve_cli.cpp |
| deliverable | deliverable:solver/abi_demo.c | PASS | 存在且非空：solver/abi_demo.c |
| deliverable | deliverable:solver/probe.cpp | PASS | 存在且非空：solver/probe.cpp |
| deliverable | deliverable:station/server.py | PASS | 存在且非空：station/server.py |
| deliverable | deliverable:station/feed_station.py | PASS | 存在且非空：station/feed_station.py |
| deliverable | deliverable:station/scenario.py | PASS | 存在且非空：station/scenario.py |
| deliverable | deliverable:scripts/selftest.py | PASS | 存在且非空：scripts/selftest.py |
| deliverable | deliverable:scripts/scenario_client.py | PASS | 存在且非空：scripts/scenario_client.py |
| deliverable | deliverable:scripts/reproduce.sh | PASS | 存在且非空：scripts/reproduce.sh |
| deliverable | deliverable:samples/scenario.json | PASS | 存在且非空：samples/scenario.json |

## 复现方式

```bash
make -C /workspace all
python3 /workspace/scripts/selftest.py            # 默认私有临时目录，结束清理
python3 /workspace/scripts/selftest.py --outdir /tmp/solo-check-run --keep
# Docker Compose 启动切馈台：
docker compose -f /workspace/docker-compose.yml up --build
python3 /workspace/scripts/scenario_client.py http://127.0.0.1:18080
```
