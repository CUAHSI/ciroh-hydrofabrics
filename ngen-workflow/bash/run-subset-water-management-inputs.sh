#!/usr/bin/env bash
set -eu  # POSIX: the container runs this with sh (dash), which lacks pipefail

if [ $# -ne 4 ]; then
  echo "Usage: $0 <data_dir> <subset_reference_gpkg> <out_dir> <source_crs>" >&2
  exit 1
fi

python Python/subset_water_management_inputs.py "$1" "$2" "$3" --source-crs "$4"
