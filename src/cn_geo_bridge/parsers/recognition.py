"""Conservative classification and mapping checks of local field tables."""

import csv
import re
from io import StringIO
from itertools import islice
from pathlib import Path
from typing import Literal
from unicodedata import normalize

import openpyxl
from pydantic import BaseModel, Field

from ._qc import (
    MISSING_MARKERS,
    _combine_headers,
    _merged_table,
    _worksheet,
    check_csv_quotes,
    read_table,
    read_text,
    text,
    validate_header_args,
    worksheet_rows,
)

Kind = Literal["collar", "strata", "geotech", "pumping", "survey", "unknown"]


class Detection(BaseModel):
    table_type: Kind
    candidate_roles: list[str] = Field(default_factory=list)
    header_row: int
    header_rows: int
    active_sheet: str | None
    recommended_tool: str | None
    available_in_profile: bool | None = None
    required_profiles: list[str] = Field(default_factory=list)
    evidence: list[str]
    warnings: list[str]


class MappingReport(Detection):
    mapping: dict[str, str]
    units: dict[str, str]
    ambiguous: dict[str, list[str]]
    confirmations: list[str]
    omitted_fields: int
    checked_rows: int = 0
    missing_rates: dict[str, float] = Field(default_factory=dict)
    blocked: dict[str, str] = Field(default_factory=dict)
    suggested_params: dict[str, object] = Field(default_factory=dict)
    missing_required_inputs: list[str] = Field(default_factory=list)


# A field is recognized only by an exact normalized alias, never a substring.
_ALIASES = {
    "bh_id": "bhid boreholeid borehole holeid hole collarid dhid drillholeid "
    "孔号 钻孔号 钻孔编号 勘探点号 勘探点编号",
    "id": "id pointid pointno 点号 点名 测点编号 测点号",
    "x": "x xmga e easting lon lng longitude 东坐标 东距 经度 x坐标",
    "y": "y ymga n northing lat latitude 北坐标 北距 纬度 y坐标",
    "z": "z zmga rl elevation elev 高程 标高",
    "collar_elev": "collarelev groundelevation groundlevel 孔口高程 孔口标高 地面高程",
    "final_depth": "finaldepth maxdepth totaldepth enddepth holedepth depth eoh "
    "孔深 终孔深度 钻孔深度",
    "top_depth": "topdepth fromdepth depthfrom from top 层顶深度 起始深度 顶深 取样顶深",
    "bottom_depth": "bottomdepth todepth depthto to bottom 层底深度 终止深度 底深 取样底深",
    "thickness": "thickness 层厚 厚度",
    "lithology": "lithology litho geology lith1validated companylitho cetlitho "
    "rocktype rockcode lith 岩性 岩土名称 地层名称 岩性描述",
    "top_elev": "topelev 层顶高程",
    "bottom_elev": "bottomelev 层底高程",
    "sample_id": "sampleid sampleno 试样编号 样品编号 样号 土样编号",
    "depth_range": "depthrange 取土深度 取样深度范围",
    "moisture": "w moisture moisturecontent watercontent 含水率 天然含水率 含水量",
    "liquid_limit": "wl ll liquidlimit liquidlimitll 液限",
    "plastic_limit": "wp pl plasticlimit plasticlimitpl 塑限",
    "plasticity_index": "ip pi plasticityindex plasticityindexpi 塑性指数",
    "liquidity_index": "il li liquidityindex 液性指数",
    "saturation": "sr saturation 饱和度",
    "void_ratio": "e voidratio 孔隙比",
    "specific_gravity": "gs specificgravity 比重 土粒比重",
    "wet_density": "rho wetdensity bulkdensity 天然密度 湿密度",
    "dry_density": "rhod drydensity 干密度",
    "unit_weight": "unitweight 重度 天然重度",
    "well_id": "wellid well 井号 井编号",
    "azimuth": "azimuth 方位角",
    "dip": "dip 倾角",
    "length": "length 孔长",
    "stage": "stage 阶段 试验阶段",
    "time": "time elapsedtime datetime timestamp 观测时间 时间 延续时间 累计时间",
    "level": "level waterlevel waterdepth depthtowater 水位 水位埋深 动水位 水位标高",
    "static_level": "staticlevel staticdepth staticwaterlevel 静水位 静水位埋深",
    "drawdown": "drawdown 降深 水位降深",
    "discharge": "discharge flowrate q 流量 涌水量 抽水量",
}
_LAB = (
    "moisture liquid_limit plastic_limit plasticity_index liquidity_index saturation void_ratio "
    "specific_gravity wet_density dry_density unit_weight"
)
_FIELDS = {
    "geotech": "sample_id bh_id depth_range top_depth bottom_depth " + _LAB,
    "pumping": "well_id time level static_level stage drawdown discharge",
    "strata": "bh_id top_depth bottom_depth lithology thickness top_elev bottom_elev "
    "final_depth collar_elev",
    "collar": "bh_id x y collar_elev final_depth",
    "survey": "id x y z",
}
_TOOLS = {
    "geotech": "geotech_lab_check",
    "pumping": "pumping_test_check",
    "strata": "borehole_strata_check",
    "collar": "borehole_strata_check",
    "survey": "survey_point_qc",
}
_TOOL_PROFILES: dict[str, tuple[str, ...]] = {
    "geotech_lab_check": ("hydrogeo", "all"),
    "pumping_test_check": ("hydrogeo", "all"),
    "borehole_strata_check": ("hydrogeo", "all"),
    "survey_point_qc": ("gis", "all"),
    "project_check": ("hydrogeo", "all"),
}
_UNIT = re.compile(
    r"(?:[(\[/_ ](kn_per_m3|kn/m3|g/cm3|kg/m3|m3/h|m3h|l/s|mrl|mbd|mbrp|pct|"
    r"min|mins|h|s|mm|cm|m|米|分钟|度|%)[)\]]?|(%))$",
    re.I,
)


