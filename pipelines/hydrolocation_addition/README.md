# Hydrolocation-addition pipeline on a small domain

## Purpose

This pipeline adds user-supplied points of interest (reservoirs, diversions,
gages, ...) to the NOAA reference hydrofabric as `hydrolocations` *before*
`refactor`, so they flow through refactor → aggregate → hfngen → reconcile and
can become nexus locations in the ngen hydrofabric. The design and task list
are in
[docs/specs/hydrolocation-addition-spec.md](../../docs/specs/hydrolocation-addition-spec.md).

It leaves [pipelines/water_management_subset](../water_management_subset/dvc.yaml)
and the other pipelines unchanged. The default domain is the Strawberry HUC8
(14060004) in VPU 14.

## Status: HA-01 scaffold + HA-06 `harmonize_sources` + HA-04 `hydrolocation_addition`

The pipeline is a copy of
[pipelines/water_management_subset](../water_management_subset/README.md) up
to `reconcile`, plus the `harmonize_sources` (HA-06) and `hydrolocation_addition`
(HA-04) stages between `reference_corrections` and `refactor`.

| Change from `water_management_subset` | Why |
|---|---|
| Outputs go to `ngen-workflow/output/hydrolocation_addition/<domain.name>/`. | Keeps outputs separate from the baseline. |
| No `subset_inputs` stage. | `harmonize_sources` clips the sources to the domain in memory (HA-06). |
| No `water_management` stage. | Replaced by `hydrolocation_addition` (HA-04) and `hydrolocation_attributes` (HA-10). |
| New `harmonize_sources` stage; same `water_management` section in [params.yaml](params.yaml) as the baseline. | Turns the diversion/reservoir sources into additions rows, linked as in the baseline (spec §3.3). |
| New `hydrolocation_addition` stage; `refactor` reads its output. | Additions enter the reference `hydrolocations` before refactor, which carries them (spec F3). |

All other stages, scripts, and settings are identical; a regression test
([test_hydrolocation_addition_pipeline.py](../../tests/scripts/test_hydrolocation_addition_pipeline.py))
checks this.

```mermaid
flowchart TD
    P[prepare: VPU 14] --> S[subset] --> C[reference_corrections]
    C --> HS[harmonize_sources] --> HA[hydrolocation_addition] --> R[refactor]
    C --> HA
    FAC[build_fac_vrt] --> R
    FDR[build_fdr_vrt] --> R
    R --> A[aggregate] --> H[hfngen]
    R --> H
    H --> M[minimal_attributes] --> V[vaa] --> REC[reconcile]
    C --> REC
```

Planned stage flow (spec §3.1): `reference_corrections` → `harmonize_sources`
→ `hydrolocation_addition` → `refactor` → `aggregate` (POI-aware) → `hfngen`
→ `minimal_attributes` → `vaa` → `reconcile` → `hydrolocation_attributes` →
`validate`.

## Harmonize sources

[`run-harmonize-sources.sh`](../../ngen-workflow/bash/run-harmonize-sources.sh)
runs [`harmonize_water_management.py`](../../ngen-workflow/Python/harmonize_water_management.py)
(spec §3.3), which imports the tested functions of
[`water_management.py`](../../ngen-workflow/Python/water_management.py) and,
on `reference/reference_hydrofabric_corrected.gpkg`:

1. extracts the USGS attributes (`gnis_id`, `gnis_name`, `wbareatype`) of the
   reference COMIDs from `water_management.usgs_reference_gpkg`;
2. clips the Lopez/WaDE diversions and ResOps/GRanD reservoirs in
   `ngen-workflow/data/water_management/feature_sources/` to the union of the
   reference `divides` (no clipped copy is written);
3. links each point to a reference flowpath (`link_diversions`,
   `link_reservoirs`), as in the baseline `water_management` stage.

Outputs, under `ngen-workflow/output/hydrolocation_addition/<domain.name>/harmonized/`:

| File | Content |
|---|---|
| `water_management_additions.csv` | `hydrolocation_additions.csv` rows: `diversion-<WDID>` (`hl_source` WaDE, `description` = site name) and `resops-<DAM_ID>` (ResOpsUS, dam name), source coordinates (EPSG from `source_crs`), linked `flowpath_id` and `link_method`. Read by `hydrolocation_addition`. |
| `water_management_attributes.gpkg` | Non-spatial tables keyed by `hl_reference`: `diversion_attributes`, `reservoir_attributes` (all source fields), `usgs_flowpath_attributes`, `provenance`. For `hydrolocation_attributes` (HA-10). |
| `usgs_flowpath_attributes.csv` | Compact USGS attribute table used for linking. |

