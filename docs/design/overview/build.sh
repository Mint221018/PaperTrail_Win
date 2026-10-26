#!/usr/bin/env bash
# 在文档自身目录构建；不依赖调用者目录，也不修改业务数据。
set -euo pipefail
DOC_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$DOC_DIR"
mkdir -p build
# macOS自带宋体为TTC；构建副本只留在忽略目录，不随源码分发字体。
if [[ "$(uname -s)" == Darwin && -f /System/Library/Fonts/Supplemental/Songti.ttc ]]; then
  mkdir -p .build-fonts
  cp /System/Library/Fonts/Supplemental/Songti.ttc .build-fonts/Songti.ttc
fi
# 显式变量便于独立安装；不将Codex/开发者机器路径写入项目。
if [[ -n "${PAPERTRAIL_TECTONIC:-}" ]]; then
  TEX_ENGINE="$PAPERTRAIL_TECTONIC"
elif command -v tectonic >/dev/null 2>&1; then
  TEX_ENGINE="$(command -v tectonic)"
else
  TEX_ENGINE=""
fi
if [[ -n "$TEX_ENGINE" ]]; then
  "$TEX_ENGINE" -X compile --keep-logs --outdir build main.tex
elif command -v xelatex >/dev/null 2>&1; then
  # 目录和引用需第二次编译收敛；失败时不覆盖最后的正式PDF。
  xelatex -halt-on-error -interaction=nonstopmode -output-directory=build main.tex
  xelatex -halt-on-error -interaction=nonstopmode -output-directory=build main.tex
else
  echo '缺少TeX编译器：请安装Tectonic或XeLaTeX，或设置PAPERTRAIL_TECTONIC。' >&2
  exit 1
fi
cp build/main.pdf papertrail-overview.pdf
printf '已生成：%s/papertrail-overview.pdf\n' "$DOC_DIR"
