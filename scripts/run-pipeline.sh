#!/usr/bin/env bash
# 一键采集与更新。每天默认一个批次；重复执行可恢复失败阶段，不覆盖原型数据库。
set -euo pipefail
source "$(dirname "$0")/env.sh"
mkdir -p logs/pipeline
pipeline_log="logs/pipeline/$(date +%Y%m%d-%H%M%S)-$$.txt"
echo "日志：$PWD/$pipeline_log"
# pipefail保留真实失败退出码，定时任务能识别失败，详细进度仍显示在终端。
"$PYSPARK_PYTHON" -u -m papertrail.ingest.pilot "$@" 2>&1 | tee "$pipeline_log"
