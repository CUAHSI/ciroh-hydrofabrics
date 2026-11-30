# Water-management test pipeline on a small domain

## Purpose

This pipeline runs the water-management workflow on a small domain inside one
VPU, so stage-placement experiments can be run quickly. It was derived from the
full-VPU `pipelines/water_management` pipeline, which has since been removed
(its guide is in git history). Inputs, HydroShare retrieval, setup and the
container image are described in the
[water-management data guide](../../ngen-workflow/data/water_management/README.md).
It is the baseline for [pipelines/hydrolocation_addition](../hydrolocation_addition/README.md).

The default domain is the Strawberry HUC8 (14060004) in VPU 14.

Stage-placement experiments
([docs/research/water-management-stage-placement.md](../../docs/research/water-management-stage-placement.md)):

1. **Water management after `reconcile`** (this `dvc.yaml`): the same stage
   order as the removed VPU pipeline.
2. **Water management before `refactor`**: points added as hydrolocations so
   they are carried through `refactor` and `aggregate`. Implemented as
   [pipelines/hydrolocation_addition](../hydrolocation_addition/README.md).

## What differs from the VPU pipeline

The stages, scripts, and settings were the same as the removed full-VPU
`pipelines/water_management` pipeline, with these changes:

| Change | Why |
|---|---|
| Outputs go to `ngen-workflow/output/water_management_subset/<domain.name>/`. | Keeps test outputs separate from the VPU run. |
| New `subset` stage after `prepare`. | Cuts the prepared VPU reference down to the network draining the domain. |
| New `subset_inputs` stage. | Clips the diversion and reservoir point sources to that network. |
| `reference_corrections` and `water_management` read the subset reference. | They take the place of the prepared VPU reference. |
| `water_management` reads its source data from `subset_inputs`. | See [Why the point sources are clipped](#why-the-point-sources-are-clipped). |
| No `foreach`; `vpuid`, `raster_prefix`, and `domain` are plain parameters. | One domain per pipeline; stage names stay simple (`refactor`, not `refactor@0`). |

A regression test checks that the hydrolocation-addition pipeline keeps the
shared settings in [params.yaml](params.yaml), so the two stay comparable.

```mermaid
flowchart TD
    P[prepare: VPU 14] --> S[subset]
    S --> SI[subset_inputs]
    S --> C[reference_corrections]
    C --> R[refactor]
    FAC[build_fac_vrt] --> R
    FDR[build_fdr_vrt] --> R
    R --> A[aggregate] --> H[hfngen]
    R --> H
    H --> M[minimal_attributes] --> V[vaa] --> REC[reconcile]
    C --> REC
    REC --> WM[water_management]
    S --> WM
    SI --> WM
```

## Domain

The domain is set in [params.yaml](params.yaml):

| Setting | Default | Meaning |
|---|---|---|
| `vpuid` / `raster_prefix` | `"14"` | VPU of the NOAA v2.2 inputs and its FAC/FDR/DEM folder. |
| `domain.name` | `strawberry_14060004` | Output folder name. The polygon must live in `ngen-workflow/data/water_management/domains/<domain.name>/`, which is the `subset` stage's dependency. |
| `domain.boundary` | `data/water_management/domains/strawberry_14060004/strawberry_14060004.shp` | Domain polygon, relative to `ngen-workflow`. Any CRS. |
| `domain.outlet_id` | `""` | Empty: keep the polygon's largest outlet. Otherwise, the NOAA flowpath id to use as the outlet. |

Domain polygons are small configuration files and are committed to Git, not
DVC-managed.

### How `subset` works

[subset_reference.py](../../ngen-workflow/Python/subset_reference.py):

1. Selects divides whose interior point lies inside the polygon.
2. Finds candidate outlets: selected flowpaths whose `toid` is not selected.
3. Keeps the largest candidate (or `domain.outlet_id`), and then every flowpath
   upstream of it. The network is closed and dendritic even where the polygon
   and the NOAA divides disagree near the boundary.
4. Sets the outlet's `toid` to 0 in `flowpaths` and `network`. This is the
   terminal convention used by the DevCon subset reference.
5. Writes `divides`, `flowpaths`, `network`, and `hydrolocations` with their
   original schemas and CRS. It drops divides without a flowline (sinks) and
   stops with an error on any other layer.

For Strawberry, the polygon has 10 candidate outlets. The largest is
flowpath 11982495, with 2,841 km² upstream of the polygon's 3,016 km². The
subset keeps 1,166 flowpaths, 1,161 divides, 1,178 network rows, and 83
hydrolocations. Of the flowpaths in the polygon, 34 are not upstream of the
outlet and are dropped. Five upstream flowpaths lie outside the polygon and
are kept. The second-largest outlet (589 km²) contains no water-management
features.

### Reference file names

Each reference product is named after the step that produced it, following
the VPU pipeline's suffix convention:

```text
reference/vpu/reference_hydrofabric.gpkg        prepare: full VPU (name fixed by prepare_reference_gpkg.sh)
reference/reference_hydrofabric_subset.gpkg     subset
reference/reference_hydrofabric_corrected.gpkg  reference_corrections
reference/reference_hydrofabric_refactored.gpkg refactor
```

`subset_inputs`, `reference_corrections`, and `water_management` read
`reference_hydrofabric_subset.gpkg`. In the VPU pipeline, `water_management`
reads the prepared reference instead.

### Why the point sources are clipped

`water_management.py` selects points with the HUC2 boundary. Its linking has
no distance limit: diversions fall back to the nearest reach of stream order
3 or more, and reservoirs fall back to the nearest reach anywhere. Against a
subset reference, points elsewhere in the HUC2 would therefore be linked to
the subset's edge reaches.

Rather than change `water_management.py`,
[subset_water_management_inputs.py](../../ngen-workflow/Python/subset_water_management_inputs.py)
writes a copy of the source-data directory. In that copy:

- `diversion_points_lopez.csv` and `updated_reservoir_attributes.csv` keep
  only points inside the subset's divides. Kept rows are byte-identical to
  the source.
- WaDE, `GRAND.csv`, and the WBD boundary are copied unchanged. They are
  attribute lookups, so the kept points are processed exactly as in a
  full-VPU run.

For Strawberry, the copy keeps 5 of 1,352 diversion rows and 2 of 679
reservoir rows (Starvation and Soldier Creek). Because WaDE is copied whole
(about 370 MB), each domain's `water_management_inputs` output adds that
much to the DVC cache.

## Running

Prerequisites are the same as the
[water-management data guide](../../ngen-workflow/data/water_management/README.md#running-the-pipelines), including
the published container image (do not rebuild it). From the repository root:

```bash
pixi run dvc repro pipelines/water_management_subset/dvc.yaml
```

`prepare` still assembles the full VPU 14 reference, because it is the
input to `subset`. All later stages work on the subset. The FAC/FDR virtual
rasters cover the whole VPU, but refactor reads only the subset's extent.

To try another domain inside VPU 14:

1. Add its polygon under
   `ngen-workflow/data/water_management/domains/<name>/`.
2. Set `domain.name` and `domain.boundary`.

A domain in another VPU also needs `vpuid` and `raster_prefix` changed, and
that VPU's inputs retrieved.

### Known issue: VPU 14 DEM tiles missing on HydroShare

As of 2026-11-29 the `supporting` resource
(`ad6fc06ca62d4330afdeeb4386e14681`) has only `dem14.vrt` under
`NHDSnapshot/DEM/14/`; `Ned14a.tif` and `Ned14b.tif` are missing, so the full
`dvc repro` stops with
`dependency 'remote://supporting/NHDSnapshot/DEM/14/Ned14b.tif' does not exist`
before `vaa`. Until the tiles are re-uploaded:

1. Copy local `Ned14a.tif` (390,138,887 bytes) and `Ned14b.tif`
   (453,776,902 bytes) into `ngen-workflow/data/NHDSnapshot/DEM/14/`. Their
   sizes must match the `.dvc` pointers; leave the pointers unchanged.
2. Import the other inputs of the later stages, which the full run would
   otherwise fetch:

   ```bash
   pixi run dvc repro ngen-workflow/data/superconus/gridded/slope.tif.dvc
   pixi run dvc repro ngen-workflow/data/superconus/vector/nwm_lakes.gpkg.dvc
   ```

3. Run the remaining stages without the DEM imports. `--downstream` runs only
   the target and the stages after it, and skips every import:

   ```bash
   pixi run dvc repro --downstream pipelines/water_management_subset/dvc.yaml:vaa
   pixi run dvc repro --downstream pipelines/water_management_subset/dvc.yaml:subset_inputs
   ```

   `subset_inputs` is on a separate branch from `vaa`, so it needs its own
   command.

Once the tiles are back on HydroShare, run the full `dvc repro` again; remove
the local copies first if DVC reports that they already exist.

## Verification

As of 2026-11-28:

- Running `prepare`, `subset`, and `subset_inputs` in the container (outside
  DVC) produced a closed network. Only the outlet has `toid` 0, in both
  `flowpaths` and `network`. The layers keep EPSG:5070 and the `vpuid` column.
- Running the unchanged `water_management.py` linking against the subset
  reference and clipped sources gave these results:
  - all 1,166 COMIDs matched USGS attributes;
  - the 5 diversions linked with `nearest order>=3`;
  - both reservoirs linked with `lakepond name match`.

  All 7 links are identical to the full-VPU links in
  `Extended_hydrofabric_data/enhanced_noaa_reference_v2.2_14.gpkg`.
- On 2026-11-29, under DVC on the published container image, every stage
  from `prepare` through `reconcile` completed for `strawberry_14060004`,
  using local copies of the VPU 14 DEM tiles (see
  [Known issue](#known-issue-vpu-14-dem-tiles-missing-on-hydroshare)).
  `subset_inputs` and `water_management` had not yet been run under DVC.
- Tests:
  [test_water_management_subset.py](../../tests/scripts/test_water_management_subset.py).
