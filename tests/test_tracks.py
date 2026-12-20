"""Depth-aligned optional engineering observations."""

import asyncio
import json
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree as ET

import openpyxl
import pytest
from fastmcp import Client

from cn_geo_bridge import EngineeringLog, borehole_log, cli
from cn_geo_bridge.mcp_server import create_mcp_server

ENG = Path(__file__).parents[1] / "sample_data" / "engineering"
CFG = ENG / "linked.json"
COUNTS = {"water": 2, "samples": 5, "spt": 4, "dpt": 5, "rqd": 6}
NS = "{http://www.w3.org/2000/svg}"


def test_linked_cli(tmp_path, capsys):
    before = {p: p.read_bytes() for p in ENG.iterdir()}
    target = tmp_path / "a.svg"
    assert (
        cli.main(
            [
                "borehole-log",
                str(ENG / "strata.csv"),
                str(target),
                "--bh-id",
                "ZK-01",
                "--engineering",
                str(CFG),
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["track_counts"] == COUNTS
    root = ET.parse(target).getroot()
    assert (root.get("width"), root.get("height")) == ("420mm", "297mm")
    assert {"初见", "稳定", "2026-06-13", "T-02", "86%", "N63.5 14 击", "23 击"} <= set(
        root.itertext()
    )
    points = [float(c.get("cy")) for c in root.iter(NS + "circle")]
    assert points == pytest.approx([62 + 5 * d for d in (3, 7, 10, 13, 16.1, 16.2, 16.3, 18.5, 20)])
    labels = [float(t.get("y")) for t in root.iter(NS + "text") if t.text.startswith("N63.5")]
    assert all(b - a >= 9.99 for a, b in zip(labels, labels[1:], strict=False))
    assert before == {p: p.read_bytes() for p in ENG.iterdir()}


def test_mcp_tracks(tmp_path):
    async def run():
        async with Client(create_mcp_server("hydrogeo")) as client:
            result = await client.call_tool(
                "borehole_log",
                dict(
                    input_path=str(ENG / "strata.csv"),
                    output_path=str(tmp_path / "a.svg"),
                    bh_id="ZK-01",
                    engineering=json.loads(CFG.read_text(encoding="utf8")),
                ),
            )
            assert result.structured_content["track_counts"] == COUNTS

    asyncio.run(run())


@pytest.mark.parametrize(
    "role,body,match",
    [
        ("water", "A,11,初见", "exceeds"),
        ("spt", "A,3,2.5", "integer"),
        ("dpt", "A,1__2,7", "decimal"),
        ("rqd", "A,1,3,101", "percentage"),
        ("rqd", "A,1,3,-1", "percentage"),
        ("samples", "A,3,3,X", "top < bottom"),
        ("samples", "A,1,3,X\nA,2,4,Y", "overlap"),
        ("spt", ",3,1", "missing borehole"),
        ("spt", "A,3,7\n" * 24, "too many observations"),
    ],
)
def test_refuse_bad_track(tmp_path, role, body, match):
    source = tmp_path / "s.csv"
    source.write_text("bh_id,top_depth,bottom_depth,lithology\nA,0,10,X\n")
    header = {
        "samples": "top_depth,bottom_depth,sample_id",
        "rqd": "top_depth,bottom_depth,rqd_pct",
        "water": "water_depth_m,kind",
    }.get(role, "depth_m,blows")
    (tmp_path / "t.csv").write_text("bh_id," + header + "\n" + body, encoding="utf-8-sig")
    spec = {"path": "t.csv"}
    if role == "dpt":
        spec["method"] = "N10"
    cfg = EngineeringLog.model_validate({"project": "demo", "vertical": True, role: spec})
    with pytest.raises(ValueError, match=match):
        borehole_log(source, tmp_path / "bad.svg", "A", engineering=cfg)
    assert not (tmp_path / "bad.svg").exists()


def test_workbook_join(tmp_path):
    source = tmp_path / "s.csv"
    source.write_text("bh_id,top_depth,bottom_depth,lithology\n001,0,10,X\n")
    book = openpyxl.Workbook()
    sheet = book.create_sheet("001")
    sheet.append(["title"])
    sheet.append(["hole", "at", "N"])
    sheet.append(["1", 99, 4])
    sheet.append(["001", 0, "8.0"])
    book.save(tmp_path / "p.xlsx")
    spec = dict(
        path="p.xlsx", sheet="001", header_row=2, id_col="hole", depth_col="at", blows_col="N"
    )
    cfg = EngineeringLog.model_validate(dict(project="Demo", spt=spec))
    target = tmp_path / "joined.svg"
    assert borehole_log(source, target, "001", engineering=cfg).track_counts == {"spt": 1}
    assert "8 击" in set(ET.parse(target).getroot().itertext())
    sheet.delete_rows(4)
    book.save(tmp_path / "p.xlsx")
    report = borehole_log(source, tmp_path / "empty.svg", "001", engineering=cfg)
    assert report.track_counts == {"spt": 0} and any(
        "no observations" in w for w in report.warnings
    )


@pytest.mark.parametrize(
    "change,match",
    [
        ({"vertical": False}, "vertical"),
        ({"paper": "A4", "landscape": False}, "width"),
        ({"spt": {"path": "../p.csv"}}, "relative"),
    ],
)
def test_limits(tmp_path, change, match):
    cfg = EngineeringLog.model_validate({**json.loads(CFG.read_text(encoding="utf8")), **change})
    with pytest.raises(ValueError, match=match):
        borehole_log(ENG / "strata.csv", tmp_path / "bad.svg", "ZK-01", engineering=cfg)


def test_preserve_high_precision_samples(tmp_path):
    source = tmp_path / "s.csv"
    source.write_text("bh_id,top_depth,bottom_depth,lithology\n001,0,20,X\n")
    (tmp_path / "t.csv").write_text(
        "bh_id,top_depth,bottom_depth,sample_id\n001,17.70000076,18.70000076,R1\n"
    )
    cfg = EngineeringLog.model_validate(
        dict(project="Demo", paper="A3", landscape=True, samples=dict(path="t.csv"))
    )
    target = tmp_path / "p.svg"
    borehole_log(source, target, "001", engineering=cfg)
    assert {"17.70000076", "至 18.70000076"} <= set(ET.parse(target).getroot().itertext())


def test_excel_rqd_units(tmp_path):
    source = tmp_path / "s.csv"
    source.write_text("bh_id,top_depth,bottom_depth,lithology\nA,0,10,X\n")
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["bh_id", "top_depth", "bottom_depth", "rqd_pct"])
    sheet.append(["A", 0, 1, 0.75])
    sheet["D2"].number_format = "0%"
    book.save(tmp_path / "t.xlsx")
    spec = {"path": "t.xlsx"}

    def draw(name):
        cfg = EngineeringLog.model_validate(dict(project="demo", rqd=spec))
        target = tmp_path / name
        borehole_log(source, target, "A", engineering=cfg)
        return set(ET.parse(target).getroot().itertext())

    with pytest.raises(ValueError, match="RQD unit"):
        draw("missing.svg")
    spec["unit"] = "fraction"
    assert "75%" in draw("f.svg")
    sheet["D2"].number_format = "General"
    sheet["D2"] = 75
    book.save(tmp_path / "t.xlsx")
    with pytest.raises(ValueError, match="fraction"):
        draw("bad.svg")
    spec["unit"] = "percent"
    assert "75%" in draw("p.svg")


def test_a4_excel_water_dates(tmp_path):
    source = tmp_path / "s.csv"
    source.write_text("bh_id,top_depth,bottom_depth,lithology\nA,0,10,X\n")
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["bh_id", "water_depth_m", "kind", "date"])
    sheet.append(["A", 1, "初见", datetime(2026, 1, 1)])
    sheet.append(["A", 2, "稳定", datetime(2026, 1, 2, 12, 35, 1)])
    book.save(tmp_path / "t.xlsx")
    cfg = EngineeringLog.model_validate(
        dict(project="demo", vertical=True, water=dict(path="t.xlsx", date_col="date"))
    )
    target = tmp_path / "a.svg"
    borehole_log(source, target, "A", engineering=cfg)
    labels = set(ET.parse(target).getroot().itertext())
    assert {"2026-01-01", "2026-01-02", "12:35:01"} <= labels
    assert "00:00:00" not in labels
