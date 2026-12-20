"""Offline integration checks for the public entry points."""

import asyncio
import json
from pathlib import Path

import httpx
import pytest
from fastmcp import Client

from cn_geo_bridge import LLMConfig, clean_dirty_coords_with_fallback, cli, llm, mcp_server
from cn_geo_bridge.models import (
    CoordParseResult,
    CrsPreflightReport,
    EncodingFixReport,
    McpBoreholeStrataQcReport,
    McpCassBridgeReport,
    McpCoordCompareReport,
    McpCsvCleanReport,
    McpGeotechLabQcReport,
    McpPumpingTestQcReport,
    McpSurveyPointQcReport,
    ReprojectCoordsResult,
    ReprojectFileReport,
    TableInspectReport,
)

DATA = Path(__file__).resolve().parents[1] / "sample_data"
RAW = "东经一百零四度二十三分四十五点二秒"
DMS = """104°23'45.2"E"""
CASES = [
    (
        "clean-coords",
        "clean_dirty_coords",
        "dirty_coords_sample.csv",
        "clean.csv",
        "cleaned_rows",
        4,
    ),
    (
        "clean-coords",
        "clean_dirty_coords",
        "messy_coords_sample.xlsx",
        "clean.xlsx",
        "failed_rows",
        1,
    ),
    (
        "cass-bridge",
        "cass_dat_bridge",
        "cass_points_sample.dat",
        "points.csv",
        "converted_records",
        5,
    ),
    ("fix-encoding", "fix_cn_encoding", "gbk_survey_points.csv", "utf8.csv", "row_count", 5),
    (
        "crs-check",
        "crs_preflight_check",
        "cgcs2000_zone35_sample.csv",
        None,
        "detected_zone_numbers",
        [35],
    ),
]


