"""Read-only cross-table checks using explicit project-relative mappings."""

from collections import Counter, defaultdict
from collections.abc import Iterator
from pathlib import Path, PureWindowsPath
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..models import IssueLocation, QcIssue
from ..parsers._qc import (
    Findings,
    check_tolerance,
    fingerprint_request,
    issue_category,
    number,
    paginate_issues,
    read_table,
    text,
)
from .borehole import _continuity, _Interval


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    path: str
    sheet: str | int = 0
    encoding: str | None = None
    header_row: int = Field(default=1, ge=1)
    header_rows: int = Field(default=1, ge=1, le=5)
    id_col: str = "bh_id"


class Collar(Source):
    final_col: str = "final_depth"


class Interval(Source):
    top_col: str = "top_depth"
    bottom_col: str = "bottom_depth"


class Water(Source):
    depth_col: str = "water_depth_m"


class Project(BaseModel):
    model_config = ConfigDict(extra="forbid")
    collar: Collar
    strata: Interval | None = None
    samples: Interval | None = None
    water: Water | None = None


class ProjectIssue(QcIssue):
    path: str
    sheet: str | int
    column: str
    row_index: int
    source: str


class ProjectReport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rows: dict[str, int]
    error_count: int
    warning_count: int
    issue_counts: dict[str, int]
    issues: list[ProjectIssue]
    truncated: bool
    warnings: list[str]
    total_issues: int = 0
    offset: int = 0
    next_offset: int | None = None
    next_cursor: str | None = None
    dataset_fingerprint: str | None = None


