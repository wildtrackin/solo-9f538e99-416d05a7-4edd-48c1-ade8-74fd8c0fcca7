# GSB 射频腔配谐切馈台 — 构建入口
# 产物：
#   solver/build/cavity-solve      C++ 求解台架 CLI（被切馈台调用 / 自测使用）
#   solver/build/libcavity_bench.so  C ABI 共享库
#   solver/build/probe             离散格式锚点比对工具（开发/验证用）
CXX ?= g++
CXXFLAGS ?= -std=c++17 -O2 -Wall -Wextra -Wno-unused-parameter -D_GNU_SOURCE
LDFLAGS ?=
BUILD := solver/build

CORE := solver/cavity_bench.cpp

.PHONY: all lib cli probe abi-demo clean test

all: cli lib probe abi-demo

$(BUILD):
	mkdir -p $(BUILD)

cli: $(BUILD)/cavity-solve

$(BUILD)/cavity-solve: $(CORE) solver/cavity_solve_cli.cpp solver/cavity_bench.h | $(BUILD)
	$(CXX) $(CXXFLAGS) $(CORE) solver/cavity_solve_cli.cpp -o $@ $(LDFLAGS) \
		-static-libstdc++ -static-libgcc

lib: $(BUILD)/libcavity_bench.so

$(BUILD)/libcavity_bench.so: $(CORE) solver/cavity_bench.h | $(BUILD)
	$(CXX) $(CXXFLAGS) -fPIC -shared $(CORE) -o $@ $(LDFLAGS)

probe: $(BUILD)/probe

$(BUILD)/probe: $(CORE) solver/probe.cpp solver/cavity_bench.h | $(BUILD)
	$(CXX) $(CXXFLAGS) $(CORE) solver/probe.cpp -o $@ $(LDFLAGS)

abi-demo: $(BUILD)/abi-demo

$(BUILD)/abi-demo: solver/abi_demo.c $(BUILD)/libcavity_bench.so | $(BUILD)
	gcc -std=c11 -O2 -Wall -Wextra solver/abi_demo.c -o $@ \
		-L$(BUILD) -lcavity_bench -Wl,-rpath,'$$ORIGIN'

test: cli
	python3 scripts/selftest.py

clean:
	rm -rf $(BUILD)
