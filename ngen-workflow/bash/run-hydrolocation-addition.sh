#!/usr/bin/env bash
set -eu  # POSIX: the container runs this with sh (dash), which lacks pipefail

if [ $# -lt 8 ]; then
  echo "Usage: $0 <reference_gpkg> <out_gpkg> <vpu_id> <contributor> <snap_meters> <id_offset> <enabled> <additions_csv> [<additions_csv> ...]" >&2
  exit 1
fi

reference_gpkg="$1"
out_gpkg="$2"
vpu_id="$3"
contributor="$4"
snap_meters="$5"
id_offset="$6"
enabled="$7"
shift 7  # the remaining arguments are the additions CSVs

mkdir -p "$(dirname "$out_gpkg")"

case "$enabled" in
  false|False)
    echo "Hydrolocation addition disabled: passing the reference geopackage through unchanged"
    cp "$reference_gpkg" "$out_gpkg"
    ;;
  true|True)
    python Python/hydrolocation_addition.py "$reference_gpkg" "$out_gpkg" "$@" \
      --vpuid "$vpu_id" --contributor "$contributor" \
      --snap-meters "$snap_meters" --id-offset "$id_offset"
    ;;
  *)
    echo "Invalid enabled value: $enabled (expected true or false)" >&2
    exit 1
    ;;
esac