def _label(value: str) -> tuple[str, str]:
    label = normalize("NFKC", value).strip().lower()
    match = _UNIT.search(label)
    unit = ""
    if match:
        unit = match[1] or match[2]
        label = label[: match.start()].removesuffix("_in")
    return re.sub(r"[\s_.-]+", "", label), unit


def _matches(header: list[str]) -> dict[str, list[str]]:
    fields = {}
    for col in header:
        key, _ = _label(col)
        for name, aliases in _ALIASES.items():
            if key in aliases.split():
                fields.setdefault(name, []).append(col)
    # E paired with a northing is an axis, not a void ratio.
    if "y" in fields and "x" in fields:
        other = [v for v in fields.get("void_ratio", []) if v not in fields["x"]]
        if other:
            fields["void_ratio"] = other
        else:
            fields.pop("void_ratio", None)
    return fields


def _looks_like_assay(header: list[str]) -> bool:
    """Reject chemistry panels where Li and Sr can denote elements."""
    oxides = {"sio2", "al2o3", "fe2o3", "cao", "mgo", "na2o", "k2o"}
    elements = {"ni", "co", "fe", "mn", "au", "ag", "cu", "zn", "pb", "rb", "cs", "zr"}
    labels = {_label(value)[0] for value in header}
    lab_keys = {key for name in _LAB.split() for key in _ALIASES[name].split()}
    weak = labels & lab_keys
    return (
        (bool(weak) and weak <= {"li", "sr"})
        or len(labels & oxides) >= 2
        or len(labels & elements) >= 3
        or any(re.search(r"(?:^|[ _(])(ppm|ppb|g/t)\b", v, re.I) for v in header)
    )


def _classify(fields: set[str], width: int) -> list[Kind]:
    del width  # Column count alone cannot distinguish strata from sample or RQD intervals.
    kinds: list[Kind] = []
    lab = fields.intersection(_LAB.split())
    if len(lab) >= 2 or (lab and "sample_id" in fields):
        kinds.append("geotech")
    if {"time", "level"} <= fields:
        kinds.append("pumping")
    if {"bh_id", "top_depth", "bottom_depth"} <= fields and (
        fields & {"lithology", "thickness", "top_elev", "bottom_elev"}
    ):
        if "geotech" not in kinds or "lithology" in fields:
            kinds.append("strata")
    if {"x", "y"} <= fields:
        if (
            "bh_id" in fields
            and "sample_id" not in fields
            and (
                "final_depth" in fields
                or {"length", "azimuth", "dip"} <= fields
                or "collar_elev" in fields
            )
        ):
            kinds.append("collar")
        elif {"id", "bh_id"} & fields and "sample_id" not in fields:
            kinds.append("survey")
    return kinds


