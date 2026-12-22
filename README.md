# cn-geo-bridge

[![CI](https://github.com/yukixiao58-collab/cn-geo-bridge/actions/workflows/ci.yml/badge.svg)](https://github.com/yukixiao58-collab/cn-geo-bridge/actions/workflows/ci.yml)
[![PyPI version](https://img.shields.io/pypi/v/cn-geo-bridge.svg)](https://pypi.org/project/cn-geo-bridge/)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![License: AGPL-3.0-only](https://img.shields.io/badge/License-AGPL%20v3-blue.svg)](LICENSE)
[![M8ven Score](https://m8ven.ai/badge/mcp/yukixiao58-collab/cn-geo-bridge)](https://m8ven.ai/mcp/yukixiao58-collab/cn-geo-bridge?s=readme)
[![Glama MCP Server](https://glama.ai/mcp/servers/yukixiao58-collab/cn-geo-bridge/badges/score.svg)](https://glama.ai/mcp/servers/yukixiao58-collab/cn-geo-bridge)
[![Listed on mcpservers.org](https://mcpservers.org/badge.svg)](https://mcpservers.org/servers/yukixiao58-collab/cn-geo-bridge)

用于中国测绘与地质数据的本地命令行工具和 MCP 服务。默认无需模型，结果以 JSON 返回。  
Local CLI and MCP server for Chinese survey, GIS, hydrogeology and engineering-geology data. All sixteen tools work without a model and return JSON reports.

> 在线查看与评分 / Directory listings: [Glama MCP Server](https://glama.ai/mcp/servers/yukixiao58-collab/cn-geo-bridge)（可在线浏览工具列表、查看质量评分并用 [MCP Inspector](https://glama.ai/mcp/inspector) 预览）· [mcpservers.org](https://mcpservers.org/servers/yukixiao58-collab/cn-geo-bridge) · [魔搭 MCP 广场](https://modelscope.cn/mcp/servers/Yuk1111/cn-geo-bridge)

| MCP | CLI | 功能 / Purpose |
| --- | --- | --- |
| `clean_dirty_coords` | `clean-coords` | 单值或 CSV/XLSX 经纬度清洗。Parse DD, DM and DMS into decimal degrees. |
| `cass_dat_bridge` | `cass-bridge` | 南方 CASS DAT 与 CSV/GPKG 双向转换。Headerless DAT uses `ID,,E,N,Z` for empty codes. |
| `fix_cn_encoding` | `fix-encoding` | 修复 CSV/SHP 中文编码。Export UTF-8 CSV or GeoPackage (default for SHP). |
| `crs_preflight_check` | `crs-check` | 预检 CSV、XLSX、DAT、GPKG、SHP 的带号与偏移风险。Inspect zone prefixes, CRS evidence and GCJ-02/BD-09 risks. |
| `inspect_table` | `inspect-table` | 只读查看表头、空值、工作表和图层。Preview CSV, XLSX, CASS DAT, GPKG or SHP and suggest ID, coordinate and depth fields. |
| `reproject_coords` | `reproject` | 预检后另存重投影结果。Transform CSV, XLSX or one GPKG layer and measure round-trip error. MCP also accepts pairs. |
| `detect_geology_table` | `detect-geology-table` | 识别孔口、分层、土工、抽水和测点表。Detect a CSV/XLSX table type. |
| `suggest_column_mapping` | `suggest-column-mapping` | 推荐质检参数、单位和待确认列。Suggest QC columns and flag ambiguities. |
| `survey_point_qc` | `survey-qc` | 测点质检。Check survey IDs, nearby XY, axis order, elevation and bounds in CSV, XLSX, CASS DAT or GPKG. |
| `coord_compare` | `coord-compare` | 两期坐标成果对比。Compare two CSV/XLSX/DAT/GPKG epochs by unique textual ID with deltas, RMSE and tolerance checks. |
| `borehole_strata_check` | `borehole-check` | 钻孔分层质检。Check CSV/XLSX intervals, optional collars, final depths and layer elevations. |
| `pumping_test_check` | `pumping-check` | 抽水/水位试验质检。Check elapsed/datetime monotonicity, drawdown ($H_0-H$ or $D-D_0$), discharge and unit-mix risks. |
| `geotech_lab_check` | `geotech-check` | 土工试验物理边界质检。Check moisture, Atterberg limits (incl. NP), saturation, void ratio, Gs, densities and sample depth. |
| `discover_geology_project` | `discover-project` | 只读扫描项目文件夹、识别表角色并生成联检草案。Scan a local folder (no cell values) and draft a `project_check` mapping. |
| `project_check` | `project-check` | 项目多表联检。Join collar, strata, sample intervals and water levels. |
| `borehole_log` | `borehole-log` | 单孔 SVG 柱状图。Draw one measured-depth log to a new file. |

## 钻孔柱状图 / Borehole log (v1.3.0)

```sh
uv run cn-geo-bridge borehole-log sample_data/log.csv output/ZK-01.svg --bh-id ZK-01
uv run cn-geo-bridge borehole-log layers.xlsx output/ZK-02.svg --bh-id ZK-02 --sheet 分层 --header-row 2 --bh-id-col 孔号 --top-depth-col 起深 --bottom-depth-col 止深 --lithology-col 岩性
```

[查看示例图](sample_data/log.svg) · [示例数据](sample_data/log.csv)

按孔号选取一个钻孔，按起深排序。深度为沿孔实测深度（米），记录底深为所选孔最深层底。缺段与岩性空白分别标记。重叠、非正层厚和无效深度会阻止出图。仅新建 SVG，重复运行请更换输出路径。图案按本孔岩性首次出现顺序分配，超过六种会重复。仅供核对资料，不代表标准地质图例或固定印刷比例。

Python: `borehole_log("sample_data/log.csv", "new.svg", "ZK-01")`. MCP profiles
`hydrogeo` and `all` expose the same tool. Input columns default to `bh_id`,
`top_depth`, `bottom_depth`, `lithology`. Use text IDs, a single unmerged
row per bed, and metre depths from 0 to 100000 with at most six decimal
places. Confirm units before drawing. The log stops at the last recorded bed.
Use project checks separately to compare against collar final depth.

### 国内工程柱状图草稿 / Chinese engineering draft

[PNG 预览](sample_data/engineering/draft-96.png) · [工程模板样图](sample_data/engineering/draft.svg) · [配置](sample_data/engineering/draft.json) · [孔口表](sample_data/engineering/collar.csv) · [分层表](sample_data/engineering/strata.csv)

```sh
uv run cn-geo-bridge borehole-log sample_data/engineering/strata.csv output/new-draft.svg --bh-id ZK-01 --engineering sample_data/engineering/draft.json
```

不传 `--engineering` 时仍使用简洁图。MCP 的 `engineering` 接受同一 JSON 对象。Python 可使用 `EngineeringLog.model_validate_json(...)` 构造参数。

- 工程模板按孔号匹配唯一孔口记录。`collar.path` 相对于分层文件所在目录。默认坐标列为 X、Y，缺少时将对应的 `x_col`、`y_col` 设为 null。确认坐标轴及高程基准一致，坐标、标高及孔深用米，孔径用毫米。孔深与最深层底不一致会拒绝出图。
- 仅在确认直孔、深度从孔口起算时设置 `vertical: true`。其他情况不计算层底标高。层号、年代成因和描述按指定列原文显示。按岩性名称配置 `legend`，可用 dots、dash、gravel、cross、diagonal、brick。未映射留白，交叉斜线表示缺段。样例花纹仅作示意。
- A4 或 A3 单页，默认纵向，沿孔比例分母可选 100、200、500。岩性柱和观测位置按比例，右侧描述行通过引线对齐。若超出单页容量会停止。打印时选实际尺寸 100%，关闭适应页面。草稿仅供复核，不能直接作为审定图。
- 两种模式均检查缺孔号的分层行。Excel 仅在确认合并区域有效后使用 `--fill-merged-data`。公式需预先缓存结果。纯数字表名用 `--sheet-name 001`，按序号用 `--sheet-index 0`。MCP 和 Python 分别使用字符串或整数作为 `sheet_name`。

### 观测资料联动 / Observation tracks (v1.3.1)

[查看横向五栏样图](sample_data/engineering/linked.png) · [SVG](sample_data/engineering/linked.svg) · [配置](sample_data/engineering/linked.json)

```sh
uv run cn-geo-bridge borehole-log sample_data/engineering/strata.csv output/linked-new.svg --bh-id ZK-01 --engineering sample_data/engineering/linked.json
```

在工程配置中按需加入以下对象。每项填写相对于分层表目录的 `path`。支持 CSV 或 XLSX，可通过 `sheet`、`header_row`、`header_rows`、`encoding` 和 `id_col` 分别映射工作表、表头、编码和孔号（默认 bh_id）。按文本孔号精确关联，保留前导零。每栏只读取一个来源。

| 配置项 | 默认列 | 说明 |
| --- | --- | --- |
| [water](sample_data/engineering/water.csv) | water_depth_m, kind | 从孔口向下的埋深及初见、稳定等类别。可加 date_col。只支持已确认直孔及非负埋深 |
| [samples](sample_data/engineering/samples.csv) | top_depth, bottom_depth, sample_id | 取样区间和样号 |
| [spt](sample_data/engineering/spt.csv) | depth_m, blows | 标贯测点和原表非负整数击数 |
| [dpt](sample_data/engineering/dpt.csv) | depth_m, blows | 动探另需填 method，同一栏只放一种试验方法 |
| [rqd](sample_data/engineering/rqd.csv) | top_depth, bottom_depth, rqd_pct | 岩芯区间及已计算的 RQD。XLSX 必须声明 unit，CSV 默认为 percent |

RQD 按单元格底层数值声明单位。Excel 百分比单元格显示 75%、存储 0.75 时，使用 `"unit": "fraction"`（0–1）。普通数值 75 表示 75% 时，使用 `"unit": "percent"`（0–100）。同一列不可混用两种单位。

列名通过 depth_col、kind_col、top_col、bottom_col、sample_col、blows_col、percent_col 指定。核对深度基准和单位后使用。观测深度以米计，最多 12 位小数，分层深度仍为 6 位。原位测试仅展示输入击数，不做修正或拒锤换算。区间应有正厚度，同栏内不得重叠。缺孔号、越界或版面不足会阻止出图。未匹配时标记无记录，并返回 warnings 和各栏 track_counts。图面标记对应真实位置，文字按需错开。

For all five tracks use A3 with `landscape: true`. A4 portrait fits one additional track. Only single-page drafts are supported. Dense series or long labels can exceed capacity. Use separate sheets for different tests. The same engineering JSON object works with MCP and Python.

## 项目发现与联检 / Project discovery & checks (v1.2.0 – v1.4.0)

当文件夹还没有 `project.json` 时，先运行只读项目预检（仅扫描顶层 CSV/XLSX、不递归、不跟随外部链接、绝不返回业务单元格原文）。角色明确时直接产出可传给 `project_check` 的 `draft_mapping`；遇到三列区间表（无法区分地层或取样）或水位单位/基准不明时，会列出 `confirmations` 等待确认。

```sh
uv run cn-geo-bridge discover-project sample_data/engineering
uv run cn-geo-bridge project-check sample_data/project
uvx cn-geo-bridge@1.4.0 project-check ./my_project --detail-limit 20
```

若已编写 [project.json 示例](sample_data/project/project.json)，`discover-project` 会先校验清单再报告未覆盖文件。孔口表必填，另选至少一种明细表。先确认单位为米、深度基准一致、孔号存为文本。工具不会自动猜测文件角色或改写原表。

示例返回 4 个错误和 3 个警告。按 `path`、`sheet`、`row_index`、`column` 定位，结合孔号、问题代码和建议复核。CSV 行号按记录计数（含表头和空行），Excel 按工作表行号计数，均从 1 开始。负水位埋深提示核实承压自流或基准。取样只支持有厚度的区间，不支持点样。

Custom mapping example for a single workbook:

```json
{
  "collar": {"path":"site.xlsx","sheet":"钻孔","id_col":"孔号","final_col":"终孔深度"},
  "strata": {"path":"site.xlsx","sheet":"分层","id_col":"孔号","top_col":"层顶","bottom_col":"层底"},
  "samples": {"path":"site.xlsx","sheet":"取样","id_col":"孔号","top_col":"起深","bottom_col":"止深"},
  "water": {"path":"site.xlsx","sheet":"水位","id_col":"孔号","depth_col":"埋深"}
}
```

Each source accepts `header_row` (1-based), `header_rows` (1–5), CSV `encoding` or XLSX `sheet` (name or zero-based index). Use `project_check(project_dir)` in Python or MCP with a UTF-8 project.json, or supply `mapping` directly (Python uses `Project.model_validate(...)`). Compare only depths in metres on a common axis and datum. Do not compare water elevations or vertical levels to inclined downhole lengths. IDs are trimmed and case-sensitive. Duplicate collars block final-depth joins. The default tolerance is 0.0001 m. CLI prints full JSON by default. MCP returns 50 issues by default, up to 500. Counts cover all findings. Check `warnings` separately for input notes.

## 表格识别 / Table recognition (v1.1.0)

在项目根目录使用示例数据运行以下命令。Run these examples from the project root.

```sh
uv run cn-geo-bridge detect-geology-table sample_data/lizheng_geotech_sample.xlsx
uv run cn-geo-bridge suggest-column-mapping sample_data/recognition_ambiguous.csv
```

默认检查首张工作表前 15 行，自动识别可选单位行。可用 `--sheet`、`--header-row`、`--header-rows` 或 `--source-encoding` 指定输入布局。字段推荐会读取数据行，`checked_rows` 表示检查行数，`missing_rates` 按参数给出缺失比例（0–1）。全空列和已识别的不兼容单位列进入 `blocked`，不会自动换算。请先处理 `blocked`、`ambiguous`、`omitted_fields` 和 `confirmations`，再使用 `mapping`。孔口表需搭配分层表。工具只读取文件，不调用模型，不推断坐标系，不自动执行质检。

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
uv run cn-geo-bridge inspect-table sample_data/survey_axes.csv --preview-rows 2
uv run cn-geo-bridge inspect-table sample_data/crs_preflight_sample.xlsx --sheet Zone35
uv run cn-geo-bridge inspect-table sample_data/lizheng_geotech_sample.xlsx --header-row 3 --header-rows 2
uv run cn-geo-bridge survey-qc sample_data/lizheng_banner_survey.xlsx --header-row 3 --header-rows 2 --id-col 勘探点编号 --x-col "东坐标 (m)" --y-col "北坐标 (m)" --z-col "高程 (m)"
uv run cn-geo-bridge survey-qc sample_data/survey_qc_sample.csv --z-col Z
uv run cn-geo-bridge coord-compare sample_data/coord_compare_base.csv sample_data/coord_compare_new.csv --z-col Z
uv run cn-geo-bridge borehole-check sample_data/lizheng_strata_sample.csv --bh-id-col 勘探点编号 --top-depth-col "层顶深度(m)" --bottom-depth-col "层底深度(m)" --thickness-col "层厚(m)" --lithology-col 岩土名称
uv run cn-geo-bridge borehole-check sample_data/borehole_strata_sample.csv --collar-path sample_data/borehole_collar_sample.csv --lithology-col lithology --top-elev-col top_elev --bottom-elev-col bottom_elev
uv run cn-geo-bridge pumping-check sample_data/pumping_test_sample.csv --level-mode depth_to_water --level-col water_depth_m --well-id-col well_id --stage-col stage --static-level-col static_depth_m --drawdown-col drawdown_m --discharge-col discharge_m3h
uv run cn-geo-bridge geotech-check sample_data/lizheng_geotech_sample.xlsx --ratio-unit percent --header-row 3 --header-rows 2 --sample-id-col 试样编号 --bh-id-col 勘探点号 --depth-range-col "取土深度 (m)" --wet-density-col "天然密度 (g/cm3)" --unit-weight-col "重度 (kN/m3)" --moisture-col "含水率 (%)" --liquid-limit-col "液限 (%)" --plastic-limit-col "塑限 (%)" --void-ratio-col 孔隙比 --saturation-col "饱和度 (%)" --specific-gravity-col 比重 --collar sample_data/borehole_collar_sample.csv --collar-bh-id-col bh_id
uv run cn-geo-bridge reproject sample_data/survey_axes.csv output/degrees.csv --x-col Y --y-col X --source-crs EPSG:4523 --target-crs EPSG:4490 --justification "Synthetic sample uses CGCS2000 3-degree zone 35"
```

单值示例得到 `104.39588889`。两个清洗样例各有一行故意出错。批量命令成功后仍需查看 `failed_rows`、`failed_records` 或 `blocking_issues`。  
The single value yields `104.39588889`. Each coordinate table includes one intentional failure. A completed report can contain rejected rows or CRS blockers. Check the fields above. Invalid single values return exit code 1 with JSON.

### 先检查，再转换 / Inspect before transforming

`inspect-table` 默认预览 5 行，可用 `--no-samples`（MCP `include_samples=false`）开启保密无样值模式（同时省略 `preview_rows` 和各列 `sample_values`），并支持 `--max-columns`（默认 100）限制宽表返回列数。候选列只依据表头。<br>
The preview accepts 0–50 rows. Set `include_samples=false` (CLI `--no-samples`) for confidential tables so no cell values appear in previews or column samples, and tune `max_columns` (1–500, default 100) for wide tables. Check `warnings`, `candidate_columns`, `omitted_rows` and `omitted_columns`. Use `--source-encoding gbk` for known GBK input, `--sheet` for Excel or `--layer` for GeoPackage. Review conflicting sidecars or ambiguous text before exporting.

仅在确认原始资料的坐标系与轴顺序后使用 `reproject`。示例依据仅适用于合成样本。<br>
Use the justification above only for this synthetic example. For real work, provide evidence for both CRSs from project records. Supply the same input and output extension. CSV and XLSX retain the source columns and append `x_reproj,y_reproj` (change with `--out-x-col` and `--out-y-col`). Excel keeps the other sheets. GPKG transforms the geometry of one selected layer, defaulting to the first. The new file contains only that layer. Any blocker aborts the export.

查看 `max_roundtrip_error` 和 `source_units`。残差很小也不能证明坐标系选择正确。<br>
Check the maximum XY distance after inverse transformation in source units. A small residual measures numerical consistency. Always verify the CRS independently.

### 质检与标记导出 / QC and flagged tables

默认只读。下列命令另存带标记的测点表或分层表。孔口表的问题见 JSON。<br>
Both checks are strictly read-only when the output path is omitted. To review flags in a spreadsheet, supply a separate CSV or XLSX. These examples use synthetic data with deliberate errors.

```sh
uv run cn-geo-bridge survey-qc sample_data/survey_qc_sample.csv output/points_qc.xlsx --z-col Z --min-x 90 --max-x 105 --max-z 102
uv run cn-geo-bridge borehole-check sample_data/borehole_strata_sample.csv output/strata_qc.csv --collar sample_data/borehole_collar_sample.csv --collar-x-col X --collar-y-col Y --bottom-elev-col bottom_elev
```

- 测点 / Survey. Map `--id-col` and `--x-col`, `--y-col` in longitude/Easting first order. The default `lon,lat` falls back to `E,N`. Euclidean `--coord-tolerance` defaults to `1e-6` in input units. Bounds are inclusive. DAT checks `id,code,E,N,Z` automatically. GPKG uses geometry XY and optional attributes from `--layer`. Specify `--z-col` outside DAT for height checks.
- 钻孔 / Boreholes. The required fields default to `bh_id,top_depth,bottom_depth`. Depth increases downwards in metres. Use `--collar-elev-col` and `--final-depth-col` for metadata in a single table. A separate collar table recognizes `collar_elev` and `final_depth` by default. For two sheets use `borehole-check holes.xlsx --collar holes.xlsx --strata-sheet Layers --collar-sheet Collars`. Default depth and elevation tolerances are 0.0001 m and 0.01 m.
- 报告与高亮 / Reports & highlighting. Inspect `error_count`, `warning_count`, `issue_counts` and `issues` even on exit code 0. Each source has its own one-based data row numbers. The CLI returns all issues. MCP returns 50 by default with `detail_limit` from 0 to 500 and `omitted_issues` for the remainder. Exports retain row order and append `qc_status` and semicolon-separated `qc_issues`; pass `--highlight` (or `highlight=true` in MCP) to color `qc_status`/`qc_issues` cells in `.xlsx` exports (red for errors, amber for warnings). Collar findings appear only in JSON.

## MCP 客户端 / MCP clients

<a href="https://glama.ai/mcp/servers/yukixiao58-collab/cn-geo-bridge">
  <img width="380" height="200" src="https://glama.ai/mcp/servers/yukixiao58-collab/cn-geo-bridge/badge" alt="cn-geo-bridge MCP server" />
</a>

两个入口均支持 `--profile`，命令行参数优先于环境变量 `CN_GEO_MCP_PROFILE`，默认 `core`。<br>
An explicit flag on either launcher overrides `CN_GEO_MCP_PROFILE`. Use one profile per server. In the JSON below replace the last argument with the profile name you need.

| Profile | Tools | Scope |
| --- | ---: | --- |
| `core` | 8 | Default, first eight tools above |
| `gis` | 10 | Core plus `survey_point_qc` and `coord_compare` |
| `hydrogeo` | 14 | Core plus `borehole_strata_check`, `pumping_test_check`, `geotech_lab_check`, `discover_geology_project`, `project_check`, `borehole_log` |
| `all` | 16 | Core plus all GIS and hydrogeology QC tools |

```sh
uv run cn-geo-bridge mcp --profile gis
uv run cn-geo-bridge-mcp --profile hydrogeo
uv run cn-geo-bridge mcp --profile all
```

在 Claude Desktop、Cursor 或 T3 Code 中选择一种 stdio 配置。替换项目绝对路径，确保客户端能找到 uv。工具调用建议使用绝对文件路径。  
Choose one stdio configuration for Claude Desktop, Cursor or T3 Code. Replace the checkout path and make uv available on the client's PATH. Use absolute data paths. For clients with a server form, enter the same command and arguments.

**uvx** 直接从 PyPI 零安装运行，无需克隆仓库。Runs directly from PyPI with no manual clone or install:

```json
{
  "mcpServers": {
    "cn-geo-bridge": {
      "command": "uvx",
      "args": ["cn-geo-bridge@1.4.0", "mcp", "--profile", "all"]
    }
  }
}
```

也可以在命令行直接零安装体验 / Try the CLI directly. Replace the sample path with a local table if running outside the checkout.

```sh
uvx cn-geo-bridge@1.4.0 inspect-table sample_data/lizheng_geotech_sample.xlsx
uvx cn-geo-bridge@1.4.0 discover-project sample_data/engineering
uvx cn-geo-bridge@1.4.0 coord-compare sample_data/coord_compare_base.csv sample_data/coord_compare_new.csv --z-col Z
uvx cn-geo-bridge@1.4.0 pumping-check sample_data/pumping_test_sample.csv --level-mode depth_to_water --level-col water_depth_m --well-id-col well_id --stage-col stage --static-level-col static_depth_m --drawdown-col drawdown_m --discharge-col discharge_m3h
uvx cn-geo-bridge@1.4.0 geotech-check sample_data/lizheng_geotech_sample.xlsx --ratio-unit percent --header-row 3 --header-rows 2 --sample-id-col 试样编号 --depth-range-col "取土深度 (m)" --unit-weight-col "重度 (kN/m3)" --moisture-col "含水率 (%)"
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
4. 检查 `survey_axes.csv` 的候选列，再按 Y、X 顺序转换这份合成样本。<br>
   Inspect `survey_axes.csv` with `inspect_table`. This synthetic fixture uses CGCS2000 3-degree zone 35. Use `reproject_coords` with `x_col="Y"`, `y_col="X"`, EPSG:4523 to EPSG:4490 and a separate output CSV. Report counts and the maximum residual.
5. 只读检查 `survey_qc_sample.csv` 的重号、重坐标和高程，区分警告与错误。<br>
   With `gis` or `all`, run `survey_point_qc` on `survey_qc_sample.csv` with `z_col="Z"`. List conflicting and repeated IDs, near-coincident points and suspected axis swaps by row. Leave the output path unset.
6. 检查钻孔分层与孔口资料，列出缺层、重叠、标高不符和遗漏的孔号。<br>
   With `hydrogeo` or `all`, check `borehole_strata_sample.csv` against `borehole_collar_sample.csv` using `borehole_strata_check`. Map `top_elev` and `bottom_elev`. Report gaps, overlaps, elevation mismatches and unmatched IDs by source. Save strata flags to a new `layers_qc.xlsx`.

`crs-check --sheet` 与 MCP `crs_preflight_check` 的 `sheet_name` 支持表名或从 0 开始的序号，默认第一张表。CSV/XLSX 默认读取 `lon,lat`，缺少该组合时尝试 `E,N`。若测量表中 X 为北坐标、Y 为东坐标，请用 `--x-col Y --y-col X`。<br>
Select one XLSX sheet by name or zero-based index (default 0). Use numeric coordinates in longitude/Easting then latitude/Northing order. CSV/XLSX headers default to `lon,lat` with an `E,N` fallback. For survey X=Northing and Y=Easting, set `x_col="Y"` and `y_col="X"`. Check `warnings` and `blocking_issues` before relying on `ready_for_reprojection`.

MCP 参数示例 / Example arguments for `reproject_coords` using pairs (up to 500). For a file, replace `coords` with both `input_path` and `output_path`.

```json
{
  "coords": [[35500120.123, 3389010.456]],
  "source_crs": "EPSG:4523",
  "target_crs": "EPSG:4490",
  "crs_justification": "Synthetic Zone35 fixture with prefixed CGCS2000 Eastings"
}
```

全部十六个工具均发布 MCP 安全提示与结构化输出模式，握手返回实际包版本与当前 Profile 说明。所有布尔写开关（`overwrite`、`use_llm_fallback` 等）采用严格布尔校验。各质检工具附带统一 `location`（`source_file`、`sheet`、`source_row`、`data_row`、`column`、`record_id`）及 `category`，并支持无状态分页（`offset`、`cursor`、`issue_code`、`record_id`），输入变更时自动拒绝过期游标。<br>
All sixteen tools publish MCP safety annotations and typed JSON output schemas, with package version and profile-aware server instructions on initialize. Write and opt-in switches (`overwrite`, `use_llm_fallback`, `include_samples`, etc.) enforce strict booleans. QC reports attach unified `location` (`source_file`, `sheet`, `source_row`, `data_row`, `column`, `record_id`) and canonical `category`, and support stateless pagination (`offset`, `cursor`, `issue_code`, `record_id`) with stale-input detection. Inspection, discovery and preflight are read-only; five QC tools are read-only when `output_path` is omitted and support optional flagged exports. Only coordinate cleaning offers optional model access. Client hints do not enforce consent.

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

## 开源协议与商业授权 / License & Commercial Licensing

- **自 `v1.4.0` 起，本项目采用 GNU Affero General Public License v3.0 only（`AGPL-3.0-only`）开源协议**，完整条款见 [LICENSE](LICENSE)。
- 历史版本 `v1.3.1` 及更早版本保持其发布时的原 MIT 协议不变。
- **商业双授权 / Commercial Licensing**：如果你希望将本项目集成到闭源商业软件、私有化商业交付产品，或以商业在线服务形式对外提供并免除 AGPL-3.0 的源码公开义务，请通过 GitHub 仓库联系作者获取商业授权。  
  Starting from `v1.4.0`, this project is licensed under **AGPL-3.0-only** (see [LICENSE](LICENSE)); releases `v1.3.1` and earlier remain under their original MIT license. For proprietary integration, closed-source distribution, or commercial services without AGPL-3.0 copyleft obligations, please contact the author via the repository for a separate commercial license.
