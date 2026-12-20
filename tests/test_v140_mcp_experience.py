"""v1.4.0 MCP usability, safety, discovery, location and pagination tests."""

import asyncio
import json
from pathlib import Path

import httpx
import openpyxl
import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from cn_geo_bridge import (
    borehole_strata_check,
    cass_dat_bridge,
    clean_dirty_coords_with_fallback,
    cli,
    coord_compare,
    detect_geology_table,
    discover_geology_project,
    fix_cn_encoding,
    geotech_lab_check,
    inspect_table,
    mcp_server,
    project_check,
    pumping_test_check,
    suggest_column_mapping,
    survey_point_qc,
)

DATA = Path(__file__).resolve().parents[1] / "sample_data"


@pytest.mark.parametrize("bad_flag", ["yes", "false", "true", 1, 0, None])
def test_strict_bool_blocks_overwrite_coercion(tmp_path: Path, bad_flag: object) -> None:
    src = DATA / "gbk_survey_points.csv"
    dst = tmp_path / "existing.csv"
    dst.write_text("KEEP_ME", encoding="utf-8")
    before = dst.read_bytes()

    async def run() -> None:
        async with Client(mcp_server.create_mcp_server("core")) as client:
            with pytest.raises(ToolError):
                await client.call_tool(
                    "fix_cn_encoding",
                    {"input_path": str(src), "output_path": str(dst), "overwrite": bad_flag},
                )

    asyncio.run(run())
    assert dst.read_bytes() == before

    with pytest.raises(ValueError, match="strict boolean"):
        fix_cn_encoding(src, dst, overwrite=bad_flag)  # type: ignore[arg-type]
    assert dst.read_bytes() == before


