// cavity_bench.h — GSB 射频腔配谐台架 C++ 求解库
//
// 求解二维单位方腔 [0,1]^2 四壁 Dirichlet(u=0) 的广义特征问题
//
//     -Δ u = λ ε(x,y) u,   0 < λ1 < λ2
//     ∬_Ω ε u1^2 dxdy = 1
//
// 腔内可放置 0..2 根边长 0.2 的方形陶瓷柱（中心 cx,cy，介电常数 eps∈(1,12]，
// 柱外 ε=1）。针 A=(0.15,0.5)、B=(0.85,0.5)，κ = |u1(针)|。
//
// 本库为纯 C++17、无外部依赖、稀疏 Lanczos 求解，N=80 格时峰值 RSS 远低于
// 32 MiB。既可以编译为 CLI（cavity-solve），也可以编译为共享库
// libcavity_bench.so（C ABI，供切馈台 ctypes/直接链接调用）。
#pragma once

#include <cstddef>
#include <string>
#include <vector>

namespace cavitybench {

struct Column {
    double cx = 0.5;   // 柱中心 x ∈ [0.1,0.9]（边长 0.2，半边长 0.1）
    double cy = 0.5;   // 柱中心 y
    double eps = 9.0;  // 柱内介电常数 ∈ (1,12]
    double half = 0.1; // 半边长（题目固定 0.2 边长）
};

struct Needle {
    double x, y;
};

struct SolveOptions {
    int N = 80;                 // 每边分格数（40 或 80；节点网格为 (N+1)^2）
    int lanczos_iters = 180;     // Lanczos 最大迭代数（>= 所需 Ritz 维数）
    double tol = 1e-11;          // （保留）求解容差
    // ε 在柱边界网格节点上的归属：
    //   "inclusive"  : 点落在闭方形 [cx-h,cx+h]×[cy-h,cy+h] 内即取柱 ε
    //   "exclusive"  : 仅严格内部取柱 ε，边界环取 1
    //   "cell"       : 节点质量按周围网格单元的 ε 面积加权（FEM/有限体积）
    std::string boundary = "inclusive";
    // 离散格式：
    //   "fem-q1-lump": 双线性 Q1 有限元 + 行和集中质量（默认；与题给锚点一致）
    //   "fd-node"    : 节点中心五点差分 + 对角集中质量（节点求积 h^2）
    std::string scheme = "fem-q1-lump";
    bool want_vector = false;    // 是否回填第一阶归一化特征向量（按内部节点）
};

struct EigenResult {
    bool ok = false;
    std::string error;
    double lambda1 = 0.0;
    double lambda2 = 0.0;
    double gap = 0.0;            // lambda2 - lambda1
    double kappaA = 0.0;         // |u1(A)|，归一化后
    double kappaB = 0.0;         // |u1(B)|
    double kappaAt(const Needle& n) const;
    int dofs = 0;
    int lanczos_k = 0;
    double residual1 = 0.0;      // ||A w1 - λ1 w1|| / (||w1||·max(1,|λ1|))
    double residual2 = 0.0;      // 第二阶同样的相对残差
    int cg_iters1 = 0;           // 第一阶逆迭代 CG 总迭代数（诊断）
    int cg_iters2 = 0;
    double rss_kb = 0.0;         // 本进程峰值 RSS（如可获得）
    // want_vector=true 时：长度 dofs，与内部节点 id(i,j)=(i-1)+(j-1)*(N-1) 对应，
    // 已按 ∬εu²=1 归一化的物理特征函数 u（不是变换后的 w）。
    std::vector<double> u1;
};

// 核心求解。cols 为空即无柱。needles 缺省为 A、B。
EigenResult solve(const std::vector<Column>& cols,
                  const SolveOptions& opt = SolveOptions{},
                  const std::vector<Needle>& needles = {{0.15, 0.5}, {0.85, 0.5}});

// 几何/合法性校验（与切馈台规则共用）。返回空串表示合法，否则返回中文原因。
std::string validateConfig(const std::vector<Column>& cols);

// 解析 JSON 配置（极简内置解析器，支持本项目所用字段）。
// 配置形如：{"N":80,"columns":[{"cx":0.65,"cy":0.5,"eps":9}],
//           "boundary":"inclusive","scheme":"fd-node"}
// 失败时 ok=false。
struct JsonConfig {
    bool ok = false;
    std::string error;
    SolveOptions opt;
    std::vector<Column> cols;
};
JsonConfig parseConfigJson(const std::string& text);

// 把 EigenResult 序列化为 JSON（不含特征向量时紧凑；含向量时可选）。
std::string resultToJson(const EigenResult& r, const SolveOptions& opt);

} // namespace cavitybench

// C ABI：供共享库调用方 / ctypes 使用。
// cavity_solve_json 接收 JSON 配置字符串，返回 malloc 分配的 JSON 字符串
// （调用方须用 cavity_free 释放）；失败也返回 JSON（{"ok":false,...}）。
extern "C" {
char* cavity_solve_json(const char* config_json);
void cavity_free(void* ptr);
const char* cavity_version(void);
}