def _interval_candidates(fields: set[str], kinds: list[Kind]) -> list[str]:
    """Return candidate roles for interval tables lacking conclusive strata markers."""
    if kinds or not ({"bh_id", "top_depth", "bottom_depth"} <= fields):
        return []
    if "sample_id" in fields:
        return ["samples"]
    return ["strata", "samples"]


def _header(
    path: Path,
    sheet_name: str | int,
    source_encoding: str | None,
    header_row: int | None,
    header_rows: int | None,
    warnings: list[str],
) -> tuple[list[str], int, int, str | None]:
    validate_header_args(
        1 if header_row is None else header_row, 1 if header_rows is None else header_rows
    )
    first = header_row or 1
    count = (1 if header_row else 15) + 4
    sheet = None
    if path.suffix.lower() == ".csv":
        raw_text = read_text(path, source_encoding, warnings)
        check_csv_quotes(raw_text)
        reader = csv.reader(StringIO(raw_text, newline=""), strict=True)
        rows = list(islice(reader, first - 1, first - 1 + count))
    elif path.suffix.lower() == ".xlsx":
        book = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            sheet = _worksheet(book, sheet_name)
            ws = book[sheet]
            declared_width, declared_height = ws.max_column, ws.max_row
            rows = [list(r) for r in worksheet_rows(ws, first=first, last=first + count - 1)]
            if (declared_width and any(len(row) > declared_width for row in rows)) or (
                declared_height and first + len(rows) - 1 > declared_height
            ):
                warnings.append("XLSX dimensions understated. Reading actual worksheet cells.")
        finally:
            book.close()
    else:
        raise ValueError("Expected CSV or XLSX")
    if not rows:
        raise ValueError("No header records")
    index = 0
    if header_row is None:
        first_nonempty = [text(v) for v in rows[0] if text(v)]
        first_fields = _matches(first_nonempty)
        first_is_classified = bool(
            _classify(set(first_fields), len(first_nonempty))
            or _interval_candidates(set(first_fields), [])
        )
        banner_cues = ("工程名称", "项目名称", "工程编号", "记录表", "成果表", "一览表", "汇总表")
        first_looks_like_banner = not first_is_classified and (
            len(first_nonempty) <= 1
            or (
                len(first_nonempty) == 2
                and any(
                    (":" in label or "：" in label or any(cue in label for cue in banner_cues))
                    for label in first_nonempty
                )
            )
        )
        best = 1
        if first_looks_like_banner:
            for i, row in enumerate(rows[:15]):
                labels = [text(v) for v in row if text(v)]
                fields = _matches(labels)
                if _classify(set(fields), len(labels)) or _interval_candidates(set(fields), []):
                    index = i
                    break
                strong = {
                    col for values in fields.values() for col in values if len(_label(col)[0]) >= 2
                }
                if len(strong) > best:
                    best, index = len(strong), i
    height = header_rows or 1
    if header_rows is None and index + 1 < len(rows):
        tokens = [text(v) for v in rows[index + 1] if text(v)]
        # A lone plain "M" may be a point ID. Parenthesized units are explicit.
        explicit = len(tokens) == 1 and normalize("NFKC", tokens[0]).startswith("(")
        if (len(tokens) >= 2 or explicit) and all(
            _UNIT.fullmatch(" " + normalize("NFKC", v).strip("()（）")) for v in tokens
        ):
            height = 2
    if index + height > len(rows):
        raise ValueError("Incomplete header band")
    start = first + index
    band = rows[index : index + height]
    if (start, height) == (1, 1):
        labels = ["" if v is None else str(v) for v in band[0]]
    elif sheet is not None and height > 1:
        # Match the QC reader's merged labels exactly.
        book = openpyxl.load_workbook(path, data_only=True)
        try:
            labels = _merged_table(book[sheet], start, height).header
        finally:
            book.close()
    else:
        labels = _combine_headers(band)
    return labels, start, height, sheet


