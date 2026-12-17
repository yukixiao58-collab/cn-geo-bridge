"""Detect Chinese text encodings and export separate UTF-8 datasets."""

import codecs
import csv
import warnings
from io import StringIO
from pathlib import Path

import chardet
import geopandas as gpd

from ..models import EncodingFixReport
from ._output import check_target, staged_output


def detect_chinese_encoding(raw_bytes: bytes) -> tuple[str, float]:
    """Prefer strict UTF-8, then check statistical guesses against the bytes."""
    if raw_bytes.startswith(codecs.BOM_UTF8):
        return "utf-8-sig", 1.0
    try:
        text = raw_bytes.decode("utf-8")
        if not text.isascii():
            try:
                alternative = raw_bytes.decode("gb18030")
            except UnicodeDecodeError:
                pass
            else:
                if alternative != text:
                    return "utf-8", 0.5
        return "utf-8", 1.0
    except UnicodeDecodeError:
        pass

    guess = chardet.detect(raw_bytes[: 1024 * 1024])
    name = (guess.get("encoding") or "").lower()
    confidence = float(guess.get("confidence") or 0)
    if name in {"big5", "big5hkscs", "cp950"}:
        try:
            raw_bytes.decode(name)
            return name, confidence
        except UnicodeDecodeError:
            pass
    if name in {"gb2312", "gbk", "gb18030"}:
        for candidate in (name, "gb18030"):
            try:
                raw_bytes.decode(candidate)
                return candidate, confidence
            except UnicodeDecodeError:
                continue

    # Short Chinese labels are often mistaken for single-byte Western text.
    try:
        text = raw_bytes.decode("gb18030")
        if any("\u4e00" <= char <= "\u9fff" for char in text):
            return "gb18030", 0.85
    except UnicodeDecodeError:
        pass
    if name:
        try:
            raw_bytes.decode(name)
            return name, confidence
        except (LookupError, UnicodeError):
            pass
    raise ValueError("Unable to detect a valid text encoding")


def _extract_dbf_text_bytes(dbf_path: Path) -> bytes:
    """Sample names and live character values without binary DBF metadata."""
    data = dbf_path.read_bytes()
    num_records = int.from_bytes(data[4:8], "little")
    header_len = int.from_bytes(data[8:10], "little")
    record_len = int.from_bytes(data[10:12], "little")
    if header_len < 33 or not record_len or header_len + num_records * record_len > len(data):
        raise ValueError("Invalid or truncated DBF table")

    parts: list[bytes] = []
    fields: list[slice] = []
    offset = 1  # deletion flag
    for pos in range(32, header_len, 32):
        if data[pos] == 0x0D:
            break
        if pos + 32 > header_len:
            raise ValueError("Incomplete DBF field descriptor")
        desc = data[pos : pos + 32]
        parts.append(desc[:11].split(b"\x00", 1)[0])
        end = offset + desc[16]
        if end > record_len:
            raise ValueError("DBF field exceeds record length")
        if desc[11:12] == b"C":
            fields.append(slice(offset, end))
        offset = end

    for index in range(num_records):
        start = header_len + index * record_len
        if data[start] != 0x2A:
            record = data[start : start + record_len]
            parts.extend(record[field].strip() for field in fields)
    return b"\n".join(parts)


def _sidecar(source: Path, suffix: str) -> Path:
    path = source.with_suffix(suffix)
    if not path.exists() and source.with_suffix(suffix.upper()).exists():
        return source.with_suffix(suffix.upper())
    return path


def _codec_name(label: str) -> str:
    """Compare common code page numbers and spelling aliases."""
    label = {"936": "gbk", "65001": "utf-8", "54936": "gb18030"}.get(label, label)
    try:
        return codecs.lookup(label).name
    except LookupError:
        return label.lower()


