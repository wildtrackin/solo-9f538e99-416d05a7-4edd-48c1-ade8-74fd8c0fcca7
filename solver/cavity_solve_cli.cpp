// cavity-solve CLI：读取 JSON 配置（--config 文件，或 stdin），输出 JSON 结果。
#include "cavity_bench.h"
#include <cstdio>
#include <fstream>
#include <iostream>
#include <sstream>
#include <string>

using namespace cavitybench;

static std::string readFile(const std::string& path) {
    std::ifstream f(path);
    std::ostringstream ss;
    ss << f.rdbuf();
    return ss.str();
}

int main(int argc, char** argv) {
    std::string config;
    for (int i = 1; i < argc; ++i) {
        std::string a = argv[i];
        if (a == "--config" && i + 1 < argc) {
            config = readFile(argv[++i]);
        } else if (a.rfind("--config=", 0) == 0) {
            config = readFile(a.substr(9));
        } else if (a == "--json" && i + 1 < argc) {
            config = argv[++i];
        } else if (a == "--version") {
            std::cout << cavity_version() << "\n";
            return 0;
        } else if (a == "--help" || a == "-h") {
            std::cout << "usage: cavity-solve [--config cfg.json | --json '{...}']\n"
                         "  无参数时从 stdin 读取 JSON 配置。\n"
                         "配置字段: N(40|80) scheme(fd-node|fem-q1-lump) "
                         "boundary(inclusive|exclusive|cell)\n"
                         "          columns:[{cx,cy,eps}]\n";
            return 0;
        } else {
            // 视为配置文件路径
            config = readFile(a);
        }
    }
    if (config.empty()) {
        std::ostringstream ss;
        ss << std::cin.rdbuf();
        config = ss.str();
    }
    JsonConfig cfg = parseConfigJson(config);
    if (!cfg.ok) {
        std::cout << "{\"ok\":false,\"error\":\"" << cfg.error << "\"}\n";
        return 2;
    }
    EigenResult r = solve(cfg.cols, cfg.opt);
    std::cout << resultToJson(r, cfg.opt) << "\n";
    return r.ok ? 0 : 1;
}
