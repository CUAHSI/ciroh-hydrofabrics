# Water-management DVC workflow

## Purpose and scope

This pipeline builds a NOAA v2.2 model-ready hydrofabric and extends it with
diversion and reservoir point layers. Its default region is the Upper Colorado
River Basin, VPU 14.

This guide documents the DVC implementation, not the original notebook experiment.
The notebook's reference-extension method and scorecard remain documented
separately in `method_documentation/02_our_method_noaa_v2.2.md` in the surrounding
WaterManagementInfra project.

The implementation was developed on `water-management-feature-addition`, based
on `revise-devcon-dvc-demo`. Shared processing commands follow the
[DevCon demo](../demo/devcon/dvc.yaml), with matching refactor and aggregation
parameters. The demo uses a pre-subset v2.3 Bear River reference in VPU 16;
this pipeline prepares v2.2 reference inputs for VPU 14. A successful demo run
does not establish that this entire pipeline has run successfully.

Key files:

- [dvc.yaml](dvc.yaml): stage commands, dependencies, and outputs.
- [params.yaml](params.yaml): region, processing thresholds, source selection, and switches.
- [water_management.py](../../ngen-workflow/Python/water_management.py): attribute extraction, reference linking, and final attachment.
- [run-water-management.sh](../../ngen-workflow/bash/run-water-management.sh): container-facing command wrapper.
- [Regression tests](../../tests/scripts/test_water_management.py).

## Workflow and stage placement

```mermaid
flowchart TD
    P[prepare] --> C[reference_corrections]
    C --> R[refactor]
    FAC[build_fac_vrt] --> R
    FDR[build_fdr_vrt] --> R
    R --> A[aggregate]
    A --> H[hfngen]
    R --> H
    H --> M[minimal_attributes]
    M --> V[vaa]
    V --> REC[reconcile]
    C --> REC
    REC --> WM[water_management]
    P --> WM
    USGS[USGS reference geopackage] --> WM
    RAW[WaDE / Lopez / ResOps / GRanD / WBD] --> WM
    WM --> CSV[USGS attribute CSV]
    WM --> POINTS[Reference-linked point geopackage]
    WM --> EXT[Extended model-ready geopackage]
```

FAC and FDR preparation are independent branches, not consecutive steps in a
strictly linear pipeline. DVC determines execution order from dependencies.

| Stage | Responsibility |
|---|---|
| `prepare` | Assemble VPU-specific NOAA parquet inputs into a reference geopackage. |
| `reference_corrections` | Apply topology corrections, or pass the prepared reference through unchanged when disabled. |
| `build_fac_vrt`, `build_fdr_vrt` | Build virtual rasters from the VPU's FAC and FDR tiles. |
| `refactor` | Refactor the reference using the correction-stage output and FAC/FDR rasters. |
| `aggregate` | Generate aggregation outlets and distribution using the configured thresholds. |
| `hfngen` | Build the initial model-ready fabric, including its nexus/network representation. |
| `minimal_attributes` | Add minimal model attributes from the supporting rasters and tables. |
| `vaa` | Add the workflow's additional model attributes. |
| `reconcile` | Reconcile the model-ready layers using the correction-stage reference and NWM lakes. |
| `water_management` | Extract USGS attributes, link water-management points to reference reaches, and attach them to the reconciled fabric. |

`reconcile` uses the **correction-stage output**, matching DevCon. Even when
corrections are disabled, that stage still creates the reference product consumed
by `refactor` and `reconcile`.

The final `water_management` stage deliberately reads the **prepared reference**
for the original reference-linking method, as well as the reconciled model-ready
fabric for final attachment. It does not replace either upstream product.

### Why one water-management stage?

Users configure one stage and one Python script. The script performs these
operations internally:

1. Extract the compact USGS lookup.
2. Link diversions and reservoirs to the NOAA reference reaches.
3. Associate those points with final flowpaths and downstream nexus identifiers.

All three operations share one stage's caching: when the stage must rerun because
an input, parameter, or its implementation changes, it reruns all three.
The CSV and reference-linked points remain available for inspection and reuse.
There are no separate extension/attachment DVC stages.

## Inputs

Paths below are relative to the repository root unless stated otherwise.

