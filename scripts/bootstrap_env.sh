#!/usr/bin/env bash
# 一键恢复开发环境（仓库被重建 / .venv 丢失后执行）。
# 用法：bash scripts/bootstrap_env.sh
set -euo pipefail
cd "$(dirname "$0")/.."

BRANCH="${1:-trae/agent-ueGNQL}"

echo "[1/3] 拉取分支 $BRANCH"
git fetch origin "$BRANCH" --quiet || true
git checkout -q -B "$BRANCH" "origin/$BRANCH" 2>/dev/null || true
git log --oneline -1

echo "[2/3] 创建 venv（复用系统已装包，避免长时间联网安装）"
if [ ! -x .venv/bin/python ]; then
  python3 -m venv --system-site-packages .venv
fi

echo "[3/3] 依赖自检"
.venv/bin/python - <<'PY'
mods = ["pandas", "numpy", "requests", "matplotlib"]
for m in mods:
    try:
        __import__(m); print(f"  {m}: OK")
    except Exception as e:
        print(f"  {m}: MISSING ({type(e).__name__}) -> pip install {m}")
try:
    import akshare; print("  akshare: OK (仅部分子命令需要)")
except Exception:
    print("  akshare: MISSING（fetch.py 的龙虎榜/涨停池等子命令不可用，指数/日线/实时走直连不受影响）")
PY
echo "完成。"
