#!/usr/bin/env python3
"""Attach the harmonizer attribute tables to the reconciled NextGen hydrofabric (HA-10, spec 3.1).

Writes `out_gpkg`: a copy of the reconciled base gpkg (layers unchanged) plus

- every harmonizer attribute table (the layers of `<harmonizer>_attributes.gpkg` that have an
  `hl_reference` column, e.g. `diversion_attributes`, `reservoir_attributes`), with a
  `fabric_hl_reference` column after `hl_reference`: the hydrolocation that represents the row in
  the fabric, i.e. itself when added, the matched existing hydrolocation when
  `hydrolocation_addition` skipped it as a duplicate (`hydrolocation_additions_report`), and empty
  when the fabric has none. Tables without `hl_reference` are not copied (`usgs_flowpath_attributes`
  is keyed by reference COMID, not by NextGen ids); provenance lists them;
- `hydrolocation_classes` (`hl_reference`, `hl_class`) for the final `hydrolocations`, because
  `reconcile` drops `hl_class` to keep the official `hydrolocations` schema;
- `hydrolocation_provenance`: the harmonizers' `provenance` rows plus this stage's, with a
  `harmonizer` column.

The `hydrolocations` layer itself is not changed. Empty attribute tables (a skipped harmonizer)
are written too, so the layer set does not depend on the settings.

Usage:
    python hydrolocation_attributes.py <base_gpkg> <reference_gpkg> <out_gpkg> <attributes_gpkg>...
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

import pandas as pd
import pyogrio

import water_management as wm

KEY = "hl_reference"
LINK = "fabric_hl_reference"
ATTRIBUTES_SUFFIX = "_attributes.gpkg"
HARMONIZER_PROVENANCE = "provenance"
REPORT_LAYER = "hydrolocation_additions_report"
CLASSES_LAYER = "hydrolocation_classes"
PROVENANCE_LAYER = "hydrolocation_provenance"
STAGE = "hydrolocation_attributes"


def read_table(gpkg: Path, layer: str) -> pd.DataFrame:
    return pd.DataFrame(pyogrio.read_dataframe(gpkg, layer=layer, read_geometry=False))


def layer_names(gpkg: Path) -> list[str]:
    return [str(name) for name, _ in pyogrio.list_layers(gpkg)]


def harmonizer_name(attributes_gpkg: Path) -> str:
    """`water_management_attributes.gpkg` -> `water_management`."""
    name = attributes_gpkg.name
    if not name.endswith(ATTRIBUTES_SUFFIX) or name == ATTRIBUTES_SUFFIX:
        raise ValueError(f"{attributes_gpkg}: expected a <harmonizer>{ATTRIBUTES_SUFFIX} file")
    return name[: -len(ATTRIBUTES_SUFFIX)]


def attribute_layers(attributes_gpkg: Path) -> list[str]:
    """The harmonizer's attribute tables: its layers keyed by `hl_reference`."""
    return [layer for layer in layer_names(attributes_gpkg)
            if KEY in pyogrio.read_info(attributes_gpkg, layer=layer)["fields"]]


def fabric_links(reference_gpkg: Path, final_refs: set[str]) -> dict[str, str]:
    """Submitted `hl_reference` -> the hydrolocation representing it in the fabric, from the
    additions report: itself when added, `matched_hl_reference` when a duplicate. Targets not in the
    final `hydrolocations` are left out. Empty without a report (hydrolocation_addition disabled)."""
    if REPORT_LAYER not in layer_names(reference_gpkg):
        return {}
    report = read_table(reference_gpkg, REPORT_LAYER)
    target = report[KEY].where(report["status"] == "added")
    target = target.where(report["status"] != "duplicate", report["matched_hl_reference"])
    return {ref: tgt for ref, tgt in zip(report[KEY], target) if isinstance(tgt, str) and tgt in final_refs}


def link_table(table: pd.DataFrame, links: dict[str, str], final_refs: set[str]) -> pd.DataFrame:
    """Insert `fabric_hl_reference` after `hl_reference`. Rows missing from the report (e.g. no
    report) link to themselves when their own `hl_reference` is in the fabric."""
    refs = table[KEY].astype(str)
    own = refs.where(refs.isin(final_refs))
    fabric = refs.map(links).fillna(own).astype(object)
    table = table.copy()
    table.insert(table.columns.get_loc(KEY) + 1, LINK, fabric.where(fabric.notna(), None))
    return table


