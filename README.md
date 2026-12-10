# 射频腔配谐切馈台（GSB solo-baseline e6ae3a29）

单位方腔 `[0,1]²` 四壁 `u=0`，馈电针 **A=(0.15, 0.5)**、**B=(0.85, 0.5)**；
腔内可放 0～2 根边长 0.2 的方形陶瓷柱（中心 `(x,y)`，`ε∈(1,12]`，柱外 `ε=1`，
不重叠、不含针）。求解广义特征问题

\[
-\Delta u=\lambda\,\varepsilon u,\qquad 0<\lambda_1<\lambda_2,\qquad
\iint_\Omega \varepsilon u_1^2\,dx\,dy=1,\qquad \kappa_N=|u_1(N)|.
\]

本仓交付一套完整、可复现的**配谐切馈台**：

1. **台架 C++ 求解库** `solver/`：纯 C++17、无外部依赖的稀疏有限元/差分
   特征求解器（Q1 双线性有限元 + 行和集中质量为默认格式；另含节点五点差分
   格式用于交叉比对），提供 CLI `cavity-solve` 与 C ABI 共享库
   `libcavity_bench.so`。N=80 时峰值 RSS ≈ 13–21 MiB，满足 **32 MiB** 内存限。
2. **切馈台服务** `station/`：Python 标准库实现的状态机 + JSON 原子持久化 +
   HTTP/JSON 接口，每次评估调用 C++ 求解器跑 **40、80 两阶格**，执行
   收敛门、开馈/留用/切换/驳回规则，重启后状态可读。
3. **复现与自测** `scripts/selftest.py`：一键构建、锚点公差核对、进程内 + HTTP
   双路规定序列、重启可读性、非法配置电池、内存门，并产出
   `reports/validation-report.{json,md}`。
4. **Docker Compose**：`docker compose up --build` 即可启动切馈台；
   `--profile check` 可在容器内跑完整规定序列。

## 规定动作与锚点（限 Λ=10, Δ=12, κ₀=0.35，y=0.5, ε=9）

| 步 | 操作 | 题给参考 | 本仓 N=80 实测 | 判定 |
|---|---|---|---|---|
| S0 | 初态：无柱、退馈待机 | — | `feed=retracted, needle=null, columns=[]` | ✅ |
| S1 | 放柱 `(0.65,0.5,9)` 后开馈 | λ₁=**7.99**，模距 **24.6**，投 **B(κ=0.678)** | λ₁=7.9958，gap=24.582，κB=0.67818（κA=0.3056）→ 选 **B** | ✅ 公差内 |
| S2 | 柱移到 `x=0.45` | 留 **B**（κB=**0.372**，κA=**0.483**） | κB=0.37196，κA=0.48298；B≥0.35 → **留 B**（A 更大也不切） | ✅ |
| S3 | 柱移到 `x=0.35` | 切 **A** | κB=0.3056<0.35，κA=0.6782≥0.35 → **切 A** | ✅ |
| S4 | 添 `x=0.65` 第二柱 `(0.35,0.65)` | **8.16** 驳回（±0.03, ±0.1, ±6e-3） | 模距 gap=**8.1668**（≈8.16）<Δ=12；λ₁=6.0192 → **驳回保旧态**（仍为 0.35 单柱 + A） | ✅ |

> **关于题面 “8.16”**：它是双柱构型的细格**模距** `λ₂−λ₁=8.16`（两根同参数
> 方柱形成近简并的双柱混模），不是 λ₁。物理上加入第二根高 ε 柱只会使 λ₁
> 下降（本构型 λ₁≈6.02，低于单柱的 ≈8.0），故 8.16 不可能是 λ₁；而模距从
> 单柱的 ≈24.6 塌缩到 8.16，正好触发 `gap≥Δ=12` 的开馈/在馈准则驳回。
> 三个公差 `(±0.03, ±0.1, ±6e-3)` 分别对应 λ₁、模距、κ 的核对容差。

40/80 收敛门（S1 构型）：`|λ₁⁸⁰−λ₁⁴⁰|/λ₁⁸⁰ = 0.044% ≤ 1%`；所有锚点工况
两格均满足收敛门，决策一律按细格 N=80。

## 目录结构

