# spec-export-preflight 2.0.0

科研图稿规范导出与文件检查 Skill。输入一份 v2 的 12 字段要求 JSON 和一个返回 Matplotlib `Figure` 的作图脚本，输出 TIFF/PDF/EPS 成品、基于真实文件测量的 `preflight.json` 与平台约定的 `result.json`。

## 目录

```text
SKILL.md                      # Agent 入口：命令、流程、判定规则、硬规则
SUBMISSION.md                 # 好任务 / 好作品 / 好效果 / 评分维度 / 基线对照
README.md                     # 本文件
export_artwork.py             # 主入口（根目录，评测器直接调用）
artwork_core.py               # 配置规范化 + TIFF/PDF/EPS 测量 + preflight/result 辅助
figure_ops.py                 # rcParams/字体、尺寸、透明度、线宽、转曲、EPS glyph 修复
preflight_artwork.py          # 对已有成品独立重测
probe_environment.py          # 只读环境探测
references/fields.md          # 12 字段语义
references/preflight.md       # preflight 键名、测量来源、判定
references/export-rules.md    # 导出细节、EPS 字体修复、限制
```

## 快速开始

```bash
python -X utf8 export_artwork.py requirements.json figure.py out
python -X utf8 preflight_artwork.py requirements.json out/Fig2.pdf --out out/preflight_recheck.json
python -X utf8 probe_environment.py --json
```

评测入口契约：自动化评测器直接在提交包根目录查找并运行

```bash
python -X utf8 export_artwork.py <requirements.json> <figure_script.py> <output_dir>
```

单案例限时 120 秒、无外网。Skill 自身只用标准库与允许的 `matplotlib`、`numpy`、`Pillow`、`PyMuPDF`/`pypdf`，不调用 Ghostscript/Inkscape 等外部程序。作图脚本的 `make_figure()` 由平台提供；Skill 不重画图稿。

## 输入

12 个字段：

`journal`, `file_name`, `format`, `width_mm`, `max_height_mm`, `dpi`, `color_mode`, `compression`, `transparency_allowed`, `fonts`, `min_line_width_pt`, `max_file_size_mb`。

- `format`：`TIFF` / `PDF` / `EPS`。
- `fonts`：PDF/EPS 为 `embed` / `outline`；TIFF 为 `null`。
- `color_mode` / `compression`：仅 TIFF；`RGB`/`CMYK`/`Grayscale`；`LZW` 或 `null`。
- `min_line_width_pt`：仅 PDF/EPS；TIFF 为 `null`。
- 字段语义和别名见 `references/fields.md`；`preflight.json` 必含键见 `references/preflight.md`。

## 输出

`<output_dir>/<file_name>`、`<output_dir>/preflight.json`、`<output_dir>/result.json`。

`preflight.json` 的 `checks` 是对象，每项固定含 `required`、`measured`、`pass`；顶层 `file`、`checks`、`all_pass`。`measured` 来自重新打开成品文件后的读取（Pillow TIFF 标签 + 像素、PyMuPDF 页面/字体/绘图/图片、EPS PostScript 解析）。

## 主要处理

- **尺寸**：`fig.set_size_inches` 强制宽度；保持原图纵横比；`max_height_mm` 只压高度；TIFF 为像素取整留余量，EPS 为整数 BoundingBox 留余量；不用 `bbox_inches="tight"`。
- **TIFF**：目标 dpi 真实渲染；RGB/CMYK/Grayscale；LZW 或未压缩；写 dpi 标签；>1.6 亿像素拒绝分配并写失败报告。
- **PDF**：保留矢量；`embed` 用 `pdf.fonttype=42` 嵌入 TrueType/Type0；`outline` 用 TextPath 转矢量路径；嵌入位图按目标 dpi。
- **EPS**：`ps.fonttype=42` 嵌入；`outline` 无字体；修复 Matplotlib 3.11 的 CJK/显式字体 glyphshow 名与子集 CharStrings 不一致问题。
- **透明度**：`transparency_allowed=false` 时全部半透明颜色按白底拼合（`c_out = a*c + (1-a)*1.0`）；清除 `/SMask`、半透明 `/ca`/`/CA` 与 TIFF alpha 通道；`true` 时也导出不透明文件。
- **线宽**：rcParams + 遍历 Figure 的 Line2D/Patch/Collection/Text bbox/Annotation arrow，统一抬到 `min + 0.02 pt`。
- **outline 坐标**：PDF/EPS 在 72 dpi 排版坐标下计算 TextPath，避免页面被放大或 4 GiB OOM。

## 自检

```bash
python -X utf8 artwork_core.py --self-test
python -X utf8 export_artwork.py --self-test
python -X utf8 preflight_artwork.py --self-test
python -X utf8 probe_environment.py --self-test
```

更完整的 41 例端到端矩阵在开发目录 `work/G3/v2_tests/`，不属于提交包；结果见 `SUBMISSION.md` 的“好效果”。

## 已知限制

- 未在平台 Linux 容器运行；本地环境 Windows 11 + Python 3.11.16 + Matplotlib 3.11.2 + Pillow 12.3.0 + PyMuPDF 1.28.2。
- Ghostscript 9.25 仅作为本地独立渲染抽查工具，不是 Skill 依赖；未在 Illustrator/Photoshop 中验证。
- 极端高度上限（例如 30 mm 放三行子图）可能因最小字号而拥挤；常规尺寸下布局完整。
- `max_file_size_mb` 不通过时不会为达标而降 dpi、改尺寸或用不允许的压缩，报告如实失败。
- 更多边界见 `references/export-rules.md`。
