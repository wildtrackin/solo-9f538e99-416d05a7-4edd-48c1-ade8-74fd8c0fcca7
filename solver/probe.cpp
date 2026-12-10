// probe.cpp — 离散格式比对工具：在题目锚点工况上比较不同网格/格式的数值，
// 用于确定与官方台架参考值（7.99/24.6/0.678、0.372/0.483、8.16）一致的离散方案。
#include "cavity_bench.h"
#include <cstdio>
#include <iomanip>
#include <iostream>
#include <string>
#include <vector>

using namespace cavitybench;

struct Case {
    std::string name;
    std::vector<Column> cols;
};

int main() {
    const double E = 9.0, Y = 0.5;
    std::vector<Case> cases = {
        {"C1 x=0.65 (ref l1=7.99 gap=24.6 kB=0.678)",
         {{0.65, Y, E}}},
        {"C2 x=0.45 (ref kA=0.483 kB=0.372)",
         {{0.45, Y, E}}},
        {"C3 x=0.35 (switch A; kB<0.35)",
         {{0.35, Y, E}}},
        {"C4 x=0.35+0.65 (ref l1=8.16, reject)",
         {{0.35, Y, E}, {0.65, Y, E}}},
        {"C0 empty", {}},
    };

    struct Variant { std::string scheme; int N; std::string bnd; };
    std::vector<Variant> vars = {
        {"fd-node", 40, "inclusive"}, {"fd-node", 80, "inclusive"},
        {"fd-node", 40, "exclusive"}, {"fd-node", 80, "exclusive"},
        {"fd-node", 40, "cell"},       {"fd-node", 80, "cell"},
        {"fem-q1-lump", 40, "inclusive"}, {"fem-q1-lump", 80, "inclusive"},
    };

    std::cout << std::fixed << std::setprecision(4);
    for (const auto& cs : cases) {
        std::cout << "\n=== " << cs.name << " ===\n";
        std::cout << std::setw(22) << "variant"
                  << std::setw(9) << "lambda1" << std::setw(9) << "lambda2"
                  << std::setw(9) << "gap" << std::setw(8) << "kA"
                  << std::setw(8) << "kB" << std::setw(8) << "k"
                  << std::setw(9) << "rssKB" << "\n";
        for (const auto& v : vars) {
            SolveOptions o;
            o.scheme = v.scheme; o.N = v.N; o.boundary = v.bnd;
            o.lanczos_iters = 260;
            EigenResult r = solve(cs.cols, o);
            std::string tag = v.scheme + " N" + std::to_string(v.N) + "/" + v.bnd;
            if (!r.ok) { std::cout << std::setw(22) << tag << " ERROR " << r.error << "\n"; continue; }
            std::cout << std::setw(22) << tag
                      << std::setw(9) << r.lambda1 << std::setw(9) << r.lambda2
                      << std::setw(9) << r.gap << std::setw(8) << r.kappaA
                      << std::setw(8) << r.kappaB << std::setw(8) << r.residual1
                      << std::setw(9) << r.rss_kb << "\n";
        }
    }
    return 0;
}
