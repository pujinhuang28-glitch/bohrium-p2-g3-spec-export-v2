# 导出与预检的实现细节

## 调用顺序

1. 读要求 JSON，得到 12 个字段与默认值。
2. 在导入/执行作图脚本前设置 rcParams：
   - `savefig.bbox = None`（不使用 tight bbox，避免物理尺寸被改或 outline 页面爆掉）；
   - `pdf.fonttype = 42`、`ps.fonttype = 42`；
   - `lines.linewidth`、`patch.linewidth`、`axes.linewidth`、`grid.linewidth`、`hatch.linewidth`、刻度线宽、`lines.markeredgewidth` 不低于 `min_line_width_pt + 0.02`；
   - 字体链 `DejaVu Sans` + 本机发现的 CJK 字体；文本若显式指定了拉丁字体，后续只给含 CJK 的文本追加 CJK 回退。
3. `make_figure()` 返回 Figure；不接受 None、非 Figure 或缺失函数的脚本。
4. 计算目标尺寸：`width_in = width_mm / 25.4`；`height_in = width_in × 原高/原宽`；若超过 `max_height_mm` 则只压高度；TIFF 给像素取整留余量；EPS 给整数 BoundingBox 留余量。
5. 若尺寸改变且没有 constrained/compressed layout：用 `tight_layout()` 重排页边距；图中 `fig.text` 贴近上下边缘时，用 `tight_layout(rect=...)` 预留边距；不改变页面物理尺寸。原脚本已有 `tight_layout()` 产生的占位引擎也会被重新计算。
6. 透明度处理：见下节。
7. 线宽夹紧：见下节。
8. `fonts == "outline"` 且格式为 PDF/EPS 时，调用 `outline_text()`。
9. 按格式保存；随后重新打开文件，按 `references/preflight.md` 测量并写报告。

## 文本、字体与 outline

- `embed`：PDF 使用 `pdf.fonttype=42`，得到 Type 0 / CIDFontType2 嵌入字体，文字可由 PyMuPDF 提取。EPS 使用 `ps.fonttype=42`，Type 42（TrueType）嵌入。
- **EPS 的 CJK/显式字体陷阱**：Matplotlib 3.11 在 EPS 中写出的 `glyphshow` 名可能是字形索引（如 `/uni00000418`），而嵌入 Type 42 子集的 `/CharStrings` 使用 `/uni4E2D`、`/A`、`/space` 等名字；Ghostscript 会静默丢弃这些字。`fix_eps_glyph_names()` 在导出后解析每个嵌入 Type 42 字体，按字体 cmap/名称把索引映射回嵌入子集的真实名字，仅修复匹配的 `glyphshow` 名，不改文字、字号或位置。
- **outline**：遍历 Figure 中全部 `Text`（含标题、标签、刻度、offset text、legend、annotation、多行、旋转文本），用 `TextPath` 生成路径并以 `PathPatch` 加入 Figure；保留文本 bbox 作为独立 patch。基线/偏移取自 `Text._get_layout(renderer)` 的显示坐标；PDF/EPS 先把 Figure 的 layout dpi 设为 72，因此路径坐标与 vector 后端的点坐标一致，不会产生 4 倍放大或超大页面。
- 不在可见区域内的刻度标签（超出 `xlim`/`ylim`）不会被 Matplotlib 真正画出，也跳过转曲，避免凭空多出刻度。
- 数学文本不强制转 Unicode；只有“含 CJK 且含 `$...$`”的字符串会用 `simplify_mixed_math()` 把简单 TeX（`\alpha`、`\pm`、`\mu`、`\frac`、`\sqrt`、`^`、`_`、`\mathrm{}` 等）换成等价 Unicode，避免 Matplotlib mathtext 用默认字体画出缺字方块。纯数学字符串仍由 Matplotlib mathtext / TextPath 处理。
- **outline 后**：PDF 应没有 `/Font` 资源，文字提取为空；EPS 应没有 `/FontType`、`/sfnts`、`glyphshow`/`show`，`ps2ascii` 输出为空。
- TIFF 栅格化文本不涉及字体对象，`fonts` 字段按规范为 `null`。

## 透明度

- `transparency_allowed` 为 `false` 时，要求无半透明对象、软蒙版和 alpha 通道；为 `true` 时也只是“允许”，本实现仍导出不透明文件。
- `flatten_transparency()` 覆盖：
  - figure/axes patch、spines、bar/rectangle/fill/legend frame/text bbox 的 face/edge 颜色；
  - `Line2D` 的 line、markerface、markeredge；
  - `Collection`（scatter、contour、pcolormesh、errorbar 等）的 face/edge 颜色；
  - `AxesImage` / `FigureImage` 的 RGBA 图像与 artist-level alpha，包括 masked 数组；
  - `Annotation.arrow_patch`（不在 `Figure.findobj()` 树中的箭头）；
  - figure-level text。
