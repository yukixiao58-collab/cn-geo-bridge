"""Read-only single-folder project discovery for project_check."""

import json
from pathlib import Path, PureWindowsPath
from typing import Literal

import openpyxl
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..parsers._qc import _worksheet, number, read_table, text
from ..parsers.recognition import (
    _classify,
    _header,
    _interval_candidates,
    _label,
    _looks_like_assay,
    _matches,
)
from .project import Collar, Interval, Project, Source, Water

ProjectRole = Literal[
    "collar",
    "strata",
    "samples",
    "water",
    "geotech",
    "pumping",
    "survey",
    "rqd",
    "penetration_test",
    "interval_ambiguous",
    "unknown",
]

_WATER_ALIASES = {
    "waterdepth",
    "waterdepthm",
    "depthtowater",
    "groundwaterdepth",
    "waterlevel",
    "level",
    "staticwaterlevel",
    "staticdepth",
    "initialwaterdepth",
    "stablewaterdepth",
    "水位",
    "地下水位",
    "水位埋深",
    "静水位",
    "静水位埋深",
    "初见水位",
    "稳定水位",
}
_RQD_ALIASES = {"rqd", "rqdpct", "rqdpercent", "岩石质量指标"}
_BLOW_ALIASES = {"blows", "blowcount", "sptn", "dptn", "n", "击数", "实测击数", "标贯击数"}
_POINT_DEPTH_ALIASES = {"depth", "depthm", "testdepth", "测试深度", "深度", "试验深度"}
_FILENAME_HINTS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("collar", "孔口", "钻孔信息"), "collar"),
    (("strata", "lith", "地层", "岩性"), "strata"),
    (("sample", "取样", "样品", "试样"), "samples"),
    (("water", "水位"), "water"),
    (("rqd",), "rqd"),
    (("spt", "dpt", "标贯", "动探"), "penetration_test"),
)


class DiscoveredTable(BaseModel):
    """Read-only header classification for one local CSV file or XLSX worksheet."""

    model_config = ConfigDict(extra="forbid")
    path: str
    sheet: str | int = 0
    header_row: int = Field(ge=1)
    header_rows: int = Field(ge=1, le=5)
    columns: list[str] = Field(default_factory=list)
    total_columns: int = 0
    role: ProjectRole
    candidate_roles: list[str] = Field(default_factory=list)
    project_check_supported: bool = False
    mapping_fragment: dict[str, object] | None = None
    filename_hint: str | None = None
    evidence: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    confirmations: list[str] = Field(default_factory=list)


class ProjectDiscoveryReport(BaseModel):
    """Read-only inventory of a local geology project folder without cell samples."""

    model_config = ConfigDict(extra="forbid")
    project_dir: str
    has_manifest: bool = False
    manifest_valid: bool | None = None
    manifest_error: str | None = None
    scanned_files: int = 0
    scanned_sheets: int = 0
    truncated_files: int = 0
    truncated_sheets: int = 0
    samples_included: bool = False
    tables: list[DiscoveredTable] = Field(default_factory=list)
    other_files: list[str] = Field(default_factory=list)
    skipped_entries: list[str] = Field(default_factory=list)
    ambiguous_roles: dict[str, list[str]] = Field(default_factory=dict)
    ready_for_project_check: bool = False
    draft_mapping: Project | None = None
    unmapped_tables: list[str] = Field(default_factory=list)
    confirmations: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


def _filename_hint(path: Path) -> str | None:
    stem = path.stem.casefold()
    for tokens, role in _FILENAME_HINTS:
        if any(token in stem for token in tokens):
            return role
    return None


def _table_ref(rel_path: str, sheet: str | int) -> str:
    return rel_path if sheet == 0 else f"{rel_path}::{sheet}"


_SAFE_ERROR_PREFIXES = (
    "Map at least one of",
    "Empty collar table",
    "Extra fields in data row",
    "Malformed CSV",
    "Invalid worksheet",
    "Unknown worksheet",
    "No header records",
    "Incomplete header band",
    "header_row",
    "header_rows",
    "collar: ",
    "strata: ",
    "samples: ",
    "water: ",
)


