#!/usr/bin/env bash
set -eu  # POSIX: the container runs this with sh (dash)

# Aggregate for pipelines/hydrolocation_addition (HA-08): renders R/aggregate_pois.Rmd, which
# passes the hydrolocations of <poi_classes> as POIs to aggregate_to_distribution.
if [ $# -ne 9 ]; then
  echo "Usage: $0 <hf_path> <reference_path> <aggregate_outlets_file> <aggregate_distribution_file> <poi_report_file> <ideal_size_sqkm> <min_length_km> <min_area_sqkm> <poi_classes>" >&2
  exit 1
fi

mkdir -p "$(dirname "$4")" "$(dirname "$5")"

Rscript -e "rmarkdown::render('R/aggregate_pois.Rmd', params = list(
  hf_path = '$1',
  reference_path = '$2',
  aggregate_outlets_file = '$3',
  aggregate_distribution_file = '$4',
  poi_report_file = '$5',
  ideal_size_sqkm = as.numeric('$6'),
  min_length_km = as.numeric('$7'),
  min_area_sqkm = as.numeric('$8'),
  poi_classes = '$9'
))"