@pytest.mark.parametrize("bad_flag", ["yes", 1, "true", None])
def test_strict_bool_blocks_llm_fallback_coercion(bad_flag: object) -> None:
    called = False

    def fail_transport(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(500, request=request)

    with httpx.Client(transport=httpx.MockTransport(fail_transport)) as http:
        with pytest.raises(ValueError, match="strict boolean"):
            clean_dirty_coords_with_fallback(
                "东经一百零四度",
                use_llm_fallback=bad_flag,  # type: ignore[arg-type]
                client=http,
            )
    assert not called

    async def run() -> None:
        async with Client(mcp_server.create_mcp_server("core")) as client:
            with pytest.raises(ToolError):
                await client.call_tool(
                    "clean_dirty_coords",
                    {"raw": "东经一百零四度", "use_llm_fallback": bad_flag},
                )

    asyncio.run(run())


def test_three_column_interval_tables_require_role_confirmation(tmp_path: Path) -> None:
    for filename in ("samples.csv", "strata.csv"):
        src = DATA / "project" / filename
        det = detect_geology_table(src)
        rep = suggest_column_mapping(src)
        assert det.table_type == rep.table_type == "unknown"
        assert det.recommended_tool is None and rep.recommended_tool is None
        assert det.candidate_roles == rep.candidate_roles == ["strata", "samples"]
        assert rep.confirmations and rep.warnings
        assert rep.suggested_params == {}

    renamed = tmp_path / "mystery.csv"
    renamed.write_text("bh_id,top_depth,bottom_depth\n001,0,4\n", encoding="utf-8")
    renamed_rep = suggest_column_mapping(renamed)
    assert renamed_rep.table_type == "unknown"
    assert renamed_rep.candidate_roles == ["strata", "samples"]
    assert renamed_rep.recommended_tool is None

    eng_samples = suggest_column_mapping(DATA / "engineering" / "samples.csv")
    assert eng_samples.table_type == "unknown"
    assert eng_samples.candidate_roles == ["samples"]
    assert eng_samples.recommended_tool is None


def test_profile_awareness_and_reusable_suggested_params() -> None:
    path = str(DATA / "lizheng_geotech_sample.xlsx")

    async def run() -> None:
        async with Client(mcp_server.create_mcp_server("core")) as core_client:
            core_res = await core_client.call_tool("suggest_column_mapping", {"input_path": path})
            data = core_res.structured_content
            assert data["recommended_tool"] == "geotech_lab_check"
            assert data["available_in_profile"] is False
            assert data["required_profiles"] == ["hydrogeo", "all"]
            assert data["missing_required_inputs"] == ["ratio_unit"]

        async with Client(mcp_server.create_mcp_server("hydrogeo")) as hydro_client:
            res = await hydro_client.call_tool("suggest_column_mapping", {"input_path": path})
            data = res.structured_content
            assert data["available_in_profile"] is True
            draft = dict(data["suggested_params"])
            assert draft["header_row"] == 3 and draft["header_rows"] == 2
            assert "moisture_col" in draft
            qc_res = await hydro_client.call_tool(
                "geotech_lab_check", {**draft, "ratio_unit": "percent"}
            )
            assert qc_res.structured_content["total_records"] > 0

    asyncio.run(run())


def test_detail_limit_zero_preserves_blocked_findings() -> None:
    rep = suggest_column_mapping(DATA / "recognition_missing.csv", detail_limit=0)
    assert rep.checked_rows == 3
    assert "time_col" in rep.blocked
    assert rep.mapping == {}
    assert rep.suggested_params == {}
    assert rep.omitted_fields >= 2


def test_inspect_table_confidential_mode_and_column_cap(tmp_path: Path) -> None:
    secret = "TOP_SECRET_ENGINEERING_TOKEN_9981"
    cols = [f"col_{i}" for i in range(600)]
    csv_path = tmp_path / "wide_secret.csv"
    row = [secret if i == 0 else f"val_{i}" for i in range(600)]
    csv_path.write_text(",".join(cols) + "\n" + ",".join(row) + "\n", encoding="utf-8")

    rep = inspect_table(csv_path, preview_rows=5, include_samples=False, max_columns=50)
    dumped = rep.model_dump_json()
    assert secret not in dumped
    assert "val_1" not in dumped
    assert rep.samples_included is False
    assert rep.preview_rows == []
    assert all(c.sample_values == [] for c in rep.columns)
    assert rep.total_columns == 600
    assert len(rep.columns) == 50
    assert rep.omitted_columns == 550
    assert rep.row_count == 1 and rep.omitted_rows == 1


def test_discover_project_manifest_bare_and_engineering(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # 1. Existing manifest in sample_data/project
    manifest_rep = discover_geology_project(DATA / "project")
    assert manifest_rep.has_manifest and manifest_rep.manifest_valid
    assert manifest_rep.ready_for_project_check and manifest_rep.draft_mapping is not None
    direct = project_check(DATA / "project")
    via_draft = project_check(DATA / "project", mapping=manifest_rep.draft_mapping)
    assert via_draft.issue_counts == direct.issue_counts

    # 2. Bare folder copy without project.json (three-column strata & samples must stay ambiguous)
    bare = tmp_path / "bare"
    bare.mkdir()
    for name in ("collar.csv", "strata.csv", "samples.csv", "water.csv"):
        (bare / name).write_bytes((DATA / "project" / name).read_bytes())
    (bare / "nested").mkdir()
    (bare / "nested" / "ignored.csv").write_text("bh_id,final_depth\nZ,1\n", encoding="utf-8")
    bare_rep = discover_geology_project(bare)
    assert not bare_rep.has_manifest
    assert not bare_rep.ready_for_project_check
    assert bare_rep.draft_mapping is None
    assert "interval_ambiguous" in bare_rep.ambiguous_roles
    assert set(bare_rep.ambiguous_roles["interval_ambiguous"]) == {"samples.csv", "strata.csv"}
    assert any("nested/" in entry for entry in bare_rep.skipped_entries)

    # 3. Engineering folder without project.json: unambiguous four roles + unsupported tracks
    eng_rep = discover_geology_project(DATA / "engineering")
    assert not eng_rep.has_manifest
    assert eng_rep.ready_for_project_check
    assert eng_rep.draft_mapping is not None
    roles = {t.path: t.role for t in eng_rep.tables}
    assert roles["collar.csv"] == "collar"
    assert roles["strata.csv"] == "strata"
    assert roles["samples.csv"] == "samples"
    assert roles["water.csv"] == "water"
    assert roles["rqd.csv"] == "rqd"
    assert roles["spt.csv"] == "penetration_test"
    assert roles["dpt.csv"] == "penetration_test"
    assert set(eng_rep.unmapped_tables) == {"dpt.csv", "rqd.csv", "spt.csv"}
    eng_qc = project_check(DATA / "engineering", mapping=eng_rep.draft_mapping)
    assert eng_qc.rows == {"collar": 1, "strata": 8, "samples": 5, "water": 2}

    # 4. Confidential check: data cells never appear in discovery output
    secret_dir = tmp_path / "secret"
    secret_dir.mkdir()
    (secret_dir / "c.csv").write_text("bh_id,final_depth\nSECRET_HOLE_999,20\n", encoding="utf-8")
    (secret_dir / "w.csv").write_text("bh_id,水位\nSECRET_HOLE_999,5\n", encoding="utf-8")
    sec_rep = discover_geology_project(secret_dir)
    assert "SECRET_HOLE_999" not in sec_rep.model_dump_json()
    assert not sec_rep.ready_for_project_check  # Water column '水位' requires depth confirmation
    assert any("depth below collar" in c for c in sec_rep.confirmations)

    # 5. CLI and MCP parity
    assert cli.main(["discover-project", str(DATA / "engineering")]) == 0
    cli_out = json.loads(capsys.readouterr().out)

    async def run() -> None:
        async with Client(mcp_server.create_mcp_server("hydrogeo")) as client:
            res = await client.call_tool(
                "discover_geology_project", {"project_dir": str(DATA / "engineering")}
            )
            assert res.structured_content == cli_out

    asyncio.run(run())


def test_unified_location_and_category_across_tools(tmp_path: Path) -> None:
    proj = project_check(DATA / "project")
    strata = borehole_strata_check(DATA / "project" / "strata.csv", DATA / "project" / "collar.csv")

    proj_gap = next(i for i in proj.issues if i.code == "strata_gap")
    strata_gap = next(i for i in strata.issues if i.code == "strata_gap")
    assert proj_gap.row_index == 3
    assert strata_gap.row_index == 2
    assert proj_gap.location == strata_gap.location
    assert proj_gap.location is not None
    assert (
        proj_gap.location.source_file,
        proj_gap.location.sheet,
        proj_gap.location.source_row,
        proj_gap.location.data_row,
        proj_gap.location.column,
        proj_gap.location.record_id,
    ) == ("strata.csv", 0, 3, 2, "top_depth", "001")
    assert proj_gap.category == strata_gap.category == "strata_gap"

    # Cross-tool canonical category for unmatched borehole IDs
    (tmp_path / "c.csv").write_text("bh_id,final_depth\n001,10\n", encoding="utf-8")
    (tmp_path / "s.csv").write_text(
        'bh_id,top_depth,bottom_depth,lithology\n\n999,0,2,"line1\nline2"\n',
        encoding="utf-8",
    )
    b_res = borehole_strata_check(tmp_path / "s.csv", tmp_path / "c.csv", lithology_col="lithology")
    p_res = project_check(
        tmp_path,
        mapping=mcp_server.project.Project.model_validate(
            {"collar": {"path": "c.csv"}, "strata": {"path": "s.csv"}}
        ),
    )
    b_unmatched = next(i for i in b_res.issues if i.code == "orphan_borehole_id")
    p_unmatched = next(i for i in p_res.issues if i.code == "unknown_bh_id")
    assert b_unmatched.category == p_unmatched.category == "unmatched_borehole_id"
    # Blank row before data record makes source_row=3 while data_row=1 in both tools.
    assert b_unmatched.location is not None and p_unmatched.location is not None
    assert (b_unmatched.location.source_row, b_unmatched.location.data_row) == (3, 1)
    assert (p_unmatched.location.source_row, p_unmatched.location.data_row) == (3, 1)

    # Multi-sheet workbook with title banner and merged 2-row header
    book = openpyxl.Workbook()
    book.active.title = "collar"
    book.active.append(["bh_id", "final_depth"])
    book.active.append(["ZK1", 10])
    ws = book.create_sheet("strata_sheet")
    ws.append(["Title Banner"])
    ws.append(["bh_id", "top_depth", "bottom_depth"])
    ws.append(["", "(m)", "(m)"])
    ws.append(["ZK1", 0, 2])
    ws.append(["ZK1", 4, 10])  # Row 5 in Excel -> gap
    wb_path = tmp_path / "multi.xlsx"
    book.save(wb_path)
    book.close()
    wb_res = borehole_strata_check(
        wb_path,
        wb_path,
        strata_sheet_name="strata_sheet",
        collar_sheet_name="collar",
        strata_header_row=2,
        strata_header_rows=2,
        top_depth_col="top_depth (m)",
        bottom_depth_col="bottom_depth (m)",
    )
    wb_gap = next(i for i in wb_res.issues if i.code == "strata_gap")
    assert wb_gap.location is not None
    assert (wb_gap.location.sheet, wb_gap.location.source_row, wb_gap.location.data_row) == (
        "strata_sheet",
        5,
        2,
    )


def test_stateless_pagination_and_stale_cursor_detection(tmp_path: Path) -> None:
    (tmp_path / "collar.csv").write_text("bh_id,final_depth\nZK1,10\n", encoding="utf-8")
    rows = ["bh_id,top_depth,bottom_depth"] + [f"ORPHAN_{i:04d},0,1" for i in range(600)]
    samples_path = tmp_path / "samples.csv"
    samples_path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    mapping = {"collar": {"path": "collar.csv"}, "samples": {"path": "samples.csv"}}

    async def run() -> None:
        async with Client(mcp_server.create_mcp_server("hydrogeo")) as client:
            p1 = (
                await client.call_tool(
                    "project_check",
                    {"project_dir": str(tmp_path), "mapping": mapping, "detail_limit": 500},
                )
            ).structured_content
            assert p1["total_issues"] == 600
            assert len(p1["issues"]) == 500
            assert p1["next_offset"] == 500
            assert p1["next_cursor"]

            p2 = (
                await client.call_tool(
                    "project_check",
                    {
                        "project_dir": str(tmp_path),
                        "mapping": mapping,
                        "detail_limit": 500,
                        "cursor": p1["next_cursor"],
                    },
                )
            ).structured_content
            assert len(p2["issues"]) == 100
            assert p2["next_offset"] is None and p2["next_cursor"] is None
            ids = [i["record_id"] for i in p1["issues"] + p2["issues"]]
            assert len(ids) == 600 and len(set(ids)) == 600

            # Filter by exact record_id
            filtered = (
                await client.call_tool(
                    "project_check",
                    {
                        "project_dir": str(tmp_path),
                        "mapping": mapping,
                        "record_id": "ORPHAN_0555",
                    },
                )
            ).structured_content
            assert filtered["total_issues"] == 1
            assert filtered["issues"][0]["record_id"] == "ORPHAN_0555"

            # Mutate input file -> stale cursor must be rejected
            samples_path.write_text("\n".join(rows[:10]) + "\n", encoding="utf-8")
            with pytest.raises(ToolError, match="changed"):
                await client.call_tool(
                    "project_check",
                    {
                        "project_dir": str(tmp_path),
                        "mapping": mapping,
                        "cursor": p1["next_cursor"],
                    },
                )

    asyncio.run(run())


def test_mcp_server_version_and_instructions_over_stdio() -> None:
    import sys

    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def run() -> None:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "cn_geo_bridge.mcp_server", "--profile", "hydrogeo"],
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                init = await session.initialize()
                assert init.server_info.name == "cn-geo-bridge"
                assert init.server_info.version == "1.4.0"
                assert init.instructions
                assert "hydrogeo" in init.instructions
                assert "overwrite=true" in init.instructions
                tools = await session.list_tools()
                names = {t.name for t in tools.tools}
                assert "discover_geology_project" in names
                assert len(names) == 14

    asyncio.run(run())


def test_survey_qc_pagination_and_filtering(tmp_path: Path) -> None:
    path = tmp_path / "points.csv"
    lines = ["id,lon,lat"] + [f"P{i:03d},0,0" for i in range(60)]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    async def run() -> None:
        async with Client(mcp_server.create_mcp_server("gis")) as client:
            first = (
                await client.call_tool(
                    "survey_point_qc",
                    {"input_path": str(path), "detail_limit": 25, "issue_code": "zero_coord"},
                )
            ).structured_content
            assert first["total_issues"] == 60
            assert len(first["issues"]) == 25
            assert first["next_offset"] == 25 and first["next_cursor"]

            second = (
                await client.call_tool(
                    "survey_point_qc",
                    {
                        "input_path": str(path),
                        "detail_limit": 50,
                        "issue_code": "zero_coord",
                        "cursor": first["next_cursor"],
                    },
                )
            ).structured_content
            assert len(second["issues"]) == 35
            assert second["next_cursor"] is None
            rows = [i["row_index"] for i in first["issues"] + second["issues"]]
            assert rows == list(range(1, 61))

    asyncio.run(run())


def test_review_regressions_h1_h2_h3_m1_m2_m3_m4_l1(tmp_path: Path) -> None:
    # H1a: unrunnable / path-escaping project.json must be marked manifest_valid=False
    bad_dir = tmp_path / "bad_manifest"
    bad_dir.mkdir()
    (bad_dir / "project.json").write_text(
        json.dumps({"collar": {"path": "../outside.csv"}}), encoding="utf-8"
    )
    bad_rep = discover_geology_project(bad_dir)
    assert bad_rep.has_manifest and bad_rep.manifest_valid is False
    assert not bad_rep.ready_for_project_check and bad_rep.draft_mapping is None

    # H1b: multi-sheet XLSX manifest with sheet=0 and sheet=1 resolves exact unmapped sheets
    ms_dir = tmp_path / "multisheet"
    ms_dir.mkdir()
    book = openpyxl.Workbook()
    ws0 = book.active
    ws0.title = "Collar"
    ws0.append(["bh_id", "final_depth"])
    ws0.append(["ZK1", 10])
    ws1 = book.create_sheet("Strata")
    ws1.append(["bh_id", "top_depth", "bottom_depth", "lithology"])
    ws1.append(["ZK1", 0, 10, "sand"])
    ws2 = book.create_sheet("UnmappedExtra")
    ws2.append(["bh_id", "top_depth", "bottom_depth"])
    ws2.append(["ZK1", 1, 2])
    book.save(ms_dir / "site.xlsx")
    book.close()
    (ms_dir / "project.json").write_text(
        json.dumps(
            {
                "collar": {"path": "site.xlsx", "sheet": 0},
                "strata": {"path": "site.xlsx", "sheet": 1},
            }
        ),
        encoding="utf-8",
    )
    ms_rep = discover_geology_project(ms_dir)
    assert ms_rep.manifest_valid is True and ms_rep.ready_for_project_check is True
    assert ms_rep.unmapped_tables == ["site.xlsx::UnmappedExtra"]

    # H2: unrecognized table with single-letter data row must NOT leak cell text as header
    leak_dir = tmp_path / "leak"
    leak_dir.mkdir()
    (leak_dir / "unknown.csv").write_text(
        "colA,colB,colC\nE,N,TOP_SECRET_COORDINATE_PAYLOAD_999\n", encoding="utf-8"
    )
    leak_rep = discover_geology_project(leak_dir)
    assert "TOP_SECRET_COORDINATE_PAYLOAD_999" not in leak_rep.model_dump_json()
    assert leak_rep.tables[0].header_row == 1
    assert leak_rep.tables[0].columns == ["colA", "colB", "colC"]

    # H3: invalid pagination cursor must NOT write output_path on disk
    pts = tmp_path / "pts.csv"
    pts.write_text("id,lon,lat\nP1,0,0\n", encoding="utf-8")
    out_file = tmp_path / "should_not_exist.csv"

    async def run_h3_m1() -> None:
        async with Client(mcp_server.create_mcp_server("gis")) as client:
            with pytest.raises(ToolError, match="Invalid pagination cursor"):
                await client.call_tool(
                    "survey_point_qc",
                    {
                        "input_path": str(pts),
                        "output_path": str(out_file),
                        "cursor": "NOT_A_VALID_CURSOR",
                    },
                )
            assert not out_file.exists()

            # M1a: cursor must reject changed issue_code filter
            many = tmp_path / "many_pts.csv"
            many.write_text(
                "id,lon,lat\n" + "".join(f"P{i},0,0\n" for i in range(10)), encoding="utf-8"
            )
            p1 = (
                await client.call_tool(
                    "survey_point_qc",
                    {"input_path": str(many), "detail_limit": 3, "issue_code": "zero_coord"},
                )
            ).structured_content
            with pytest.raises(ToolError, match="filters changed"):
                await client.call_tool(
                    "survey_point_qc",
                    {
                        "input_path": str(many),
                        "detail_limit": 3,
                        "issue_code": "missing_id",
                        "cursor": p1["next_cursor"],
                    },
                )

    asyncio.run(run_h3_m1())

    # M1b + L1: changing mapping invalidates cursor; final page / past-end sets truncated=False
    p_first = project_check(DATA / "project", detail_limit=5)
    assert p_first.truncated is True and p_first.next_cursor is not None
    p_last = project_check(DATA / "project", detail_limit=5, cursor=p_first.next_cursor)
    assert p_last.truncated is False and p_last.next_cursor is None
    p_past = project_check(DATA / "project", detail_limit=5, offset=999)
    assert p_past.truncated is False and p_past.issues == []
    alt_map = mcp_server.project.Project.model_validate(
        {"collar": {"path": "collar.csv"}, "strata": {"path": "strata.csv"}}
    )
    with pytest.raises(ValueError, match="changed"):
        project_check(DATA / "project", mapping=alt_map, cursor=p_first.next_cursor)

    # M2: coord_compare and survey_point_qc DAT populate exact source_row
    b_csv = tmp_path / "base.csv"
    n_csv = tmp_path / "new.csv"
    b_csv.write_text("title\nid,lon,lat\n\nP1,100,200\n", encoding="utf-8")
    n_csv.write_text("title\nid,lon,lat\n\nP1,105,200\n", encoding="utf-8")
    cmp_rep = coord_compare(b_csv, n_csv, baseline_header_row=2, new_header_row=2, xy_tolerance=0.1)
    assert cmp_rep.issues[0].location is not None
    assert (cmp_rep.issues[0].location.source_row, cmp_rep.issues[0].location.data_row) == (4, 1)
    dat_file = tmp_path / "pts.dat"
    dat_file.write_text("\nP1,,0,0,10\n", encoding="utf-8")
    dat_rep = survey_point_qc(dat_file)
    assert dat_rep.issues[0].location is not None
    assert (dat_rep.issues[0].location.source_row, dat_rep.issues[0].location.data_row) == (2, 1)

    # M3: Python API strict-boolean checks for strict, fill_merged_data, highlight, overwrite
    with pytest.raises(ValueError, match="strict boolean"):
        cass_dat_bridge(dat_file, tmp_path / "out.csv", strict=0)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="strict boolean"):
        inspect_table(pts, fill_merged_data="false")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="strict boolean"):
        survey_point_qc(pts, highlight="false")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="strict boolean"):
        survey_point_qc(pts, output_path=None, overwrite="yes")  # type: ignore[arg-type]

    # M4a: bh_id, depth, sample_id is NOT a collar table; M4b: truncated scan is not ready
    m4_dir = tmp_path / "m4"
    m4_dir.mkdir()
    (m4_dir / "a_collar.csv").write_text("bh_id,final_depth\nZK1,10\n", encoding="utf-8")
    (m4_dir / "b_strata.csv").write_text(
        "bh_id,top_depth,bottom_depth,lithology\nZK1,0,10,sand\n", encoding="utf-8"
    )
    (m4_dir / "c_point_sample.csv").write_text(
        "bh_id,depth,sample_id\nZK1,2.5,S-1\n", encoding="utf-8"
    )
    m4_full = discover_geology_project(m4_dir)
    roles = {t.path: t.role for t in m4_full.tables}
    assert roles["c_point_sample.csv"] == "unknown"
    assert m4_full.ready_for_project_check is True
    m4_trunc = discover_geology_project(m4_dir, max_files=2)
    assert m4_trunc.truncated_files == 1
    assert m4_trunc.ready_for_project_check is False and m4_trunc.draft_mapping is None


