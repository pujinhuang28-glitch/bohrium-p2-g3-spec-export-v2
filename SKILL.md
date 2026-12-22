---
name: spec-export-preflight
description: "科研图稿规范导出与文件检查：当任务给出 12字段技术要求 JSON 和提供 make_figure() 的 matplotlib 作图脚本，要求导出 TIFF/PDF/EPS、实测真实文件并产出 preflight.json 与 result.json 时使用；也适用于字体嵌入/转曲、透明度、线宽、DPI、物理尺寸与预检真实性核验。"
---

# 规范导出与文件检查（spec-export-preflight）

把「一份 v2技术要求 JSON+一个返回 matplotlib `Figure` 的作图脚本」变成：**按规范导出的 TIFF/PDF/EPS 成品** + **对实际文件字节逐项实测的 `preflight.json`** + **平台约定的 `result.json`**。

## 入口命令（先看这一节）

在本 Skill 根目录运行（脚本与同级依赖都在根目录，不在 `scripts/`）：

```bash
python -X utf8 export_artwork.py <要求.json> <作图脚本.py> <输出目录>
```

退出码：`0` = 目标文件已写出且报告已生成（**不代表全部通过**）；`1` = 硬失败（没有可用目标文件）；`2` = 命令行用法错误。可选 `--case-id`、`--case-file` 用于显式补 `case_id` / `output_contract`；`--self-test` 运行内置端到端自检；`--version` 打印版本。

## 先看什么

1. **`<输出目录>/preflight.json`**：先看 `all_pass`；逐项看 `checks` 这个 **dict** 中每个键的 `required` / `measured` / `pass`。`all_pass` 只有在所有 `pass` 都为 `true` 时才为 `true`。
2. **`<输出目录>/result.json`**：看 `status`（`complete` / `partial` / `failed`）、`uncertainty`、`notes`、`applied`、`elapsed_sec`，以及 `preflight` 的完整副本；需要 `case_id` / `output_contract` 时看顶层字段与 `contract_fill`。
3. **导出文件本身**：文件名必须等于 `file_name`；预检值来自重新读取文件，不要手工改报告里的数字。

`preflight.json` 的精确必含键：所有格式 `format`、`width_mm`、`height_mm`、`file_size_mb`；TIFF 加 `dpi`、`color_mode`，`compression=="LZW"` 时再加 `compression`；PDF/EPS 加 `fonts`、`min_line_width_pt`，PDF 含嵌入位图时再加 `dpi`；`transparency_allowed==false` 时加 `transparency`。详见 `references/preflight.md`。

## 何时使用

- 平台给出要求 JSON 与 `make_figure()` 作图脚本，要求导出并生成 `preflight.json` / `result.json`。
- 用户要求按指定物理宽度、高度上限、DPI、颜色模式、压缩、透明度、字体嵌入/转曲、最小线宽、文件大小上限导出 TIFF/PDF/EPS。
- 用户要求核对成品文件是否真的合规，而不是只看作图脚本里的参数。
- 不适用：重画图稿、改科学数据/文字/结论、用生图模型、需要 Ghostscript/Illustrator 等外部程序转换，或要求“验证某外部软件兼容性”的任务。

## 输入与输出

| 输入 | 说明 |
|---|---|
| 要求 JSON | 12 个字段；精确键名与语义见 `references/fields.md` |
| 作图脚本 | Python 文件，定义并返回 matplotlib `Figure` 的 `make_figure()`；图稿内容不归 Skill 改 |
| 输出目录 | `<file_name>`、`preflight.json`、`result.json` |

| 产物 | 内容 |
|---|---|
| `<file_name>` | TIFF / PDF / EPS；单页；PDF/EPS 的矢量内容不栅格化 |
| `preflight.json` | 仅 `file`、`checks`（dict）、`all_pass` |
| `result.json` | `case_id`、`status`、路径、实测摘要、`applied`、`uncertainty`、环境、合同字段 |

## 标准流程

### 第 1 步：读 12 字段并确认图稿脚本

读取 `journal, file_name, format, width_mm, max_height_mm, dpi, color_mode, compression, transparency_allowed, fonts, min_line_width_pt, max_file_size_mb`。确认作图脚本可导入、`make_figure()` 存在且返回 Figure。不要自行生成图稿或替换数据。

`format` 为 `TIFF` / `PDF` / `EPS`；`fonts` 仅 PDF/EPS 生效；`color_mode` / `compression` 仅 TIFF 生效；`min_line_width_pt` 仅 PDF/EPS 生效。

### 第 2 步：配置 rcParams 后调用 make_figure()

导出脚本会在调用 `make_figure()` **之前**设置：`savefig.bbox=None`、`pdf.fonttype=42`、`ps.fonttype=42`、字体回退链、最小线宽相关的 rcParams。它随后根据 `width_mm`、原图纵横比和 `max_height_mm` 设置物理尺寸；原尺寸改变且没有布局引擎时，用 `tight_layout()` 重排边距（不改变页面尺寸）。不要动图稿的数据、标题或科学内容。

### 第 3 步：执行导出

```bash
python -X utf8 export_artwork.py requirements.json figure.py out
```

主要处理：