def _safe_error_summary(exc: Exception) -> str:
    """Return a concise diagnostic without echoing untrusted cell text or JSON values."""
    if isinstance(exc, ValidationError):
        parts = []
        for err in exc.errors(include_url=False, include_input=False)[:5]:
            loc = ".".join(str(p) for p in err.get("loc", ()))
            msg = err.get("msg", "validation error")
            parts.append(f"{loc}: {msg}" if loc else msg)
        return "; ".join(parts) or "Manifest schema validation failed."
    if isinstance(exc, json.JSONDecodeError):
        return f"Invalid JSON at line {exc.lineno}, column {exc.colno}."
    msg = str(exc)
    if msg.startswith(_SAFE_ERROR_PREFIXES):
        return msg
    return f"{type(exc).__name__} while reading file (details redacted to protect cell values)."


def _looks_like_banner_header(header: list[str]) -> bool:
    """Detect sparse or merged title/metadata banners such as '项目名称：SECRET-SITE'."""
    labels = [text(v) for v in header if text(v)]
    distinct = set(labels)
    if not distinct or len(distinct) > 2:
        return False
    cues = ("工程名称", "项目名称", "工程编号", "记录表", "成果表", "一览表", "汇总表")
    return any(
        (":" in label or "：" in label or any(cue in label for cue in cues)) for label in distinct
    )


def _looks_like_data_header(header: list[str]) -> bool:
    """Detect headerless data rows containing numeric values."""
    non_empty = [text(v) for v in header if text(v)]
    return bool(non_empty) and any(number(v) is not None for v in non_empty)


def _check_metre_unit(col: str, ref: str, warnings: list[str], confirmations: list[str]) -> None:
    """Require metres when a depth column carries an explicit unit suffix."""
    _, unit = _label(col)
    if unit and unit not in {"m", "米"}:
        warnings.append(f"Depth column '{col}' uses unit '{unit}'; project_check requires metres.")
        confirmations.append(
            f"{ref}: convert '{col}' from '{unit}' to metres before running project_check."
        )


