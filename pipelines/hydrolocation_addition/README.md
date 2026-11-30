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

## Status: HA-01 scaffold + HA-04 `hydrolocation_addition`

The pipeline is a copy of
[pipelines/water_management_subset](../water_management_subset/README.md) up
to `reconcile`, plus the `hydrolocation_addition` stage (HA-04) between
`reference_corrections` and `refactor`.

| Change from `water_management_subset` | Why |
|---|---|
| Outputs go to `ngen-workflow/output/hydrolocation_addition/<domain.name>/`. | Keeps outputs separate from the baseline. |
| No `subset_inputs` stage. | Clipping the sources moves into `harmonize_sources` (HA-06). |
| No `water_management` stage. | Replaced by `hydrolocation_addition` (HA-04) and `hydrolocation_attributes` (HA-10). |
| No `water_management` section in [params.yaml](params.yaml). | No remaining stage reads it; harmonizer settings come with HA-06. |
| New `hydrolocation_addition` stage; `refactor` reads its output. | Additions enter the reference `hydrolocations` before refactor, which carries them (spec F3). |

All other stages, scripts, and settings are identical; a regression test
([test_hydrolocation_addition_pipeline.py](../../tests/scripts/test_hydrolocation_addition_pipeline.py))
checks this.

```mermaid
flowchart TD
    P[prepare: VPU 14] --> S[subset] --> C[reference_corrections]
    C --> HA[hydrolocation_addition] --> R[refactor]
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

## Hydrolocation addition

[`run-hydrolocation-addition.sh`](../../ngen-workflow/bash/run-hydrolocation-addition.sh)
runs [`hydrolocation_addition.py`](../../ngen-workflow/Python/hydrolocation_addition.py)
on `reference/reference_hydrofabric_corrected.gpkg` and writes
`reference/reference_hydrofabric_hydrolocations.gpkg`: the same reference with
the additions appended to `hydrolocations` (linked `flowpath_id`, `pathmeas`,
`reachmeas`, `hl_id`, `poi_id`) and a `hydrolocation_additions_report` table
with one row per submitted point. The log prints a summary
(submitted / unlinked / added, by `hl_type`). CSV format and linking rules:
[data/hydrolocation_addition](../../ngen-workflow/data/hydrolocation_addition/README.md).

| Parameter | Default | Meaning |
|---|---|---|
| `hydrolocation_addition.enabled` | `true` | `false` copies the corrected reference unchanged. |
| `hydrolocation_addition.additions_csv` | example CSV | Additions table, relative to `ngen-workflow` (the HA-06 harmonizer output will replace it). |
| `hydrolocation_addition.contributor` | `CUAHSI` | `hl_source` for rows that leave it empty. |
| `hydrolocation_addition.snap_meters` | `1000` | Max distance to the nearest flowpath for rows without `flowpath_id`. |
| `hydrolocation_addition.id_offset` | `1000000000` | First `hl_id`/`poi_id` for additions (spec §3.6). |

Duplicates of existing hydrolocations are not detected yet (HA-07), so the
example's `resops-493` is added next to `grand-493`. Added points are carried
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
