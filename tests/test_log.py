"""Single-hole SVG output and input safety."""

import asyncio
import json
from pathlib import Path
from xml.etree import ElementTree as ET

import openpyxl
import pytest
from fastmcp import Client

from cn_geo_bridge import EngineeringLog, borehole_log, cli
from cn_geo_bridge.mcp_server import create_mcp_server

DATA = Path(__file__).parents[1] / "sample_data" / "log.csv"
NS = "{http://www.w3.org/2000/svg}"


def test_geometry_cli_and_exclusive_target(tmp_path, capsys):
    target = tmp_path / "out.svg"
    before = DATA.read_bytes()
    assert cli.main(["borehole-log", str(DATA), str(target), "--bh-id", "ZK-01"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["layer_count"] == 8 and report["logged_bottom_m"] == 24
    root = ET.parse(target)
    beds = [r for r in root.iter(NS + "rect") if r.get("fill", "").startswith("url(")]
    assert len(beds) == 8
    assert float(beds[2].get("height")) == pytest.approx(620 * 0.25 / 24)
    assert beds[1].get("fill") == beds[3].get("fill")
    labels = [float(t.get("y")) for t in root.iter(NS + "text") if t.get("x") == "576"]
    assert min(b - a for a, b in zip(labels, labels[1:], strict=False)) >= 33.99
    original = target.read_bytes()
    with pytest.raises(FileExistsError):
        borehole_log(DATA, target, "ZK-01")
    with pytest.raises(ValueError):
        borehole_log(DATA, DATA, "ZK-01")
    assert DATA.read_bytes() == before and target.read_bytes() == original


def test_gaps_xml_and_selection(tmp_path):
    source = tmp_path / "s.csv"
    source.write_text(
        "bh_id,top_depth,bottom_depth,lithology\n001,3,4,\n1,0,bad,X\n001,1,2,<script>&\n",
        encoding="utf8",
    )
    dest = tmp_path / "gap.svg"
    report = borehole_log(source, dest, "001")
    assert (report.layer_count, report.gap_count) == (2, 2)
    tree = ET.parse(dest)
    assert tree.find(".//" + NS + "script") is None
    assert "<script>&" in list(tree.getroot().itertext())
    assert list(tree.getroot().itertext()).count("缺段 / GAP") == 2


@pytest.mark.parametrize(
    "interval", ["-1,3", "1,1", "1,0", "0,NaN", "0,inf", "0,0.0000001", "0,1__2", "0,1_.2", "0,2"]
)
def test_invalid_or_overlap(tmp_path, interval):
    source = tmp_path / "s.csv"
    source.write_text(f"bh_id,top_depth,bottom_depth,lithology\nA,1,3,X\nA,{interval},Y\n")
    dest = tmp_path / "bad.svg"
    with pytest.raises(ValueError, match="Row"):
        borehole_log(source, dest, "A")
    with pytest.raises(ValueError, match="No matching"):
        borehole_log(source, dest, "a")
    assert not dest.exists()


def test_mcp_excel(tmp_path):
    book = openpyxl.Workbook()
    sheet = book.create_sheet("strata")
    sheet.append(["banner"])
    sheet.append(["孔号", "起", "止", "岩性"])
    sheet.append(["A", 0, 3, "砂"])
    path = tmp_path / "s.xlsx"
    book.save(path)

    async def run():
        async with Client(create_mcp_server("hydrogeo")) as client:
            result = await client.call_tool(
                "borehole_log",
                dict(
                    input_path=str(path),
                    output_path=str(tmp_path / "s.svg"),
                    bh_id="A",
                    sheet_name="strata",
                    header_row=2,
                    bh_id_col="孔号",
                    top_depth_col="起",
                    bottom_depth_col="止",
                    lithology_col="岩性",
                ),
            )
            assert result.structured_content["layer_count"] == 1

    asyncio.run(run())


ENG = DATA.parent / "engineering"


@pytest.mark.parametrize("formula", [True, False])
def test_missing_id_cannot_shorten_log(tmp_path, formula, capsys):
    book = openpyxl.Workbook()
    first = book.active
    first.title = "001"
    other = book.create_sheet("other")
    for ws in (first, other):
        ws.append(["bh_id", "top_depth", "bottom_depth", "lithology"])
        ws.append(["A", 0, 2, "sand"])
    first.append(["=A2" if formula else None, 2, 8, "clay"])
    if not formula:
        first.merge_cells("A2:A3")
    src = tmp_path / "hole.xlsx"
    book.save(src)
    dest = tmp_path / "a.svg"
    args = ["borehole-log", str(src), str(dest), "--bh-id", "A"]
    assert cli.main(args + ["--sheet", "001"]) == 1
    assert "Row 3" in capsys.readouterr().err and not dest.exists()
    result = cli.main(args + ["--sheet-name", "001", "--fill-merged-data"])
    if formula:
        assert result == 1 and not dest.exists()
    else:
        assert result == 0 and json.loads(capsys.readouterr().out)["logged_bottom_m"] == 8


@pytest.mark.parametrize("bad", ["1__2", "1_.2"])
def test_bad_depth(tmp_path, bad):
    src = tmp_path / "bad.csv"
    src.write_text(f"bh_id,top_depth,bottom_depth,lithology\nA,0,{bad},sand\n")
    with pytest.raises(ValueError, match="invalid decimal"):
        borehole_log(src, tmp_path / "a.svg", "A")


def settings(**extra):
    return EngineeringLog.model_validate(
        {**json.loads((ENG / "draft.json").read_text(encoding="utf8")), **extra}
    )


@pytest.mark.parametrize("paper,scale,mm", [("A4", 200, 180), ("A3", 500, 72), ("A3", 200, 180)])
def test_engineering_dimensions(tmp_path, paper, scale, mm):
    dest = tmp_path / "draft.svg"
    r = borehole_log(
        ENG / "strata.csv", dest, "ZK-01", engineering=settings(paper=paper, scale=scale)
    )
    assert not r.warnings
    svg = ET.parse(dest).getroot()
    assert svg.get("width") == ("210mm" if paper == "A4" else "297mm")
    labels = list(svg.itertext())
    assert "16.36" in labels and "3425678.12" in labels and "②-1" in labels
    beds = [b for b in svg.iter(NS + "rect") if b.get("x") == "23"]
    assert len(beds) == 8 and sum(float(b.get("height")) for b in beds) == pytest.approx(mm)
    assert beds[2].get("fill") == "url(#dots)"


def test_draft_bounds_and_collar(tmp_path):
    dest = tmp_path / "a.svg"
    for cfg in [settings(scale=100), settings(collar={"path": "../c.csv"})]:
        with pytest.raises(ValueError):
            borehole_log(ENG / "strata.csv", dest, "ZK-01", engineering=cfg)
        assert not dest.exists()
    src = tmp_path / "s.csv"
    src.write_bytes((ENG / "strata.csv").read_bytes())
    collar = tmp_path / "collar.csv"
    header = "bh_id,X,Y,collar_elev,final_depth,diameter,date\n"
    row = "ZK-01,1,2,40,36,100,2026\n"
    for body in (row + row, row.replace(",36,", ",38,")):
        collar.write_text(header + body)
        with pytest.raises(ValueError):
            borehole_log(src, dest, "ZK-01", engineering=settings())
        assert not dest.exists()
    r = borehole_log(ENG / "strata.csv", dest, "ZK-01", engineering=settings(vertical=False))
    assert r.warnings and "16.36" not in list(ET.parse(dest).getroot().itertext())


def test_engineering_mcp(tmp_path):
    async def run():
        async with Client(create_mcp_server("hydrogeo")) as client:
            result = await client.call_tool(
                "borehole_log",
                dict(
                    input_path=str(ENG / "strata.csv"),
                    output_path=str(tmp_path / "a.svg"),
                    bh_id="ZK-01",
                    engineering=settings().model_dump(),
                ),
            )
            assert result.structured_content["logged_bottom_m"] == 36

    asyncio.run(run())
