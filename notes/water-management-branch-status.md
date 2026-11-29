# Branch status: `water-management-feature-addition`

Status as of 2026-11-29.

## What the branch adds

- Pipelines:
  [pipelines/water_management/](../pipelines/water_management/) (full VPU 14)
  and [pipelines/water_management_subset/](../pipelines/water_management_subset/)
  (Strawberry HUC8, 14060004).
- Code: `water_management.py`, `subset_reference.py`, and
  `subset_water_management_inputs.py` in `ngen-workflow/Python/`; three
  `run-*.sh` wrappers in `ngen-workflow/bash/`; an `enabled` switch in
  `run-topology-fix.sh` (corrections are off for the subset).
- Data: DVC pointers for the water-management sources (WaDE, diversions,
  reservoirs, WBD, USGS reference) on the `water_management` remote, and the
  Strawberry boundary shapefile.
- Tests: `tests/scripts/test_water_management.py` and
  `tests/scripts/test_water_management_subset.py` (49 pass).
- Docs: `README.md`, `pipelines/README.md`, both pipeline READMEs, and
  [docs/research/water-management-stage-placement.md](../docs/research/water-management-stage-placement.md).

On 2026-11-29 the subset pipeline completed all 13 stages under DVC (recorded
in `pipelines/water_management_subset/dvc.lock`).

## Decisions

1. **Use the published image; do not rebuild it.** A local rebuild on
   2026-11-28 pulled the newest `hfutils`, which broke `aggregate` twice:
   `network_is_dag()` was removed (hfutils `cba5acee`, 2026-07-09), and
   `union_polygons()` now returns character IDs (hfutils `9d2e4f72`,
   2026-07-30). The Docker Hub image (`sha256:f03369f7…`, built 2026-07-21,
   hfutils `0e9dfd7f`) is unchanged and is what collaborators use. The
   Dockerfile edits were reverted, and the rebuild was never pushed.
2. **No `pyyaml` in the image.** `water_management.py` uses `pyyaml` when
   installed and otherwise `ruamel.yaml`, which the image ships through conda.
3. **`set -euo pipefail` → `set -eu`** in `run-water-management.sh`,
   `run-subset-reference.sh`, and `run-subset-water-management-inputs.sh`. The
   image's dash rejects `pipefail`; none of the scripts uses a pipeline.
4. **Local VPU 14 DEM tiles.** `Ned14a.tif` and `Ned14b.tif` are missing on
   HydroShare, so local copies were used and the remaining stages were run with
   `dvc repro --downstream` (see the
   [known issue](../pipelines/water_management_subset/README.md#known-issue-vpu-14-dem-tiles-missing-on-hydroshare)).

## Assumptions

- The local DEM tiles are identical to the originals: byte sizes match the
  `.dvc` pointers and the grids match `dem14.vrt` exactly. The S3 multipart
  checksums in the pointers could not be reproduced, so this is not a checksum
  match.
- `ruamel.yaml` parses the current `params.yaml` files identically to
  `pyyaml`. They can differ on YAML 1.1-only values such as `yes`/`no`/`on`.
- The subset keeps the largest outlet (11982495, 2,841 km²): 34 flowpaths in
  the polygon but not upstream of it are dropped; 5 upstream flowpaths outside
  the polygon are kept.

## Open items

1. **Mixed-image outputs.** `prepare` through `refactor` ran on the 2026-11-28
   rebuild; `aggregate` onward ran on the published image. Re-run everything on
   the published image for consistent results:

   ```bash
   pixi run dvc repro --force --downstream pipelines/water_management_subset/dvc.yaml:prepare
   ```

2. **COMID crosswalk never matches.** All 7 points (5 diversions, 2 reservoirs)
   got `FINAL_LINK = nearest_flowpath`. `comid_crosswalk()` reads
   `network.hf_id` from `ngen_hydrofabric_reconciled.gpkg`, but those values
   are internal IDs (1, 4, 5, …), not NHDPlus COMIDs, so the "843 reference
   comids map to final flowpaths" count is misleading. Spot-check the 7
   assignments on a map; the fix is to build the COMID → final flowpath map
   from the refactor/aggregate lookup tables.
3. **DEM tiles on HydroShare.** Ask the maintainers to re-upload `Ned14a.tif`
   and `Ned14b.tif` to `NHDSnapshot/DEM/14/` in the `supporting` resource
   (`ad6fc06ca62d4330afdeeb4386e14681`). They appear to have been missed in
   the 2026-11-19 re-upload. Then remove the known-issue section and use a
   plain `dvc repro`.
4. **Rebuilding the image is unsafe.** The Dockerfile pins `hfutils`, but the
   later `remotes::install_github()` calls for `hfrefactor`, `hfaggregate`, and
   `hfngen` upgrade it. Before any rebuild:
   - merge `CUAHSI/hfaggregate` branch `fix-network-is-dag` (uses
     `hfutils::hf_network_is_dag`);
   - add the `union_polygons` ID-type fix to `hfaggregate` (drafted, not
     pushed);
   - enforce the pin with `upgrade = 'never'` on the later installs.
5. **Full VPU 14 pipeline** (`pipelines/water_management`) has not been run end
   to end.
6. **The published image is `arm64` only.** `amd64` users must build it, which
   runs into item 4.
7. **Minor:** the next full `dvc repro` re-runs `subset` once (its script
   changed) with identical output. The container's PROJ warnings are
   harmless.

## Housekeeping

- About 40 `.dvc` pointers under `ngen-workflow/data/NHDSnapshot` and
  `ngen-workflow/data/superconus` were refreshed by DVC after the 2026-11-19
  HydroShare re-upload: output checksums and sizes were added and etags
  updated, with sizes unchanged. Commit them separately from the feature.
- `dvc push` has not been run; it would upload this run's outputs to the shared
  `cache` resource.
- The local tag `cuahsi/ciroh-hydrofabrics-hydrofabric:rebuild-2026-11-28`
  holds the 2026-11-28 rebuild and can be removed.
