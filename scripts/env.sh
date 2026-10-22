#!/usr/bin/env bash
# 统一启动环境。只修改当前命令的子进程，不改系统默认Java或Shell配置。
set -euo pipefail
papertrail_project_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd "$papertrail_project_dir"
export PAPERTRAIL_PROJECT_ROOT="$papertrail_project_dir"
# .env是用户本机维护的Shell变量配置，不随Git迁移；示例中不包含凭据。
if [[ -f .env ]]; then
  set -a
  source .env
  set +a
fi
export PAPERTRAIL_PROJECT_ROOT="$papertrail_project_dir"
export PYSPARK_PYTHON="${PAPERTRAIL_PYTHON:-$papertrail_project_dir/.venv/bin/python}"
if [[ ! -x "$PYSPARK_PYTHON" ]]; then
  echo '未找到项目Python环境。请先运行：bash scripts/bootstrap.sh' >&2
  return 1 2>/dev/null || exit 1
fi

# 尊重用户显式配置；自动发现同时覆盖macOS ARM、Intel与WSL/Linux的JDK布局。
papertrail_java_supported() {
  [[ -x "$1/bin/java" ]] || return 1
  local papertrail_java_version
  papertrail_java_version="$("$1/bin/java" -version 2>&1)" || return 1
  [[ "$papertrail_java_version" == *'version "11.'* || "$papertrail_java_version" == *'version "17.'* ]]
}
papertrail_java_candidate="${PAPERTRAIL_JAVA_HOME:-}"
if [[ -z "$papertrail_java_candidate" && -n "${JAVA_HOME:-}" ]] && papertrail_java_supported "$JAVA_HOME"; then
  papertrail_java_candidate="$JAVA_HOME"
fi
if [[ -z "$papertrail_java_candidate" && -x /usr/libexec/java_home ]]; then
  for papertrail_jdk_version in 11 17; do
    papertrail_jdk_location="$(/usr/libexec/java_home -v "$papertrail_jdk_version" 2>/dev/null || true)"
    if [[ -n "$papertrail_jdk_location" ]] && papertrail_java_supported "$papertrail_jdk_location"; then
      papertrail_java_candidate="$papertrail_jdk_location"; break
    fi
  done
fi
if [[ -z "$papertrail_java_candidate" ]] && command -v brew >/dev/null 2>&1; then
  for papertrail_jdk_formula in openjdk@11 openjdk@17; do
    papertrail_jdk_prefix="$(brew --prefix "$papertrail_jdk_formula" 2>/dev/null || true)"
    if papertrail_java_supported "$papertrail_jdk_prefix/libexec/openjdk.jdk/Contents/Home"; then
      papertrail_java_candidate="$papertrail_jdk_prefix/libexec/openjdk.jdk/Contents/Home"
      break
    fi
  done
fi
if [[ -z "$papertrail_java_candidate" ]] && command -v java >/dev/null 2>&1; then
  papertrail_java_candidate="$(java -XshowSettings:properties -version 2>&1 | awk -F'= ' '/^[[:space:]]*java.home = / {print $2; exit}' || true)"
fi
if [[ -n "$papertrail_java_candidate" ]]; then
  export JAVA_HOME="$papertrail_java_candidate"
  export PATH="$JAVA_HOME/bin:$PATH"
fi

if [[ -z "${HADOOP_HOME:-}" ]]; then
  if command -v hdfs >/dev/null 2>&1; then
    HADOOP_HOME="$("$PYSPARK_PYTHON" -c 'from pathlib import Path; import shutil; print(Path(shutil.which("hdfs")).resolve().parents[1])')"
    export HADOOP_HOME
  elif [[ -x "$HOME/opt/hadoop/bin/hdfs" ]]; then
    export HADOOP_HOME="$HOME/opt/hadoop"
  fi
fi
if [[ -n "${HADOOP_HOME:-}" ]]; then
  export HADOOP_CONF_DIR="${HADOOP_CONF_DIR:-$HADOOP_HOME/etc/hadoop}"
fi
export SPARK_LOCAL_IP="${SPARK_LOCAL_IP:-127.0.0.1}"
export PYTHONPATH="$papertrail_project_dir/src${PYTHONPATH:+:$PYTHONPATH}"
export PYSPARK_SUBMIT_ARGS="${PYSPARK_SUBMIT_ARGS:---master local[2] --driver-memory 2g pyspark-shell}"