def classes_table(reference_gpkg: Path, final_hl: pd.DataFrame) -> pd.DataFrame:
    """`hl_class` of every final hydrolocation, in the order of the final layer."""
    classes = read_table(reference_gpkg, "hydrolocations")[[KEY, "hl_class"]].drop_duplicates(KEY)
    return final_hl[[KEY]].merge(classes, on=KEY, how="left")


def stage_provenance(reference_gpkg: Path) -> pd.DataFrame:
    rows = [
        (LINK, f"{REPORT_LAYER} in {reference_gpkg.name}",
         "own hl_reference if added; matched_hl_reference if skipped as a duplicate; "
         "empty if the hydrolocation is not in the fabric"),
        (CLASSES_LAYER, f"hydrolocations.hl_class in {reference_gpkg.name}",
         "reconcile drops hl_class from hydrolocations; one row per final hydrolocation"),
    ]
    return wm.provenance_table(rows)


def build(base_gpkg: Path, reference_gpkg: Path, out_gpkg: Path, attributes_gpkgs: list[Path]) -> None:
    """Collect every output table first (so name clashes fail before writing), then write."""
    final_hl = read_table(base_gpkg, "hydrolocations")
    final_refs = set(final_hl[KEY].astype(str))
    links = fabric_links(reference_gpkg, final_refs)

    tables: dict[str, pd.DataFrame] = {}
    provenance = []
    taken = set(layer_names(base_gpkg)) | {CLASSES_LAYER, PROVENANCE_LAYER}
    for gpkg in attributes_gpkgs:
        harmonizer = harmonizer_name(gpkg)
        for layer in attribute_layers(gpkg):
            if layer in taken:
                raise ValueError(f"{gpkg}: table {layer} already exists in the output")
            taken.add(layer)
            tables[layer] = link_table(read_table(gpkg, layer), links, final_refs)
        if HARMONIZER_PROVENANCE in layer_names(gpkg):
            provenance.append(read_table(gpkg, HARMONIZER_PROVENANCE).assign(harmonizer=harmonizer))
        not_copied = sorted(set(layer_names(gpkg)) - set(attribute_layers(gpkg)) - {HARMONIZER_PROVENANCE})
        if not_copied:
            provenance.append(wm.provenance_table([
                (layer, gpkg.name, "not copied: no hl_reference key (not keyed by NextGen ids)")
                for layer in not_copied
            ]).assign(harmonizer=STAGE))
    provenance.append(stage_provenance(reference_gpkg).assign(harmonizer=STAGE))
    tables[CLASSES_LAYER] = classes_table(reference_gpkg, final_hl)
    tables[PROVENANCE_LAYER] = pd.concat(provenance, ignore_index=True)[["harmonizer", "item", "source", "note"]]

    out_gpkg.parent.mkdir(parents=True, exist_ok=True)
    out_gpkg.unlink(missing_ok=True)
    shutil.copyfile(base_gpkg, out_gpkg)
    for layer, table in tables.items():
        wm.write_layer(table, out_gpkg, layer)

    # summary for the pipeline log
    print(f"Wrote {out_gpkg}")
    for layer, table in tables.items():
        if LINK in table:
            unlinked = table.loc[table[LINK].isna(), KEY].tolist()
            print(f"  {layer}: {len(table):,} rows, {len(table) - len(unlinked):,} linked to a hydrolocation"
                  + (f"; not in the fabric: {', '.join(map(str, unlinked))}" if unlinked else ""))
    missing = tables[CLASSES_LAYER]["hl_class"].isna().sum()
    print(f"  {CLASSES_LAYER}: {len(final_hl):,} hydrolocations, {missing:,} without a class")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("base_gpkg", type=Path, help="reconciled NextGen hydrofabric (reconcile output)")
    parser.add_argument("reference_gpkg", type=Path,
                        help="reference with additions (hydrolocations.hl_class, hydrolocation_additions_report)")
    parser.add_argument("out_gpkg", type=Path, help="output: base gpkg plus the attribute tables")
    parser.add_argument("attributes_gpkgs", type=Path, nargs="+", help="<harmonizer>_attributes.gpkg files")
    args = parser.parse_args(argv)

    inputs = {p.resolve() for p in (args.base_gpkg, args.reference_gpkg, *args.attributes_gpkgs)}
    if args.out_gpkg.resolve() in inputs:
        parser.error("The output gpkg must differ from the input files")
    try:
        build(args.base_gpkg, args.reference_gpkg, args.out_gpkg, args.attributes_gpkgs)
    except ValueError as error:
        parser.error(str(error))
    return 0


if __name__ == "__main__":
    sys.exit(main())
