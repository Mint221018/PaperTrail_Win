#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
# 仅影响本命令及其子进程，复用Hadoop的Java11，不修改系统默认JDK。
export JAVA_HOME="${PAPERTRAIL_JAVA_HOME:-/opt/homebrew/opt/openjdk@11/libexec/openjdk.jdk/Contents/Home}"
export HADOOP_HOME="${HADOOP_HOME:-$HOME/opt/hadoop}"
export HADOOP_CONF_DIR="$HADOOP_HOME/etc/hadoop"
export SPARK_LOCAL_IP=127.0.0.1
export PYSPARK_PYTHON="$PWD/.venv/bin/python"
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export PYSPARK_SUBMIT_ARGS="--master local[4] --driver-memory 6g pyspark-shell"
if [[ ! -x "$JAVA_HOME/bin/java" || ! -x "$PYSPARK_PYTHON" ]]; then
  echo "请先配置Java11和项目.venv，参见docs/iterations/001/运行指南.md" >&2
  exit 1
fi