def test_gpt_review_regressions_b1_h1_h2_h3_h4_m1_m2(tmp_path: Path) -> None:
    from zipfile import ZipFile

    # B1-1: unclosed quote CSV must raise and NEVER leak data rows when include_samples=False
    bad_csv = tmp_path / "unclosed.csv"
    bad_csv.write_text('id,lon,"lat\nSECRET-FIRST,1,2\nSECRET-NEXT,3,4\n', encoding="utf-8")
    with pytest.raises(ValueError, match="unclosed quoted field") as exc_info:
        inspect_table(bad_csv, include_samples=False)
    assert "SECRET-FIRST" not in str(exc_info.value)
    assert "SECRET-NEXT" not in str(exc_info.value)

    # B1-2: data row after normal headers & headerless numeric CSV must not leak in discovery
    b1_dir = tmp_path / "b1"
    b1_dir.mkdir()
    (b1_dir / "promoted.csv").write_text(
        "colA,colB,colC,colD\nid,E,N,SECRET-ROW\n", encoding="utf-8"
    )
    (b1_dir / "headerless.csv").write_text("BH_SECRET,5,10\n", encoding="utf-8")
    (b1_dir / "project.json").write_text('{"customer":"SECRET-CLIENT"}', encoding="utf-8")

    # B1-3: corrupt numeric cell in XLSX must not echo SECRET-NUMBER in warnings or MCP error
    book = openpyxl.Workbook()
    book.active.append(["bh_id", "final_depth"])
    book.active.append(["ZK1", 10])
    good_xlsx = tmp_path / "good.xlsx"
    book.save(good_xlsx)
    book.close()
    corrupt_xlsx = b1_dir / "corrupt.xlsx"
    with ZipFile(good_xlsx) as zin, ZipFile(corrupt_xlsx, "w") as zout:
        for item in zin.infolist():
            raw = zin.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                raw = raw.replace(b"<v>10</v>", b"<v>SECRET-NUMBER</v>")
            zout.writestr(item, raw)

    b1_rep = discover_geology_project(b1_dir)
    dumped = b1_rep.model_dump_json()
    for token in ("SECRET-ROW", "BH_SECRET", "SECRET-CLIENT", "SECRET-NUMBER"):
        assert token not in dumped
    with pytest.raises(ValueError, match="redacted") as x_err:
        inspect_table(corrupt_xlsx, include_samples=False)
    assert "SECRET-NUMBER" not in str(x_err.value)

    # B1-4: banner XLSX redacts project title in confidential inspect_table
    banner_rep = inspect_table(DATA / "lizheng_geotech_sample.xlsx", include_samples=False)
    assert all(c.name.startswith("redacted_column_") for c in banner_rep.columns)

    # H1 + M1: cursor rejects changed QC params, swapped files, trailing '!', and coerced offsets
    f_a = tmp_path / "a.csv"
    f_b = tmp_path / "b.csv"
    f_a.write_text("id,lon,lat,Z\nP1,1,1,10\nP2,3,1,10\nP3,5,1,10\n", encoding="utf-8")
    f_b.write_text("id,lon,lat,Z\nP1,2,1,10\nP2,4,1,10\nP3,6,1,10\n", encoding="utf-8")
    out_guard = tmp_path / "guard.csv"
    out_guard.write_text("KEEP", encoding="utf-8")

    async def run_h1_m1() -> None:
        async with Client(mcp_server.create_mcp_server("all")) as client:
            p1 = (
                await client.call_tool(
                    "survey_point_qc",
                    {"input_path": str(f_a), "z_col": "Z", "min_x": 4, "detail_limit": 1},
                )
            ).structured_content
            cur = p1["next_cursor"]
            assert cur
            # Changing min_x invalidates cursor & prevents overwrite
            with pytest.raises(ToolError, match="changed"):
                await client.call_tool(
                    "survey_point_qc",
                    {
                        "input_path": str(f_a),
                        "z_col": "Z",
                        "min_x": 2,
                        "cursor": cur,
                        "output_path": str(out_guard),
                        "overwrite": True,
                    },
                )
            assert out_guard.read_text(encoding="utf-8") == "KEEP"
            # Trailing '!' invalidates cursor & prevents overwrite
            with pytest.raises(ToolError, match="Invalid pagination cursor"):
                await client.call_tool(
                    "survey_point_qc",
                    {
                        "input_path": str(f_a),
                        "z_col": "Z",
                        "min_x": 4,
                        "cursor": cur + "!",
                        "output_path": str(out_guard),
                        "overwrite": True,
                    },
                )
            assert out_guard.read_text(encoding="utf-8") == "KEEP"
            # Coerced offset (True / "1") rejected before writing
            for bad_off in (True, "1"):
                with pytest.raises(ToolError):
                    await client.call_tool(
                        "survey_point_qc",
                        {
                            "input_path": str(f_a),
                            "offset": bad_off,
                            "output_path": str(out_guard),
                            "overwrite": True,
                        },
                    )
                assert out_guard.read_text(encoding="utf-8") == "KEEP"
            # Swapping baseline & new invalidates coord_compare cursor
            c1 = (
                await client.call_tool(
                    "coord_compare",
                    {"baseline_path": str(f_a), "new_path": str(f_b), "detail_limit": 1},
                )
            ).structured_content
            with pytest.raises(ToolError, match="changed"):
                await client.call_tool(
                    "coord_compare",
                    {
                        "baseline_path": str(f_b),
                        "new_path": str(f_a),
                        "detail_limit": 1,
                        "cursor": c1["next_cursor"],
                    },
                )

    asyncio.run(run_h1_m1())

    # H2: explicit non-metre depth units block ready_for_project_check
    h2_dir = tmp_path / "h2_units"
    h2_dir.mkdir()
    (h2_dir / "collar.csv").write_text("bh_id,final_depth_cm\nB1,1000\n", encoding="utf-8")
    (h2_dir / "strata.csv").write_text(
        "bh_id,top_depth,bottom_depth,lithology\nB1,0,12,rock\n", encoding="utf-8"
    )
    h2_rep = discover_geology_project(h2_dir)
    assert not h2_rep.ready_for_project_check
    assert any("cm" in c and "metres" in c for c in h2_rep.confirmations)

    # H3: point-sample with coordinates (bh_id, depth, sample_id, x, y) must NOT be collar
    h3_csv = tmp_path / "pt_sample.csv"
    h3_csv.write_text("bh_id,depth,sample_id,x,y\nB1,6,AA,1,2\n", encoding="utf-8")
    assert detect_geology_table(h3_csv).table_type == "unknown"
    h3_dir = tmp_path / "h3_dir"
    h3_dir.mkdir()
    (h3_dir / "collar.csv").write_text("bh_id,final_depth\nB1,20\n", encoding="utf-8")
    (h3_dir / "strata.csv").write_text(
        "bh_id,top_depth,bottom_depth,lithology\nB1,0,20,rock\n", encoding="utf-8"
    )
    (h3_dir / "pt.csv").write_text("bh_id,depth,sample_id,x,y\nB1,6,AA,1,2\n", encoding="utf-8")
    h3_rep = discover_geology_project(h3_dir)
    assert {t.path: t.role for t in h3_rep.tables}["pt.csv"] == "unknown"
    assert h3_rep.ready_for_project_check is True

    # H4: header-only collar / ragged CSV / broken manifest / truncated manifest
    h4_empty = tmp_path / "h4_empty"
    h4_empty.mkdir()
    (h4_empty / "collar.csv").write_text("bh_id,final_depth\n", encoding="utf-8")
    (h4_empty / "strata.csv").write_text(
        "bh_id,top_depth,bottom_depth,lithology\nB1,0,2,sand\n", encoding="utf-8"
    )
    (h4_empty / "project.json").write_text(
        json.dumps({"collar": {"path": "collar.csv"}, "strata": {"path": "strata.csv"}}),
        encoding="utf-8",
    )
    assert discover_geology_project(h4_empty).manifest_valid is False

    h4_extra = tmp_path / "h4_extra"
    h4_extra.mkdir()
    (h4_extra / "collar.csv").write_text("bh_id,final_depth\nB1,10\n", encoding="utf-8")
    (h4_extra / "strata.csv").write_text(
        "bh_id,top_depth,bottom_depth\nB1,0,2,EXTRA\n", encoding="utf-8"
    )
    (h4_extra / "project.json").write_text(
        json.dumps({"collar": {"path": "collar.csv"}, "strata": {"path": "strata.csv"}}),
        encoding="utf-8",
    )
    assert discover_geology_project(h4_extra).manifest_valid is False

    h4_broken = tmp_path / "h4_broken"
    h4_broken.mkdir()
    (h4_broken / "collar.csv").write_text("bh_id,final_depth\nB1,10\n", encoding="utf-8")
    (h4_broken / "strata.csv").write_text(
        "bh_id,top_depth,bottom_depth,lithology\nB1,0,10,sand\n", encoding="utf-8"
    )
    (h4_broken / "project.json").write_text(
        json.dumps({"collar": {"path": "missing.csv"}, "strata": {"path": "strata.csv"}}),
        encoding="utf-8",
    )
    h4_b_rep = discover_geology_project(h4_broken)
    assert h4_b_rep.manifest_valid is False and h4_b_rep.ready_for_project_check is False

    # Valid manifest but truncated scan must not claim ready_for_project_check=True
    h4_t_rep = discover_geology_project(DATA / "project", max_files=1)
    assert h4_t_rep.manifest_valid is True and h4_t_rep.truncated_files > 0
    assert h4_t_rep.ready_for_project_check is False

    # M2: exact column attribution & XLSX blank-row data_row alignment across tools
    bad_b = tmp_path / "bad_bottom.csv"
    bad_b.write_text("bh_id,top_depth,bottom_depth\nB1,0,invalid\n", encoding="utf-8")
    b_rep = borehole_strata_check(bad_b)
    assert b_rep.issues[0].location is not None
    assert b_rep.issues[0].location.column == "bottom_depth"

    bad_y = tmp_path / "bad_lat.csv"
    bad_y.write_text("id,lon,lat\nP1,1,bad\n", encoding="utf-8")
    y_rep = survey_point_qc(bad_y)
    assert y_rep.issues[0].location is not None
    assert y_rep.issues[0].location.column == "lat"

    cmp_sample = coord_compare(
        DATA / "coord_compare_base.csv", DATA / "coord_compare_new.csv", z_col="Z"
    )
    dup_base = next(i for i in cmp_sample.issues if i.code == "duplicate_id_baseline")
    assert dup_base.location is not None and dup_base.location.column == "id"

    # XLSX with blank row: borehole_strata_check and project_check align data_row & source_row
    xb_dir = tmp_path / "xlsx_blank"
    xb_dir.mkdir()
    wb = openpyxl.Workbook()
    ws_c = wb.active
    ws_c.title = "collar"
    ws_c.append(["bh_id", "final_depth"])
    ws_c.append(["B1", 10])
    ws_s = wb.create_sheet("strata")
    ws_s.append(["bh_id", "top_depth", "bottom_depth"])
    ws_s.append(["B1", 0, 2])
    ws_s.append([None, None, None])  # blank row 3
    ws_s.append(["B1", 4, 10])  # row 4 -> strata_gap
    xb_path = xb_dir / "site.xlsx"
    wb.save(xb_path)
    wb.close()
    p_xb = project_check(
        xb_dir,
        mapping=mcp_server.project.Project.model_validate(
            {
                "collar": {"path": "site.xlsx", "sheet": "collar"},
                "strata": {"path": "site.xlsx", "sheet": "strata"},
            }
        ),
    )
    b_xb = borehole_strata_check(
        xb_path, xb_path, strata_sheet_name="strata", collar_sheet_name="collar"
    )
    p_gap = next(i for i in p_xb.issues if i.code == "strata_gap")
    b_gap = next(i for i in b_xb.issues if i.code == "strata_gap")
    assert p_gap.location == b_gap.location
    assert p_gap.location is not None
    assert (p_gap.location.source_row, p_gap.location.data_row) == (4, 2)


