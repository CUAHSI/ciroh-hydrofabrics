#!/usr/bin/env bash
set -eu  # POSIX: the container runs this with sh (dash)

# hydrolocation_checks for pipelines/hydrolocation_addition (HA-11): checks the final gpkg against the
# reference with additions, the refactored reference and the POI reports (spec 3.5); writes the
# check report and exits non-zero when a check fails.
if [ $# -lt 7 ]; then
  echo "Usage: $0 <reference_gpkg> <refactored_gpkg> <final_gpkg> <poi_report_csv> <conflicts_csv> <out_csv> <poi_classes> [--baseline <gpkg>]" >&2
  exit 1
fi

python Python/check_hydrolocations.py "$@"
