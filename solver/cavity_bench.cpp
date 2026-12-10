// cavity_bench.cpp — 射频腔配谐台架 C++ 求解库实现（纯 C++17，无外部依赖）
#include "cavity_bench.h"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <functional>
#include <sstream>
#include <stdexcept>
#include <vector>
#include <sys/resource.h>
#include <unistd.h>

namespace cavitybench {

// ---------------------------------------------------------------------------
// 小工具
// ---------------------------------------------------------------------------
static double peakRssKb() {
    // Linux: VmHWM 为进程峰值常驻内存（KB）。
    std::ifstream f("/proc/self/status");
    std::string line;
    while (std::getline(f, line)) {
        if (line.rfind("VmHWM:", 0) == 0) {
            long kb = 0;
            std::sscanf(line.c_str(), "VmHWM: %ld kB", &kb);
            return (double)kb;
        }
    }
    struct rusage ru;
    if (getrusage(RUSAGE_SELF, &ru) == 0) return (double)ru.ru_maxrss; // Linux: KB
    return 0.0;
}

static bool containsPoint(const Column& c, double x, double y, bool strict) {
    double x0 = c.cx - c.half, x1 = c.cx + c.half;
    double y0 = c.cy - c.half, y1 = c.cy + c.half;
    if (strict) return x > x0 && x < x1 && y > y0 && y < y1;
    return x >= x0 && x <= x1 && y >= y0 && y <= y1;
}

std::string validateConfig(const std::vector<Column>& cols) {
    if (cols.size() > 2) return "柱数量非法：腔内最多放置 2 根方柱";
    const Needle NA{0.15, 0.5}, NB{0.85, 0.5};
    for (size_t k = 0; k < cols.size(); ++k) {
        const auto& c = cols[k];
        if (!(c.eps > 1.0 && c.eps <= 12.0))
            return "介电常数非法：ε 必须满足 1 < ε ≤ 12";
        if (std::fabs(c.half - 0.1) > 1e-9)
            return "方柱边长非法：固定为 0.2（半边长 0.1）";
        // 方柱必须完整位于 [0,1]^2 内
        if (c.cx - c.half < -1e-12 || c.cx + c.half > 1.0 + 1e-12 ||
            c.cy - c.half < -1e-12 || c.cy + c.half > 1.0 + 1e-12)
            return "柱中心非法：边长 0.2 的方柱须完整位于腔体内（中心∈[0.1,0.9]）";
        // 不得包含针（针落在柱闭方形内即非法）
        for (const Needle& n : {NA, NB}) {
            if (containsPoint(c, n.x, n.y, false))
                return "柱位非法：方柱不得包含馈电针 A/B";
        }
    }
    // 两两不重叠（正面积相交即重叠；边/点接触允许）
    for (size_t a = 0; a < cols.size(); ++a)
        for (size_t b = a + 1; b < cols.size(); ++b) {
            const auto& A = cols[a], &B = cols[b];
            double ox = std::min(A.cx + A.half, B.cx + B.half) -
                        std::max(A.cx - A.half, B.cx - B.half);
            double oy = std::min(A.cy + A.half, B.cy + B.half) -
                        std::max(A.cy - A.half, B.cy - B.half);
            if (ox > 1e-9 && oy > 1e-9)
                return "柱位非法：两根方柱不得重叠";
        }
    return "";
}

// ---------------------------------------------------------------------------
// 极简 JSON 解析器（仅覆盖配置/结果所需子集）
// ---------------------------------------------------------------------------
namespace jsonmini {
struct Value {
    enum Type { NUL, BOOL, NUM, STR, ARR, OBJ } type = NUL;
    bool b = false;
    double num = 0;
    std::string str;
    std::vector<Value> arr;
    std::vector<std::pair<std::string, Value>> obj;
    const Value* find(const std::string& k) const {
        if (type != OBJ) return nullptr;
        for (auto& kv : obj) if (kv.first == k) return &kv.second;
        return nullptr;
    }
    double numOr(double d) const { return type == NUM ? num : d; }
    std::string strOr(const std::string& s) const { return type == STR ? str : s; }
};

struct Parser {
    const char* p;
    explicit Parser(const std::string& s) : p(s.c_str()) {}
    void ws() { while (*p && (*p == ' ' || *p == '\t' || *p == '\n' || *p == '\r')) ++p; }
    Value parse() { ws(); Value v = val(); ws(); return v; }
    Value val() {
        ws();
        if (*p == '{') return object();
        if (*p == '[') return array();
        if (*p == '"') return string();
        if (*p == 't' || *p == 'f') return boolean();
        if (*p == 'n') { p += 4; return Value{}; }
        return number();
    }
    Value object() {
        Value v; v.type = Value::OBJ; ++p; ws();
        if (*p == '}') { ++p; return v; }
        while (true) {
            ws(); Value k = string(); ws();
            if (*p != ':') throw std::runtime_error("JSON: expected ':'");
            ++p; Value w = val();
            v.obj.emplace_back(k.str, std::move(w));
            ws();
            if (*p == ',') { ++p; continue; }
            if (*p == '}') { ++p; break; }
            throw std::runtime_error("JSON: expected ',' or '}'");
        }
        return v;
    }
    Value array() {
        Value v; v.type = Value::ARR; ++p; ws();
        if (*p == ']') { ++p; return v; }
        while (true) {
            v.arr.push_back(val()); ws();
            if (*p == ',') { ++p; continue; }
            if (*p == ']') { ++p; break; }
            throw std::runtime_error("JSON: expected ',' or ']'");
        }
        return v;
    }
    Value string() {
        Value v; v.type = Value::STR;
        if (*p != '"') throw std::runtime_error("JSON: expected string");
        ++p;
        std::string s;
        while (*p && *p != '"') {
            if (*p == '\\') {
                ++p;
                switch (*p) {
                    case '"': s.push_back('"'); break;
                    case '\\': s.push_back('\\'); break;
                    case '/': s.push_back('/'); break;
                    case 'n': s.push_back('\n'); break;
                    case 't': s.push_back('\t'); break;
                    case 'r': s.push_back('\r'); break;
                    case 'b': s.push_back('\b'); break;
                    case 'f': s.push_back('\f'); break;
                    case 'u': {
                        unsigned code = (unsigned)std::strtoul(p + 1, nullptr, 16);
                        p += 4;
                        if (code < 0x80) s.push_back((char)code);
                        else if (code < 0x800) {
                            s.push_back((char)(0xC0 | (code >> 6)));
                            s.push_back((char)(0x80 | (code & 0x3F)));
                        } else {
                            s.push_back((char)(0xE0 | (code >> 12)));
                            s.push_back((char)(0x80 | ((code >> 6) & 0x3F)));
                            s.push_back((char)(0x80 | (code & 0x3F)));
                        }
                        break;
                    }
                    default: s.push_back(*p);
                }
                ++p;
            } else {
                s.push_back(*p++);
            }
        }
        if (*p != '"') throw std::runtime_error("JSON: unterminated string");
        ++p;
        v.str = s;
        return v;
    }
    Value boolean() {
        Value v; v.type = Value::BOOL;
        if (std::strncmp(p, "true", 4) == 0) { v.b = true; p += 4; }
        else if (std::strncmp(p, "false", 5) == 0) { v.b = false; p += 5; }
        else throw std::runtime_error("JSON: bad bool");
        return v;
    }
    Value number() {
        const char* start = p;
        if (*p == '-' || *p == '+') ++p;
        while (*p && (std::isdigit((unsigned char)*p) || *p == '.' || *p == 'e' ||
                      *p == 'E' || *p == '+' || *p == '-'))
            ++p;
        Value v; v.type = Value::NUM;
        v.num = std::strtod(std::string(start, p - start).c_str(), nullptr);
        return v;
    }
};

static Value parseJson(const std::string& s) { return Parser(s).parse(); }
} // namespace jsonmini

JsonConfig parseConfigJson(const std::string& text) {
    JsonConfig cfg;
    try {
        jsonmini::Value root = jsonmini::parseJson(text);
        if (root.type != jsonmini::Value::OBJ) throw std::runtime_error("配置根必须是对象");
        if (const auto* v = root.find("N")) cfg.opt.N = (int)v->numOr(80);
        if (const auto* v = root.find("n")) cfg.opt.N = (int)v->numOr(80);
        if (const auto* v = root.find("scheme")) cfg.opt.scheme = v->strOr("fem-q1-lump");
        if (const auto* v = root.find("boundary")) cfg.opt.boundary = v->strOr("inclusive");
        if (const auto* v = root.find("lanczos_iters")) cfg.opt.lanczos_iters = (int)v->numOr(220);
        if (const auto* v = root.find("want_vector")) cfg.opt.want_vector = (v->type == jsonmini::Value::BOOL ? v->b : false);
        if (const auto* arr = root.find("columns")) {
            if (arr->type != jsonmini::Value::ARR) throw std::runtime_error("columns 必须是数组");
            for (const auto& cv : arr->arr) {
                Column c;
                if (const auto* v = cv.find("cx")) c.cx = v->num;
                if (const auto* v = cv.find("x")) c.cx = v->num;
                if (const auto* v = cv.find("cy")) c.cy = v->num;
                if (const auto* v = cv.find("y")) c.cy = v->num;
                if (const auto* v = cv.find("eps")) c.eps = v->num;
                if (const auto* v = cv.find("epsilon")) c.eps = v->num;
                if (const auto* v = cv.find("half")) c.half = v->num;
                if (const auto* v = cv.find("side")) c.half = v->num / 2.0;
                cfg.cols.push_back(c);
            }
        }
        cfg.ok = true;
    } catch (std::exception& e) {
        cfg.ok = false;
        cfg.error = e.what();
    }
    return cfg;
}

// ---------------------------------------------------------------------------
// 稀疏 CSR 矩阵（对称）
// ---------------------------------------------------------------------------
struct CsrMatrix {
    int n = 0;
    std::vector<int> rowptr, colidx;
    std::vector<double> val;
    // 以 (row,col) 累加的装配器
    std::vector<std::vector<std::pair<int, double>>> rows;
    void init(int n_) { n = n_; rows.assign(n_, {}); }
    void add(int r, int c, double x) {
        if (r < 0 || c < 0 || r >= n || c >= n) return;
        rows[r].push_back({c, x});
    }
    void finalize() {
        rowptr.assign(n + 1, 0);
        colidx.clear(); val.clear();
        for (int r = 0; r < n; ++r) {
            // 合并同列
            auto& rv = rows[r];
            std::sort(rv.begin(), rv.end(), [](auto& a, auto& b) { return a.first < b.first; });
            for (size_t i = 0; i < rv.size();) {
                size_t j = i;
                double s = 0;
                while (j < rv.size() && rv[j].first == rv[i].first) { s += rv[j].second; ++j; }
                if (s != 0.0) { colidx.push_back(rv[i].first); val.push_back(s); }
                i = j;
            }
            rowptr[r + 1] = (int)colidx.size();
        }
        rows.clear();
    }
    void matvec(const std::vector<double>& x, std::vector<double>& y) const {
        y.assign(n, 0.0);
        for (int r = 0; r < n; ++r) {
            double s = 0;
            for (int k = rowptr[r]; k < rowptr[r + 1]; ++k) s += val[k] * x[colidx[k]];
            y[r] = s;
        }
    }
};

// ---------------------------------------------------------------------------
// 对称三对角 Jacobi 特征分解（稳健、无外部依赖）
// 输入 alpha[0..k-1] 对角，beta[1..k-1] 次对角（beta[0] 不用）。
// 输出升序特征值 eig 与特征向量矩阵 V（V[i*k+j] = 第 j 个特征向量第 i 分量）。
// ---------------------------------------------------------------------------
static void tridiagEigenJacobi(const std::vector<double>& alpha,
                               const std::vector<double>& beta,
                               std::vector<double>& eig,
                               std::vector<double>& V) {
    int k = (int)alpha.size();
    std::vector<double> A(k * k, 0.0);
    for (int i = 0; i < k; ++i) A[i * k + i] = alpha[i];
    for (int i = 1; i < k; ++i) { A[i * k + (i - 1)] = beta[i]; A[(i - 1) * k + i] = beta[i]; }
    V.assign(k * k, 0.0);
    for (int i = 0; i < k; ++i) V[i * k + i] = 1.0;

    double scale = 0;
    for (int i = 0; i < k; ++i) scale += std::fabs(A[i * k + i]);
    scale = std::max(scale / k, 1e-30);
    const double off_tol = 1e-14 * scale * k;

    for (int sweep = 0; sweep < 80; ++sweep) {
        double off = 0;
        for (int p = 0; p < k; ++p)
            for (int q = p + 1; q < k; ++q) off += A[p * k + q] * A[p * k + q];
        if (std::sqrt(off) <= off_tol) break;
        for (int ip = 0; ip < k - 1; ++ip) {
            for (int iq = ip + 1; iq < k; ++iq) {
                double aipiq = A[ip * k + iq];
                if (std::fabs(aipiq) < 1e-30 * scale) continue;
                double tau = (A[iq * k + iq] - A[ip * k + ip]) / (2.0 * aipiq);
                double t;
                if (tau >= 0) t = 1.0 / (tau + std::sqrt(1.0 + tau * tau));
                else t = -1.0 / (-tau + std::sqrt(1.0 + tau * tau));
                double c = 1.0 / std::sqrt(1.0 + t * t);
                double s = t * c;
                for (int i = 0; i < k; ++i) {
                    double g = A[i * k + ip], h = A[i * k + iq];
                    A[i * k + ip] = c * g - s * h;
                    A[i * k + iq] = s * g + c * h;
                }
                for (int i = 0; i < k; ++i) {
                    double g = A[ip * k + i], h = A[iq * k + i];
                    A[ip * k + i] = c * g - s * h;
                    A[iq * k + i] = s * g + c * h;
                }
                for (int i = 0; i < k; ++i) {
                    double g = V[i * k + ip], h = V[i * k + iq];
                    V[i * k + ip] = c * g - s * h;
                    V[i * k + iq] = s * g + c * h;
                }
            }
        }
    }
    eig.resize(k);
    for (int i = 0; i < k; ++i) eig[i] = A[i * k + i];
    std::vector<int> ord(k);
    for (int i = 0; i < k; ++i) ord[i] = i;
    std::sort(ord.begin(), ord.end(), [&](int a, int b) { return eig[a] < eig[b]; });
    std::vector<double> Ve(k * k);
    std::vector<double> es(k);
    for (int j = 0; j < k; ++j) {
        es[j] = eig[ord[j]];
        for (int i = 0; i < k; ++i) Ve[i * k + j] = V[i * k + ord[j]];
    }
    eig.swap(es);
    V.swap(Ve);
}

// Lanczos 求对称矩阵 A（以 matvec 给出）的最小两个 Ritz 对。
// 返回 Ritz 值 lam1/lam2 与对应的欧氏单位 Ritz 向量 w1/w2（长度 n）。
// 只在结束时做一次三对角 Jacobi，控制内存与耗时。
static void lanczosTwoSmallest(
    int n,
    const std::function<void(const std::vector<double>&, std::vector<double>&)>& amatvec,
    int maxit,
    double& lam1, double& lam2,
    std::vector<double>& w1, std::vector<double>& w2,
    int& kused) {
    maxit = std::min(maxit, n);
    std::vector<std::vector<double>> V;
    V.reserve(maxit);
    std::vector<double> alpha, beta;
    alpha.reserve(maxit); beta.reserve(maxit + 1);
    beta.push_back(0.0); // beta[0] 占位；beta[i] 连接 alpha[i-1] 与 alpha[i]

    // 确定性伪随机起点（LCG），保证对对称构型的奇/偶模都有非零重叠。
    std::vector<double> v(n);
    uint64_t seed = 0x5EED1234ULL;
    double norm0 = 0;
    for (int i = 0; i < n; ++i) {
        seed = seed * 6364136223846793005ULL + 1442695040888963407ULL;
        double r = (double)((seed >> 33) & 0x7FFFFFFF) / (double)0x7FFFFFFF - 0.5;
        v[i] = r;
        norm0 += r * r;
    }
    norm0 = std::sqrt(norm0);
    for (double& x : v) x /= norm0;
    V.push_back(v);

    std::vector<double> w(n), av(n);
    int k = 0;
    for (k = 0; k < maxit; ++k) {
        amatvec(V[k], av);
        for (int i = 0; i < n; ++i) w[i] = av[i] - (k > 0 ? beta[k] * V[k - 1][i] : 0.0);
        double a = 0;
        for (int i = 0; i < n; ++i) a += V[k][i] * w[i];
        alpha.push_back(a);
        for (int i = 0; i < n; ++i) w[i] -= a * V[k][i];
        // 全重正交（两遍），保证 Lanczos 基正交、Ritz 值可靠
        for (int pass = 0; pass < 2; ++pass) {
            for (int j = 0; j <= k; ++j) {
                double d = 0;
                for (int i = 0; i < n; ++i) d += w[i] * V[j][i];
                for (int i = 0; i < n; ++i) w[i] -= d * V[j][i];
            }
        }
        double b = 0;
        for (int i = 0; i < n; ++i) b += w[i] * w[i];
        b = std::sqrt(b);
        beta.push_back(b);
        if (b < 1e-14) { ++k; break; } // Krylov 不变子空间（罕见）
        std::vector<double> nv(n);
        for (int i = 0; i < n; ++i) nv[i] = w[i] / b;
        V.push_back(std::move(nv));
    }
    int kk = k; // alpha 长度
    kused = kk;
    std::vector<double> eig, Z;
    tridiagEigenJacobi(alpha, beta, eig, Z);
    lam1 = eig[0];
    lam2 = eig.size() > 1 ? eig[1] : eig[0];
    w1.assign(n, 0.0);
    w2.assign(n, 0.0);
    for (int j = 0; j < kk; ++j) {
        double z1 = Z[j * kk + 0];
        double z2 = eig.size() > 1 ? Z[j * kk + 1] : 0.0;
        for (int i = 0; i < n; ++i) { w1[i] += z1 * V[j][i]; w2[i] += z2 * V[j][i]; }
    }
    double n1 = 0, n2 = 0;
    for (int i = 0; i < n; ++i) { n1 += w1[i] * w1[i]; n2 += w2[i] * w2[i]; }
    n1 = std::sqrt(n1); n2 = std::sqrt(n2);
    if (n1 > 0) for (double& x : w1) x /= n1;
    if (n2 > 0) for (double& x : w2) x /= n2;
}

// 预条件共轭梯度求解 A x = b（A 由 amatvec 给出，Jacobi 预条件对角 diagA）。
// 返回实际迭代数；x 初始值作为初猜（可为零向量）。
static int cgSolve(
    int n,
    const std::function<void(const std::vector<double>&, std::vector<double>&)>& amatvec,
    const std::vector<double>& diagA,
    const std::vector<double>& b,
    std::vector<double>& x,
    double rtol, int maxiter) {
    std::vector<double> r(n), z(n), p(n), Ap(n);
    amatvec(x, Ap);
    for (int i = 0; i < n; ++i) r[i] = b[i] - Ap[i];
    double bn = 0; for (double v : b) bn += v * v; bn = std::sqrt(bn);
    if (bn == 0) bn = 1.0;
    double r0 = 0; for (double v : r) r0 += v * v; r0 = std::sqrt(r0);
    if (r0 <= rtol * bn) return 0;
    for (int i = 0; i < n; ++i) z[i] = r[i] / diagA[i];
    p = z;
    double rz = 0; for (int i = 0; i < n; ++i) rz += r[i] * z[i];
    int it = 0;
    for (it = 1; it <= maxiter; ++it) {
        amatvec(p, Ap);
        double pAp = 0; for (int i = 0; i < n; ++i) pAp += p[i] * Ap[i];
        if (!(pAp > 0)) break;
        double alpha = rz / pAp;
        for (int i = 0; i < n; ++i) { x[i] += alpha * p[i]; r[i] -= alpha * Ap[i]; }
        double rn = 0; for (double v : r) rn += v * v; rn = std::sqrt(rn);
        if (rn <= rtol * bn) break;
        for (int i = 0; i < n; ++i) z[i] = r[i] / diagA[i];
        double rzNew = 0; for (int i = 0; i < n; ++i) rzNew += r[i] * z[i];
        double beta = rzNew / std::max(rz, 1e-300);
        for (int i = 0; i < n; ++i) p[i] = z[i] + beta * p[i];
        rz = rzNew;
    }
    return it;
}

// Rayleigh 商 λ = wᵀ A w（w 欧氏单位）。
static double rayleigh(int n,
                       const std::function<void(const std::vector<double>&, std::vector<double>&)>& amatvec,
                       const std::vector<double>& w) {
    std::vector<double> Aw(n);
    amatvec(w, Aw);
    double q = 0; for (int i = 0; i < n; ++i) q += w[i] * Aw[i];
    return q;
}

static double relResidual(int n,
                          const std::function<void(const std::vector<double>&, std::vector<double>&)>& amatvec,
                          const std::vector<double>& w, double lam) {
    std::vector<double> Aw(n), d(n);
    amatvec(w, Aw);
    double e = 0, wn = 0;
    for (int i = 0; i < n; ++i) { d[i] = Aw[i] - lam * w[i]; e += d[i] * d[i]; wn += w[i] * w[i]; }
    return std::sqrt(e) / std::max(std::sqrt(wn), 1e-300) / std::max(1.0, std::fabs(lam));
}

// ---------------------------------------------------------------------------
// 主求解
// ---------------------------------------------------------------------------
double EigenResult::kappaAt(const Needle& n) const {
    // 简单情形由 solve 直接填 kappaA/kappaB；此方法保留给外部向量插值。
    (void)n;
    return 0.0;
}

EigenResult solve(const std::vector<Column>& cols,
                  const SolveOptions& optIn,
                  const std::vector<Needle>& needles) {
    SolveOptions opt = optIn;
    EigenResult R;
    R.rss_kb = peakRssKb();
    auto illegal = validateConfig(cols);
    if (!illegal.empty()) { R.error = illegal; R.ok = false; return R; }
    if (opt.N < 8 || opt.N > 400) { R.error = "网格阶数 N 超出支持范围 [8,400]"; R.ok = false; return R; }
    if (opt.scheme != "fd-node" && opt.scheme != "fem-q1-lump") {
        R.error = "未知离散格式: " + opt.scheme; R.ok = false; return R;
    }

    const int N = opt.N;
    const double h = 1.0 / N;
    const int NN = N + 1; // 每边节点数
    // 内部节点 id：(i-1) + (j-1)*(N-1)，i,j ∈ 1..N-1
    const int M = (N - 1) * (N - 1);
    R.dofs = M;
    auto gid = [&](int i, int j) -> int {
        if (i <= 0 || j <= 0 || i >= N || j >= N) return -1;
        return (i - 1) + (j - 1) * (N - 1);
    };

    CsrMatrix K; K.init(M);
    std::vector<double> Mdiag(M, 0.0); // 广义质量对角系数（K u = λ M u）
    std::vector<double> Qdiag(M, 0.0); // 归一化求积质量（uᵀ Q u = ∬εu²）

    auto epsAtNode = [&](int i, int j) -> double {
        double x = i * h, y = j * h;
        double e = 1.0;
        for (const Column& c : cols) {
            bool inside;
            if (opt.boundary == "exclusive") inside = containsPoint(c, x, y, true);
            else inside = containsPoint(c, x, y, false);
            if (inside) e = c.eps; // 列不重叠，后写即可
        }
        return e;
    };

    if (opt.scheme == "fd-node") {
        for (int j = 1; j <= N - 1; ++j) {
            for (int i = 1; i <= N - 1; ++i) {
                int p = gid(i, j);
                K.add(p, p, 4.0 / (h * h));
                int q;
                if ((q = gid(i - 1, j)) >= 0) K.add(p, q, -1.0 / (h * h));
                if ((q = gid(i + 1, j)) >= 0) K.add(p, q, -1.0 / (h * h));
                if ((q = gid(i, j - 1)) >= 0) K.add(p, q, -1.0 / (h * h));
                if ((q = gid(i, j + 1)) >= 0) K.add(p, q, -1.0 / (h * h));
                double e;
                if (opt.boundary == "cell") {
                    // 节点周围 4 个 h×h 单元的 ε（按单元中心归属）面积平均
                    double sum = 0; int cnt = 0;
                    for (int dj = -1; dj <= 0; ++dj)
                        for (int di = -1; di <= 0; ++di) {
                            int ci = i + di, cj = j + dj; // 单元 (ci,cj) 覆盖 [ci h,(ci+1)h]
                            if (ci < 0 || cj < 0 || ci >= N || cj >= N) continue;
                            double cx = (ci + 0.5) * h, cy = (cj + 0.5) * h;
                            double ce = 1.0;
                            for (const Column& c : cols)
                                if (containsPoint(c, cx, cy, false)) ce = c.eps;
                            sum += ce; ++cnt;
                        }
                    e = sum / cnt;
                } else {
                    e = epsAtNode(i, j);
                }
                Mdiag[p] = e;                 // PDE 质量项 ε
                Qdiag[p] = h * h * e;        // 节点求积 ∬εu² ≈ h² Σ ε u²
            }
        }
    } else {
        // Q1 双线性有限元 + 行和集中质量。2×2 Gauss 积分装配刚度。
        // 节点全局编号 g(i,j)=j*NN+i；单元 e=(i,j) 四角 (i,j),(i+1,j),(i+1,j+1),(i,j+1)。
        auto gn = [&](int i, int j) { return j * NN + i; };
        // Q1 形函数及其对物理坐标导数（参考坐标 ξ,η∈[-1,1]，单元边长 h）
        auto q1Grad = [&](int corner, double xi, double eta,
                          double& dNdx, double& dNdy) {
            // corner: 0=(-1,-1) 1=(+1,-1) 2=(+1,+1) 3=(-1,+1)
            static const double sx[4] = {-1, 1, 1, -1};
            static const double sy[4] = {-1, -1, 1, 1};
            double s = sx[corner], t = sy[corner];
            double dN_dxi = s * (1 + t * eta) / 4.0;
            double dN_deta = t * (1 + s * xi) / 4.0;
            dNdx = dN_dxi * (2.0 / h);
            dNdy = dN_deta * (2.0 / h);
        };
        const double gpts[2] = {-1.0 / std::sqrt(3.0), 1.0 / std::sqrt(3.0)};
        const double gw = 1.0; // 2×2 高斯权重各为 1（参考域权重）
        for (int j = 0; j < N; ++j) {
            for (int i = 0; i < N; ++i) {
                double cx = (i + 0.5) * h, cy = (j + 0.5) * h;
                double eeps = 1.0;
                for (const Column& c : cols)
                    if (containsPoint(c, cx, cy, false)) eeps = c.eps;
                int gnodes[4] = {gn(i, j), gn(i + 1, j), gn(i + 1, j + 1), gn(i, j + 1)};
                int ldof[4];
                for (int a = 0; a < 4; ++a) {
                    int gi = gnodes[a] % NN, gj = gnodes[a] / NN;
                    ldof[a] = gid(gi, gj); // 边界节点 → -1
                }
                double Ke[4][4] = {};
                for (int gx = 0; gx < 2; ++gx)
                    for (int gy = 0; gy < 2; ++gy) {
                        double xi = gpts[gx], eta = gpts[gy];
                        double wgt = gw * gw * (h * h / 4.0); // Jacobi |J|=h²/4
                        double gx_[4], gy_[4];
                        for (int a = 0; a < 4; ++a) q1Grad(a, xi, eta, gx_[a], gy_[a]);
                        for (int a = 0; a < 4; ++a)
                            for (int b = 0; b < 4; ++b)
                                Ke[a][b] += wgt * (gx_[a] * gx_[b] + gy_[a] * gy_[b]);
                    }
                for (int a = 0; a < 4; ++a) {
                    if (ldof[a] < 0) continue;
                    for (int b = 0; b < 4; ++b) {
                        if (ldof[b] < 0) continue;
                        K.add(ldof[a], ldof[b], Ke[a][b]);
                    }
                    // 行和集中质量：每个角点分到 ε * ∫cell N_a = ε h²/4
                    Mdiag[ldof[a]] += eeps * h * h / 4.0;
                    Qdiag[ldof[a]] += eeps * h * h / 4.0;
                }
            }
        }
    }
    K.finalize();

    // A = M^{-1/2} K M^{-1/2}，对称正定；其最小特征值即 λ1,λ2。
    std::vector<double> sqM(M);
    for (int p = 0; p < M; ++p) {
        if (!(Mdiag[p] > 0)) { R.error = "质量矩阵对角元非正（装配错误）"; R.ok = false; return R; }
        sqM[p] = std::sqrt(Mdiag[p]);
    }
    CsrMatrix KA; // 仅用于 matvec 时即时缩放，不额外存储
    auto amatvec = [&](const std::vector<double>& x, std::vector<double>& y) {
        std::vector<double> xs(M);
        for (int p = 0; p < M; ++p) xs[p] = x[p] / sqM[p];
        std::vector<double> kx(M);
        K.matvec(xs, kx);
        for (int p = 0; p < M; ++p) y[p] = kx[p] / sqM[p];
    };

    // 取 A 的对角元用于 Jacobi 预条件 CG。
    std::vector<double> diagA(M, 1.0);
    for (int r = 0; r < M; ++r) {
        double kd = 0;
        for (int kk = K.rowptr[r]; kk < K.rowptr[r + 1]; ++kk)
            if (K.colidx[kk] == r) kd = K.val[kk];
        diagA[r] = kd / Mdiag[r];
        if (!(diagA[r] > 0)) diagA[r] = 1.0;
    }

    double lam1 = 0, lam2 = 0;
    std::vector<double> w1, w2;
    int kused = 0;
    lanczosTwoSmallest(M, amatvec, opt.lanczos_iters, lam1, lam2, w1, w2, kused);

    // ---- 逆迭代 + CG 精化第一阶（Lanczos Ritz 向量已很接近，数轮即收敛）----
    int cg1 = 0;
    for (int round = 0; round < 8; ++round) {
        std::vector<double> y(M, 0.0);
        cg1 += cgSolve(M, amatvec, diagA, w1, y, 1e-13, 6000);
        double yn = 0; for (double v : y) yn += v * v; yn = std::sqrt(yn);
        if (yn < 1e-30) break;
        for (double& v : y) v /= yn;
        w1.swap(y);
        double q = rayleigh(M, amatvec, w1);
        if (q > 0) lam1 = q;
    }
    R.cg_iters1 = cg1;
    R.residual1 = relResidual(M, amatvec, w1, lam1);

    // ---- 第二阶：对 w1 正交亏格后逆迭代精化（A 对称，特征向量欧氏正交）----
    {
        double d = 0; for (int i = 0; i < M; ++i) d += w2[i] * w1[i];
        for (int i = 0; i < M; ++i) w2[i] -= d * w1[i];
        double wn = 0; for (double v : w2) wn += v * v; wn = std::sqrt(wn);
        if (wn > 1e-12) for (double& v : w2) v /= wn;
        else w2 = w1; // 兜底（不应发生）
    }
    int cg2 = 0;
    for (int round = 0; round < 16; ++round) {
        std::vector<double> y(M, 0.0);
        cg2 += cgSolve(M, amatvec, diagA, w2, y, 1e-13, 6000);
        // 亏格投影：y <- y - w1 (w1ᵀ y)
        double d = 0; for (int i = 0; i < M; ++i) d += w1[i] * y[i];
        for (int i = 0; i < M; ++i) y[i] -= d * w1[i];
        double yn = 0; for (double v : y) yn += v * v; yn = std::sqrt(yn);
        if (yn < 1e-30) break;
        for (double& v : y) v /= yn;
        w2.swap(y);
        double q = rayleigh(M, amatvec, w2);
        if (q > lam1) lam2 = q;
    }
    R.cg_iters2 = cg2;
    R.residual2 = relResidual(M, amatvec, w2, lam2);

    if (!(lam1 > 0) || !(lam2 > lam1)) {
        // 精化后若次序异常，回退用 Lanczos Ritz 值并交换
        if (lam2 <= lam1) { std::swap(lam1, lam2); std::swap(w1, w2); }
        if (!(lam1 > 0)) { R.error = "特征值求解异常"; R.ok = false; return R; }
    }
    R.lambda1 = lam1; R.lambda2 = lam2; R.gap = lam2 - lam1;
    R.lanczos_k = kused;

    // 还原物理特征函数 u0 = M^{-1/2} w1，再按 uᵀ Q u = 1 归一化。
    std::vector<double> u0(M);
    for (int p = 0; p < M; ++p) u0[p] = w1[p] / sqM[p];
    double qnorm = 0;
    for (int p = 0; p < M; ++p) qnorm += Qdiag[p] * u0[p] * u0[p];
    double scale = 1.0 / std::sqrt(std::max(qnorm, 1e-300));
    std::vector<double> u1(M);
    for (int p = 0; p < M; ++p) u1[p] = u0[p] * scale;

    auto needleValue = [&](double x, double y) -> double {
        // 优先精确网格节点；否则双线性插值（边界 u=0）。
        double fi = x / h, fj = y / h;
        int i0 = (int)std::floor(fi + 1e-9), j0 = (int)std::floor(fj + 1e-9);
        double tx = fi - i0, ty = fj - j0;
        auto nodeU = [&](int i, int j) -> double {
            if (i <= 0 || j <= 0 || i >= N || j >= N) return 0.0;
            int p = gid(i, j);
            return p >= 0 ? u1[p] : 0.0;
        };
        if (std::fabs(tx) < 1e-9 && std::fabs(ty) < 1e-9) return nodeU(i0, j0);
        double v00 = nodeU(i0, j0), v10 = nodeU(i0 + 1, j0);
        double v01 = nodeU(i0, j0 + 1), v11 = nodeU(i0 + 1, j0 + 1);
        return (1 - tx) * (1 - ty) * v00 + tx * (1 - ty) * v10 +
               (1 - tx) * ty * v01 + tx * ty * v11;
    };

    if (needles.size() >= 2) {
        R.kappaA = std::fabs(needleValue(needles[0].x, needles[0].y));
        R.kappaB = std::fabs(needleValue(needles[1].x, needles[1].y));
    } else {
        R.kappaA = std::fabs(needleValue(0.15, 0.5));
        R.kappaB = std::fabs(needleValue(0.85, 0.5));
    }
    if (opt.want_vector) R.u1 = std::move(u1);
    R.rss_kb = peakRssKb();
    R.ok = true;
    return R;
}

// ---------------------------------------------------------------------------
// JSON 序列化
// ---------------------------------------------------------------------------
static std::string num(double x, int prec = 12) {
    char buf[64];
    std::snprintf(buf, sizeof(buf), "%.*g", prec, x);
    return std::string(buf);
}

std::string resultToJson(const EigenResult& r, const SolveOptions& opt) {
    std::ostringstream os;
    os << "{\"ok\":" << (r.ok ? "true" : "false");
    if (!r.ok) {
        os << ",\"error\":";
        // 简单转义
        os << "\"";
        for (char c : r.error) {
            if (c == '"' || c == '\\') os << '\\';
            os << c;
        }
        os << "\"}";
        return os.str();
    }
    os << ",\"N\":" << opt.N
       << ",\"scheme\":\"" << opt.scheme << "\""
       << ",\"boundary\":\"" << opt.boundary << "\""
       << ",\"lambda1\":" << num(r.lambda1, 10)
       << ",\"lambda2\":" << num(r.lambda2, 10)
       << ",\"gap\":" << num(r.gap, 10)
       << ",\"kappaA\":" << num(r.kappaA, 10)
       << ",\"kappaB\":" << num(r.kappaB, 10)
       << ",\"dofs\":" << r.dofs
       << ",\"lanczos_k\":" << r.lanczos_k
       << ",\"residual1\":" << num(r.residual1, 6)
       << ",\"residual2\":" << num(r.residual2, 6)
       << ",\"cg_iters1\":" << r.cg_iters1
       << ",\"cg_iters2\":" << r.cg_iters2
       << ",\"rss_kb\":" << (long)r.rss_kb;
    if (opt.want_vector && !r.u1.empty()) {
        os << ",\"u1\":[";
        for (size_t i = 0; i < r.u1.size(); ++i) {
            if (i) os << ',';
            os << num(r.u1[i], 8);
        }
        os << ']';
    }
    os << '}';
    return os.str();
}

} // namespace cavitybench

// ---------------------------------------------------------------------------
// C ABI
// ---------------------------------------------------------------------------
extern "C" char* cavity_solve_json(const char* config_json) {
    using namespace cavitybench;
    std::string text = config_json ? config_json : "{}";
    JsonConfig cfg = parseConfigJson(text);
    EigenResult R;
    SolveOptions opt;
    if (!cfg.ok) {
        R.ok = false; R.error = cfg.error; opt = SolveOptions{};
    } else {
        opt = cfg.opt;
        R = solve(cfg.cols, opt);
    }
    std::string out = resultToJson(R, opt);
    char* buf = (char*)std::malloc(out.size() + 1);
    std::memcpy(buf, out.c_str(), out.size() + 1);
    return buf;
}

extern "C" void cavity_free(void* ptr) {
    if (ptr) std::free(ptr);
}

extern "C" const char* cavity_version(void) {
    return "cavity-bench 1.0.0 (GSB solo-baseline e6ae3a29)";
}
