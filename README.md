# cn-geo-bridge

[![CI](https://github.com/yukixiao58-collab/cn-geo-bridge/actions/workflows/ci.yml/badge.svg)](https://github.com/yukixiao58-collab/cn-geo-bridge/actions/workflows/ci.yml)
[![PyPI version](https://img.shields.io/pypi/v/cn-geo-bridge.svg)](https://pypi.org/project/cn-geo-bridge/)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

用于中国测绘与地质数据的本地命令行工具和 MCP 服务。默认无需模型，结果以 JSON 返回。  
Local CLI and MCP server for Chinese survey and geology data. All four tools work without a model and return JSON reports.

| MCP | CLI | 功能 / Purpose |
| --- | --- | --- |
| `clean_dirty_coords` | `clean-coords` | 单值或 CSV/XLSX 经纬度清洗。Parse DD, DM and DMS into decimal degrees. |
| `cass_dat_bridge` | `cass-bridge` | 南方 CASS DAT 与 CSV/GPKG 双向转换。Headerless DAT uses `ID,,E,N,Z` for empty codes. |
| `fix_cn_encoding` | `fix-encoding` | 修复 CSV/SHP 中文编码。Export UTF-8 CSV or GeoPackage (default for SHP). |
| `crs_preflight_check` | `crs-check` | 预检 CSV、XLSX、DAT、GPKG、SHP 的带号与偏移风险。Inspect zone prefixes, CRS evidence and GCJ-02/BD-09 risks. |

## 快速开始 / Quickstart

安装 Python 3.11+ 和 uv，在项目根目录运行。首次安装需要下载依赖。  
Use Python 3.11+ and uv. Run from the project root. Initial setup downloads dependencies.

```sh
uv sync
uv run pytest
uv run cn-geo-bridge --help
uv run cn-geo-bridge clean-coords --raw "东经104度23分45.2秒"
uv run cn-geo-bridge clean-coords sample_data/dirty_coords_sample.csv output/clean.csv
uv run cn-geo-bridge clean-coords sample_data/messy_coords_sample.xlsx output/clean.xlsx --sheet "测点"
uv run cn-geo-bridge cass-bridge sample_data/cass_points_sample.dat output/points.csv
uv run cn-geo-bridge cass-bridge output/points.csv output/points.dat
uv run cn-geo-bridge fix-encoding sample_data/gbk_survey_points.csv output/utf8.csv
uv run cn-geo-bridge crs-check sample_data/cgcs2000_zone35_sample.csv --x-col E --y-col N
uv run cn-geo-bridge crs-check sample_data/crs_preflight_sample.xlsx --sheet Zone35
```

单值示例得到 `104.39588889`。两个清洗样例各有一行故意出错。批量命令成功后仍需查看 `failed_rows`、`failed_records` 或 `blocking_issues`。  
The single value yields `104.39588889`. Each coordinate table includes one intentional failure. A completed report can contain rejected rows or CRS blockers. Check the fields above. Invalid single values return exit code 1 with JSON.

## MCP 客户端 / MCP clients

在 Claude Desktop、Cursor 或 T3 Code 中选择一种 stdio 配置。替换项目绝对路径，确保客户端能找到 uv。工具调用建议使用绝对文件路径。  
Choose one stdio configuration for Claude Desktop, Cursor or T3 Code. Replace the checkout path and make uv available on the client's PATH. Use absolute data paths. For clients with a server form, enter the same command and arguments.

**uvx** 直接从 PyPI 零安装运行，无需克隆仓库。Runs directly from PyPI with no manual clone or install:

```json
{
  "mcpServers": {
    "cn-geo-bridge": {
      "command": "uvx",
      "args": ["cn-geo-bridge", "mcp"]
    }
  }
}
```

也可以在命令行直接零安装体验 / Try the CLI directly without installing:

```sh
uvx cn-geo-bridge clean-coords --raw "东经104度23分45.2秒"
```

**uv run** 使用本地克隆仓库与锁文件（请将路径替换为你的本地目录）。Uses a local checkout and lockfile:

```json
{
  "mcpServers": {
    "cn-geo-bridge": {
      "command": "uv",
      "args": ["--directory", "/path/to/cn-geo-bridge", "run", "cn-geo-bridge", "mcp"]
    }
  }
}
```

### 对话示例 / Example requests

以下示例假设客户端已知样例目录和输出目录的绝对路径。Give the client absolute paths to your sample and output directories first.

1. 把 `messy_coords_sample.xlsx` 的“测点”表清洗到新的 `clean.csv`。不要调用模型。列出失败点号和原因，有省略行就告诉我。<br>
   Clean the 测点 sheet in `messy_coords_sample.xlsx` into a new `clean.csv` with fallback off. List failed point IDs and reasons, and tell me if the preview omits rows.
2. 只读预检 `crs_preflight_sample.xlsx` 的 Zone35 表，先读 E 再读 N。报告带号、警告和缺失的坐标系依据，不要猜测源坐标系。<br>
   Check the Zone35 sheet of `crs_preflight_sample.xlsx` in E,N order. Report the zone, warnings and missing evidence. Leave the source CRS unset unless documented.
3. 把 `cass_points_sample.dat` 严格转换为新的 `points.csv`，再预检输出的 E、N 列。告诉我转换点数和还需确认的投影信息。<br>
   Convert `cass_points_sample.dat` in strict mode to a new `points.csv`, then preflight its E,N columns. Report the point count and any projection details I still need to confirm.

`crs-check --sheet` 与 MCP `crs_preflight_check` 的 `sheet_name` 支持表名或从 0 开始的序号，默认第一张表。CSV/XLSX 默认读取 `lon,lat`，缺少该组合时尝试 `E,N`。若测量表中 X 为北坐标、Y 为东坐标，请用 `--x-col Y --y-col X`。<br>
Select one XLSX sheet by name or zero-based index (default 0). Use numeric coordinates in longitude/Easting then latitude/Northing order. CSV/XLSX headers default to `lon,lat` with an `E,N` fallback. For survey X=Northing and Y=Easting, set `x_col="Y"` and `y_col="X"`. Check `warnings` and `blocking_issues` before relying on `ready_for_reprojection`.

四个工具都提供安全提示和结构化输出模式。预检只读，三个导出工具可在确认后覆盖独立目标文件，仅坐标清洗可选调用模型。<br>
All four tools publish MCP safety annotations and typed JSON output schemas. Preflight is read-only. Confirm before replacing any export. Only coordinate cleaning offers optional model access. Client hints do not enforce consent.

## 可选本地转写 / Optional local transcription

1. 安装 Ollama，启动本地服务并下载模型。Start Ollama and run `ollama pull qwen2.5:7b` once before working offline.
2. 如需定制，将 [.env.example](.env.example) 复制为工作目录的 `.env`，保留已有配置。Copy the template to the process working directory if needed. For uvx, set the variables in the client's server environment if its working directory differs.
3. 仅在需要时启用 `--llm-fallback` 或 MCP 参数 `use_llm_fallback=true`。Opt in per call.

```sh
uv run cn-geo-bridge clean-coords --llm-fallback --raw "东经一百零四度二十三分四十五点二秒"
```

默认值 / Defaults: `http://localhost:11434/v1`, `ollama`, `qwen2.5:7b`.  
优先级从高到低 / Highest priority first:

1. `--llm-base-url`, `--llm-api-key`, `--llm-model`
2. 进程环境变量 / process environment
3. 工作目录的 `.env` / working-directory file
4. 默认值 / built-in defaults

同一来源中 `CN_GEO_LLM_BASE_URL`、`CN_GEO_LLM_API_KEY`、`CN_GEO_LLM_MODEL` 优先于对应的 `OPENAI_*`。保密数据请先核实实际端点。  
Within each source, project variables take priority over `OPENAI_BASE_URL`, `OPENAI_API_KEY` and `OPENAI_MODEL`. Check inherited variables before enabling fallback on confidential data. A remote endpoint receives unrecognized coordinate text. Keep secrets out of command history and version control.

## 安全与边界 / Safety and limits

- 原件只读。重复运行请换新文件名，确认后才能使用 `--overwrite` 或 `overwrite=true`。Inputs stay read-only. Replacement applies to a separate output, including the entire destination GeoPackage.
- Python 先解析，模型只转写无法识别的文本。数值计算和校验始终由 Python 完成。Python validates and computes every coordinate. Review transcriptions against the original because a plausible but incorrect value can pass range checks.
- 预检不重投影，也不纠偏。重投影须提供明确的坐标系依据。北京54、西安80七参数转换不在 MVP 范围内。Preflight reports risks only. Reprojection requires documented CRS justification. Beijing54/Xi'an80 seven-parameter transformations are out of scope.

详见 [安全与隐私 / Security](SECURITY.md)、[贡献指南 / Contributing](CONTRIBUTING.md)、[验证记录 / Validation](VALIDATION.md) 与 [变更日志 / Changelog](CHANGELOG.md)。

## 0.2.0 批量处理说明 / Batch safeguards

- CSV 列数不齐或引号损坏时，清洗会停止并保留已有目标文件。经纬度及 CASS 各字段必须分别映射。CSV cleaning stages writes and rejects ragged rows. Map each coordinate to a distinct column.
- MCP 的 `clean_dirty_coords`、`cass_dat_bridge` 默认仅返回前 50 行或前 50 个错误。可设 `detail_limit` 为 0–500。总数和文件内容不受限制。Check `omitted_rows` or `omitted_errors` for truncation. CLI reports retain full details.
- 编码同时可解读为 UTF-8 和 GB18030 时，请检查 `warnings`。自动模式仍优先 UTF-8，已知 GBK 来源请指定 `--source-encoding gbk`。Ambiguous bytes can produce incorrect text. Verify the source encoding before using the export.
- 文件 CRS 与声明冲突、未知投影模式或非二维 CRS 会阻止重投影。预检无法证明坐标系正确。Verify the survey metadata even when preflight passes.