def _classify_project_table(
    rel_path: str,
    sheet: str | int,
    header: list[str],
    header_row: int,
    header_rows: int,
    encoding: str | None,
    header_warnings: list[str],
) -> DiscoveredTable:
    ref = _table_ref(rel_path, sheet)
    warnings = list(header_warnings)
    if _looks_like_data_header(header) or _looks_like_banner_header(header):
        warnings.append(
            "Header row looked like a banner or data record; column names were redacted."
        )
        kept = [f"redacted_column_{i}" for i in range(1, min(len(header), 100) + 1)]
        return DiscoveredTable(
            path=rel_path,
            sheet=sheet,
            header_row=header_row,
            header_rows=header_rows,
            columns=kept,
            total_columns=len(header),
            role="unknown",
            candidate_roles=[],
            project_check_supported=False,
            mapping_fragment=None,
            filename_hint=_filename_hint(Path(rel_path)),
            evidence=[],
            warnings=warnings,
            confirmations=[],
        )

    matches = _matches(header)
    field_set = set(matches)
    label_map = [(col, *_label(col)) for col in header]
    confirmations: list[str] = []

    water_cols = [col for col, key, _ in label_map if key in _WATER_ALIASES]
    rqd_cols = [col for col, key, _ in label_map if key in _RQD_ALIASES]
    blow_cols = [col for col, key, _ in label_map if key in _BLOW_ALIASES]
    point_depth_cols = [col for col, key, _ in label_map if key in _POINT_DEPTH_ALIASES]

    id_candidates = matches.get("bh_id", [])
    top_candidates = matches.get("top_depth", [])
    bottom_candidates = matches.get("bottom_depth", [])
    final_candidates = matches.get("final_depth", [])

    role: ProjectRole = "unknown"
    candidate_roles: list[str] = []
    fragment: dict[str, object] | None = None

    def base_fragment() -> dict[str, object]:
        data: dict[str, object] = {"path": rel_path}
        if sheet != 0:
            data["sheet"] = sheet
        if encoding is not None and rel_path.lower().endswith(".csv"):
            data["encoding"] = encoding
        if header_row != 1:
            data["header_row"] = header_row
        if header_rows != 1:
            data["header_rows"] = header_rows
        return data

    if _looks_like_assay(header):
        role = "unknown"
        warnings.append("Possible assay table; excluded from project_check mapping.")
    else:
        kinds = _classify(field_set, sum(bool(text(v)) for v in header))
        if (
            {"bh_id", "top_depth", "bottom_depth"} <= field_set
            and rqd_cols
            and "lithology" not in field_set
        ):
            role = "rqd"
            candidate_roles = ["rqd"]
        elif (
            id_candidates
            and blow_cols
            and point_depth_cols
            and not (top_candidates or bottom_candidates or "lithology" in field_set)
            and "x" not in field_set
        ):
            role = "penetration_test"
            candidate_roles = ["penetration_test"]
        elif len(kinds) == 1:
            role = kinds[0]
            candidate_roles = [role]
        elif len(kinds) > 1:
            role = "unknown"
            candidate_roles = list(kinds)
            warnings.append("Conflicting table types: " + ", ".join(kinds))
        elif (
            id_candidates
            and final_candidates
            and not (
                top_candidates
                or bottom_candidates
                or "sample_id" in field_set
                or "dip" in field_set
                or "azimuth" in field_set
            )
            and not blow_cols
        ):
            # Minimal borehole collar table (e.g. bh_id + final_depth).
            role = "collar"
            candidate_roles = ["collar"]
        elif (
            (id_candidates or matches.get("well_id"))
            and water_cols
            and "time" not in field_set
            and not (top_candidates or bottom_candidates)
        ):
            role = "water"
            candidate_roles = ["water"]
        else:
            interval_roles = _interval_candidates(field_set, kinds)
            if interval_roles == ["samples"]:
                role = "samples"
                candidate_roles = ["samples"]
            elif interval_roles == ["strata", "samples"]:
                role = "interval_ambiguous"
                candidate_roles = ["strata", "samples"]
                warnings.append(
                    "Ambiguous three-column depth interval table (bh_id, top_depth, bottom_depth "
                    "without lithology, thickness or sample_id)."
                )
                confirmations.append(
                    f"{_table_ref(rel_path, sheet)}: confirm whether this depth-interval table "
                    "is strata, samples, or another track (filename is only a weak hint)."
                )

    if role == "collar":
        if len(id_candidates) == 1 and len(final_candidates) == 1:
            _check_metre_unit(final_candidates[0], ref, warnings, confirmations)
            fragment = {
                **base_fragment(),
                "id_col": id_candidates[0],
                "final_col": final_candidates[0],
            }
        else:
            confirmations.append(f"{ref}: confirm unique bh_id and final_depth columns.")
    elif role in {"strata", "samples", "interval_ambiguous"}:
        if len(id_candidates) == 1 and len(top_candidates) == 1 and len(bottom_candidates) == 1:
            _check_metre_unit(top_candidates[0], ref, warnings, confirmations)
            _check_metre_unit(bottom_candidates[0], ref, warnings, confirmations)
            fragment = {
                **base_fragment(),
                "id_col": id_candidates[0],
                "top_col": top_candidates[0],
                "bottom_col": bottom_candidates[0],
            }
        else:
            confirmations.append(
                f"{ref}: confirm unique bh_id, top_depth and bottom_depth columns."
            )
    elif role == "water":
        water_id_cols = id_candidates or matches.get("well_id", [])
        if len(water_id_cols) == 1 and len(water_cols) == 1:
            w_col = water_cols[0]
            w_key, w_unit = _label(w_col)
            fragment = {
                **base_fragment(),
                "id_col": water_id_cols[0],
                "depth_col": w_col,
            }
            if w_unit and w_unit not in {"m", "米"}:
                warnings.append(
                    f"Water column '{w_col}' has unit '{w_unit}'; project_check requires metres."
                )
                confirmations.append(
                    f"{_table_ref(rel_path, sheet)}: convert '{w_col}' to metres before running "
                    "project_check."
                )
            elif "depth" not in w_key and "埋深" not in w_col:
                confirmations.append(
                    f"{_table_ref(rel_path, sheet)}: confirm '{w_col}' is depth below collar "
                    "in metres (not elevation)."
                )
        else:
            confirmations.append(
                f"{_table_ref(rel_path, sheet)}: confirm unique borehole ID "
                "and water depth columns."
            )

    supported = role in {"collar", "strata", "samples", "water"}
    kept_cols = [str(c) for c in header[:100]]
    return DiscoveredTable(
        path=rel_path,
        sheet=sheet,
        header_row=header_row,
        header_rows=header_rows,
        columns=kept_cols,
        total_columns=len(header),
        role=role,
        candidate_roles=candidate_roles,
        project_check_supported=supported,
        mapping_fragment=fragment,
        filename_hint=_filename_hint(Path(rel_path)),
        evidence=sorted(
            field_set
            | ({"rqd"} if rqd_cols else set())
            | ({"blows"} if blow_cols else set())
            | ({"water_depth"} if water_cols else set())
        ),
        warnings=warnings,
        confirmations=confirmations,
    )


