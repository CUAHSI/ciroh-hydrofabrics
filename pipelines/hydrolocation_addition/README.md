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

## Status: HA-01 scaffold

The pipeline is currently a copy of
[pipelines/water_management_subset](../water_management_subset/README.md) up
to `reconcile`. It produces the same outputs as that baseline and is the
starting point for the new stages.

| Change from `water_management_subset` | Why |
|---|---|
| Outputs go to `ngen-workflow/output/hydrolocation_addition/<domain.name>/`. | Keeps outputs separate from the baseline. |
| No `subset_inputs` stage. | Clipping the sources moves into `harmonize_sources` (HA-06). |
| No `water_management` stage. | Replaced by `hydrolocation_addition` (HA-04) and `hydrolocation_attributes` (HA-10). |
| No `water_management` section in [params.yaml](params.yaml). | No remaining stage reads it; harmonizer settings come with HA-06. |

All other stages, scripts, and settings are identical; a regression test
([test_hydrolocation_addition_pipeline.py](../../tests/scripts/test_hydrolocation_addition_pipeline.py))
checks this.

```mermaid
flowchart TD
    P[prepare: VPU 14] --> S[subset] --> C[reference_corrections]
    C --> R[refactor]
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
