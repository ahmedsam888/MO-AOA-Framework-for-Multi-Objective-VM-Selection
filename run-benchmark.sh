#!/usr/bin/env bash
# Comparative batch: all five algorithms, paired seeds, HV/IGD on shared fronts.
# Usage: RUNS=30 TASKS="5000 10000 20000" BASE_SEED=42 WORKERS=2 ./run-benchmark.sh
set -euo pipefail
cd "$(dirname "$0")"
RUNS="${RUNS:-30}"; TASKS="${TASKS:-5000 10000 20000}"; BASE_SEED="${BASE_SEED:-42}"; WORKERS="${WORKERS:-2}"
mvn -q compile dependency:build-classpath -Dmdep.outputFile=target/classpath.txt -Dmdep.includeScope=runtime
# shellcheck disable=SC2086
python3 analysis/benchmark.py --runs "$RUNS" --tasks $TASKS --base-seed "$BASE_SEED" --workers "$WORKERS"