def _detect_source(
    source: Path, source_encoding: str | None, raw: bytes | None = None
) -> tuple[str, float, list[str]]:
    """Share text detection and DBF sidecar diagnostics across readers."""
    if source_encoding is None:
        if raw is None:
            raw = _extract_dbf_text_bytes(_sidecar(source, ".dbf"))
        encoding, confidence = detect_chinese_encoding(raw)
    else:
        encoding, confidence = source_encoding, 1.0

    notes: list[str] = []
    if source_encoding is None and encoding in {"big5", "big5hkscs", "cp950"}:
        notes.append(
            "Detected Big5-family text. Verify Chinese labels or set source_encoding explicitly."
        )
    if source_encoding is None and encoding == "utf-8" and confidence < 1:
        notes.append(
            "Ambiguous UTF-8 / GB18030 bytes. Verify output or set source_encoding explicitly."
        )
    if source.suffix.lower() == ".shp":
        cpg = _sidecar(source, ".cpg")
        if cpg.is_file():
            label = cpg.read_text(encoding="utf-8-sig", errors="replace").strip()
            if _codec_name(label) != _codec_name(encoding):
                notes.append(f".cpg declares {label}, using {encoding} for DBF text")
    return encoding, confidence, notes


def fix_cn_encoding(
    input_path: str | Path,
    output_path: str | Path | None = None,
    *,
    source_encoding: str | None = None,
    overwrite: bool = False,
    layer: str | None = None,
) -> EncodingFixReport:
    """Transcode CSV or export Shapefile attributes, preserving GPKG geometry."""
    source = Path(input_path)
    src = source.suffix.lower()
    if src not in {".csv", ".shp"}:
        raise ValueError("Expected .csv or .shp input")
    suffix = "_utf8.csv" if src == ".csv" else "_fixed.gpkg"
    target = source.with_name(source.stem + suffix) if output_path is None else Path(output_path)
    dst = target.suffix.lower()
    if dst == ".shp":
        raise ValueError("Use .gpkg to avoid SHP 10-character field truncation and encoding issues")
    if dst != ".csv" and not (src == ".shp" and dst == ".gpkg"):
        raise ValueError(f"Unsupported conversion: {src} to {dst}")

    companions = []
    if src == ".shp":
        companions = [_sidecar(source, ext) for ext in (".dbf", ".cpg", ".shx", ".prj")]
        dbf = companions[0]
        if not dbf.is_file():
            raise FileNotFoundError(dbf)
    check_target(target, overwrite, source, *companions)

    raw = source.read_bytes() if src == ".csv" else None
    encoding, confidence, notes = _detect_source(source, source_encoding, raw)
    if raw is not None:
        text = raw.decode(encoding).removeprefix("\ufeff")
        reader = csv.reader(StringIO(text, newline=""), strict=True)
        columns = next(reader, [])
        if not any(name.strip() for name in columns):
            raise ValueError("Expected a non-empty CSV header")
        rows = list(reader)
        count = len(rows)
    else:
        frame = gpd.read_file(source, engine="pyogrio", encoding=encoding)
        columns = [name for name in frame.columns if name != frame.geometry.name]
        count = len(frame)

    report = EncodingFixReport(
        input_path=str(source),
        output_path=str(target),
        input_format="csv" if src == ".csv" else "shp",
        output_format="csv" if dst == ".csv" else "gpkg",
        detected_encoding=encoding,
        confidence=confidence,
        row_count=count,
        column_names=columns,
        warnings=notes,
    )
    with staged_output(target, overwrite) as staged:
        if src == ".csv":
            with staged.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.writer(stream, lineterminator="\n")
                writer.writerow(columns)
                writer.writerows(rows)
        elif dst == ".csv":
            frame[columns].to_csv(staged, index=False, encoding="utf-8", lineterminator="\n")
        else:
            # A source FID is an attribute, not the new layer's primary key.
            names = {name.casefold() for name in columns}
            options = {}
            for key, default in (("FID", "fid"), ("GEOMETRY_NAME", "geom")):
                name = default
                while name in names:
                    name = "_" + name
                if name != default:
                    options[key] = name
            with warnings.catch_warnings():
                if frame.crs is None:
                    warnings.filterwarnings(
                        "ignore", message="'crs' was not provided.*", category=UserWarning
                    )
                frame.to_file(
                    staged,
                    driver="GPKG",
                    layer=layer or source.stem,
                    index=False,
                    engine="pyogrio",
                    layer_options=options,
                )
    return report