- 半透明公式为 `c_out = a*c + (1-a)*1.0`。完全不透明的 `edgecolor='none'` 在 PDF 中会产生 `/CA 0` ExtGState；为了让“无 alpha”在文件字节层面明确，opaque 的透明边按 face 颜色处理，并在导出后清理残留的 `/ca 0`、`/CA 0`（只把 0 值改 1，保持字节长度）以及 `/ca 1`、`/CA 1` 键（默认就是 1，删除不改变外观）。
- 不透明 TIFF 最后保存为 RGB / CMYK / L 基础模式，不写 alpha。
- 不声称在 Photoshop/Illustrator 等未运行的软件里验证过。

## 线宽

- 预处理设置 rcParams 后，`clamp_line_widths()` 再遍历 Figure：
  - `Line2D`（含 grid、ticks、errorbar 的 cap/data 线、legend handle）；
  - `Patch`（spines、bars、fill、legend frame、text bbox、FancyArrowPatch）；
  - `Collection`（contour、scatter、pcolormesh、errorbar 的 LineCollection）；
  - `Annotation.arrow_patch`；
  - Text 的 bbox patch。
- 夹紧目标为 `min_line_width_pt + 0.02 pt`，留浮点测量余量；PDF 的 `page.get_drawings()` 和 EPS 的 `setlinewidth` 实测最小值必须 ≥ 要求值。
- 注意 `fig.findobj()` 不包含 `Annotation.arrow_patch`，所以单独遍历；否则会漏掉 0.3 pt 的箭头描边。

## 图像与 DPI

- TIFF：目标像素宽高在渲染前计算；超过 160,000,000 像素会报 RuntimeError 并写失败报告，避免 1200 dpi 大图 OOM；其余情况用 Matplotlib 以目标 dpi 渲染到 PNG，再 Pillow 转模式/写 dpi 标签/压缩。`dpi` 标签与像素尺寸都由实际文件实测复核。
- PDF/EPS 的位图：`fig.set_dpi(72)` 仅用于矢量排版（含 outline 坐标），`savefig(dpi=要求的dpi)` 决定嵌入位图分辨率；PyMuPDF `page.get_image_rects()` 从放置矩形的 pt 尺寸与像素宽高算有效 dpi。EPS 的 `colorimage` 像素数与矩阵同理；虽然 EPS 预检不要求 `dpi` 键，导出仍按 `dpi` 渲染位图。
- 不修改图像像素尺寸来伪造 dpi，不用插值放大。

## EPS 与 PDF 的页面尺寸

- PDF：所有绘制坐标由 vector 后端在 72 dpi 排版；页面尺寸 = `width_mm/25.4×72` pt，写入 MediaBox。
- EPS：`%%HiResBoundingBox` 为精确尺寸；`%%BoundingBox` 向上取整。高度上限为 EPS 时目标高度取 `floor(cap_in×72)/72`，保证两个 bbox 都不超过上限；宽度仍满足 ±0.5 mm。
- 不传 `bbox_inches='tight'`；`savefig.bbox` 已设为 `None`。输出目录不会留下临时文件。

## 已知限制与保守行为

- 平台 Linux 容器未实测；本地验证为 Windows 11、Python 3.11.16、Matplotlib 3.11.2、Pillow 12.3.0、PyMuPDF 1.28.2、pypdf 6.19.0。
- 依赖 Matplotlib/Pillow/PyMuPDF；缺 PyMuPDF 时 PDF 走 pypdf/原始解析回退，功能会弱化。Skill 不依赖 Ghostscript/Inkscape 等外部程序；Ghostscript 9.25 只在本地作为独立渲染抽查工具使用，不是 Skill 依赖。
- `transparency_allowed=true` 导出为不透明；这符合“允许”的语义，并在白底上与半透明显示等价，但不保留可编辑 alpha 对象。
- 极端 `max_height_mm`（例如 30 mm 放三行子图）仍可能因最小字体尺寸导致拥挤；常规尺寸下 `tight_layout` 与边距预留能保持图文完整。
- 未在 Illustrator/Photoshop 等软件中验证；不声明这些兼容性。
- `max_file_size_mb` 不通过时不会为了达标而降 dpi/尺寸或换不允许的压缩；报告如实 `pass: false`。