Settings: the `water_management` section of [params.yaml](params.yaml), the
same as the [baseline](../water_management_subset/README.md) (the stage mounts
`params.yaml` into the container). `water_management.enabled: false` writes a
header-only additions CSV, which `hydrolocation_addition` accepts as 0
submitted. `water_management.snap_meters` is not used here (it only applies to
the baseline's attachment to the reconciled fabric).

## Hydrolocation addition

[`run-hydrolocation-addition.sh`](../../ngen-workflow/bash/run-hydrolocation-addition.sh)
runs [`hydrolocation_addition.py`](../../ngen-workflow/Python/hydrolocation_addition.py)
on `reference/reference_hydrofabric_corrected.gpkg` with the
`harmonized/water_management_additions.csv` of `harmonize_sources`, and writes
`reference/reference_hydrofabric_hydrolocations.gpkg`: the same reference with
the additions appended to `hydrolocations` (linked `flowpath_id`, `pathmeas`,
`reachmeas`, `hl_id`, `poi_id`) and a `hydrolocation_additions_report` table
with one row per submitted point. Rows already in the hydrofabric are skipped
(HA-07; spec §3.4 step 5) and listed in the report with the `hl_id` they
matched. The log prints a summary (submitted / already available, per rule /
unlinked / added, by `hl_type`). A header-only CSV is 0 submitted. CSV format and linking rules:
[data/hydrolocation_addition](../../ngen-workflow/data/hydrolocation_addition/README.md).

| Parameter | Default | Meaning |
|---|---|---|
| `hydrolocation_addition.enabled` | `true` | `false` copies the corrected reference unchanged. |
| `hydrolocation_addition.contributor` | `CUAHSI` | `hl_source` for rows that leave it empty. |
| `hydrolocation_addition.snap_meters` | `1000` | Max distance to the nearest flowpath for rows without `flowpath_id`. |
| `hydrolocation_addition.id_offset` | `1000000000` | First `hl_id`/`poi_id` for additions (spec §3.6). |
| `hydrolocation_addition.duplicate_distance_m` | `100` | A row is already available if an existing hydrolocation on the same flowpath with the same `hl_class` is within this distance. |
| `hydrolocation_addition.equivalent_hl_types` | `resops=grand,lake=lakeparm` | Groups of `hl_type`s whose `hl_link` names the same feature (comma-separated groups of `=`-joined types; empty for none). |

The additions CSV is not a parameter: the stage always reads the
`harmonize_sources` output (its path is built from `domain.name` in
[dvc.yaml](dvc.yaml)). The example CSV in
[data/hydrolocation_addition](../../ngen-workflow/data/hydrolocation_addition/README.md)
is for docs and standalone runs. ResOps reservoirs whose `grand-<DAM_ID>`
already exists are skipped (ResOps `DAM_ID` is the GRanD id). Added points are carried
as hydrolocations but do not create nexuses until `aggregate` passes them as
POIs (HA-08).

## Domain

Set in [params.yaml](params.yaml), with the same meaning as in the
[baseline](../water_management_subset/README.md#domain): `vpuid`,
`raster_prefix`, `domain.name`, `domain.boundary`, and `domain.outlet_id`.
Domain polygons live in `ngen-workflow/data/water_management/domains/<domain.name>/`.

## Running

Prerequisites are the same as the
[VPU pipeline](../water_management/README.md#running-the-pipeline), including
the published container image (do not rebuild it). From the repository root:

```bash
pixi run dvc repro pipelines/hydrolocation_addition/dvc.yaml
```

While the VPU 14 DEM tiles are missing on HydroShare (see the baseline's
[known issue](../water_management_subset/README.md#known-issue-vpu-14-dem-tiles-missing-on-hydroshare)),
copy the tiles locally as described there and run the stages without the
DVC imports:

```bash
P=pipelines/hydrolocation_addition/dvc.yaml
pixi run dvc repro --single-item $P:build_fac_vrt $P:build_fdr_vrt
pixi run dvc repro --downstream $P:prepare
```

## Verification

As of 2026-11-29, for `strawberry_14060004` under DVC on the published
container image (with local VPU 14 DEM tiles), every stage from `prepare`
through `reconcile` completed. Every layer of every output, from
`reference/vpu/reference_hydrofabric.gpkg` to
`ngen/ngen_hydrofabric_reconciled.gpkg`, matched the
`water_management_subset` baseline row for row, including geometries (for
example 1,166 → 843 refactored flowpaths, 706 divides, 276 reconciled nexus
points, and 83 hydrolocations).

As of 2026-11-30, with HA-04 and the example additions CSV, every stage from
`hydrolocation_addition` through `reconcile` completed on the container. All 4
example rows were linked and added (3 diversions with new `poi_id`s from
1,000,000,000; `resops-493` reusing the `poi_id` of `grand-493`), carried
through refactor, and present in the reconciled `hydrolocations` (83 → 87).
Flowpath, divide, and nexus counts are unchanged (843, 706, 276), and the
added rows have no `nex_id` yet (HA-08).

As of 2026-11-30, with HA-07, the rerun from `hydrolocation_addition` through
`reconcile` skipped `resops-493` as `grand-493` (by mapped id) and added the 3
diversions (`hl_id`/`poi_id` 1,000,000,000 to 1,000,000,002), so the reconciled
`hydrolocations` has 86 rows (83 + 3). Flowpath, divide, and nexus counts are
unchanged.

As of 2026-11-30, with HA-06, `hydrolocation_addition` reads the
`harmonize_sources` output. On the container, `harmonize_sources` matched all
1,166 reference COMIDs to USGS attributes and wrote 7 additions: 5 diversions
(`nearest order>=3`) and 2 reservoirs (`lakepond name match`).
`hydrolocation_addition` skipped `resops-488` and `resops-493` as `grand-488`
and `grand-493` (by mapped id) and added the 5 diversions (2 reuse the
`poi_id` of an existing point on their flowpath; 3 get new ids from
1,000,000,000). The reconciled `hydrolocations` has 88 rows (83 + 5);
flowpath, divide, and nexus counts are unchanged (843 refactored, 706, 276).
