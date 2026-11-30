"""Tests for ngen-workflow/Python/topology_fix.py.

The first group tests `resequence_flowpaths`, which re-derives hydroseq and
dnhydroseq after corrections have changed the routing. The second group runs
the `fix_topology` command on a small GeoPackage.
"""

import importlib.util
import sqlite3
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pytest
from pyogrio import write_dataframe
from shapely.geometry import LineString
from typer.testing import CliRunner

SCRIPT = (
    Path(__file__).resolve().parents[2] / "ngen-workflow" / "Python" / "topology_fix.py"
)
spec = importlib.util.spec_from_file_location("topology_fix", SCRIPT)
topology_fix = importlib.util.module_from_spec(spec)
spec.loader.exec_module(topology_fix)


def flowpaths(rows):
    """Build a flowpaths table from (id, toid, hydroseq, dnhydroseq) tuples."""
    return pd.DataFrame(rows, columns=["id", "toid", "hydroseq", "dnhydroseq"])


def test_reversed_pair_gets_downstream_to_upstream_sequence():
    # Before the correction 1 -> 2 -> 3 -> 0, with hydroseq 30, 20, 10.
    # The correction reverses 1 and 2, so the routing is now 2 -> 1 -> 3 -> 0,
    # but the sequence values still describe the old direction.
    corrected = flowpaths(
        [
            (1, 3, 30, 20),
            (2, 1, 20, 10),
            (3, 0, 10, 0),
        ]
    )

    result = topology_fix.resequence_flowpaths(corrected, corrected_ids=[1, 2])

    # 1 is now nearer the outlet than 2, so 1 takes the smaller value.
    assert result.set_index("id")["hydroseq"].to_dict() == {1: 20, 2: 30, 3: 10}
    assert result.set_index("id")["dnhydroseq"].to_dict() == {1: 10, 2: 20, 3: 0}


def test_flowpath_upstream_of_a_corrected_one_stays_above_it_and_others_are_untouched():
    # Same reversed pair 2 -> 1 -> 3 -> 0. Flowpath 4 is not in the corrections
    # but drains into 2, which now sits farther from the outlet than before, so
    # 4 must end up above 2. Flowpath 5 drains into 3 and is unrelated.
    corrected = flowpaths(
        [
            (1, 3, 30, 20),
            (2, 1, 20, 10),
            (3, 0, 10, 0),
            (4, 2, 25, 20),
            (5, 3, 15, 10),
        ]
    )

    result = topology_fix.resequence_flowpaths(corrected, corrected_ids=[1, 2])

    assert result.set_index("id")["hydroseq"].to_dict() == {
        1: 20,
        2: 25,
        3: 10,
        4: 30,
        5: 15,
    }
    assert result.set_index("id")["dnhydroseq"].to_dict() == {
        1: 10,
        2: 20,
        3: 0,
        4: 25,
        5: 10,
    }


def test_a_correction_that_creates_a_cycle_is_rejected():
    # 1 -> 2 -> 1 never reaches an outlet, so no valid ordering exists.
    cyclic = flowpaths([(1, 2, 20, 10), (2, 1, 10, 20)])

    with pytest.raises(ValueError, match="cycle"):
        topology_fix.resequence_flowpaths(cyclic, corrected_ids=[1])


def test_a_correction_that_needs_values_above_its_new_downstream_is_rejected():
    # Flowpath 1 was re-pointed to 2, which is not affected and has hydroseq
    # 100. The only value 1 can take is its own 50, so 1 cannot sit above 2.
    stuck = flowpaths([(1, 2, 50, 10), (2, 0, 100, 0)])

    with pytest.raises(ValueError, match="larger"):
        topology_fix.resequence_flowpaths(stuck, corrected_ids=[1])


# The `fix_topology` command on a small Reference GeoPackage.


def make_reference_gpkg(path):
    """Write a three-flowpath Reference GeoPackage, 1 -> 2 -> 3 -> 0.

    Its network layer is written through OGR so it has the fid primary key and
    the feature-count triggers that the official products have.
    """
    rows = pd.DataFrame(
        {
            "id": [1, 2, 3],
            "toid": [2, 3, 0],
            "hydroseq": [30, 20, 10],
            "dnhydroseq": [20, 10, 0],
        }
    )
    lines = [
        LineString([(0, 0), (1, 0)]),
        LineString([(1, 0), (2, 0)]),
        LineString([(2, 0), (3, 0)]),
    ]
    gpd.GeoDataFrame(rows, geometry=lines, crs="EPSG:5070").to_file(
        path, layer="flowpaths", driver="GPKG"
    )
    write_dataframe(rows, path, layer="network", driver="GPKG", append=True)


def run_fix_topology(tmp_path):
    """Reverse flowpaths 1 and 2 (now 2 -> 1 -> 3) and return the output path."""
    source = tmp_path / "reference.gpkg"
    corrections = tmp_path / "topology.csv"
    output = tmp_path / "reference_fixed.gpkg"
    make_reference_gpkg(source)
    corrections.write_text(
        "flowpath_id,reverse_flow_direction,flowpath_toid\n"
        "1,true,3\n"
        "2,true,1\n"
    )
    result = CliRunner().invoke(
        topology_fix.app, [str(source), str(corrections), str(output)]
    )
    assert result.exit_code == 0, result.output
    return output


def read_sequences(gpkg, layer):
    with sqlite3.connect(gpkg) as conn:
        rows = conn.execute(
            f"select id, toid, hydroseq, dnhydroseq from {layer} order by id"
        ).fetchall()
    return {fid: (toid, hs, dn) for fid, toid, hs, dn in rows}


def test_corrected_flowpaths_and_network_have_consistent_sequences(tmp_path):
    output = run_fix_topology(tmp_path)

    # Routing is 2 -> 1 -> 3 -> 0; 1 is now nearer the outlet than 2.
    expected = {1: (3, 20, 10), 2: (1, 30, 20), 3: (0, 10, 0)}
    assert read_sequences(output, "flowpaths") == expected
    assert read_sequences(output, "network") == expected


def test_network_keeps_its_fid_primary_key_and_triggers(tmp_path):
    output = run_fix_topology(tmp_path)

    with sqlite3.connect(output) as conn:
        columns = conn.execute("select name, pk from pragma_table_info('network')").fetchall()
        triggers = conn.execute(
            "select name from sqlite_master where type = 'trigger' and tbl_name = 'network'"
        ).fetchall()
        fids = conn.execute("select fid, id from network order by fid").fetchall()

    assert ("fid", 1) in columns
    assert len(triggers) == 2
    # Row order and fid values are unchanged from the input.
    assert fids == [(1, 1), (2, 2), (3, 3)]
