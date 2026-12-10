/*
 * abi_demo.c —— 直接链接 libcavity_bench.so 的 C 调用示例。
 *
 * 构建：make abi-demo
 * 运行：./solver/build/abi-demo [config.json]
 *
 * 演示“调用台架 C++ 求解库”的库级路径（切馈台默认通过同核心的 CLI
 * 子进程调用；本示例证明 C ABI 可用，也可供其它 C/C++/ctypes 集成）。
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

extern char *cavity_solve_json(const char *config_json);
extern void cavity_free(void *ptr);
extern const char *cavity_version(void);

int main(int argc, char **argv) {
    printf("%s\n", cavity_version());
    const char *cfg =
        "{\"N\":80,\"columns\":[{\"cx\":0.65,\"cy\":0.5,\"eps\":9}]}";
    char *out = cavity_solve_json(cfg);
    if (!out) { fprintf(stderr, "null result\n"); return 1; }
    printf("%s\n", out);
    cavity_free(out);

    if (argc > 1) {
        FILE *f = fopen(argv[1], "rb");
        if (f) {
            fseek(f, 0, SEEK_END);
            long n = ftell(f);
            fseek(f, 0, SEEK_SET);
            char *buf = (char *)malloc((size_t)n + 1);
            if (buf) {
                size_t rd = fread(buf, 1, (size_t)n, f);
                buf[rd] = '\0';
                char *o2 = cavity_solve_json(buf);
                printf("%s\n", o2 ? o2 : "(null)");
                cavity_free(o2);
                free(buf);
            }
            fclose(f);
        }
    }
    return 0;
}
