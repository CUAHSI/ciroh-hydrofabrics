#!/usr/bin/env bash
set -eu  # POSIX: the container runs this with sh (dash)

# hydrolocation_attributes for pipelines/hydrolocation_addition (HA-10): copies the reconciled base
# gpkg and adds the harmonizer attribute tables, hydrolocation_classes and hydrolocation_provenance.
if [ $# -lt 4 ]; then
  echo "Usage: $0 <base_gpkg> <reference_gpkg> <out_gpkg> <attributes_gpkg>..." >&2
  exit 1
fi

python Python/hydrolocation_attributes.py "$@"
