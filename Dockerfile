# syntax=docker/dockerfile:1
# 配谐切馈台镜像：多阶段构建 C++ 台架求解库 + Python 标准库切馈台服务。
# 运行时不依赖任何第三方 Python 包；C++ 求解器静态链接 libstdc++/libgcc，
# 仅依赖基础镜像 glibc。

# ---------- builder: 编译 C++ 台架 ----------
FROM gcc:12-bookworm AS builder
WORKDIR /src
COPY Makefile ./Makefile
COPY solver ./solver
# 仅构建 CLI 与共享库（probe 为开发比对工具，不必进运行镜像）
RUN make cli lib && \
    test -x /src/solver/build/cavity-solve && \
    test -f /src/solver/build/libcavity_bench.so && \
    /src/solver/build/cavity-solve --version

# ---------- runtime: 切馈台服务 ----------
FROM python:3.11-slim-bookworm AS runtime
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    CAVITY_SOLVER_BIN=/opt/cavity-bench/cavity-solve \
    STATION_STATE=/var/lib/feed-station/state.json \
    CAVITY_CACHE_DIR=/var/cache/feed-station
RUN mkdir -p /opt/cavity-bench /app/station /app/scripts /app/samples \
             /var/lib/feed-station /var/cache/feed-station \
    && chmod 0777 /var/lib/feed-station /var/cache/feed-station
COPY --from=builder /src/solver/build/cavity-solve   /opt/cavity-bench/cavity-solve
COPY --from=builder /src/solver/build/libcavity_bench.so /opt/cavity-bench/libcavity_bench.so
COPY station /app/station
COPY scripts /app/scripts
COPY samples /app/samples
WORKDIR /app
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=5s --start-period=25s --retries=12 \
  CMD python3 -c "import urllib.request,sys; r=urllib.request.urlopen('http://127.0.0.1:8080/health',timeout=5); sys.exit(0 if r.status==200 else 1)"
CMD ["python3", "/app/station/server.py", "--host", "0.0.0.0", "--port", "8080"]