def _build_suggested_params(
    report: MappingReport,
    input_path: str | Path,
    source_encoding: str | None,
) -> tuple[dict[str, object], list[str]]:
    """Build ready-to-reuse downstream parameters and list human-confirmed inputs."""
    missing: list[str] = []
    kind = report.table_type
    if kind == "collar":
        missing.append("strata_path")
    elif kind == "pumping":
        missing.append("level_mode")
    elif kind == "geotech":
        if set(report.mapping) & {
            "moisture_col",
            "liquid_limit_col",
            "plastic_limit_col",
            "saturation_col",
        }:
            missing.append("ratio_unit")
    if kind == "unknown" or report.blocked or report.ambiguous or not report.mapping:
        return {}, missing

    path_str = str(input_path)
    params: dict[str, object] = {}
    if kind == "strata":
        params["strata_path"] = path_str
        if report.active_sheet is not None:
            params["strata_sheet_name"] = report.active_sheet
        if report.header_row != 1:
            params["strata_header_row"] = report.header_row
        if report.header_rows != 1:
            params["strata_header_rows"] = report.header_rows
    elif kind == "collar":
        params["collar_path"] = path_str
        if report.active_sheet is not None:
            params["collar_sheet_name"] = report.active_sheet
        if report.header_row != 1:
            params["collar_header_row"] = report.header_row
        if report.header_rows != 1:
            params["collar_header_rows"] = report.header_rows
    else:
        params["input_path"] = path_str
        if report.active_sheet is not None:
            params["sheet_name"] = report.active_sheet
        if report.header_row != 1:
            params["header_row"] = report.header_row
        if report.header_rows != 1:
            params["header_rows"] = report.header_rows
    if source_encoding is not None:
        params["source_encoding"] = source_encoding
    params.update(report.mapping)
    if kind == "geotech" and "sample_id_col" not in report.mapping:
        params["sample_id_col"] = None
    return params, missing


