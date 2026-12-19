#!/usr/bin/env bash
# The existing product-radar-web serves this bundle without Docker changes.
# No Git fetch or live writes happen without an explicit command and --write.
set -euo pipefail
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
if [ "$#" -eq 0 ]; then
  exec python3 "$SCRIPT_DIR/radar_orangepi_bundle.py" --help
fi
exec python3 "$SCRIPT_DIR/radar_orangepi_bundle.py" "$@"