def test_gpt_rereview_regressions_confidential_units_draft_perf(tmp_path: Path) -> None:
    import time

    # 1. Confidential banner above 2-col header (CSV & XLSX), header_rows=2, & 4-col banner cue
    c_csv = tmp_path / "banner2.csv"
    c_csv.write_text("项目名称：SECRET-SITE\nbh_id,final_depth\nZK1,10\n", encoding="utf-8")
    assert "SECRET-SITE" not in inspect_table(c_csv, include_samples=False).model_dump_json()

    wb = openpyxl.Workbook()
    wb.active.append(["项目名称：SECRET-SITE"])
    wb.active.append(["bh_id", "final_depth"])
    wb.active.append(["ZK1", 10])
    c_xlsx = tmp_path / "banner2.xlsx"
    wb.save(c_xlsx)
    wb.close()
    assert "SECRET-SITE" not in inspect_table(c_xlsx, include_samples=False).model_dump_json()

    m2_csv = tmp_path / "merged_secret.csv"
    m2_csv.write_text("id,name\nP1,SECRET-VAL\n", encoding="utf-8")
    assert (
        "SECRET-VAL"
        not in inspect_table(m2_csv, header_rows=2, include_samples=False).model_dump_json()
    )

    p_dir = tmp_path / "promo"
    p_dir.mkdir()
    (p_dir / "t.csv").write_text(
        "工程名称,样品编号,备注,描述\nid,E,N,SECRET-PROMOTED\n", encoding="utf-8"
    )
    assert "SECRET-PROMOTED" not in discover_geology_project(p_dir).model_dump_json()

    # 2. Manifest explicit non-metre depth units must block ready_for_project_check
    u_dir = tmp_path / "manifest_units"
    u_dir.mkdir()
    (u_dir / "collar.csv").write_text("bh_id,final_depth_cm\nB1,1000\n", encoding="utf-8")
    (u_dir / "strata.csv").write_text(
        "bh_id,top_depth,bottom_depth_mm\nB1,0,12000\n", encoding="utf-8"
    )
    (u_dir / "project.json").write_text(
        json.dumps(
            {
                "collar": {"path": "collar.csv", "final_col": "final_depth_cm"},
                "strata": {"path": "strata.csv", "bottom_col": "bottom_depth_mm"},
            }
        ),
        encoding="utf-8",
    )
    u_rep = discover_geology_project(u_dir)
    assert u_rep.manifest_valid is True and u_rep.ready_for_project_check is False
    assert any("cm" in c for c in u_rep.confirmations)
    assert any("mm" in c for c in u_rep.confirmations)

    # 3. Manifest-free empty collar or ragged strata must NOT be ready_for_project_check
    e_dir = tmp_path / "auto_empty"
    e_dir.mkdir()
    (e_dir / "collar.csv").write_text("bh_id,final_depth\n", encoding="utf-8")
    (e_dir / "strata.csv").write_text(
        "bh_id,top_depth,bottom_depth,lithology\nB1,0,5,sand\n", encoding="utf-8"
    )
    assert discover_geology_project(e_dir).ready_for_project_check is False

    r_dir = tmp_path / "auto_ragged"
    r_dir.mkdir()
    (r_dir / "collar.csv").write_text("bh_id,final_depth\nB1,10\n", encoding="utf-8")
    (r_dir / "strata.csv").write_text(
        "bh_id,top_depth,bottom_depth,lithology\nB1,0,5,sand,EXTRA\n", encoding="utf-8"
    )
    assert discover_geology_project(r_dir).ready_for_project_check is False

    # 4. Exact columns for geotech, coord_compare, pumping
    g_csv = tmp_path / "geo.csv"
    g_csv.write_text(
        "sample_id,top_d,bot_d,wl,wp,rho,rhod\nS1,1,bad,30,-5,1.9,-1.2\n", encoding="utf-8"
    )
    g_rep = geotech_lab_check(
        g_csv,
        ratio_unit="percent",
        top_depth_col="top_d",
        bottom_depth_col="bot_d",
        liquid_limit_col="wl",
        plastic_limit_col="wp",
        wet_density_col="rho",
        dry_density_col="rhod",
    )
    by_code = {i.code: i.location.column for i in g_rep.issues if i.location is not None}
    assert by_code["invalid_sample_depth"] == "bot_d"
    assert by_code["negative_atterberg_limit"] == "wp"
    assert by_code["non_positive_density"] == "rhod"

    cb1 = tmp_path / "cb1.csv"
    cb2 = tmp_path / "cb2.csv"
    cb1.write_text("id,lon,lat\nP1,100,bad\n", encoding="utf-8")
    cb2.write_text("id,lon,lat\nP1,100,200\n", encoding="utf-8")
    cb_rep = coord_compare(cb1, cb2)
    bad_lat = next(i for i in cb_rep.issues if i.code == "missing_or_invalid_coord")
    assert bad_lat.location is not None and bad_lat.location.column == "lat"

    pmp = tmp_path / "pmp.csv"
    pmp.write_text("time_min,water_level,stage,q\n0,5,pumping,0\n", encoding="utf-8")
    pmp_rep = pumping_test_check(
        pmp, level_mode="depth_to_water", stage_col="stage", discharge_col="q"
    )
    npd = next(i for i in pmp_rep.issues if i.code == "non_positive_discharge")
    assert npd.location is not None and npd.location.column == "q"

    # 5. O(1) non_blank_row_for avoids quadratic blowup on 4000 duplicate points
    perf_csv = tmp_path / "perf.csv"
    perf_csv.write_text(
        "id,lon,lat\n" + "".join("P1,100,200\n" for _ in range(4000)), encoding="utf-8"
    )
    t0 = time.perf_counter()
    perf_rep = survey_point_qc(perf_csv)
    elapsed = time.perf_counter() - t0
    assert perf_rep.total_records == 4000 and elapsed < 2.0

    # 6. Recognition tools reject coerced header_row=True / header_rows="1"
    async def run_strict_headers() -> None:
        async with Client(mcp_server.create_mcp_server("core")) as client:
            for kwargs in ({"header_row": True}, {"header_rows": "1"}):
                with pytest.raises(ToolError):
                    await client.call_tool(
                        "detect_geology_table",
                        {"input_path": str(DATA / "survey_axes.csv"), **kwargs},
                    )

    asyncio.run(run_strict_headers())

    # 7. Final sign-off regressions: XLSX header_rows=2 & header_row=2 banner,
    #    two-col header promotion, two-col banner in discovery, and [cm] / /mm units.
    wb2 = openpyxl.Workbook()
    wb2.active.append(["id", "name"])
    wb2.active.append(["P1", "SECRET-VAL"])
    x2 = tmp_path / "merged_secret.xlsx"
    wb2.save(x2)
    wb2.close()
    assert (
        "SECRET-VAL"
        not in inspect_table(x2, header_rows=2, include_samples=False).model_dump_json()
    )
    assert (
        "DEMO-2026-01"
        not in inspect_table(
            DATA / "lizheng_geotech_sample.xlsx", header_row=2, include_samples=False
        ).model_dump_json()
    )

    f_dir = tmp_path / "final_sec"
    f_dir.mkdir()
    (f_dir / "two_col.csv").write_text("备注,描述,\ntime,level,SECRET-PROMOTED\n", encoding="utf-8")
    (f_dir / "two_banner.csv").write_text(
        "项目名称：SECRET-BANNER,工程编号：SECRET-CODE\nfoo,bar\n", encoding="utf-8"
    )
    f_dumped = discover_geology_project(f_dir).model_dump_json()
    assert "SECRET-PROMOTED" not in f_dumped
    assert "SECRET-BANNER" not in f_dumped
    assert "SECRET-CODE" not in f_dumped

    u2_dir = tmp_path / "unit_brackets"
    u2_dir.mkdir()
    (u2_dir / "collar.csv").write_text("bh_id,final_depth [cm]\nB1,1000\n", encoding="utf-8")
    (u2_dir / "strata.csv").write_text(
        "bh_id,top_depth,final_depth/mm\nB1,0,12000\n", encoding="utf-8"
    )
    (u2_dir / "project.json").write_text(
        json.dumps(
            {
                "collar": {"path": "collar.csv", "final_col": "final_depth [cm]"},
                "strata": {
                    "path": "strata.csv",
                    "top_col": "top_depth",
                    "bottom_col": "final_depth/mm",
                },
            }
        ),
        encoding="utf-8",
    )
    u2_rep = discover_geology_project(u2_dir)
    assert u2_rep.manifest_valid is True and u2_rep.ready_for_project_check is False
    assert any("cm" in c for c in u2_rep.confirmations)
    assert any("mm" in c for c in u2_rep.confirmations)

    # 8. Merged A2:C2 banner & blank-row-1 + header_rows=2 must stay redacted
    wb3 = openpyxl.Workbook()
    ws3 = wb3.active
    ws3.append(["Top"])
    ws3["A2"] = "工程编号：SECRET-123"
    ws3.merge_cells("A2:C2")
    ws3.append(["id", "lon", "lat"])
    ws3.append(["P1", 104, 30])
    x3 = tmp_path / "merged_banner.xlsx"
    wb3.save(x3)
    wb3.close()
    assert (
        "SECRET-123" not in inspect_table(x3, header_row=2, include_samples=False).model_dump_json()
    )

    blank_h = tmp_path / "blank_h1.csv"
    blank_h.write_text(",\nP1,SECRET-ROW2\n", encoding="utf-8")
    assert (
        "SECRET-ROW2"
        not in inspect_table(blank_h, header_rows=2, include_samples=False).model_dump_json()
    )
    wb4 = openpyxl.Workbook()
    wb4.active.append([None, None])
    wb4.active.append(["P1", "SECRET-XLSX-ROW2"])
    x4 = tmp_path / "blank_h1.xlsx"
    wb4.save(x4)
    wb4.close()
    assert (
        "SECRET-XLSX-ROW2"
        not in inspect_table(x4, header_rows=2, include_samples=False).model_dump_json()
    )
