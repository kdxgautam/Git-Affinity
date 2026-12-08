#!/usr/bin/env sh
# Persistent local MLflow tracking server for GitAffinity experiments.
# Runs MLflow in an isolated uvx environment (the server's dependency pins never touch
# the project or the public API image). Metadata: SQLite; artifacts: served by the
# server itself (clients upload over HTTP, so exports work from any working directory).
#
#   scripts/mlflow_server.sh            # http://127.0.0.1:5000
#   MLFLOW_HOME=/path PORT=5001 scripts/mlflow_server.sh
set -eu
MLFLOW_VERSION="${MLFLOW_VERSION:-3.18.0}"
MLFLOW_HOME="${MLFLOW_HOME:-$(cd "$(dirname "$0")/.." && pwd)/.mlflow}"
PORT="${PORT:-5000}"
mkdir -p "$MLFLOW_HOME/artifacts"
exec uvx --from "mlflow==${MLFLOW_VERSION}" mlflow server \
  --backend-store-uri "sqlite:///${MLFLOW_HOME}/mlflow.db" \
  --artifacts-destination "${MLFLOW_HOME}/artifacts" \
  --serve-artifacts \
  --host 127.0.0.1 --port "$PORT" --workers 1