| Input group | Location / purpose |
|---|---|
| NOAA reference parquet inputs | `ngen-workflow/data/superconus/v2.2/{divides,flowpaths,network}/vpuid_14.parquet` and `ngen-workflow/data/superconus/hydrolocations/vpuid_14.parquet`. |
| FAC/FDR tiles | `ngen-workflow/data/NHDSnapshot/{FAC,FDR}/14/`. |
| Corrections | `ngen-workflow/data/water_management/corrections/topology.csv`; scenario-specific, currently header-only, Git-tracked (not DVC-managed). |
| Minimal attributes / VAA | Soil and vegetation rasters, imperviousness, slope, groundwater and channel-geometry tables, soil data, and the VPU DEM under `ngen-workflow/data/`. Exact paths are declared in [dvc.yaml](dvc.yaml). |
| NWM lakes | `ngen-workflow/data/superconus/vector/nwm_lakes.gpkg`. |
| USGS source reference | Default: `ngen-workflow/data/water_management/reference_data/usgs_reference/reference_CONUS.gpkg`, layer `reference_flowline`. Regional attributes are selected inside the stage using prepared NOAA COMIDs. |
| WaDE | `ngen-workflow/data/water_management/feature_sources/wade_data/<state>/{sites,waterallocations,watersources}.csv`. The current sources cover CO, NM, UT, and WY. |
| Diversion locations | `ngen-workflow/data/water_management/feature_sources/diversions/diversion_points_lopez.csv`. |
| Reservoir attributes | `ngen-workflow/data/water_management/feature_sources/reservoirs/{updated_reservoir_attributes,GRAND}.csv`. |
| Region boundary | `ngen-workflow/data/water_management/reference_data/wbd/WBDHU2.shp` and its shapefile companions. |

### Scenario data layout

Shared processing scripts remain in `ngen-workflow/bash/` and
`ngen-workflow/Python/`. Water-management-specific inputs are grouped by role:

```text
ngen-workflow/data/water_management/
├── corrections/
│   └── topology.csv
├── feature_sources/
│   ├── diversions/
│   ├── reservoirs/
│   └── wade_data/
└── reference_data/
    ├── usgs_reference/
    └── wbd/
```

- `corrections/` contains instructions for modifying existing reference features.
  The small `topology.csv` is scenario configuration, not a source dataset, so
  it is committed directly to Git (like the shared demo corrections file) and
  is not DVC-managed or published to a data remote. Its comments identify
  NOAA v2.2 / VPU 14; the shared demo corrections file is not used or modified.
  The header-only file means no corrections are specified, not that topology
  has been validated. Keep corrections disabled until verified instructions
  are added. Enabling with zero rows still runs the correction script and
  rewrites layers; only the disabled branch guarantees a byte-for-byte copy.
- `feature_sources/` contains source data for adding diversion and reservoir
  features, including WaDE enrichment tables. These are inputs, not generated
  extensions.
- `reference_data/` contains supporting datasets for flowpath linking and region
  selection; these are not themselves new water-management features.

Directory `.dvc` pointers and their ignore rules live beside their managed
directories under the new groups. The USGS file pointer remains beside its
GeoPackage inside `reference_data/usgs_reference/`. The canonical USGS input is
the CONUS source; a manually prepared regional GeoPackage is no longer needed.
The source pointer records its origin, layer and SHA256 checksum.

All source datasets under `feature_sources/` and `reference_data/` are
DVC-managed; do not commit their contents directly to Git. Commit code,
configuration (including `corrections/topology.csv`), `.dvc` pointers,
ignore rules, and pipeline lock metadata instead. Dataset paths in
`params.yaml` identify local checkouts, not remote storage locations; the
latter belong in `.dvc/config`.

### Source data on HydroShare

