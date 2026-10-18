#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/env.sh"
export RUN_SPARK_TESTS="${RUN_SPARK_TESTS:-1}"
exec "$PYSPARK_PYTHON" -m unittest discover -s tests -v