def project_check(
    project_dir: str | Path,
    *,
    mapping: Project | None = None,
    depth_tolerance: float = 1e-4,
    detail_limit: int | None = None,
    offset: int = 0,
    cursor: str | None = None,
    issue_code: str | None = None,
    record_id: str | None = None,
) -> ProjectReport:
    """Join explicit CSV/XLSX sources by trimmed case-sensitive text ID, in metres."""
    check_tolerance("depth_tolerance", depth_tolerance)
    if detail_limit is not None and (type(detail_limit) is not int or detail_limit < 0):
        raise ValueError("detail_limit must be a nonnegative integer")
    root = Path(project_dir).resolve(strict=True)
    if mapping is None:
        manifest = (root / "project.json").resolve(strict=True)
        if not manifest.is_relative_to(root):
            raise ValueError("Manifest outside project")
        mapping = Project.model_validate_json(manifest.read_text(encoding="utf-8-sig"))
    if not (mapping.strata or mapping.samples or mapping.water):
        raise ValueError("Map at least one of strata, samples or water")
    counts: Counter[str] = Counter()
    rows: dict[str, int] = {}
    all_issues: list[ProjectIssue] = []
    warnings: list[str] = []
    errors = 0
    tol = depth_tolerance
    participating_paths: list[tuple[str, Path]] = []
    data_row_map: dict[tuple[str, int], int] = {}

    def records(
        role: str, spec: Source, *cols: str
    ) -> Iterator[tuple[int, str, dict[str, object]]]:
        """Keep CSV record numbers (including blanks) and Excel worksheet rows."""
        relative = Path(spec.path)
        if relative.anchor or PureWindowsPath(spec.path).anchor or ".." in relative.parts:
            raise ValueError(f"{role}: expected a relative path inside the project")
        if relative.suffix.lower() == ".csv" and spec.sheet != 0:
            raise ValueError(f"{role}: CSV files have no worksheets")
        path = (root / relative).resolve()
        if not path.is_relative_to(root):
            raise ValueError(f"{role}: expected a relative path inside the project")
        participating_paths.append((role, path))
        notes: list[str] = []
        table = read_table(
            path,
            spec.sheet,
            spec.encoding,
            notes,
            header_row=spec.header_row,
            header_rows=spec.header_rows,
            keep_blank_csv=True,
        )
        warnings.extend(f"{role}: {note}" for note in notes)
        table.validate(spec.id_col, *cols)
        rows[role] = 0
        for i, values in enumerate(table.rows, spec.header_row + spec.header_rows):
            if any(map(text, values)):
                rows[role] += 1
                data_row_map[(role, i)] = rows[role]
                row = dict(zip(table.header, values, strict=True))
                yield i, text(row[spec.id_col]), row
        if not rows[role]:
            if role == "collar":
                raise ValueError("Empty collar table")
            warnings.append(f"{role}: no data records")

    def add(
        role: str,
        spec: Source,
        i: int,
        bh: str,
        col: str,
        code: str,
        message: str,
        severity: Literal["error", "warning"] = "error",
    ) -> None:
        nonlocal errors
        counts[code] += 1
        errors += severity == "error"
        data_row = data_row_map.get((role, i))
        all_issues.append(
            ProjectIssue(
                source=role,
                path=spec.path,
                sheet=spec.sheet,
                row_index=i,
                record_id=bh or None,
                column=col,
                code=code,
                category=issue_category(code),
                message=message,
                severity=severity,
                location=IssueLocation(
                    source_file=spec.path,
                    sheet=spec.sheet,
                    source_row=i,
                    data_row=data_row,
                    column=col,
                    record_id=bh or None,
                ),
            )
        )

    collar = mapping.collar
    depths: dict[str, float | None] = {}
    indices: dict[str, int] = {}
    duplicates: set[str] = set()
    for i, bh, row in records("collar", collar, collar.final_col):
        depth = number(row[collar.final_col])
        if depth is None or depth <= 0:
            add(
                "collar",
                collar,
                i,
                bh,
                collar.final_col,
                "invalid_final_depth",
                "Supply a positive final depth in metres.",
            )
            depth = None
        if not bh:
            add("collar", collar, i, bh, collar.id_col, "missing_bh_id", "Supply the hole ID.")
        elif bh in indices:
            duplicates.add(bh)
            depths[bh] = None
            add(
                "collar",
                collar,
                i,
                bh,
                collar.id_col,
                "duplicate_borehole_id",
                f"Resolve duplicate of row {indices[bh]} before depth checks.",
            )
        else:
            indices[bh] = i
            depths[bh] = depth

    layers: dict[str, list[_Interval]] = defaultdict(list)
    seen: set[str] = set()
    for role, source in (
        ("strata", mapping.strata),
        ("samples", mapping.samples),
        ("water", mapping.water),
    ):
        if source is None:
            continue
        cols = (
            (source.depth_col,)
            if isinstance(source, Water)
            else (source.top_col, source.bottom_col)
        )
        for i, bh, row in records(role, source, *cols):
            final = depths.get(bh)
            if not bh:
                add(role, source, i, bh, source.id_col, "missing_bh_id", "Supply the hole ID.")
            elif bh not in indices:
                add(role, source, i, bh, source.id_col, "unknown_bh_id", "Check ID against collar.")
            elif bh in duplicates:
                add(
                    role,
                    source,
                    i,
                    bh,
                    source.id_col,
                    "ambiguous_bh_id",
                    "Resolve duplicate collars. Final depth check skipped.",
                )
            elif final is None:
                add(
                    role,
                    source,
                    i,
                    bh,
                    source.id_col,
                    "unverified_depth",
                    "Correct collar depth before comparing.",
                    "warning",
                )
            if isinstance(source, Water):
                level = number(row[source.depth_col])
                if level is None:
                    add(
                        role,
                        source,
                        i,
                        bh,
                        source.depth_col,
                        "invalid_water_depth",
                        "Supply finite depth to water in metres.",
                    )
                elif level < 0:
                    add(
                        role,
                        source,
                        i,
                        bh,
                        source.depth_col,
                        "water_above_collar",
                        "Confirm artesian conditions and reference datum.",
                        "warning",
                    )
                elif final is not None and level > final + tol:
                    add(
                        role,
                        source,
                        i,
                        bh,
                        source.depth_col,
                        "water_beyond_final",
                        f"Check water depth {level} m against final depth {final} m.",
                    )
                continue
            if role == "strata":
                seen.add(bh)
            top, bottom = number(row[source.top_col]), number(row[source.bottom_col])
            if top is None or top < 0:
                add(role, source, i, bh, source.top_col, "invalid_top", "Supply nonnegative depth.")
            if bottom is None or bottom <= 0 or (top is not None and bottom <= top):
                add(
                    role,
                    source,
                    i,
                    bh,
                    source.bottom_col,
                    "invalid_bottom",
                    "Supply a positive depth greater than the top.",
                )
            if final is not None:
                for col, value in ((source.bottom_col, bottom), (source.top_col, top)):
                    if value is not None and value > final + tol:
                        add(
                            role,
                            source,
                            i,
                            bh,
                            col,
                            f"{role}_beyond_final",
                            f"Check depth {value} m against final depth {final} m.",
                        )
                        break
            if (
                role == "strata"
                and bh
                and bh not in duplicates
                and top is not None
                and bottom is not None
                and 0 <= top < bottom
            ):
                layers[bh].append(_Interval(i, top, bottom))

    strata = mapping.strata
    if strata:
        for bh, i in indices.items():
            if bh not in seen and bh not in duplicates:
                add(
                    "collar",
                    collar,
                    i,
                    bh,
                    collar.id_col,
                    "collar_without_strata",
                    "Check for absent strata.",
                    "warning",
                )
        for bh, intervals in layers.items():
            findings = Findings()
            _continuity(bh, intervals, depths.get(bh), tol, findings)
            for issue in findings.issues:
                assert issue.row_index is not None
                col = (
                    strata.bottom_col if issue.code == "incomplete_final_depth" else strata.top_col
                )
                add(
                    "strata",
                    strata,
                    issue.row_index,
                    bh,
                    col,
                    issue.code,
                    issue.message,
                    issue.severity,
                )
    fingerprint = fingerprint_request(
        participating_paths,
        {
            "tool": "project_check",
            "mapping": mapping.model_dump(),
            "depth_tolerance": depth_tolerance,
        },
    )
    page, total_matching, effective_offset, _, next_offset, next_cursor = paginate_issues(
        all_issues,
        detail_limit=detail_limit,
        offset=offset,
        cursor=cursor,
        fingerprint=fingerprint,
        issue_code=issue_code,
        record_id=record_id,
    )
    return ProjectReport(
        rows=rows,
        error_count=errors,
        warning_count=counts.total() - errors,
        issue_counts=dict(counts),
        issues=page,
        truncated=effective_offset + len(page) < total_matching,
        warnings=warnings,
        total_issues=total_matching,
        offset=effective_offset,
        next_offset=next_offset,
        next_cursor=next_cursor,
        dataset_fingerprint=fingerprint,
    )
