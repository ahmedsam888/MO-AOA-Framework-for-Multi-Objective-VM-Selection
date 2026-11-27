#!/usr/bin/env bash
# One optimizer run. Usage: ./run.sh [tasks] [vms] [seed] [algorithm]
# algorithm: MO_AOA | NSGA_II | PSO | ACO | ROUND_ROBIN
set -euo pipefail
cd "$(dirname "$0")"
TASKS="${1:-5000}"; VMS="${2:-100}"; SEED="${3:-42}"; ALGORITHM="${4:-ROUND_ROBIN}"
mvn -q "-Dlogback.configurationFile=src/main/resources/logback.xml" compile exec:java "-Dexec.args=$TASKS $VMS $SEED results $ALGORITHM"
