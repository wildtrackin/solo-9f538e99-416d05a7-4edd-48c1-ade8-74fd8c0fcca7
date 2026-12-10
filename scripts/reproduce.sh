#!/usr/bin/env bash
# 一键复现：构建 C++ 台架并运行完整自测（参数透传给 selftest.py）。
# 例：
#   scripts/reproduce.sh                         # 默认私有临时目录，结束清理
#   scripts/reproduce.sh --outdir /tmp/run --keep
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
make all
exec python3 "$ROOT/scripts/selftest.py" "$@"
