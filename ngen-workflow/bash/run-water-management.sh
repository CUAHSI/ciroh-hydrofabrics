#!/usr/bin/env bash
set -eu  # POSIX: the container runs this with sh (dash), which lacks pipefail

if [ $# -lt 9 ] || [ $# -gt 10 ]; then
  echo "Usage: $0 <reference_gpkg> <final_gpkg> <usgs_reference_gpkg> <data_dir> <vpu_id> <attrs_csv> <points_gpkg> <out_gpkg> <params_yaml> [enabled=true]" >&2
  exit 1
fi

# The container entrypoint runs this file with `sh` (dash), so keep it POSIX: no bash arrays.
enabled="${10:-true}"
case "$enabled" in
  true|True) skip="" ;;
  false|False) skip="--skip" ;;
  *)
    echo "Invalid enabled value: $enabled (expected true or false)" >&2
    exit 1
    ;;
esac

# $skip is intentionally unquoted: it is either empty or the single word --skip.
python Python/water_management.py run "$1" "$2" "$3" "$4" "$5" "$6" "$7" "$8" \
  --params "$9" $skip
