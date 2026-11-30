#!/usr/bin/env bash
set -eu  # POSIX: the container runs this with sh (dash), which lacks pipefail

if [ $# -ne 9 ]; then
  echo "Usage: $0 <reference_gpkg> <usgs_reference_gpkg> <data_dir> <vpu_id> <additions_csv> <attributes_gpkg> <attrs_csv> <params_yaml> <enabled>" >&2
  exit 1
fi

# The container entrypoint runs this file with `sh` (dash), so keep it POSIX: no bash arrays.
# The container has no PyYAML; water_management.load_config falls back to ruamel.yaml.
enabled="$9"
case "$enabled" in
  true|True) skip="" ;;
  false|False) skip="--skip" ;;
  *)
    echo "Invalid enabled value: $enabled (expected true or false)" >&2
    exit 1
    ;;
esac

# $skip is intentionally unquoted: it is either empty or the single word --skip.
python Python/harmonize_water_management.py "$1" "$2" "$3" "$4" "$5" "$6" "$7" \
  --params "$8" $skip