def _analyze(
    input_path: str | Path,
    sheet_name: str | int,
    source_encoding: str | None,
    header_row: int | None,
    header_rows: int | None,
    detail_limit: int,
    active_profile: str | None = None,
) -> tuple[MappingReport, list[str]]:
    if not 0 <= detail_limit <= 500:
        raise ValueError("detail_limit must be 0..500")
    warnings: list[str] = []
    header, start, height, sheet = _header(
        Path(input_path), sheet_name, source_encoding, header_row, header_rows, warnings
    )
    matches = _matches(header)
    evidence = sorted(matches)
    field_set = set(matches)
    kinds = _classify(field_set, sum(bool(text(v)) for v in header))
    kind = kinds[0] if len(kinds) == 1 else "unknown"
    interval_roles = _interval_candidates(field_set, kinds)
    candidate_roles: list[str] = list(kinds) if kinds else list(interval_roles)
    checks: list[str] = []
    if _looks_like_assay(header):
        kind = "unknown"
        candidate_roles = []
        warnings.append("Possible assay table. Element names may overlap geotechnical fields.")
    elif interval_roles == ["strata", "samples"]:
        warnings.append(
            "Ambiguous depth-interval table (bh_id, top_depth, bottom_depth without "
            "lithology or thickness). Confirm role before running borehole_strata_check."
        )
        checks.append(
            "Confirm whether this interval table represents strata, samples, or another "
            "interval track (filename alone is not authoritative)."
        )
    elif interval_roles == ["samples"]:
        warnings.append(
            "Detected sample interval columns (bh_id, top_depth, bottom_depth, sample_id). "
            "Use project_check samples mapping rather than borehole_strata_check."
        )
        checks.append("Confirm that this table is a sample interval table for project_check.")
    elif not kinds:
        warnings.append("Insufficient recognized headers. Check header_row and header_rows.")
    elif len(kinds) > 1:
        warnings.append("Conflicting table types: " + ", ".join(kinds))
    if kind == "survey":
        matches["id"] = matches.get("id", []) + matches.get("bh_id", [])
    if kind == "collar":
        matches["collar_elev"] = matches.get("collar_elev", []) + matches.get("z", [])
    if kind == "pumping":
        matches["well_id"] = matches.get("well_id", []) + matches.get("bh_id", [])
    mapping: dict[str, str] = {}
    ambiguous: dict[str, list[str]] = {}
    units: dict[str, str] = {}
    if kind in ("survey", "collar"):
        checks.append("Verify coordinate axes and CRS.")
    if kind == "collar":
        if "length" in matches and "final_depth" not in matches:
            checks.append("Verify whether length represents final drilled depth.")
        checks.append("Provide a separate strata table. Use this sheet as collar_path.")
    if kind == "pumping":
        if not matches.get("well_id"):
            checks.append("No well ID matched. Verify that this is one well before running QC.")
        checks.append("Confirm level_mode, well grouping and units before computing drawdown.")
    if kind == "geotech":
        if "depth_range" in matches and ({"top_depth", "bottom_depth"} & set(matches)):
            checks.append("Choose either depth_range_col or separate depths, never both.")
            matches.pop("depth_range")
        if set(matches) & {"moisture", "liquid_limit", "plastic_limit", "saturation"}:
            checks.append("Confirm ratio_unit (percent or fraction). IP uses percentage points.")
        if "sample_id" not in matches:
            checks.append("Confirm sample_id_col=None if no sample identifiers are available.")
    names = [f for f in _FIELDS.get(kind, "").split() if matches.get(f)]
    ordered_keys: list[str] = []
    for name in names:
        key = name + "_col"
        if kind == "collar":
            key = "collar_table_elev_col" if name == "collar_elev" else "collar_" + key
        ordered_keys.append(key)
        candidates = matches[name]
        if len(candidates) > 1:
            ambiguous[key] = candidates[:5]
        else:
            mapping[key] = candidates[0]
            unit = _label(candidates[0])[1]
            if unit:
                units[key] = unit
    if any(len(matches[n]) > 1 for n in names):
        checks.append(
            "Resolve competing or repeated columns before use. Up to five shown per field."
        )
    recommended_tool = _TOOLS.get(kind)
    required_profiles = list(_TOOL_PROFILES.get(recommended_tool, ())) if recommended_tool else []
    available_in_profile: bool | None = None
    if active_profile is not None:
        if recommended_tool:
            available_in_profile = active_profile in required_profiles
            if not available_in_profile:
                warnings.append(
                    f"Recommended tool '{recommended_tool}' is unavailable in profile "
                    f"'{active_profile}'. Enable one of: {', '.join(required_profiles)}."
                )
        else:
            available_in_profile = None
    report = MappingReport(
        table_type=kind,
        candidate_roles=candidate_roles,
        header_row=start,
        header_rows=height,
        active_sheet=sheet,
        recommended_tool=recommended_tool,
        available_in_profile=available_in_profile,
        required_profiles=required_profiles,
        evidence=evidence,
        warnings=warnings,
        mapping=mapping,
        ambiguous=ambiguous,
        units=units,
        confirmations=checks,
        omitted_fields=0,
    )
    return report, ordered_keys


def _apply_detail_limit(report: MappingReport, ordered_keys: list[str], detail_limit: int) -> None:
    """Truncate displayed fields after validation without dropping blocked findings."""
    report.evidence = report.evidence[:detail_limit]
    visible = set(ordered_keys[:detail_limit])
    report.omitted_fields = max(0, len(ordered_keys) - detail_limit)
    report.mapping = {k: v for k, v in report.mapping.items() if k in visible}
    report.ambiguous = {k: v for k, v in report.ambiguous.items() if k in visible}
    report.units = {k: v for k, v in report.units.items() if k in visible}
    report.missing_rates = {
        k: v for k, v in report.missing_rates.items() if k in visible or k in report.blocked
    }
    if detail_limit == 0:
        report.suggested_params = {}