- **TIFF**：以目标 dpi 真实光栅化，转 RGB / CMYK / Grayscale，按 `LZW` 或未压缩保存，写 dpi 标签。超过 1.6 亿像素会报错而不是 OOM。
- **PDF**：矢量内容保留；`embed` 使用 TrueType/Type0 嵌入；`outline` 把所有文字转成矢量路径；内嵌位图按 `dpi` 输出。
- **EPS**：`embed` 用 Type 42 嵌入；`outline` 无字体；修复 Matplotlib 3.11 在 EPS 中把 CJK/Arial 的 `glyphshow` 名写成字形索引的问题（否则 Ghostscript 会静默丢字）。
- **透明度**：`transparency_allowed=false` 时所有半透明颜色按白底拼合（`c_out = a*c + (1-a)*1.0`），不留 alpha/SMask/半透明 `/ca`/`/CA`；为 `true` 时本实现也导出不透明文件。
- **线宽**：把所有实际描边（含坐标轴、刻度、网格、误差棒、图例框、柱边、等高线、标记边、Annotation 箭头、文字 bbox）抬到 `min_line_width_pt + 0.02 pt`。
- **页面**：不传 `bbox_inches="tight"`；PDF/EPS 的 outline 坐标在 72 dpi 排版坐标下计算，避免页面被放大。

### 第 4 步：读报告并如实汇报

- `all_pass: true` 且 `status: complete`：全部要求项均有实测通过。
- `all_pass: false` / `status: partial`：逐项看 `pass: false` 的键；属于文件大小、颜色模式等真实不达标的，保留失败结果，不要通过改 dpi 标签、插值放大或伪造字段来“变绿”。
- `status: failed`：没有目标文件；`result.json` 的 `uncertainty` / `notes` 记录原因，退出码为 1。
- 对用户汇报：导出文件、格式、实测宽度/高度、DPI、颜色/压缩、字体方式、透明度、最小线宽、文件大小、`all_pass` 与失败项。没有做过的检查不要写。

### 第 5 步：独立复核

```bash
python -X utf8 preflight_artwork.py requirements.json out/Fig2.pdf --out out/preflight_recheck.json
```

该命令只读成品文件重测；退出码 `0` = 全部通过，`2` = 报告已生成但未全部通过，`1` = 输入/输出错误。其 `checks` 应与导出时报告一致。

## 判定规则摘要

- 宽：`|measured-width| <= 0.5 mm`；高：`measured <= max_height_mm`；文件大小：字节 ÷ 1048576 ≤ 上限。
- DPI：TIFF 标签与要求误差 ≤ 0.5；PDF 有嵌入位图时所有位图最小有效 dpi ≥ 要求值（0.5 dpi 余量）；EPS 无 `dpi` 预检键。
- 字体：`embed` = 可提取、全部嵌入、无 Type3；`outline` = 无字体且无可提取文字。无文字的图按不适用通过。
- 线宽：成品中最小描边 ≥ 要求值。
- 透明度：`false` 时必须实测为 `"none"`。
- 未知/未指定的要求项不生成检查；不编造 `measured`。

完整规则与实现细节见 `references/preflight.md`、`references/export-rules.md`。

## 环境与依赖

- 仅用 Python 标准库 + `matplotlib`、`numpy`、`Pillow`、`PyMuPDF`（`pymupdf` / `fitz`）、`pypdf`；不依赖 Ghostscript、Inkscape、ImageMagick 或网络。
- PyMuPDF 缺失时 PDF 可退回 pypdf/原始解析，但位图 DPI、字体/线宽测量能力会下降；不要声称做了没有测到的项。
- 先探测环境的只读命令：`python -X utf8 probe_environment.py --json`（可加 `--out env.json`）。
- 不写死本机路径；输入/输出路径均由运行时参数给出（平台约定 `/input`、`/app/output` 除外）。

## 硬规则

1. 所有 `measured` 必须来自对实际导出文件的读取；无法测量就写 `null` 并让 `pass=false`，不要伪造通过。
2. 不要手工改 `preflight.json` / `result.json` 把失败改成通过；不要删失败检查。
3. 不要用预制图、示意图或记忆中的图冒充 `make_figure()` 输出；不要修改图稿的数据/文字/科学结论。
4. 不要用改文件头 dpi、插值放大、重采样来假装更高分辨率；TIFF 的 dpi 必须是真实渲染像素 + 写入标签。
5. 不要在未实际运行的软件上声称“已验证兼容”；本 Skill 不声称做过 Photoshop/Illustrator 验证。
6. 不要把 `bbox_inches="tight"` 用于最终导出；它改变物理尺寸，并可能让 outline 页面爆炸。
7. 不要把 `transparency_allowed=true` 当作“必须保留透明”；本实现的保守行为是不透明输出。
8. 不得在包内写入账号、密码、令牌或 API Key；不要提交二进制图片/PDF（测试产物放输出目录，不放进 Skill 包）。

## 脚本与文件

| 文件 | 作用 |
|---|---|
| `export_artwork.py` | 主入口：读 12 字段 → make_figure → 导出 → 实测 → preflight/result |
| `artwork_core.py` | 配置规范化、TIFF/PDF/EPS 实测、preflight 构建、合同映射、环境探测 |
| `figure_ops.py` | rcParams/字体、尺寸与布局、透明度拼合、线宽夹紧、文字转曲、EPS glyph 名修复 |
| `preflight_artwork.py` | 对已有成品独立重测 |
| `probe_environment.py` | 只读探测可选库 |
| `references/` | `fields.md`、`preflight.md`、`export-rules.md` |
| `SUBMISSION.md` / `README.md` | 提交说明 / 使用与维护说明 |

自检（临时目录，自动清理）：

```bash
python -X utf8 artwork_core.py --self-test
python -X utf8 export_artwork.py --self-test
python -X utf8 preflight_artwork.py --self-test
python -X utf8 probe_environment.py --self-test
```

本包只含文本文件；不要放 `__pycache__`、`*.pyc`、测试用的 PDF/TIFF/PNG 或本机绝对路径。已知限制见 `references/export-rules.md` 末节。