The scenario source datasets are published in the HydroShare resource
[Input Data for Adding Water Management Features to a NOAA Hydrofabric
v2.2–based NextGen Hydrofabric: Upper Colorado River Basin](https://www.hydroshare.org/resource/af2d919ac7d04df4a68264ebb8078ac2/)
and exposed to DVC as the `water_management` remote in `.dvc/config`:

```ini
['remote "water_management"']
    url = s3://ciroh-data/af2d919ac7d04df4a68264ebb8078ac2/data/contents/
    profile = hydroshare
```

The resource root mirrors `ngen-workflow/data/water_management/`, the same
convention as the `v2.2`, `v2.3`, and `supporting` remotes, so
`remote://water_management/<path>` maps to
`ngen-workflow/data/water_management/<path>`:

| Remote path | Local pointer |
|---|---|
| `feature_sources/diversions/` | `feature_sources/diversions.dvc` |
| `feature_sources/reservoirs/` | `feature_sources/reservoirs.dvc` |
| `feature_sources/wade_data/` | `feature_sources/wade_data.dvc` |
| `reference_data/wbd/` | `reference_data/wbd.dvc` |
| `reference_data/usgs_reference/reference_CONUS.gpkg` | `reference_data/usgs_reference/reference_CONUS.gpkg.dvc` |

`corrections/topology.csv` is Git-tracked configuration and is intentionally
not part of the resource.

#### Retrieving the data

With the `hydroshare` AWS profile configured (see the
[repository data instructions](../../README.md#download-data)), from the
repository root:

```bash
pixi run dvc pull ngen-workflow/data/water_management/feature_sources/*.dvc \
  ngen-workflow/data/water_management/reference_data/wbd.dvc \
  ngen-workflow/data/water_management/reference_data/usgs_reference/reference_CONUS.gpkg.dvc
```

Use the project environment's DVC (`pixi run dvc` or `pixi shell`). A
separately installed `dvc` whose botocore version does not match its S3
plugin fails with
`compute_endpoint_resolver_builtin_defaults() missing 1 required positional argument`.

#### How the pointers were created

The pointers were first created locally with `dvc add`, which records hashes
but no source location. After the files were uploaded to the resource
(2026-11-28), each pointer was converted once to an import from the
`water_management` remote. This is a one-time operation; afterwards only the
rewritten `.dvc` files and `.gitignore` entries are committed:

```bash
D=ngen-workflow/data/water_management
# Directories: the destination is the *parent* directory. Passing an existing
# directory as the destination nests the import (e.g. diversions/diversions).
for p in feature_sources/diversions feature_sources/reservoirs \
         feature_sources/wade_data reference_data/wbd; do
  pixi run dvc import-url --force "remote://water_management/$p" "$D/$(dirname "$p")/"
done
# Single file: the destination is the file path itself.
pixi run dvc import-url --force \
  remote://water_management/reference_data/usgs_reference/reference_CONUS.gpkg \
  "$D/reference_data/usgs_reference/reference_CONUS.gpkg"
```

Notes on this procedure:

- `--force` replaces the existing pointer and deletes the local copy before
  downloading, so the data is re-downloaded (about 3.4 GB in total). If an
  import fails part-way, rerun it; the data is safe on HydroShare.
- Each import downloads the data and records its hash. The resulting output
  hashes were compared with the original `dvc add` hashes and all five matched
  (`diversions` `649b2891…`, `reservoirs` `43ba23c3…`, `wade_data` `a37072f0…`,
  `wbd` `9c40dcdb…`, `reference_CONUS.gpkg` `a05212ac…`), confirming that the
  HydroShare copies are identical to the data used during development.
- DVC writes imports as `frozen: true`, like the existing v2.3 imports, so
  `dvc status` and `dvc repro` do not query HydroShare on every run.
- `import-url --force` rewrites the whole `.dvc` file. The hand-written `meta:`
  block in `reference_CONUS.gpkg.dvc` (source, `source_layer`, `source_sha256`)
  was re-added at the top of the file afterwards; DVC preserves it from then on,
  and the regression tests check `meta.source_layer`.

#### Updating a published dataset

1. Upload the changed files to the same path in the HydroShare resource.
2. Refresh the pointer from the repository root, for example:
   `pixi run dvc update ngen-workflow/data/water_management/feature_sources/wade_data.dvc`.
   `dvc update` refreshes frozen imports and keeps them frozen.
3. Commit the updated `.dvc` file and rerun the pipeline.

To add a new source dataset, upload it under the matching path in the
resource and create its pointer with `dvc import-url` as above, rather than
`dvc add`; `dvc add` registers data locally but does not record or upload a
source location.

## Configuration

Edit [params.yaml](params.yaml).

| Setting | Default | Meaning |
|---|---|---|
| `vpuids[0].id`, `vpuids[0].prefix` | `"14"`, `"14"` | Reference VPU and raster prefix. |
| `reference_corrections.enabled` | `false` | Enable corrections, or create a pass-through reference. |
| `reference_corrections.topology_csv` | `data/water_management/corrections/topology.csv` | Scenario correction instructions, relative to `ngen-workflow`; used in both the command and DVC dependencies. |
| `refactor.split_flines_meters` | `10000` | Flowline splitting threshold, metres. |
| `refactor.collapse_flines_meters` | `1000` | Flowline collapse threshold, metres. |
| `refactor.collapse_flines_main_meters` | `1000` | Main-flowline collapse threshold, metres. |
| `refactor.simplify_tolerance_meters` | `400` | Simplification tolerance, metres. |
| `aggregate.ideal_size_sqkm` | `5` | Ideal aggregation area, square kilometres. |
| `aggregate.min_length_km` | `0.5` | Minimum flowpath length, kilometres. |
| `aggregate.min_area_sqkm` | `1` | Minimum area, square kilometres. |
| `water_management.enabled` | `true` | Enable all three water-management operations. |
| `water_management.snap_meters` | `1000` | Maximum distance for the final-attachment nearest-flowpath fallback. |
| `water_management.usgs_reference_gpkg` | `data/water_management/reference_data/usgs_reference/reference_CONUS.gpkg` | CONUS source path relative to `ngen-workflow`, not the repository root. |
| `water_management.usgs_reference_layer` | `reference_flowline` | USGS layer containing the four required attributes. |
| `water_management.source_crs` | `EPSG:4326` | CRS of the diversion/reservoir source coordinates. |
| `water_management.reservoir_search_radius_m` | `1000` | Search radius for a reservoir's flowpath (reference method). |
| `water_management.lakepond_chain_max_steps` | `20` | Maximum downstream steps when following LakePond reaches. |
| `water_management.diversion_fallback_min_streamorder` | `3` | Minimum stream order for the unnamed-diversion nearest-reach fallback. |
| `water_management.lake_wbareatype` | `LakePond` | USGS `wbareatype` value marking lake/pond reaches. |
| `water_management.name_prefixes` / `name_suffixes` | direction / hydrologic words | Words stripped when normalising GNIS names. |
| `water_management.reservoir_extra_prefixes` / `reservoir_extra_suffixes` | see file | Extra words stripped for reservoir river names. |

The refactor and aggregation defaults match DevCon. Changing the VPU alone is
not sufficient to support a new region: its NOAA/raster inputs, USGS coverage,
and water-management source coverage must also be available.

Only corrections and water management currently have enable/disable switches.
Other stages are not generically switchable.

### Keep selectable input paths in parameters

[params.yaml](params.yaml) contains user choices: VPU IDs, enable flags,
processing thresholds, and source datasets or layers that users can select.
For example, `reference_corrections.topology_csv` and
`water_management.usgs_reference_gpkg` select scenario inputs. Their paths
are relative to `ngen-workflow/` and are referenced in both the stage command
and its `deps` in [dvc.yaml](dvc.yaml).

Fixed shared inputs, such as soil rasters and groundwater tables, remain
directly in the pipeline definition. Expose a path as a parameter when choosing
an alternative becomes a supported user operation, not merely because it is
an input. A source path in parameters is configuration, not embedded data:
source datasets such as the USGS reference are DVC-managed, with remote
locations in `.dvc/config`; the small corrections CSV is Git-tracked.

### Keep output names in the pipeline definition

[dvc.yaml](dvc.yaml) defines how stages connect and what they produce.
Intermediate and final filenames are fixed pipeline products, not user-facing
parameters. For example, `minimal_attributes` writes
`ngen_hydrofabric_attributes.gpkg`, and `reconcile` writes
`ngen_hydrofabric_reconciled.gpkg`. Neither filename is configured in
[params.yaml](params.yaml).

Use matching paths in the producer's command and `outs`, and in every
consumer's command and `deps`. Some shared scripts determine output names
internally, so the pipeline declarations must match their actual behavior.
If repeated path constants become hard to maintain, use DVC `vars` in the
pipeline definition rather than adding output-name parameters. Current
products are listed in [Stage outputs](#stage-outputs).

### Disabled-stage behavior

- The `reference_corrections` stage always produces
  `reference/<vpu>/reference_hydrofabric_corrected.gpkg`. With corrections enabled,
  it contains the corrected reference. With corrections disabled, it is a
  byte-for-byte copy of the `prepare` output,
  `reference/<vpu>/reference_hydrofabric.gpkg`. The filename follows the correction
  stage, not a claim that corrections were applied when disabled.
  Both `refactor` and `reconcile` use this correction-stage output in their commands and
  DVC dependencies, regardless of the flag. The `water_management` stage still
  uses the original prepared reference for point linking.
- Water management disabled: the CSV contains only its four-column header,
  the point geopackage contains skip provenance, and the final output is an
  unchanged copy of the reconciled fabric. Prior asset outputs are replaced;
  they are not retained as if the stage had run.

Changing an enable flag does not remove its stage from the DVC graph. The flag
is tracked as a parameter; reproducing the pipeline after changing it updates
the pass-through or processed outputs and lets DVC determine which downstream
stages need to run.

#### Dependencies when a stage is disabled

This pipeline currently keeps a **static dependency graph**. DVC has no
implicit optional dependency behavior for these enable flags: it checks the
declared dependencies before the command can take its disabled branch.

- For disabled corrections, the shell script only needs the prepared reference
  to make the copy. DVC still requires the declared corrections CSV and scripts.
- For disabled water management, the Python skip path does not read USGS,
  WaDE, diversion, reservoir, or boundary data. DVC still requires those
  declared sources, along with the prepared reference and reconciled fabric.
- Changes to an unused but declared source can trigger a disabled stage to run.

For now, keep these dependencies available (the corrections CSV comes with the
Git checkout; retrieve DVC-tracked inputs with `dvc pull` as needed). This preserves complete tracking when a stage is enabled
and avoids introducing a second configuration mechanism.

If running without disabled-stage source data becomes a requirement, use
mode-specific stage definitions or generate the stage configuration from the
enable flags. The disabled mode should declare only the pass-through inputs
and the code/configuration it actually uses; the enabled mode must include all
source dependencies. Both modes should retain the same output paths, including
the correction-stage reference. Switching modes must update the declared dependencies as
well as the command. Do not simply delete dependencies from the shared stage:
that would prevent DVC from detecting source changes when it is enabled.
Conditional dependency selection is not implemented in this pipeline yet.

## Stage outputs

All paths in this table are relative to `ngen-workflow/output/water_management/`.
Files are grouped by product family, not by stage: `reference/` (NOAA reference
fabric, suffix = processing step), `ngen/` (`ngen_hydrofabric[_step].gpkg`), plus
`aggregate/`, `rasters/` and `water_management/`. The `vaa` R script writes beside
its input, so all `ngen/` products share one directory.
`<vpu>` is `14` with the default configuration.

| Stage | Declared DVC output |
|---|---|
| `prepare` | `reference/<vpu>/reference_hydrofabric.gpkg` |
| `reference_corrections` | `reference/<vpu>/reference_hydrofabric_corrected.gpkg` (corrected or copied unchanged) |
| `build_fac_vrt` | `rasters/<prefix>_fac.vrt` |
| `build_fdr_vrt` | `rasters/<prefix>_fdr.vrt` |
| `refactor` | `reference/<vpu>/reference_hydrofabric_refactored.gpkg` |
| `aggregate` | `aggregate/<vpu>/aggregate_outlets.gpkg`, `aggregate/<vpu>/aggregate_distribution.gpkg` |
| `hfngen` | `ngen/<vpu>/ngen_hydrofabric.gpkg` |
| `minimal_attributes` | `ngen/<vpu>/ngen_hydrofabric_attributes.gpkg` |
| `vaa` | `ngen/<vpu>/ngen_hydrofabric_vaa.gpkg` |
| `reconcile` | `ngen/<vpu>/ngen_hydrofabric_reconciled.gpkg` |
| `water_management` | `water_management/<vpu>/usgs_flowpath_attributes.csv` |
| `water_management` | `water_management/<vpu>/water_management_points.gpkg` |
| `water_management` | `ngen/<vpu>/ngen_hydrofabric_water_management.gpkg` |

These are the current names, not a proposed naming redesign.

### Contents of the three water-management products

1. **USGS attribute CSV:** `comid`, `gnis_id`, `gnis_name`, `wbareatype`; no geometry.
   Contains only USGS COMIDs present in the prepared NOAA reference, not every
   CONUS reach or every reach intersecting a regional boundary. Its row count
   and size depend on the prepared reference and source coverage.
2. **Reference-linked point geopackage:** `DIVERSION_POINTS`,
   `RESERVOIR_POINTS`, `usgs_flowpath_attributes`, and `provenance`.
   The attribute table is keyed to NOAA reference flowpaths and records
   whether a USGS match was found.
3. **Extended model-ready geopackage:** a copy of the reconciled fabric with
   `DIVERSION_POINTS`, `RESERVOIR_POINTS`, and `water_management_provenance`
   added. Existing layers are not modified by the attachment operation.

## Water-management method and provenance

### USGS extraction

`extract_usgs_attributes` in [water_management.py](../../ngen-workflow/Python/water_management.py):

- In the full stage, selects the configured CONUS source layer's attributes by
  `comid` membership in the prepared NOAA reference's `flowpaths.id`.
  This follows the actual reference footprint, including letter-suffixed VPUs,
  rather than clipping USGS geometry or selecting by a separate HUC boundary.
- Opens the source GeoPackage read-only and uses a temporary indexed COMID
  table for selection. Unselected attributes and geometry are not loaded into
  Python, and no intermediate subset GeoPackage is created.
- Requires all four lookup columns and at least one source row.
- Rejects null or non-integer COMIDs.
- Retains the first record per COMID, matching the existing reference method.
- Reports matched and missing NOAA COMID counts. Partial matches produce a
  warning and leave unmatched reaches without USGS attributes; zero matches
  are an error, not a successful empty lookup.
- Writes the CSV and computes a SHA256 checksum of the source geopackage.

The generated geopackage provenance and USGS attribute tables record the source
filename, layer, checksum, unique COMID count, and matched/missing counts.
Changing the prepared reference or CONUS input causes DVC to reconsider the
same water-management stage, whose dependencies include both.

### Reference linking

The CSV is left-joined to NOAA reference flowpaths by `flowpaths.id == comid`.
USGS supplies the GNIS name/identifier and lake/pond classification missing from
the NOAA reference inputs; reconciliation does not provide an equivalent
reference-reach lookup.

- Diversions: normalized water-source/river-name matching, then the nearest
  reference reach with stream order at least 3.
- Reservoirs: search within 1 km, prefer suitable `LakePond` reaches with
  river-name matching, use distance fallbacks when needed, then follow the
  downstream lake/pond chain.

`SOURCE_COMID`, `LINK_METHOD`, `USED_USGS_FOR_LINK`, and `USGS_DERIVED_FIELDS`
retain their reference-method meanings. Their values do not measure ground-truth
accuracy.

### Final attachment

The current implementation interprets the integer part of final
`network.hf_id` as the reference COMID. If several final flowpaths match, it
chooses the candidate with the lowest `hf_hydroseq`. **This interpretation
requires validation against a real generated fabric.**

Added point fields:

| Field | Meaning |
|---|---|
| `FLOWPATH_ID` | Associated final `wb-` flowpath. |
| `NEXUS_ID` | That final flowpath's downstream `toid`. |
| `FINAL_LINK` | `crosswalk`, `nearest_flowpath`, or `unlinked`. |
| `N_CANDIDATE_FLOWPATHS` | Number of distinct final flowpath candidates for the reference COMID; missing when there is no crosswalk match. |

When the COMID crosswalk has no match, attachment searches for the nearest final
flowpath within `snap_meters`. If none is found, the point remains in the output
with missing final identifiers and `FINAL_LINK=unlinked`.

The two 1,000-metre defaults are different:

- The reservoir search radius belongs to the original reference-linking method.
- `snap_meters` controls only the added final-network proximity fallback.

Points are not snapped onto flowpaths; attachment reprojects them to the final
CRS when necessary, preserving their physical locations. Distances assume a
projected, metre-based CRS. Proximity does not establish a correct hydrological connection.
Adding the point layers does not create new nexus, force aggregation outlets,
or implement reservoir operations/diversion routing in a model.

## Running the pipeline

Prerequisites: DVC with access to the required data remotes (`v2.2`, `v2.3`,
and `supporting` for shared inputs; `water_management` for the scenario
sources described in [Source data on HydroShare](#source-data-on-hydroshare)),
Docker Compose, and
the project's hydrofabric image/environment with its R, GDAL, and Python
dependencies. The Python implementation requires Python 3.11 or newer and
`geopandas`, `numpy`, `pandas`, `pyogrio`, and either `pyyaml` or
`ruamel.yaml` (it uses `pyyaml` when installed; the container image has only
`ruamel.yaml`).

### Setup

Clone the repository, check out this branch, and create the pixi environment,
which provides DVC, the AWS CLI, and the Python test dependencies:

```bash
git clone https://github.com/CUAHSI/ciroh-hydrofabrics
cd ciroh-hydrofabrics
git checkout water-management-feature-addition
pixi workspace platform add linux-64
pixi install
pixi shell
aws configure --profile hydroshare
aws configure set profile.hydroshare.endpoint_url https://s3.hydroshare.org
```

Notes:

- `pixi workspace platform add linux-64` adds Linux to the platforms pixi
  resolves. [pixi.toml](../../pixi.toml) on this branch already lists
  `osx-arm64` and `linux-64`, so the step only matters on a checkout or
  machine whose platform is not listed yet.
- `pixi shell` activates the project environment, so `dvc` and `aws` in that
  shell are the project's versions. Without it, prefix commands with
  `pixi run` (for example `pixi run dvc repro …`). A separately installed
  `dvc` can fail on HydroShare's S3 endpoint; see
  [Retrieving the data](#retrieving-the-data).
- `aws configure --profile hydroshare` asks for the access key and secret of a
  HydroShare S3 service account; see
  [HydroShare S3 credentials](../../README.md#hydroshare-s3-credentials) for
  how to create one. The region and output format can be left at their
  defaults. The second `aws configure` command is required: it points the
  profile at HydroShare instead of AWS, and `aws configure` does not prompt
  for it.
- Use the published container image; do not rebuild it. See
  [Container image](#container-image).

### Container image

Every stage, including `water_management`, runs inside the `hydrofabric`
service from [docker-compose.yml](../../docker-compose.yml), whose image is
`cuahsi/ciroh-hydrofabrics-hydrofabric:latest`. Use the image published on
Docker Hub (digest `sha256:f03369f7…`, built 2026-07-21); `docker compose run`
and `docker compose pull` both fetch it. The image does not include `pyyaml`,
so [water_management.py](../../ngen-workflow/Python/water_management.py) reads
`params.yaml` with `ruamel.yaml`, which the image ships through conda, and
uses `pyyaml` only when it is installed (for example in the pixi environment
on the host). Both parse the pipeline's `params.yaml` files identically.

To confirm that your local image is the published one and that the stage can
read its settings, run from the repository root:

```bash
docker image inspect cuahsi/ciroh-hydrofabrics-hydrofabric:latest --format '{{.Id}}'
# expect sha256:f03369f76279...

docker compose run --rm \
  -v "$PWD/pipelines/water_management/params.yaml:/params/params.yaml:ro" \
  hydrofabric -lc \
  "cd Python && python -c 'from water_management import load_config; print(load_config(\"/params/params.yaml\"))'"
```

Notes:

- **Do not run `docker compose build`** (or `docker compose up/run --build`).
  `docker-compose.yml` declares both `image:` and `build:`, so a build replaces
  the local `:latest` tag. The Dockerfile pins `hfutils`, but the later
  `remotes::install_github()` calls for `hfrefactor`, `hfaggregate`, and
  `hfngen` upgrade it to the newest commit, because those packages list
  `lynker-spatial/hfutils` under `Remotes:`. Current `hfutils` removed
  `network_is_dag()` and makes `union_polygons()` return character IDs, and
  `hfaggregate` fails on both (`object 'network_is_dag' not found`, then
  `Can't combine ..1$set <character> and ..2$set <integer>`). The build also
  starts from the floating `rocker/geospatial:4` tag, so R, GDAL, and other
  packages change as well.
- If a local build has replaced the image, restore the published one with
  `docker compose pull hydrofabric`.
- The published image is `arm64` only (Apple Silicon). On `amd64` hosts it has
  to be built locally, which runs into the `hfutils` problem above.
- Python in the container prints
  `ERROR 1: PROJ: proj_create_from_database: Open of /opt/conda/share/proj failed`
  when run as the compose user (`1000:1000`). It is harmless: the 2026-11-28
  rebuild printed the same message, EPSG:4326 → EPSG:5070 reprojection
  returned identical coordinates in both images, and R `sf` resolves EPSG:5070.
- `docker-compose.yml` sets `mem_limit: 16g`. Docker Desktop's own memory
  allocation (Settings → Resources) caps this; allow 12–16 GB for a full VPU 14
  run, particularly `refactor`.

### Run

From the repository root, using the project environment's DVC:

```bash
pixi run dvc repro pipelines/water_management/dvc.yaml
```

To inspect dependencies for the default single-VPU configuration:

```bash
dvc dag pipelines/water_management/dvc.yaml:water_management@0
```

The `@0` suffix is the first item of the `vpuids` list, not the VPU code.
Use the actual expanded stage names if the list changes.

When a newer USGS source is available:

1. Upload it to `reference_data/usgs_reference/` in the
   [input resource](#source-data-on-hydroshare).
2. Create its pointer with `pixi run dvc import-url` from
   `remote://water_management/reference_data/usgs_reference/<file>` and add a
   `meta:` block with its source, layer and SHA256 checksum.
3. Update `water_management.usgs_reference_gpkg` and, if necessary,
   `water_management.usgs_reference_layer`.
4. Run `dvc repro pipelines/water_management/dvc.yaml`.

DVC then regenerates all three water-management outputs together. Do not use
`dvc add` on the CSV: it is already owned by the pipeline stage.
A newer source must cover the target region and share NOAA's reference COMIDs.
Different identifiers or renamed attribute columns require an explicit mapping;
they are not automatically supported by changing a filename.

### Rebuild only the CSV

For an independent extraction with the repository's Python environment:

```bash
pixi run python ngen-workflow/Python/water_management.py extract-usgs-attributes \
  /path/to/new_usgs_reference.gpkg \
  .scratch/usgs_flowpath_attributes.csv \
  --usgs-layer reference_flowline \
  --reference-gpkg /path/to/prepared_reference.gpkg
```

This is the same extraction function used inside the full stage. It prints source
provenance and writes the lookup. A scratch destination avoids changing a
pipeline-managed output outside DVC. The separate command does not create point
layers or a model-ready fabric.
Omitting `--reference-gpkg` retains the standalone command's full-layer
extraction behavior; the full stage always supplies the prepared reference.

## Verification and remaining work

As of 2026-11-27:

- Focused regression tests cover CONUS COMID selection, missing/invalid source
  data, an alternative source layer, duplicate COMIDs, repeated runs, disabled
  behavior, output protection, attachment behavior, DVC output declarations,
  and the separation of output filenames from user parameters.
- DVC graph parsing and shell/Python syntax checks passed.
- With the available NOAA v2.2 VPU 14 reference clip, CONUS selection matched
  all 83,765 unique NOAA COMIDs (zero missing) and wrote a 1,670,075-byte CSV.
  GNIS identifiers, names and lake-type values matched the previous regional
  input for all 83,754 shared COMIDs. This is a COMID-selected lookup, not a
  byte-identical copy of the former boundary-based regional CSV.
- Using the existing NOAA reference clip, 1,318 diversion links and 37 reservoir
  links matched the notebook's reference `SOURCE_COMID` values. Rebuilding these
  point layers with the new CONUS-selected lookup preserved all point fields,
  reference associations and geometry compared with the previous regional input.
- Using real point inputs and a **synthetic final network**, point fields and
  geometry matched the workflow before integrated extraction was introduced.
- On 2026-11-28 the scenario source datasets were published to the HydroShare
  input resource and their pointers converted to `water_management` imports;
  all five data hashes matched the original local data. See
  [Source data on HydroShare](#source-data-on-hydroshare).
- On 2026-11-28 a local rebuild of the `hydrofabric` image to add `pyyaml`
  broke `aggregate` (newer `hfutils`). The rebuild was dropped and never
  pushed: the pipeline runs on the published image, and
  [water_management.py](../../ngen-workflow/Python/water_management.py) falls
  back to `ruamel.yaml` there. `load_config` returns the expected settings in
  that image, and `aggregate` runs. See [Container image](#container-image).
- On 2026-11-28 [run-water-management.sh](../../ngen-workflow/bash/run-water-management.sh)
  was rewritten in POSIX shell. The container entrypoint is `sh` (dash), which
  ignores the script's bash shebang, and the earlier bash-array version failed
  with `Syntax error: "(" unexpected` before Python started.
- On 2026-11-29 `set -euo pipefail` was replaced with `set -eu` in
  `run-water-management.sh`, `run-subset-reference.sh`, and
  `run-subset-water-management-inputs.sh`. The dash in the published image
  rejects `pipefail` (`set: Illegal option -o pipefail`); the newer dash in the
  2026-11-28 rebuild accepted it. None of these scripts uses a pipeline.

**The full VPU 14 Docker/DVC pipeline has not been run end to end.** The counts
above describe the tested reference clip, not a completed full-VPU model-ready
run. The final `hf_id` crosswalk must be validated against actual split/collapsed
reference reaches, and unmatched/ambiguous final associations must be reviewed.
The nearest-flowpath fallback is retained behavior, not a scientifically
validated replacement for that crosswalk.

Run the focused tests with the repository's test environment:

```bash
./run_tests.sh tests/scripts/test_water_management.py
```