def _validate_manifest(
    root: Path,
    manifest: Project,
    *,
    warnings: list[str],
    confirmations: list[str],
) -> set[tuple[str, str | int]]:
    """Validate that a manifest satisfies all project_check structural, safety and unit rules."""
    if not (manifest.strata or manifest.samples or manifest.water):
        raise ValueError("Map at least one of strata, samples or water")
    resolved_refs: set[tuple[str, str | int]] = set()
    specs: list[tuple[str, Source, tuple[str, ...], tuple[str, ...]]] = [
        (
            "collar",
            manifest.collar,
            (manifest.collar.id_col, manifest.collar.final_col),
            (manifest.collar.final_col,),
        )
    ]
    if manifest.strata is not None:
        specs.append(
            (
                "strata",
                manifest.strata,
                (manifest.strata.id_col, manifest.strata.top_col, manifest.strata.bottom_col),
                (manifest.strata.top_col, manifest.strata.bottom_col),
            )
        )
    if manifest.samples is not None:
        specs.append(
            (
                "samples",
                manifest.samples,
                (manifest.samples.id_col, manifest.samples.top_col, manifest.samples.bottom_col),
                (manifest.samples.top_col, manifest.samples.bottom_col),
            )
        )
    if manifest.water is not None:
        specs.append(
            (
                "water",
                manifest.water,
                (manifest.water.id_col, manifest.water.depth_col),
                (manifest.water.depth_col,),
            )
        )
    for role, spec, cols, depth_cols in specs:
        relative = Path(spec.path)
        if relative.anchor or PureWindowsPath(spec.path).anchor or ".." in relative.parts:
            raise ValueError(f"{role}: expected a relative path inside the project")
        suffix = relative.suffix.lower()
        if suffix not in {".csv", ".xlsx"}:
            raise ValueError(f"{role}: expected a .csv or .xlsx file")
        if suffix == ".csv" and spec.sheet != 0:
            raise ValueError(f"{role}: CSV files have no worksheets")
        path = (root / relative).resolve()
        if not path.is_relative_to(root):
            raise ValueError(f"{role}: expected a relative path inside the project")
        if not path.is_file():
            raise FileNotFoundError(f"{role}: file not found ({spec.path})")
        notes: list[str] = []
        sheet_ref: str | int = 0
        if suffix == ".xlsx":
            book = openpyxl.load_workbook(path, read_only=True, data_only=True)
            try:
                sheet_ref = _worksheet(book, spec.sheet)
            finally:
                book.close()
        table = read_table(
            path,
            sheet_ref,
            spec.encoding,
            notes,
            header_row=spec.header_row,
            header_rows=spec.header_rows,
            keep_blank_csv=True,
        )
        if len(set(cols)) != len(cols) or any(
            not name.strip() or table.header.count(name) != 1 for name in cols
        ):
            raise ValueError(f"{role}: expected distinct, unique columns: {', '.join(cols)}")
        if role == "collar" and not any(any(map(text, row)) for row in table.rows):
            raise ValueError("Empty collar table")
        rel_posix = path.relative_to(root).as_posix()
        ref = _table_ref(rel_posix, sheet_ref)
        for dcol in depth_cols:
            _check_metre_unit(dcol, ref, warnings, confirmations)
        resolved_refs.add((rel_posix, sheet_ref))
    return resolved_refs


