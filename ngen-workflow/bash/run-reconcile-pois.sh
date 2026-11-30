#!/usr/bin/env bash
set -eu  # POSIX: the container runs this with sh (dash)

# Reconcile for pipelines/hydrolocation_addition (HA-09): renders R/reconcile_pois.Rmd, which
# links each POI to its flowpath's outlet nexus and reports nexuses shared by several POIs.
if [ $# -ne 6 ]; then
  echo "Usage: $0 <ngen_gpkg> <vpu_id> <out_gpkg> <reference_gpkg> <nwm_lakes_gpkg> <nexus_poi_conflicts_file>" >&2
  exit 1
fi

mkdir -p "$(dirname "$3")" "$(dirname "$6")"

Rscript -e "rmarkdown::render('R/reconcile_pois.Rmd', params = list(
  ngen_gpkg = '$1',
  vpu_id = '$2',
  out_nextgen = '$3',
  reference_gpkg = '$4',
  nwm_lakes_gpkg = '$5',
  nexus_poi_conflicts_file = '$6'
))"
