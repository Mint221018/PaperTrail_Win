#!/usr/bin/env bash
# 补全已有论文库，不重新下载300篇arXiv原文；批量书目和公开正式版均由程序自动获取。
set -euo pipefail
source "$(dirname "$0")/env.sh"
mkdir -p logs/library
library_log="logs/library/$(date +%Y%m%d-%H%M%S)-$$.txt"
echo "日志：$PWD/$library_log"
"$PYSPARK_PYTHON" -u -m papertrail.ingest.library "$@" 2>&1 | tee "$library_log"
