# Pipelines Quickstart (Fork + Demo/DevCon + DVC + Push)

This guide shows how to:
- Fork the repository
- Run the demo/devcon pipeline
- Configure a DVC remote
- Commit updated DVC files
- Push data to DVC remote and code to your Git fork

## 1) Fork and clone

1. Fork this repository on GitHub.
2. Clone your fork locally:

```bash
git clone git@github.com:<your-username>/ciroh-hydrofabrics.git
cd ciroh-hydrofabrics
```

## 2) Create and activate environment

Use your project’s standard environment setup (for example conda/venv + project dependencies).

Example (replace with project-specific commands if different):

```bash
python -m venv .venv
source .venv/bin/activate
pip install dvc-s3
```

## 3) Configure DVC remote

Using HydroShare as a remote:
- Create a Hydroshare resource
- Get the resource id from the url
    - `https://hydroshare.org/resource/{resource_id}`
- Use the `resource_id` with the swagger api at https://hydroshare.org/hsapi to retrieve the S3 path to the resource.
![Get S3 path to a hydroshare resource](../images/openapi-hs-s3-path.png)

*If an aws s3 profile `hydroshare` has not been created. directions are in root ![README](../README.md)*
```bash
dvc remote add -d myremote <s3://{bucket}/{prefix}> 
dvc remote modify myremote profile hydroshare
```

Or use another storage mechnaism for remote storage

Examples for `<remote-url>`:
- S3: `s3://my-bucket/ciroh-hydrofabrics`
- Azure Blob: `azure://my-container/ciroh-hydrofabrics`
- GCS: `gs://my-bucket/ciroh-hydrofabrics`

If credentials are needed, configure them per your backend/provider.

## 4) Run the demo/devcon pipeline

From repository root, run the demo/devcon pipeline:

```bash
dvc repro pipelines/demo/devcon/dvc.yaml
```

## 5) Review and commit updated DVC metadata

After pipeline execution, check changed files:

```bash
git status
```

Typical files to commit:
- `dvc.lock`
- `*.dvc`

Commit changes:

```bash
git checkout -b demo/remote-demo-devcon-dvc
git add dvc.lock dvc.yaml **/*.dvc
git commit -m "Update demo/devcon pipeline outputs and DVC metadata"
```

> If your shell does not expand `**/*.dvc`, add files explicitly or use `find`.

## 6) Push data/artifacts to DVC remote

```bash
dvc push
```

## 7) Push code to your fork

```bash
git push -u origin demo/update-demo-devcon-dvc
```

## 8) Collaborate

Give read or write access to the remote for a collaborator. With HydroShare, open the manage access panel and give approriate access to collaborators or a group of collaborators.

Collaborators will clone your repsoitory and the pipeline cache will be downloaded from your dvc remote.
```bash
dvc repro pipelines/demo/devcon/dvc.yaml
```

## Water-management pipeline (`pipelines/water_management`)

See the [dedicated workflow guide](water_management/README.md) for the full stage
graph, inputs and outputs, configuration, extraction command, and validation limits.

NOAA v2.2 reference -> ngen hydrofabric, extended with diversion points and reservoirs (default VPU 14).
Run from `pipelines/water_management`: `dvc repro`.

One optional `water_management` stage runs after `reconcile`, using
[water_management.py](../ngen-workflow/Python/water_management.py). It first extracts
a compact USGS attribute CSV, then links
WaDE/Lopez diversions and ResOps/GRanD reservoirs to prepared reference reaches
(`SOURCE_COMID`), then associates them with the final `wb-`/`nex-` ids.
Inputs are DVC-tracked under `ngen-workflow/data/water_management/`.

All three products are DVC outputs:
- `usgs_flowpath_attributes.csv`: four USGS attribute columns, without geometry.
- `water_management_points.gpkg`: reference-linked points, USGS attribute lookup, and provenance for inspection.
- `ngen_hydrofabric_final_water_management.gpkg`: a copy of the reconciled fabric with
  `DIVERSION_POINTS`, `RESERVOIR_POINTS`, and water-management provenance added.

The single stage reruns all three operations when any of its inputs change; they are
no longer independently cached. Existing point-linking behavior is preserved:
the final crosswalk's `hf_id` interpretation still needs validation against a real
generated fabric, and unmatched points use the nearest-flowpath fallback within
`snap_meters`. Point coordinates are not moved.

Switches in `params.yaml` (a disabled stage passes its input through, so the graph stays valid):
- `reference_corrections.enabled` (default `false`)
- `water_management.enabled` (default `true`), `water_management.snap_meters` (fallback snap distance)
- `water_management.usgs_reference_gpkg`: USGS source path relative to `ngen-workflow`.
- `water_management.usgs_reference_layer` (default `reference_flowline`): source layer to extract.

When water management is disabled, the CSV is header-only, the point output
contains skip provenance, and the model-ready output is an unchanged copy of
the reconciled fabric. DVC still requires the stage's declared dependencies.

### Rebuilding USGS attributes

The documented `extract_usgs_attributes` function in
[water_management.py](../ngen-workflow/Python/water_management.py) reads the
DVC-tracked CONUS source geopackage and selects only `comid`, `gnis_id`, `gnis_name`,
and `wbareatype` for the prepared NOAA reference's COMIDs, without geometry or
unrelated layers. Selection runs inside the existing water-management stage;
no prebuilt regional GeoPackage is required. It preserves source
values and keeps the first record per COMID. Missing required columns, an empty
layer, or null/non-integer COMIDs raise errors instead of producing a lookup.
Matched and missing NOAA COMID counts are reported and recorded in provenance.
Partial coverage emits a warning; zero matching COMIDs is an error. The stage
left-joins the selected lookup to the prepared NOAA flowpaths by COMID.

The pipeline writes the CSV to
`ngen-workflow/output/water_management/water_management/<vpuid>/usgs_flowpath_attributes.csv`.
It is a stage output, not a separately `dvc add`-tracked input. Source identity,
layer, SHA256 checksum, and unique COMID count are included in the generated
`usgs_flowpath_attributes` and provenance tables.

To rebuild just the CSV from a newer reference, run this named command from the
repository root with the geospatial Python environment activated. Use a scratch
output to avoid modifying a pipeline-managed product outside DVC:

```bash
python ngen-workflow/Python/water_management.py extract-usgs-attributes \
  /path/to/new_usgs_reference.gpkg \
  .scratch/usgs_flowpath_attributes.csv \
  --usgs-layer reference_flowline \
  --reference-gpkg /path/to/prepared_reference.gpkg
```

Without `--reference-gpkg`, the standalone command extracts the entire source
layer, preserving its existing behavior.

To use the new source in the full workflow:
1. Place it under `ngen-workflow/data/water_management/reference_data/usgs_reference/` and track
   it with `dvc add`; update its source metadata as appropriate.
   Publish the source with `dvc push` to a writable configured remote.
2. Set `water_management.usgs_reference_gpkg` and, if needed,
   `water_management.usgs_reference_layer` in
   [params.yaml](water_management/params.yaml).
3. Run `dvc repro pipelines/water_management/dvc.yaml` from the repository root.

DVC will regenerate the CSV, point links, and extended fabric together.
The source must cover the requested VPU and share the NOAA reference's COMIDs.
A newer USGS product with different identifiers or renamed attribute columns is
not automatically compatible and requires an explicit schema/identifier mapping.