def discover_geology_project(
    project_dir: str | Path,
    *,
    max_files: int = 50,
    max_sheets_per_workbook: int = 20,
    source_encoding: str | None = None,
) -> ProjectDiscoveryReport:
    """Scan top-level CSV/XLSX files in one local folder without returning cell values.

    Never recurses into subdirectories or follows symlinks outside project_dir.
    Validates an existing project.json if present; otherwise classifies tables and
    builds a draft Project mapping only when roles are unambiguous.
    """
    if type(max_files) is not int or not 1 <= max_files <= 200:
        raise ValueError("max_files must be an integer between 1 and 200")
    if type(max_sheets_per_workbook) is not int or not 1 <= max_sheets_per_workbook <= 50:
        raise ValueError("max_sheets_per_workbook must be an integer between 1 and 50")

    root = Path(project_dir).resolve(strict=True)
    if not root.is_dir():
        raise NotADirectoryError(root)

    report = ProjectDiscoveryReport(project_dir=str(root), samples_included=False)
    table_files: list[Path] = []
    manifest_resolved_refs: set[tuple[str, str | int]] = set()

    for entry in sorted(root.iterdir(), key=lambda p: p.name.casefold()):
        if entry.is_symlink():
            try:
                resolved = entry.resolve(strict=True)
            except OSError:
                report.skipped_entries.append(f"{entry.name} (broken symlink)")
                continue
            if not resolved.is_relative_to(root):
                report.skipped_entries.append(f"{entry.name} (external symlink skipped)")
                continue
        if entry.is_dir():
            report.skipped_entries.append(f"{entry.name}/ (subdirectory not scanned)")
            continue
        if entry.name.casefold() == "project.json":
            report.has_manifest = True
            manifest_warnings: list[str] = []
            manifest_confirmations: list[str] = []
            try:
                manifest = Project.model_validate_json(entry.read_text(encoding="utf-8-sig"))
                manifest_resolved_refs = _validate_manifest(
                    root,
                    manifest,
                    warnings=manifest_warnings,
                    confirmations=manifest_confirmations,
                )
                report.manifest_valid = True
                report.draft_mapping = manifest
                report.warnings.extend(manifest_warnings)
                report.confirmations.extend(manifest_confirmations)
            except Exception as exc:
                safe_err = _safe_error_summary(exc)
                report.manifest_valid = False
                report.manifest_error = safe_err
                report.draft_mapping = None
                report.warnings.append(f"Existing project.json failed validation: {safe_err}")
                report.confirmations.append(
                    "Fix or replace invalid project.json before running project_check "
                    "(or pass an explicit mapping)."
                )
            continue
        if entry.suffix.lower() in {".csv", ".xlsx"}:
            table_files.append(entry)
        else:
            report.other_files.append(entry.name)

    if len(table_files) > max_files:
        report.truncated_files = len(table_files) - max_files
        report.warnings.append(
            f"Folder has {len(table_files)} table files; scanned first {max_files} "
            f"({report.truncated_files} omitted)."
        )
        table_files = table_files[:max_files]

    for path in table_files:
        report.scanned_files += 1
        rel = path.relative_to(root).as_posix()
        if path.suffix.lower() == ".csv":
            report.scanned_sheets += 1
            notes: list[str] = []
            try:
                header, start, height, _ = _header(path, 0, source_encoding, None, None, notes)
                report.tables.append(
                    _classify_project_table(rel, 0, header, start, height, source_encoding, notes)
                )
            except Exception as exc:
                report.warnings.append(f"{rel}: skipped ({_safe_error_summary(exc)})")
            continue

        try:
            book = openpyxl.load_workbook(path, read_only=True, data_only=True)
            try:
                titles = [ws.title for ws in book.worksheets]
            finally:
                book.close()
        except Exception as exc:
            report.warnings.append(f"{rel}: failed to open workbook ({_safe_error_summary(exc)})")
            continue

        if len(titles) > max_sheets_per_workbook:
            omitted = len(titles) - max_sheets_per_workbook
            report.truncated_sheets += omitted
            report.warnings.append(
                f"{rel}: workbook has {len(titles)} sheets; scanned first "
                f"{max_sheets_per_workbook} ({omitted} omitted)."
            )
            titles = titles[:max_sheets_per_workbook]

        for title in titles:
            report.scanned_sheets += 1
            notes = []
            try:
                header, start, height, active = _header(
                    path, title, source_encoding, None, None, notes
                )
                sheet_id: str | int = active if active is not None else title
                report.tables.append(
                    _classify_project_table(
                        rel, sheet_id, header, start, height, source_encoding, notes
                    )
                )
            except Exception as exc:
                report.warnings.append(f"{rel}::{title}: skipped ({_safe_error_summary(exc)})")

    # If a valid project.json exists, treat it as authoritative and report uncovered tables.
    if report.has_manifest and report.manifest_valid and report.draft_mapping is not None:
        for tbl in report.tables:
            if (tbl.path, tbl.sheet) not in manifest_resolved_refs:
                report.unmapped_tables.append(_table_ref(tbl.path, tbl.sheet))
        if report.truncated_files or report.truncated_sheets:
            report.confirmations.append(
                "Folder scan was truncated by max_files or max_sheets_per_workbook; "
                "unmapped_tables may be incomplete."
            )
        report.ready_for_project_check = len(report.confirmations) == 0
        return report

    # Without a valid manifest, synthesize a draft only when roles are unambiguous.
    by_role: dict[str, list[DiscoveredTable]] = {
        "collar": [],
        "strata": [],
        "samples": [],
        "water": [],
        "interval_ambiguous": [],
    }
    for tbl in report.tables:
        if tbl.role in by_role:
            by_role[tbl.role].append(tbl)
        report.confirmations.extend(tbl.confirmations)

    for role in ("collar", "strata", "samples", "water"):
        if len(by_role[role]) > 1:
            refs = [_table_ref(t.path, t.sheet) for t in by_role[role]]
            report.ambiguous_roles[role] = refs
            report.confirmations.append(
                f"Multiple {role} candidates found ({', '.join(refs)}). "
                "Choose one before running project_check."
            )
    if by_role["interval_ambiguous"]:
        refs = [_table_ref(t.path, t.sheet) for t in by_role["interval_ambiguous"]]
        report.ambiguous_roles["interval_ambiguous"] = refs

    if not by_role["collar"]:
        report.confirmations.append(
            "No collar table (bh_id + final_depth) was uniquely identified."
        )

    if report.truncated_files or report.truncated_sheets:
        report.confirmations.append(
            "Folder scan was truncated by max_files or max_sheets_per_workbook; "
            "raise limits before relying on an automatic project_check mapping."
        )

    can_build = (
        len(by_role["collar"]) == 1
        and by_role["collar"][0].mapping_fragment is not None
        and not report.ambiguous_roles
        and not report.truncated_files
        and not report.truncated_sheets
        and any(
            len(by_role[r]) == 1 and by_role[r][0].mapping_fragment is not None
            for r in ("strata", "samples", "water")
        )
    )
    mapped_tables: set[str] = set()
    if can_build:
        collar_tbl = by_role["collar"][0]
        assert collar_tbl.mapping_fragment is not None
        project_kwargs: dict[str, object] = {
            "collar": Collar.model_validate(collar_tbl.mapping_fragment)
        }
        mapped_tables.add(_table_ref(collar_tbl.path, collar_tbl.sheet))
        for role, cls in (("strata", Interval), ("samples", Interval), ("water", Water)):
            if len(by_role[role]) == 1 and by_role[role][0].mapping_fragment is not None:
                tbl = by_role[role][0]
                assert tbl.mapping_fragment is not None
                project_kwargs[role] = cls.model_validate(tbl.mapping_fragment)
                mapped_tables.add(_table_ref(tbl.path, tbl.sheet))
        report.draft_mapping = Project.model_validate(project_kwargs)
        draft_warnings: list[str] = []
        draft_confirmations: list[str] = []
        try:
            _validate_manifest(
                root,
                report.draft_mapping,
                warnings=draft_warnings,
                confirmations=draft_confirmations,
            )
        except Exception as exc:
            safe_err = _safe_error_summary(exc)
            report.warnings.append(f"Draft mapping failed project_check preflight: {safe_err}")
            report.confirmations.append(f"Fix table issue before running project_check: {safe_err}")
        for msg in draft_warnings:
            if msg not in report.warnings:
                report.warnings.append(msg)
        for msg in draft_confirmations:
            if msg not in report.confirmations:
                report.confirmations.append(msg)
        report.ready_for_project_check = len(report.confirmations) == 0
        if not report.ready_for_project_check:
            report.warnings.append(
                "Draft mapping generated, but confirmations remain before running project_check."
            )
    else:
        report.ready_for_project_check = False

    for tbl in report.tables:
        ref = _table_ref(tbl.path, tbl.sheet)
        if ref not in mapped_tables:
            report.unmapped_tables.append(ref)

    return report
