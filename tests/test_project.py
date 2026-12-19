"""Cross-table checks use only local, explicitly mapped files."""

import asyncio
import json
from pathlib import Path

import openpyxl
import pytest
from fastmcp import Client

from cn_geo_bridge import Project, cli, project_check
from cn_geo_bridge.mcp_server import create_mcp_server

DATA = Path(__file__).parents[1] / "sample_data" / "project"


def test_project_report(capsys):
    before = {p: p.read_bytes() for p in DATA.iterdir()}
    report = project_check(DATA)
    assert report.rows == dict(collar=2, strata=3, samples=2, water=2)
    assert report.error_count == 4 and report.warning_count == 3
    assert report.issue_counts == dict(
        unknown_bh_id=1,
        samples_beyond_final=1,
        water_beyond_final=1,
        water_above_collar=1,
        collar_without_strata=1,
        strata_gap=1,
        incomplete_final_depth=1,
    )
    assert not report.truncated
    gap = next(i for i in report.issues if i.code == "strata_gap")
    assert (gap.path, gap.row_index, gap.column, gap.record_id) == (
        "strata.csv",
        3,
        "top_depth",
        "001",
    )
    assert cli.main(["project-check", str(DATA), "--detail-limit", "0"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["truncated"] and not result["issues"] and result["error_count"] == 4
    assert before == {p: p.read_bytes() for p in DATA.iterdir()}


def test_mcp_project():
    async def run():
        async with Client(create_mcp_server("hydrogeo")) as client:
            result = await client.call_tool(
                "project_check",
                dict(
                    project_dir=str(DATA),
                    mapping=json.loads((DATA / "project.json").read_text()),
                    detail_limit=2,
                ),
            )
            assert result.structured_content["truncated"]
            assert len(result.structured_content["issues"]) == 2

    asyncio.run(run())


def test_ambiguous_and_missing(tmp_path):
    (tmp_path / "c.csv").write_text("bh_id,final_depth\nA,1\nA,10\nB,nan\n001,4\n")
    (tmp_path / "s.csv").write_text(
        "bh_id,top_depth,bottom_depth\n\nA,2,5\nB,0,2\n1,0,1\n,0,1\n001,-1,0\n001,3,3\n"
    )
    mapping = Project.model_validate(dict(collar=dict(path="c.csv"), samples=dict(path="s.csv")))
    r = project_check(tmp_path, mapping=mapping)
    assert r.issue_counts == dict(
        duplicate_borehole_id=1,
        invalid_final_depth=1,
        ambiguous_bh_id=1,
        unverified_depth=1,
        unknown_bh_id=1,
        missing_bh_id=1,
        invalid_top=1,
        invalid_bottom=2,
    )
    assert r.issues[2].row_index == 3


def test_workbook_tolerance_and_precision(tmp_path):
    book = openpyxl.Workbook()
    book.active.append(["ID", "D"])
    book.active.append(["A", 1000])
    levels = book.create_sheet("levels")
    levels.append(["title"])
    levels.append(["ID", "water_depth_m"])
    for depth in (1000.0001, 1000.0002, "inf"):
        levels.append(["A", depth])
    book.save(tmp_path / "data.xlsx")
    mapping = Project.model_validate(
        dict(
            collar=dict(path="data.xlsx", id_col="ID", final_col="D"),
            water=dict(path="data.xlsx", sheet="levels", id_col="ID", header_row=2),
        )
    )
    r = project_check(tmp_path, mapping=mapping)
    assert r.issue_counts == dict(water_beyond_final=1, invalid_water_depth=1)
    assert "1000.0002" in r.issues[0].message
    assert (r.issues[0].sheet, r.issues[0].row_index) == ("levels", 4)


@pytest.mark.parametrize(
    "bad",
    [
        dict(path="../outside.csv"),
        dict(path="//server/share/a.csv"),
        dict(path="water.csv", sheet="wrong"),
        dict(path="water.csv", depth_col="bh_id"),
    ],
)
def test_reject_mapping(bad):
    mapping = Project.model_validate(dict(collar=dict(path="collar.csv"), water=bad))
    with pytest.raises(ValueError):
        project_check(DATA, mapping=mapping)


def test_strata_overlap_and_overrun(tmp_path):
    (tmp_path / "c.csv").write_text("bh_id,final_depth\nA,10\n")
    (tmp_path / "s.csv").write_text("bh_id,top_depth,bottom_depth\nA,5,11\nA,0,6\n")
    mapping = Project.model_validate(dict(collar=dict(path="c.csv"), strata=dict(path="s.csv")))
    assert project_check(tmp_path, mapping=mapping).issue_counts == dict(
        strata_overlap=1, unsorted_strata=1, strata_beyond_final=1
    )
