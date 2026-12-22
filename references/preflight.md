# preflight.json：结构与判据

顶层只有三个键：

```json
{
  "file": "Fig2.pdf",
  "checks": {
    "format": {"required": "PDF", "measured": "PDF", "pass": true},
    "width_mm": {"required": 89, "measured": 88.98, "pass": true}
  },
  "all_pass": true
}
```

`checks` 是对象（dict），不是列表。每项只含 `required`、`measured`、`pass`；`pass` 为布尔，`all_pass` 等于所有项均为 `true`。`measured` 全部来自重新打开成品文件后的读取，不从要求 JSON 抄写。

## 必含键名

| 条件 | 必含键 | `required` 的写法 | `measured` 来源 |
|---|---|---|---|
| 所有格式 | `format` | 要求格式字符串 | 文件头魔数（TIFF `II*\0`/`MM\0*`、PDF `%PDF-`、EPS `%!PS…EPSF`） |
| 所有格式 | `width_mm` | 要求数值（mm） | TIFF：像素 ÷ XResolution × 25.4；PDF：MediaBox 宽 ÷ 72 × 25.4；EPS：HiResBoundingBox 宽 ÷ 72 × 25.4 |
| 所有格式 | `height_mm` | `"<= 240"` 形式 | 同上，取高 |
| 所有格式 | `file_size_mb` | `"<= 5"` 形式 | 实际字节数 ÷ 1048576 |
| TIFF | `dpi` | 要求数值 | TIFF X/YResolution 与 ResolutionUnit（cm 时 × 2.54） |
| TIFF | `color_mode` | `"RGB"` / `"CMYK"` / `"Grayscale"` | Pillow 解码模式 + TIFF Photometric |
| TIFF 且 `compression=="LZW"` | `compression` | `"LZW"` | TIFF Compression tag（5 = LZW） |
| PDF / EPS | `fonts` | `"embed"` / `"outline"` | PDF：PyMuPDF 字体列表、扩展名、Type3 标志、文字提取；EPS：`/FontType`、`/sfnts`、`%%IncludeResource`、`glyphshow/show` 文本算子 |
| PDF / EPS | `min_line_width_pt` | `">= 0.5"` 形式 | PDF：`page.get_drawings()` 中所有有描边的 path 的 `width` 最小值；EPS：`setlinewidth` 数值最小值 |
| PDF 且含嵌入位图 | `dpi` | 要求数值 | PyMuPDF：每个位图的像素宽高 ÷ 放置矩形的英寸尺寸，取最小有效 dpi |
| `transparency_allowed == false` | `transparency` | `"none"` | TIFF：alpha 通道/ExtraSamples；PDF：实际 `/ca`/`/CA` 与 `/SMask`；EPS：`setalpha`/`setopacityalpha` |

EPS 即使含位图也不要求 `dpi` 键（与 v2 键名清单一致），但导出器仍按 `dpi` 设置位图有效分辨率。

## 判定规则

- `format`：实测文件头与要求一致。
- `width_mm`：`|measured - required| <= 0.5`（mm）。
- `height_mm`：`measured <= max_height_mm`。导出器在 TIFF 中为像素取整留了不足 1 像素余量；EPS 同时兼顾整数 `%%BoundingBox`。
- `file_size_mb`：`bytes / 1048576 <= max_file_size_mb`。
- TIFF `dpi`：`|measured - required| <= 0.5`。
- TIFF `color_mode`：实测规范名严格等于要求。
- TIFF `compression`：仅 LZW 要求时检查，实测 `"LZW"`。
- PDF/EPS `fonts`：
  - `embed`：PDF 字体全部嵌入、无 Type3；PDF 有非空可提取文字或确实没有文字；EPS 字体为 Type 42 且无 `%%IncludeResource: font`，或确实没有文字。无文字时 `measured` 为 `"none (no text)"`，按不适用通过。
  - `outline`：PDF 无字体且文字提取为空；EPS 无 `/FontType` 且无 `glyphshow/show` 文本算子；`measured` 为 `"outline"`。
  - 嵌入字体 `measured` 为 `"TrueType"`（全部为 TrueType/Type0 CIDFontType2 时）或 `"embedded"`；未嵌入/Type3/不可提取为失败值。
- PDF `dpi`：所有嵌入位图的最小有效 dpi ≥ 要求值（留 0.5 dpi 浮点余量）。
- `min_line_width_pt`：实测最小描边 ≥ 要求值（留 0.005 pt 浮点余量）。
- `transparency`：`measured` 为 `"none"` 或 `"present"`；`false` 要求下只接受 `"none"`。

## 无法测量时

- 文件不存在/结构不可读：对应 `measured` 为 `null`、`pass` 为 `false`；整体 `all_pass` 为 `false`。
- 不加入“猜测通过”的检查；不在 `checks` 里添加未要求的键（例如 TIFF 的 `fonts` 或 EPS 的 `dpi`）。

## `result.json`

`export_artwork.py` 除 `preflight.json` 外还写 `result.json`：

- `case_id`、`status`（`complete`/`partial`/`failed`）、`file_path`、`preflight_path`、`result_path`、`all_pass`、`checks`、`preflight`；
- `measured`（格式、字节数、宽高、dpi、颜色/压缩、字体信息、透明度、最小线宽、位图数、页数）；
- `required`（规范化后的要求）、`applied`（实际应用尺寸/字体/线宽夹紧/轮廓/透明度处理）、`uncertainty`、`notes`、`environment`、`elapsed_sec`；
- 若发现 `output_contract`，把其中每个字段提升到顶层并在 `contract_fill` 记录映射；未识别字段用 `{"summary":…,"available_fields":…}` 兜底。

`status` 不是“猜分数”：`all_pass` 为真时为 `complete`，已产出但存在未通过项时为 `partial`，没有产出目标文件时为 `failed`。
