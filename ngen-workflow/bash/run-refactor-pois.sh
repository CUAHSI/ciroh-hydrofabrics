#!/usr/bin/env bash
set -eu  # POSIX: the container runs this with sh (dash)

# Refactor for pipelines/hydrolocation_addition (HA-08): run-refactor.sh plus <poi_classes>,
# the comma-separated hl_class values whose reference flowpaths are kept from collapsing.
if [ $# -ne 9 ]; then
  echo "Usage: $0 <fac_file> <fdr_file> <gpkg_file> <out_file> <split_flines_meters> <collapse_flines_meters> <collapse_flines_main_meters> <simplify_tolerance_m> <poi_classes>" >&2
  exit 1
fi

out_file="$4"
mkdir -p "$(dirname "$out_file")"

Rscript R/refactor_pois.r \
  --fac_file "$1" \
  --fdr_file "$2" \
  --nextgen_geopackage "$3" \
  --out_file "$out_file" \
  --split_flines_meters "$5" \
  --collapse_flines_meters "$6" \
  --collapse_flines_main_meters "$7" \
  --simplify_tolerance_m "$8" \
  --poi_classes "$9"
