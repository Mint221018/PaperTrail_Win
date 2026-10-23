#!/usr/bin/env bash
# 新机器重建项目环境；不复制旧.venv，不安装系统服务，不更改现有Hadoop数据。
set -euo pipefail
papertrail_project_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd "$papertrail_project_dir"
papertrail_bootstrap_python="${PAPERTRAIL_BOOTSTRAP_PYTHON:-}"
papertrail_skip_install=false
while [[ $# -gt 0 ]]; do
  case "$1" in
    --python) [[ $# -ge 2 ]] || { echo '--python后需指定Python命令或路径' >&2; exit 2; }; papertrail_bootstrap_python="$2"; shift 2 ;;
    --skip-install) papertrail_skip_install=true; shift ;;
    --help|-h) echo '用法：bash scripts/bootstrap.sh [--python python3.12] [--skip-install]'; echo '默认创建/沿用.venv并安装锁定依赖；--skip-install只建环境，不表示依赖已就绪。'; exit 0 ;;
    *) echo "未知选项：$1" >&2; exit 2 ;;
  esac
done
if [[ -z "$papertrail_bootstrap_python" ]]; then
  for papertrail_python_name in python3.12 python3.11 python3.10 python3; do
    if command -v "$papertrail_python_name" >/dev/null 2>&1 && "$papertrail_python_name" -c 'import sys; raise SystemExit(not ((3,10)<=sys.version_info[:2]<(3,13)))'; then
      papertrail_bootstrap_python="$papertrail_python_name"; break
    fi
  done
fi
if [[ -z "$papertrail_bootstrap_python" ]] || ! "$papertrail_bootstrap_python" -c 'import sys; raise SystemExit(not ((3,10)<=sys.version_info[:2]<(3,13)))'; then
  echo '需要Python3.10—3.12，推荐已验证的3.12。请安装后通过--python指定。' >&2; exit 1
fi
if [[ ! -e .venv ]]; then
  "$papertrail_bootstrap_python" -m venv .venv
elif [[ ! -x .venv/bin/python ]]; then
  echo '现有.venv不完整或来自其他系统，请将其移走后重新初始化；脚本不会自动删除。' >&2; exit 1
fi
.venv/bin/python -c 'import sys; raise SystemExit(not ((3,10)<=sys.version_info[:2]<(3,13)))'
if [[ "$papertrail_skip_install" == false ]]; then
  .venv/bin/python -m pip install -r requirements.txt
  .venv/bin/python -m pip install --no-deps -e .
  .venv/bin/python -m pip check
fi
echo 'Python环境初始化结束。下一步：bash scripts/doctor.sh --full'
echo '启动工作台：bash scripts/dev.sh serve --database data/app/papertrail.db --port 8769'