def test_config(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for prefix in ("CN_GEO_LLM_", "OPENAI_"):
        for key in ("BASE_URL", "API_KEY", "MODEL"):
            monkeypatch.delenv(prefix + key, raising=False)
    config = LLMConfig.from_env()
    assert (config.base_url, config.api_key, config.model, config.timeout_seconds) == (
        "http://localhost:11434/v1",
        "ollama",
        "qwen2.5:7b",
        15.0,
    )
    path = tmp_path / ".env"
    path.write_text(
        "CN_GEO_LLM_MODEL=file\nOPENAI_API_KEY=test\nOPENAI_BASE_URL=http://file", encoding="utf-8"
    )
    assert LLMConfig.from_env(env_file=path) == LLMConfig(
        model="file",
        api_key="test",
        base_url="http://file",
    )
    monkeypatch.setenv("OPENAI_MODEL", "process")
    assert LLMConfig.from_env().model == "process"
    monkeypatch.setenv("CN_GEO_LLM_MODEL", "preferred")
    assert LLMConfig.from_env().model == "preferred"
    assert LLMConfig.from_env(model="cli", api_key="cli", base_url="http://cli") == (
        LLMConfig(model="cli", api_key="cli", base_url="http://cli")
    )


def test_transcription_opt_in_and_deterministic_first():
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": f" {DMS}\n"}}]})

    config = LLMConfig(base_url="http://local/v1/", model="mock", api_key="test")
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert not clean_dirty_coords_with_fallback(RAW, client=client).success
        options = dict(client=client, use_llm_fallback=True, llm_config=config)
        assert clean_dirty_coords_with_fallback(DMS, **options).success
        assert not clean_dirty_coords_with_fallback("104°99'", **options).success
        assert len(calls) == 0
        result = clean_dirty_coords_with_fallback(RAW, **options)
        assert not client.is_closed
    assert result.success and result.raw == RAW and result.decimal_degrees == 104.39588889
    assert result.format_detected == "dms"
    (request,) = calls
    assert str(request.url) == "http://local/v1/chat/completions"
    assert request.headers["Authorization"] == "Bearer test"
    body = json.loads(request.content)
    assert body["temperature"] == 0 and body["model"] == "mock"
    assert body["messages"][1] == {"role": "user", "content": RAW}
    assert "Never calculate" in body["messages"][0]["content"]


@pytest.mark.parametrize("reply", ["UNPARSEABLE", """104°99'00"E""", "500", "timeout", None, "bad"])
def test_transcription_failure(reply):
    def respond(request):
        if reply == "timeout":
            raise httpx.ReadTimeout("timeout", request=request)
        if reply == "500":
            return httpx.Response(500)
        if reply == "bad":
            return httpx.Response(200, json={"choices": []})
        return httpx.Response(200, json={"choices": [{"message": {"content": reply}}]})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = clean_dirty_coords_with_fallback(
            RAW,
            use_llm_fallback=True,
            llm_config=LLMConfig(),
            client=client,
        )
    assert not result.success and result.error and result.raw == RAW
    assert result.decimal_degrees is None and result.format_detected == "unparseable"


def test_batch_transcription(tmp_path, monkeypatch, capsys):
    source = DATA / "coord_transcription_sample.csv"
    before = source.read_bytes()
    calls = []
    clients = []

    def transcribe(raw, config, *, client):
        clients.append(client)
        calls.append(raw)
        assert config == LLMConfig(base_url="http://local", model="mock", api_key="test")
        return DMS if raw == RAW else "90.000000001"

    monkeypatch.setattr(llm, "normalize_coord_with_llm", transcribe)
    assert (
        cli.main(
            [
                "clean-coords",
                str(source),
                str(tmp_path / "output.csv"),
                "--llm-fallback",
                "--llm-base-url",
                "http://local",
                "--llm-model",
                "mock",
                "--llm-api-key",
                "test",
            ]
        )
        == 0
    )
    first, second = json.loads(capsys.readouterr().out)["rows"]
    assert first["raw_lon"] == RAW and first["lon_dd"] == 104.39588889
    assert second["lat_dd"] is None and "90" in second["error"]
    assert calls == [RAW, second["raw_lat"]]
    assert first["via_llm"] and second["via_llm"]
    assert clients[0] is clients[1] and clients[0].is_closed
    assert source.read_bytes() == before


def test_owned_client_closed(monkeypatch):
    def respond(request):
        return httpx.Response(200, json={"choices": [{"message": {"content": DMS}}]})

    client = httpx.Client(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(httpx, "Client", lambda: client)
    assert llm.normalize_coord_with_llm(RAW, LLMConfig()) == DMS
    assert client.is_closed


def test_excel_fallback_and_same_file_guard(tmp_path, monkeypatch, capsys):
    source = tmp_path / "copy.xlsx"
    original = (DATA / "messy_coords_sample.xlsx").read_bytes()
    source.write_bytes(original)
    assert cli.main(["clean-coords", str(source), str(source), "--overwrite"]) == 1
    assert source.read_bytes() == original
    calls = []

    def refuse(raw, config, *, client):
        calls.append(raw)
        return "UNPARSEABLE"

    monkeypatch.setattr(llm, "normalize_coord_with_llm", refuse)
    assert (
        cli.main(
            [
                "clean-coords",
                str(source),
                str(tmp_path / "new.csv"),
                "--sheet",
                "0",
                "--llm-fallback",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["failed_rows"] == 1
    assert calls == ["待补测"]
    assert source.read_bytes() == original


@pytest.mark.parametrize("profile", ["core", "gis", "hydrogeo", "all"])
def test_mcp_metadata(profile) -> None:
    from cn_geo_bridge.parsers.recognition import Detection, MappingReport

    expected = {
        "detect_geology_table": ((True, False, True, False), [Detection]),
        "suggest_column_mapping": ((True, False, True, False), [MappingReport]),
        "clean_dirty_coords": ((False, True, False, True), [CoordParseResult, McpCsvCleanReport]),
        "cass_dat_bridge": ((False, True, False, False), [McpCassBridgeReport]),
        "fix_cn_encoding": ((False, True, False, False), [EncodingFixReport]),
        "crs_preflight_check": ((True, False, True, False), [CrsPreflightReport]),
        "inspect_table": ((True, False, True, False), [TableInspectReport]),
        "reproject_coords": (
            (False, True, False, False),
            [ReprojectCoordsResult, ReprojectFileReport],
        ),
    }

    if profile in ("gis", "all"):
        expected["survey_point_qc"] = ((False, True, False, False), [McpSurveyPointQcReport])
        expected["coord_compare"] = ((False, True, False, False), [McpCoordCompareReport])
    if profile in ("hydrogeo", "all"):
        expected["borehole_strata_check"] = (
            (False, True, False, False),
            [McpBoreholeStrataQcReport],
        )
        expected["pumping_test_check"] = (
            (False, True, False, False),
            [McpPumpingTestQcReport],
        )
        expected["borehole_log"] = ((False, False, False, False), [mcp_server.log.LogReport])
        expected["discover_geology_project"] = (
            (True, False, True, False),
            [mcp_server.discover.ProjectDiscoveryReport],
        )
        expected["project_check"] = ((True, False, True, False), [mcp_server.project.ProjectReport])
        expected["geotech_lab_check"] = (
            (False, True, False, False),
            [McpGeotechLabQcReport],
        )

    async def inspect() -> None:
        async with Client(mcp_server.create_mcp_server(profile)) as client:
            tools = await client.list_tools()
            assert len(tools) == {"core": 8, "gis": 10, "hydrogeo": 14, "all": 16}[profile]
            assert {tool.name for tool in tools} == expected.keys()
            for tool in tools:
                flags, models = expected[tool.name]
                hints = tool.annotations
                assert hints is not None
                assert (
                    hints.read_only_hint,
                    hints.destructive_hint,
                    hints.idempotent_hint,
                    hints.open_world_hint,
                ) == flags
                assert tool.description
                assert all(p.get("description") for p in tool.input_schema["properties"].values())
                schema = tool.output_schema
                assert schema and schema["type"] == "object"
                for branch, model in zip(schema.get("anyOf", [schema]), models, strict=True):
                    assert branch["properties"].keys() == model.model_fields.keys()
                    assert branch["required"]
                    assert not branch.get("additionalProperties")

    asyncio.run(inspect())


@pytest.mark.parametrize("command", ["survey-qc", "borehole-check"])
def test_full_qc_cli(command, tmp_path, capsys):
    path = tmp_path / "many.csv"
    if command == "survey-qc":
        path.write_text("id,lon,lat,z\n" + "A,0,0,1\n" * 60, encoding="utf8")
        options = ["--z-col", "z", "--min-z", "2"]
        code = "out_of_bounds_z"
    else:
        path.write_text("bh_id,top_depth,bottom_depth\n" + "X,0,1\n" * 60, encoding="utf8")
        options = ["--collar-path", str(DATA / "borehole_collar_sample.csv")]
        code = "orphan_borehole_id"
    target = tmp_path / "flags.csv"
    assert cli.main([command, str(path), str(target), *options]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["issue_counts"][code] == 60 and "omitted_issues" not in report
    assert len(report["issues"]) == report["error_count"] + report["warning_count"]
    assert target.read_text(encoding="utf8").count(code) == 60


@pytest.mark.parametrize("sheet", ["Zone35", 1])
def test_preflight_sheet(sheet: str | int, capsys) -> None:
    path = str(DATA / "crs_preflight_sample.xlsx")
    assert cli.main(["crs-check", path, "--sheet", str(sheet)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["detected_zone_numbers"] == [35]

    async def inspect() -> None:
        async with Client(mcp_server.mcp) as client:
            result = await client.call_tool(
                "crs_preflight_check", {"input_path": path, "sheet_name": sheet}
            )
            assert result.structured_content == report

    asyncio.run(inspect())


def test_mcp(tmp_path):
    async def exercise():
        async with Client(mcp_server.mcp) as client:
            assert {tool.name for tool in await client.list_tools()} == {
                "detect_geology_table",
                "suggest_column_mapping",
                "clean_dirty_coords",
                "cass_dat_bridge",
                "fix_cn_encoding",
                "crs_preflight_check",
                "inspect_table",
                "reproject_coords",
            }
            result = await client.call_tool("clean_dirty_coords", {"raw": DMS})
            assert result.structured_content.keys() == CoordParseResult.model_fields.keys()
            assert result.structured_content["decimal_degrees"] == 104.39588889
            result = await client.call_tool("crs_preflight_check", {"coords": [[104, 30]]})
            assert result.structured_content["sample_count"] == 1
            for _, tool, filename, output, key, expected in CASES:
                source = DATA / filename
                before = source.read_bytes()
                args = {"input_path": str(source)}
                if output:
                    args["output_path"] = str(tmp_path / output)
                result = await client.call_tool(tool, args)
                model = {
                    "clean_dirty_coords": McpCsvCleanReport,
                    "cass_dat_bridge": McpCassBridgeReport,
                    "fix_cn_encoding": EncodingFixReport,
                    "crs_preflight_check": CrsPreflightReport,
                }[tool]
                assert result.structured_content.keys() == model.model_fields.keys()
                assert result.structured_content[key] == expected
                if output:
                    target = tmp_path / output
                    written = target.read_bytes()
                    assert written
                    retry = await client.call_tool(tool, args, raise_on_error=False)
                    assert retry.is_error and target.read_bytes() == written
                assert before == source.read_bytes()
            for tool, args in [
                ("clean_dirty_coords", {}),
                ("clean_dirty_coords", {"raw": DMS, "input_path": "a"}),
                ("crs_preflight_check", {"coords": [[1, 2]], "input_path": "a"}),
                ("crs_preflight_check", {}),
            ]:
                assert (await client.call_tool(tool, args, raise_on_error=False)).is_error

    asyncio.run(exercise())


@pytest.mark.parametrize("command,tool,filename,output,key,expected", CASES)
def test_cli_files(command, tool, filename, output, key, expected, tmp_path, capsys):
    source = DATA / filename
    before = source.read_bytes()
    args = [command, str(source)]
    if output:
        args.append(str(tmp_path / output))
    if filename.endswith(".xlsx"):
        args.extend(["--sheet", "测点"])
    assert cli.main(args) == 0
    assert json.loads(capsys.readouterr().out)[key] == expected
    if output:
        assert (tmp_path / output).stat().st_size
    assert source.read_bytes() == before


def test_cli_raw_and_errors(capsys):
    assert cli.main(["clean-coords", "--raw", DMS]) == 0
    assert json.loads(capsys.readouterr().out)["decimal_degrees"] == 104.39588889
    assert cli.main(["clean-coords", "--raw", RAW]) != 0
    assert json.loads(capsys.readouterr().out)["raw"] == RAW
    assert cli.main(["clean-coords", "missing.csv"]) != 0
    assert "output_path" in capsys.readouterr().err


def test_stdio_entry(monkeypatch):
    monkeypatch.delenv("CN_GEO_MCP_PROFILE", raising=False)
    started = []
    monkeypatch.setattr(mcp_server.mcp, "run", lambda: started.append(True))
    assert cli.main(["mcp"]) == 0
    assert started == [True]


@pytest.mark.parametrize("standalone", [True, False])
def test_profile_precedence(standalone, monkeypatch, capsys):
    started = []
    monkeypatch.setattr(mcp_server, "run_server", started.append)

    def launch(*args):
        if standalone:
            mcp_server.main(args)
        else:
            assert cli.main(["mcp", *args]) == 0

    monkeypatch.delenv("CN_GEO_MCP_PROFILE", raising=False)
    launch()
    monkeypatch.setenv("CN_GEO_MCP_PROFILE", "hydrogeo")
    launch()
    launch("--profile", "gis")
    monkeypatch.setenv("CN_GEO_MCP_PROFILE", "unknown")
    launch("--profile", "all")
    for argv in ([], ["--profile", "bogus"]):
        with pytest.raises(SystemExit, match="2"):
            launch(*argv)
        assert "Invalid profile" in capsys.readouterr().err
    assert started == ["core", "hydrogeo", "gis", "all"]
    with pytest.raises(ValueError, match="Invalid profile"):
        mcp_server.create_mcp_server("unknown")


def test_inspect_and_reproject_commands(tmp_path, capsys):
    path = str(DATA / "crs_preflight_sample.xlsx")
    assert cli.main(["inspect-table", path, "--sheet", "1", "--preview-rows", "0"]) == 0
    table = json.loads(capsys.readouterr().out)
    assert table["omitted_rows"] == 5 and table["active_sheet"] == "Zone35"
    assert (
        cli.main(
            [
                "reproject",
                path,
                str(tmp_path / "cli.xlsx"),
                "--sheet",
                "Zone35",
                "--source-crs",
                "EPSG:4523",
                "--target-crs",
                "EPSG:4490",
                "--justification",
                "sample control sheet",
                "--out-x-col",
                "east",
                "--out-y-col",
                "north",
            ]
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["transformed_records"] == 5 and report["out_x_col"] == "east"

    async def check():
        async with Client(mcp_server.create_mcp_server("gis")) as client:
            args = dict(input_path=path, sheet_name=1, preview_rows=0)
            assert (await client.call_tool("inspect_table", args)).structured_content == table
            for limit in (-1, 51):
                args["preview_rows"] = limit
                assert (
                    await client.call_tool("inspect_table", args, raise_on_error=False)
                ).is_error
            opts = dict(
                source_crs="EPSG:4523",
                target_crs="EPSG:4490",
                crs_justification="sample control sheet",
            )
            files = dict(
                input_path=path,
                output_path=str(tmp_path / "mcp.xlsx"),
                sheet_name=1,
                out_x_col="east",
                out_y_col="north",
            )
            out = await client.call_tool("reproject_coords", opts | files)
            assert out.structured_content == report | {"output_path": files["output_path"]}
            pairs = dict(coords=[[35500000, 0]])
            result = (await client.call_tool("reproject_coords", opts | pairs)).structured_content
            assert result["transformed_coords"][0] == pytest.approx([105, 0])
            assert result["max_roundtrip_error"] < 1e-3
            assert result.keys() == ReprojectCoordsResult.model_fields.keys()
            for invalid in (
                {},
                {"input_path": path},
                pairs | files,
                pairs | {"output_path": "unused.csv"},
                pairs | {"crs_justification": " "},
                {"coords": [[35500000, 0]] * 501},
                {"coords": [[35500000, True]]},
            ):
                assert (
                    await client.call_tool("reproject_coords", opts | invalid, raise_on_error=False)
                ).is_error

    asyncio.run(check())


def test_v050_cli_and_mcp_tools(tmp_path: Path, capsys) -> None:
    # 1. GIS coord-compare CLI + highlighted XLSX export
    cmp_out = tmp_path / "cmp.xlsx"
    assert (
        cli.main(
            [
                "coord-compare",
                str(DATA / "coord_compare_base.csv"),
                str(DATA / "coord_compare_new.csv"),
                str(cmp_out),
                "--z-col",
                "Z",
                "--highlight",
            ]
        )
        == 0
    )
    cmp_report = json.loads(capsys.readouterr().out)
    assert cmp_report["matched_count"] >= 1
    assert cmp_out.exists()

    # 2. Hydrogeo pumping-check CLI
    assert (
        cli.main(
            [
                "pumping-check",
                str(DATA / "pumping_test_sample.csv"),
                "--level-mode",
                "depth_to_water",
                "--level-col",
                "water_depth_m",
                "--well-id-col",
                "well_id",
                "--stage-col",
                "stage",
                "--static-level-col",
                "static_depth_m",
                "--drawdown-col",
                "drawdown_m",
                "--discharge-col",
                "discharge_m3h",
            ]
        )
        == 0
    )
    pump_report = json.loads(capsys.readouterr().out)
    assert pump_report["well_count"] == 2
    assert pump_report["issue_counts"]["non_monotonic_time"] == 1

    # 3. Hydrogeo geotech-check CLI
    assert (
        cli.main(
            [
                "geotech-check",
                str(DATA / "geotech_lab_sample.csv"),
                "--ratio-unit",
                "percent",
                "--bh-id-col",
                "bh_id",
                "--top-depth-col",
                "top_depth",
                "--bottom-depth-col",
                "bottom_depth",
                "--moisture-col",
                "w_pct",
                "--liquid-limit-col",
                "wl_pct",
                "--plastic-limit-col",
                "wp_pct",
                "--plasticity-index-col",
                "ip",
                "--liquidity-index-col",
                "il",
                "--saturation-col",
                "sr_pct",
                "--void-ratio-col",
                "e",
                "--specific-gravity-col",
                "gs",
                "--wet-density-col",
                "rho",
                "--dry-density-col",
                "rho_d",
                "--collar",
                str(DATA / "borehole_collar_sample.csv"),
            ]
        )
        == 0
    )
    geo_report = json.loads(capsys.readouterr().out)
    assert geo_report["total_records"] == 6
    assert geo_report["valid_records"] == 2

    # 4. MCP calls with detail_limit truncation across all profile
    async def check_mcp() -> None:
        async with Client(mcp_server.create_mcp_server("all")) as client:
            c_res = (
                await client.call_tool(
                    "coord_compare",
                    {
                        "baseline_path": str(DATA / "coord_compare_base.csv"),
                        "new_path": str(DATA / "coord_compare_new.csv"),
                        "z_col": "Z",
                        "detail_limit": 2,
                    },
                )
            ).structured_content
            assert len(c_res["issues"]) == 2
            assert c_res["omitted_issues"] == (c_res["error_count"] + c_res["warning_count"] - 2)

            p_res = (
                await client.call_tool(
                    "pumping_test_check",
                    {
                        "input_path": str(DATA / "pumping_test_sample.csv"),
                        "level_mode": "depth_to_water",
                        "level_col": "water_depth_m",
                        "well_id_col": "well_id",
                        "stage_col": "stage",
                        "static_level_col": "static_depth_m",
                        "drawdown_col": "drawdown_m",
                        "discharge_col": "discharge_m3h",
                        "detail_limit": 2,
                    },
                )
            ).structured_content
            assert len(p_res["issues"]) == 2
            assert p_res["omitted_issues"] > 0

            g_res = (
                await client.call_tool(
                    "geotech_lab_check",
                    {
                        "input_path": str(DATA / "geotech_lab_sample.csv"),
                        "ratio_unit": "percent",
                        "moisture_col": "w_pct",
                        "liquid_limit_col": "wl_pct",
                        "plastic_limit_col": "wp_pct",
                        "saturation_col": "sr_pct",
                        "void_ratio_col": "e",
                        "wet_density_col": "rho",
                        "dry_density_col": "rho_d",
                        "detail_limit": 2,
                    },
                )
            ).structured_content
            assert len(g_res["issues"]) == 2
            assert g_res["omitted_issues"] > 0

            # v1.0.0: reject non-default header_row & header_rows on raw/coords modes via MCP
            for field in ("header_row", "header_rows"):
                for tool_name, payload in (
                    ("clean_dirty_coords", {"raw": DMS, field: 2}),
                    ("crs_preflight_check", {"coords": [[104, 30]], field: 2}),
                    (
                        "reproject_coords",
                        {
                            "coords": [[35500000, 0]],
                            "source_crs": "EPSG:4523",
                            "target_crs": "EPSG:4490",
                            "crs_justification": "test",
                            field: 2,
                        },
                    ),
                ):
                    assert (
                        await client.call_tool(tool_name, payload, raise_on_error=False)
                    ).is_error

            # v1.0.0: geotech_lab_check accepts sample_id_col=None via MCP
            g_no_id = (
                await client.call_tool(
                    "geotech_lab_check",
                    {
                        "input_path": str(DATA / "geotech_lab_sample.csv"),
                        "ratio_unit": "percent",
                        "sample_id_col": None,
                        "bh_id_col": "bh_id",
                        "moisture_col": "w_pct",
                    },
                )
            ).structured_content
            assert g_no_id["total_records"] == 6
            assert g_no_id["issue_counts"]["negative_moisture"] == 1

    asyncio.run(check_mcp())
    for flag in ("--header-row", "--header-rows"):
        assert cli.main(["clean-coords", "--raw", DMS, flag, "2"]) == 1
