#!/usr/bin/env bash
set -eu  # POSIX: the container runs this with sh (dash), which lacks pipefail

# The container entrypoint runs this file with `sh` (dash), so keep it POSIX: no bash arrays.
if [ $# -lt 3 ] || [ $# -gt 4 ]; then
  echo "Usage: $0 <reference_gpkg> <boundary> <out_gpkg> [outlet_id]" >&2
  exit 1
fi

if [ $# -eq 4 ] && [ -n "$4" ]; then
  python Python/subset_reference.py "$1" "$2" "$3" --outlet-id "$4"
else
  python Python/subset_reference.py "$1" "$2" "$3"
fi
