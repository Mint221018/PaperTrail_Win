#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ -f .env ]]; then
  set -a
  source .env
  set +a
fi
# 测试直接使用Node，无需安装npm依赖。正式的前端构建由frontend/package.json定义。
if [[ -n "${PAPERTRAIL_NODE:-}" ]]; then
  prototype_node="$PAPERTRAIL_NODE"
elif command -v node >/dev/null 2>&1; then
  prototype_node="$(command -v node)"
else
  prototype_node=""
fi
if [[ -z "$prototype_node" || ! -x "$prototype_node" ]]; then
  echo "未找到Node.js，请通过PAPERTRAIL_NODE指定Node可执行文件。" >&2
  exit 1
fi
exec "$prototype_node" --test tests/frontend/*.test.mjs
