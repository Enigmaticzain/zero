#!/usr/bin/env bash
# Single documented entry point for the complete live-OS build.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
exec python3 -B "$ROOT/scripts/deployment/os/build.py" "$@"