```
/workspace
├── Dockerfile                # 多阶段：gcc 构建 C++ → python:3.11-slim 运行台站
├── docker-compose.yml         # feed-station 服务 + check profile 的 repro 服务
├── Makefile                   # make cli | lib | probe | abi-demo | all
├── README.md
├── samples/scenario.json      # 规定序列、锚点、公差、非法用例（样本/单一事实源）
├── solver/
│   ├── cavity_bench.h         # C++ API + C ABI 声明
│   ├── cavity_bench.cpp       # 网格装配、Lanczos+CG 精化、JSON、C ABI
│   ├── cavity_solve_cli.cpp   # cavity-solve CLI（stdin/--config/--json）
│   ├── abi_demo.c              # C 调用 libcavity_bench.so 的 ABI 示例
│   ├── probe.cpp              # 离散格式 × 网格锚点比对工具（开发验证）
│   └── build/                 # 构建产物（cavity-solve、libcavity_bench.so、probe、abi-demo）
├── station/
│   ├── feed_station.py        # 规则引擎 + 状态机 + 持久化 + SolverClient（纯 stdlib）
│   ├── server.py              # HTTP/JSON 服务
│   └── scenario.py             # 规定序列执行器（进程内/HTTP 通用）
├── scripts/
│   ├── selftest.py            # 一键自测（--outdir/--keep/--skip-build/--report-dir）
│   ├── reproduce.sh           # make all + selftest 的便捷复现入口
│   └── scenario_client.py     # 对运行中的台站执行序列并打印轨迹
└── reports/                   # 验证结果（validation-report.json/md、轨迹副本）
```

## 数值方法

- **离散（默认 `fem-q1-lump`）**：`N×N` 个双线性 Q1 单元（N=40/80），
  2×2 Gauss 积分装配刚度 `K=∫∇φ·∇φ`；陶瓷柱边界与网格线对齐
  （中心为 0.05 的倍数、边长 0.2 ⇒ 半边长恰为 `4h`/`8h`），柱内单元取 ε=9；
  行和集中质量 `M`（对角，含 h²/4 的单元贡献）。针点 A/B 在两档网格上均恰为
  节点，直接取节点值（任意点支持双线性插值）。
- **特征求解**：广义问题 `K u = λ M u` 经 `A=M^{-1/2} K M^{-1/2}` 对称化；
  确定性随机起点的全重正交 Lanczos（180 维）取最小两个 Ritz 对，再用
  Jacobi 预条件 CG 做逆迭代精化（第一阶 8 轮、第二阶亏格投影 16 轮），
  残差可达 1e-8 量级。全程稀疏、O(N²) 内存。
- **归一化与 κ**：解出欧氏单位 `w₁` 后还原 `u₀=M^{-1/2}w₁`，按
  `u = u₀/√(u₀ᵀQ u₀)` 归一（集中质量格式 Q=M；节点差分格式 Q=h²diagε），
  保证 `∬εu₁²=1`，随后 `κ_A=|u₁(A)|`、`κ_B=|u₁(B)|`。
- **交叉格式**：`probe` 工具还实现了节点五点差分（含边界环
  inclusive/exclusive/cell 三种 ε 归属）。它与 Q1 集中质量在锚点上一致到
  公差以内；默认采用与题给三位小数 κ 完全吻合的 Q1 格式。

CLI 配置示例：

```bash
echo '{"N":80,"columns":[{"cx":0.65,"cy":0.5,"eps":9}]}' \
  | ./solver/build/cavity-solve
# {"ok":true,"lambda1":7.995836093,"lambda2":32.57796041,"gap":24.58212432,
#  "kappaA":0.3055720012,"kappaB":0.6781801731,"rss_kb":13400,...}
```

C ABI：`char* cavity_solve_json(const char*); void cavity_free(void*);`
（返回 malloc 的 JSON 字符串），可用 ctypes 或直接链接
`-lcavity_bench` 调用；`cavity_version()` 返回版本。

## 切馈台规则（与题面逐条对应）

- **初态**：无柱、`feed=retracted`、`active_needle=null`（待机）。
- **合法改配直存**：退馈待机态下，几何合法（0–2 柱、边长 0.2、
  ε∈(1,12]、完整在腔内、不含针、互不正面积重叠）的配置立即原子写入
  状态文件；同时仍跑 40/80 评估供观测。
- **开馈 `open_feed`**：细格须 `λ₁≤Λ` 且 `λ₂−λ₁≥Δ` 且 40/80 λ₁ 相对差
  ≤1%；在 `κ≥κ₀` 的针中选 κ 最大者，**并列选 A**；无达标针则失配驳回、
  保持退馈。
- **在馈改配 `configure`**：先做合法性与收敛门；再按细格准则审查新配置：
  超差（网格不收敛）、`λ₁>Λ`、`gap<Δ`（双柱混模）一律**驳回并保旧态**；
  准则通过后执行留用规则——**当前在用针 κ≥κ₀ 就留用**（即使另一针 κ 更大，
  如 S2 的 B=0.372 vs A=0.483）；当前针不足则切到 κ 最大的达标备针
  （S3：B=0.306 → A=0.678）；两针都不达标则失配驳回。