def _check_mapping(
    report: MappingReport, path: Path, sheet: str | int, encoding: str | None
) -> None:
    """Validate suggested fields against rows as the downstream QC reader sees them."""
    if not report.mapping:
        return
    notes: list[str] = []
    table = read_table(
        path, sheet, encoding, notes, header_row=report.header_row, header_rows=report.header_rows
    )
    report.warnings.extend(note for note in notes if note not in report.warnings)
    report.checked_rows = len(table.rows)
    for key, label in list(report.mapping.items()):
        reason = None
        if table.header.count(label) != 1:
            reason = "Header is not unique in the QC reader"
        elif not table.rows:
            reason = "No data records"
        else:
            index = table.header.index(label)
            missing = sum(text(row[index]).casefold() in _EMPTY for row in table.rows)
            report.missing_rates[key] = missing / report.checked_rows
            if missing == report.checked_rows:
                reason = "No usable values"
            elif missing * 2 >= report.checked_rows:
                report.confirmations.append(
                    f"{label}: {missing}/{report.checked_rows} values missing."
                )
        unit = report.units.get(key)
        if unit and not reason and unit not in _allowed_units(key):
            reason = f"Unsupported unit {unit}. Convert to the QC unit before use"
        if reason:
            report.blocked[key] = f"{label}: {reason}"
            del report.mapping[key]
    for x, y in (("x_col", "y_col"), ("collar_x_col", "collar_y_col")):
        if x in report.mapping and y in report.mapping:
            xu, yu = report.units.get(x), report.units.get(y)
            if xu and yu and (xu == "度") != (yu == "度"):
                for key in (x, y):
                    report.blocked[key] = (
                        report.mapping.pop(key) + ": Mixed angular and linear axes"
                    )
    if report.blocked:
        report.warnings.append(
            "Blocked columns require review. Do not run QC with partial mappings."
        )


_EMPTY = MISSING_MARKERS | {""}


def _allowed_units(key: str) -> set[str]:
    """Accept explicit suffixes only in the units used by the corresponding QC."""
    if key in {"dry_density_col", "wet_density_col"}:
        return {"g/cm3"}
    if key == "unit_weight_col":
        return {"kn/m3", "kn_per_m3"}
    if key in {
        "moisture_col",
        "saturation_col",
        "liquid_limit_col",
        "plastic_limit_col",
        "plasticity_index_col",
    }:
        return {"%", "pct"}
    if key == "time_col":
        return {"min", "mins", "分钟", "h", "s"}
    if key == "discharge_col":
        return {"m3/h", "m3h", "l/s"}
    if key in {"x_col", "y_col", "collar_x_col", "collar_y_col"}:
        return {"m", "米", "度"}
    if key in {"level_col", "static_level_col"}:
        return {"m", "米", "mrl", "mbd", "mbrp"}
    if "elev" in key or key == "z_col":
        return {"m", "米", "mrl"}
    if "depth" in key or key in {"drawdown_col", "thickness_col"}:
        return {"m", "米"}
    return set()


def suggest_column_mapping(
    input_path: str | Path,
    *,
    sheet_name: str | int = 0,
    source_encoding: str | None = None,
    header_row: int | None = None,
    header_rows: int | None = None,
    detail_limit: int = 50,
    active_profile: str | None = None,
) -> MappingReport:
    """Suggest candidate QC arguments without executing a check."""
    report, ordered_keys = _analyze(
        input_path,
        sheet_name,
        source_encoding,
        header_row,
        header_rows,
        detail_limit,
        active_profile=active_profile,
    )
    _check_mapping(report, Path(input_path), sheet_name, source_encoding)
    suggested_params, missing = _build_suggested_params(report, input_path, source_encoding)
    report.suggested_params = suggested_params
    report.missing_required_inputs = missing
    _apply_detail_limit(report, ordered_keys, detail_limit)
    return report


def detect_geology_table(
    input_path: str | Path,
    *,
    sheet_name: str | int = 0,
    source_encoding: str | None = None,
    header_row: int | None = None,
    header_rows: int | None = None,
    detail_limit: int = 50,
    active_profile: str | None = None,
) -> Detection:
    """Detect one table from its headers without inferring units from data."""
    result, ordered_keys = _analyze(
        input_path,
        sheet_name,
        source_encoding,
        header_row,
        header_rows,
        detail_limit,
        active_profile=active_profile,
    )
    _apply_detail_limit(result, ordered_keys, detail_limit)
    return Detection.model_validate(result.model_dump())