- **持久化/重启可读**：每条命令后把完整状态（配置、馈电、在用针、限、
  序号、审计历史）原子写 `state.json`（tmp+fsync+rename）；服务启动加载，
  损坏文件备份为 `.corrupt` 并重建。

HTTP 接口（`Content-Type: application/json`）：

| 方法路径 | 说明 |
|---|---|
| `GET /health` | 存活 + 版本 + 当前状态 |
| `GET /api/state` | 读取持久化状态 |
| `POST /api/command` | 执行命令：`reset` / `configure` / `open_feed` / `retract_feed` / `add_column` / `move_column` / `remove_column` / `evaluate` / `get_state` |
| `POST /api/evaluate` | 仅评估 `{"columns":[...]}`，不改状态 |

命令/响应示例：

```bash
curl -s localhost:18080/api/command -H 'Content-Type: application/json' -d '{
  "cmd":"configure","columns":[{"cx":0.65,"cy":0.5,"eps":9}]}'
curl -s localhost:18080/api/command -H 'Content-Type: application/json' -d '{"cmd":"open_feed"}'
```

规则级驳回 HTTP 仍为 200，响应体 `"accepted":false,"decision":"reject-criteria"`
且 `state` 为保旧态后的快照；JSON 语法/协议错误返回 400。

## 本地构建与自测

```bash
make all                       # 构建 solver/build/cavity-solve、libcavity_bench.so、probe
python3 scripts/selftest.py   # 全量自测（约 15–40 s，取决于机器）
```

`selftest.py` 参数：

- `--outdir DIR`：逐例 JSON、批量轨迹、缓存、HTTP 状态与日志的输出目录；
  缺省自动 `mktemp -d /tmp/solo-check.XXXXXXXX`；
- `--keep`：保留自动临时目录（默认用完清理）；显式 `--outdir` 时目录默认保留；
- `--skip-build`：跳过构建（已构建时）；
- `--report-dir DIR`：验证报告目录，默认 `/workspace/reports`。

退出码 0 表示全部检查通过。最近一次运行的权威结果见
`reports/validation-report.md` / `.json`（含全部 59 项检查与逐例数值）。

只跑规定序列（需要先启动台站）：

```bash
python3 station/server.py --port 8080            # 终端 A
python3 scripts/scenario_client.py http://127.0.0.1:8080
```

## Docker Compose 启动切馈台

```bash
docker compose up --build            # 前台；宿主端口 18080 → 容器 8080
# 或后台：
docker compose up -d --build
curl -s http://127.0.0.1:18080/health
python3 scripts/scenario_client.py http://127.0.0.1:18080
# 容器内一键复现（构建 repro 镜像服务并跑完整序列）：
docker compose --profile check up --build repro
```

状态与求解缓存分别挂在命名卷 `gsb-feed-station-data`、
`gsb-feed-station-cache`；`docker compose restart feed-station` 后
`GET /api/state` 仍为驳回后的保旧态（S4 结束态：0.35 单柱、开馈、A）。

## 依赖与运行环境

- 构建 C++：g++（C++17；Debian 12 / gcc 12 验证），`make`；无第三方库。
  CLI 以 `-static-libstdc++ -static-libgcc` 链接，运行仅需 glibc。
- 台站与脚本：Python 3.10+（仅标准库；本环境 Python 3.11 验证）。
- Docker：支持 Compose v2（`docker compose`）；镜像多阶段基于
  `gcc:12-bookworm` 与 `python:3.11-slim-bookworm`。
- 资源：C++ 求解器单例 N=80 峰值 RSS ≤ ~21 MiB（自报 VmHWM ≈ 13.4 MiB），
  单次求解 ≈ 0.8–1.5 s（12 核机器）；台站为轻量 Python 进程，求解以短生命周期
  子进程调用，内存预算独立计量。

## 验证结论

`scripts/selftest.py` 覆盖：C++ 三件产物（CLI/共享库/probe）与 C ABI 示例构建、
题给锚点公差、40/80 收敛门、32 MiB 内存门、进程内与 HTTP 双路规定序列、
驳回保旧态、进程/HTTP 双重重启可读、7 类非法配置、`x/y/epsilon/side` 别名
兼容、交付物与 Compose 约定（有 docker 时额外 `docker compose config` 校验）。
最近一次运行的逐项结果与计数见 `reports/validation-report.md` / `.json`
（退出码 0 即全部通过）。题给四个关键数值
`7.99 / 24.6 / 0.678` 与 `0.483 / 0.372`、双柱 `8.16` 均在指定公差内复现，
状态机决策轨迹与题面完全一致，驳回保旧态与重启可读均经进程内与 HTTP 双重验证。

便捷入口：`scripts/reproduce.sh`（等价于 `make all && python3 scripts/selftest.py "$@"`）。
