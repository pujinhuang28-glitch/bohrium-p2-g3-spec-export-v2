# 规范导出与文件检查 Skill（spec-export-preflight）

## 好任务

**面向的任务**：把「一份 v2 技术要求 JSON + 一个返回 matplotlib `Figure`、提供 `make_figure()` 的作图脚本」按规范导出成 TIFF、PDF 或 EPS，再从**实际写出的文件字节**逐项测量，产出 `preflight.json` 与平台 `result.json`。平台测试的调用方式是 `python -X utf8 export_artwork.py <要求.json> <作图脚本.py> <输出目录>`。

**典型输入**：12 个字段——`journal`、`file_name`、`format`、`width_mm`、`max_height_mm`、`dpi`、`color_mode`、`compression`、`transparency_allowed`、`fonts`、`min_line_width_pt`、`max_file_size_mb`。作图脚本的 `make_figure()` 决定图稿内容。**期望产出**：`<file_name>`、`preflight.json`（每项 `required`/`measured`/`pass`，顶层 `all_pass`）、`result.json`（`case_id` 与 `output_contract` 字段）。

**明确不处理**：重新设计或重画图稿、修改科学数据/文字/结论、生图模型调用、需要 Ghostscript/Illustrator/Photoshop 等外部程序才能做的转换，以及“在没运行过的软件里验证兼容性”。

**为什么值得做**：这题的高频故障不是“图画不出来”，而是 `bbox_inches="tight"` 悄悄改掉物理宽度、Type 3 字体无法编辑、EPS 的 CJK 文字被静默丢弃、半透明对象在 PDF/TIFF 中留下 alpha、0.06 pt 的线宽被 0.5 pt 要求判失败，以及报告写 `pass: true` 却从未打开成品文件。v2 又把这些要求收紧成明确的键名和数量契约。把“导出 + 真实文件实测 + 如实报告”固定成可复跑脚本，能让每个数字都对回文件，失败也能被暴露而不是被掩盖。

## 好作品

**入口与分工**：`SKILL.md` 是 Agent 入口，开头就是根目录入口命令、三个必看产物（`preflight.json` 的 `all_pass`、`checks`、`result.json` 的 `status`/`uncertainty`）以及 12 字段名单。`export_artwork.py` 是评测器直接寻找并执行的主入口；`artwork_core.py` 负责配置规范化、TIFF/PDF/EPS 真实文件测量、preflight 和 output_contract 映射；`figure_ops.py` 负责 rcParams/字体、尺寸与布局、透明度拼合、线宽夹紧、TextPath 转曲、EPS glyph 名修复；`preflight_artwork.py` 对已有成品独立复测；`probe_environment.py` 只读探测依赖。字段表、preflight 判据和导出规则分别放在 `references/fields.md`、`references/preflight.md`、`references/export-rules.md`，让 `SKILL.md` 保持 141 行、10,000 字节。

**主要步骤与判断规则**：

1. 读 12 字段，确认 `make_figure()`；按格式确定哪些字段生效。
2. 调用 `make_figure()` **之前**设置 `savefig.bbox=None`、`pdf.fonttype=42`、`ps.fonttype=42`、字体回退链和线宽相关 rcParams；字体链自动发现本机 CJK 字体，含 CJK 的显式拉丁字体文本会被追加 CJK/DejaVu 回退。
3. 调用 `make_figure()`，按 `width_mm`、原图纵横比和 `max_height_mm` 计算目标英寸尺寸：宽度硬约束；高度只在上限处截断；TIFF 为像素取整、EPS 为整数 BoundingBox 各留余量；不用 tight bbox。
4. 透明度：`transparency_allowed=false` 时把 figure/axes patch、Line2D、Patch、Collection、AxesImage/FigureImage（含 masked 数据）、Annotation 箭头、文字及其 bbox 的半透明颜色全部按 `c_out=a*c+(1-a)*1.0` 在白底拼合；PDF 清理 `/SMask` 与半透明 `/ca`/`/CA`；TIFF 按基础模式落盘。
5. 线宽：rcParams + 遍历所有实际描边，抬到 `min_line_width_pt + 0.02 pt`；`Annotation.arrow_patch` 和 `Text` 的 bbox patch 也包含在内。
6. 字体：`embed` 用 TrueType/Type0 嵌入并可提取；`outline` 用 `TextPath` 转路径，移除全部 `Text`，保留文字 bbox。EPS 额外修复 Matplotlib 3.11 的 CJK/显式字体 `glyphshow` 名（字形索引）与 Type 42 子集 `/CharStrings` 名不一致的问题，否则 Ghostscript 会丢字。
7. 用 PyMuPDF / Pillow / PostScript 解析**重新打开成品**测量；`preflight.json` 的 `checks` 是 dict，只含规则要求的键；无法测量时写 `null` 并 `pass:false`，不补造通过。
8. `result.json` 写 `case_id`、`status`、`file_path`、`preflight_path`、`all_pass`、`checks`、`preflight`、`measured`、`required`、`applied`、`uncertainty`、`environment`、`elapsed_sec`，并可按 `output_contract` 提升字段。

**复用方式**：换案例只需换要求 JSON 与作图脚本；`python -X utf8 export_artwork.py 要求.json figure.py out` 即可。`preflight_artwork.py` 可对任何一次导出独立复核；`--self-test` 和 `--version` 覆盖本地自检；`--case-id`/`--case-file` 可补 `case_id`/`output_contract`。

**设计取舍**：`transparency_allowed=true` 也导出不透明（允许不等于必须保留，白底视觉等价且颜色模式更确定）；`max_file_size_mb` 不通过时不通过降 dpi、改尺寸或换压缩来“变绿”；TIFF 同时要求 CMYK 与透明时本实现走不透明，因此不会出现 CMYK+alpha 的不可表示状态（透明在 v2 中只是 `allowed`，不是必须保留）。这些选择都写在 `SKILL.md` 与 `references/export-rules.md`，不冒充外部软件验证。

## 好效果

以下都是本地实际运行过的验证（Windows 11、Python 3.11.16、Matplotlib 3.11.2、Pillow 12.3.0、PyMuPDF 1.28.2、pypdf 6.19.0；**未在平台 Linux 容器中运行**）。

**1. 四个脚本自检均退出码 0**

- `artwork_core.py --self-test`：8 项通过（12 字段规范化、TIFF 实测/预检）。
- `export_artwork.py --self-test`：4 个端到端案例通过（TIFF 灰度 LZW、PDF embed、PDF outline、EPS outline）。
- `preflight_artwork.py --self-test`：10 项通过。
- `probe_environment.py --self-test`：环境结构/JSON 序列化通过。

**2. 41 例 12 字段端到端矩阵，0 失败**

每例均由独立 subprocess 从 submission 根目录执行 `python -X utf8 export_artwork.py ...`，结果在 `work/G3/v2_tests/selftest_v2_summary.json`，运行目录 `work/G3/v2_tests/runs/`：

- 覆盖 **41 例**：TIFF 14、PDF 15、EPS 12；其中 33 例 `transparency_allowed=false`、11 例 `fonts=outline`（PDF 5 + EPS 6）、5 例 PDF 含嵌入位图。
- TIFF：RGB / CMYK / Grayscale × LZW / `null` × 300 / 600 dpi，共 12 组合；另含 1200 dpi 高图（约 47.7 Mpx，峰值 RSS 1373 MB，2.1 s）。
- PDF/EPS：`embed` / `outline` × 无位图 / 有位图 × 透明 false / true，共 16 组合；另含宽图、高图、纯/混合数学文本、无文字图、最小线宽 0.5/0.25、文件大小上限 0.01 MB。
- **40 例 `all_pass=true` / `status=complete`**；唯一预期失败例 `size_cap` 把上限设为 0.01 MB，实测 0.2296 MB，`file_size_mb.pass=false`、`status=partial`，其余项通过。没有为它改 dpi/尺寸/压缩。

关键实测：

- 所有 41 例 `preflight.json` 的 `format` 均通过；`width_mm` 最大误差 **0.015 mm**（目标 89 mm，TIFF 实测 88.985 mm）；所有 `height_mm` 不超过上限（PDF 高图上限 100 实测 100.0；EPS 高图上限 100 实测 99.836；TIFF 1200 高图上限 240 实测 239.988）。
- `dpi` 实测覆盖 300 / 600 / 1200（10 例 300、8 例 600、1 例 1200）；5 个 PDF 含位图例全部通过有效 dpi 检查（300/600 dpi）。
- `min_line_width_pt`：要求 0.5 的 13 例实测均为 **0.52**；要求 0.25 的 14 例实测均为 **0.27**。
- 33 个 `transparency_allowed=false` 用例的 `transparency.measured` 全为 **"none"**；PDF 无 `/SMask`、无半透明 `/ca`/`/CA`；TIFF 无 alpha 标签/通道；EPS 无 `setalpha`。
- 5 个 PDF outline 用例：字体数 0、文字提取长度 0；6 个 EPS outline 用例：无 `/FontType`、无 `glyphshow/show`，`ps2ascii` 输出为空。
- 9 个有文字的 PDF embed 用例：字体均为 Type0/TrueType（无 Type3），文字可提取；另 1 个无文字例按不适用通过。5 个有文字的 EPS embed 用例：`/FontType 42`，无 `%%IncludeResource: font`；另 1 个无文字例按不适用通过。
- 全部 41 例的 `preflight.json` 键集合严格等于该格式/配置所要求的键（无多、无少）；可用键共 10 个。
- 每例执行 `preflight_artwork.py` 独立复测，`checks` 与导出时报告 **41/41 完全一致**。
- 最大耗时 **6.2 s**（EPS embed CJK 字体子集），最大峰值 RSS **1373 MB**（1200 dpi 高图）；均低于 120 s / 2 GB。

**3. 额外手工核验（超出 41 例的部分）**

- 显式 `fontname="Arial"` 与 `"Times New Roman"` 的 PDF/EPS embed：CJK 与符号能渲染；EPS 经本机 Ghostscript 9.25 渲染、`ps2ascii` 抽取到“中文标题 / 时间”等文字。修复前 Ghostscript 会丢掉 CJK/部分拉丁字形，这是实际发现问题后加入的 EPS glyph 名修复。
- `ax.annotate(..., arrowprops=dict(lw=0.3))` 的最小线宽：未特殊处理前 `min_line_width_pt` 实测 0.3 导致 `all_pass=false`；遍历 `Annotation.arrow_patch` 后实测 0.52、通过；outline 时保留 Annotation 可见、只清空其文本，使箭头仍绘制。
- `ax.table` 的 cell 文本不在 `Figure.findobj(Text)` 中：`_all_texts()` 纳入表格后，outline 的 PDF 字体数 0、文字提取为空，表格文字与线条可见。
- `imshow` 的 masked 数组：`to_rgba` 的 alpha=0 按白底拼合后，掩膜区域保持白色，没有被填充为数据。
- `constrained_layout=True` + colorbar 的 PDF：2 个嵌入位图，实测有效 dpi 300，`fonts=embed` 通过。
- 用本机 Ghostscript 9.25 对 EPS 做过独立渲染抽查（只作验证，Skill 本身不依赖 Ghostscript，也不声称在平台或 Adobe 软件中验证过）。

**4. 仍未覆盖/限制**

- 未在平台 Linux 容器实测；不能保证不同发行版/Matplotlib 版本的字体可用性和 EPS 子集命名细节完全一致。代码会回退并记录，必要时如实失败。
- `transparency_allowed=true` 仍导出不透明；没有保留可编辑 alpha 对象。
- 极端高度上限（例如 30 mm 放三行子图）可能因最小字号而拥挤；常规尺寸下布局与边距预留正常。
- TIFF 超过 1.6 亿像素直接拒绝并写失败报告，不为省资源降 dpi；`max_file_size_mb` 不达标时不换不允许的压缩或插值放大。
- 未做 OCR 级文字完整性检查；未在 Illustrator/Photoshop 等软件中验证。没有编造基准分数或平台分数。

## 与评分维度的对应

1. **文件是否符合技术要求**
   - 12 字段规范化与 v2 检查键在 `references/fields.md`、`references/preflight.md` 中与实现逐项对应；41 例覆盖 TIFF 3 色 × 2 压缩 × 2 dpi、PDF/EPS 的 embed/outline × 位图 × 透明、`max_height_mm`、`max_file_size_mb`、线宽 0.5/0.25。
   - 实测证据：`width_mm` 最大误差 0.015 mm；TIFF 300/600/1200 dpi 标签与像素尺寸一致；PDF 位图有效 dpi 300/600；`file_size_mb` 用 1048576 字节/MB；预期失败例 `size_cap` 实测 0.2296 MB > 0.01 MB 并如实 `pass=false`（见 `work/G3/v2_tests/runs/size_cap/out/preflight.json`）。
   - `max_height_mm` 在 TIFF/EPS 都有取整余量：EPS 高图上限 100 mm 实测 99.836 mm，同时整数 `%%BoundingBox` 也不超过上限。

2. **文件能否正常显示且图文完整**
   - `tight_layout` + figure-level text 边距预留；PDF/EPS 的 outline 在 72 dpi 排版坐标系中生成，页面不会因文字路径被放大；outline 的 PDF 经 PyMuPDF 渲染、EPS 经 Ghostscript 9.25 渲染，文字、上下标、CJK、图例、注释箭头均可见（`work/G3/v2_tests/runs/` 与 `_scratch` 之外的本地检查）。
   - 5 个 PDF outline 与 6 个 EPS outline 的文字/字体实测为空；9 个有文字的 PDF embed 与 5 个有文字的 EPS embed 的 CJK/Greek/上标均可提取或渲染；2 个无文字的 embed 图按不适用通过。
   - 没有用 `bbox_inches="tight"`；没有只在原尺寸上测试，而是 41 例都经 `width_mm`/`max_height_mm` 重排；EPS 的 CJK glyphshow 缺陷是在 Ghostscript 实际渲染中发现并修复的，不是纸面声明。

3. **矢量、字体和图像属性是否按要求保留**
   - PDF/EPS 中的线、文字、坐标轴、图例、等高线、注释箭头保持矢量；只有位图按要求嵌入。PDF 位图经 `page.get_image_rects()` 实测有效 dpi；TIFF 不是把 dpi 标签写在低分辨率图上，而是先按目标 dpi 渲染再写标签。
   - `fonts=embed`：9/9 个有文字的 PDF embed 例为 Type0/TrueType 无 Type3、文字可提取；5/5 个有文字的 EPS embed 例 `/FontType 42`、无 `IncludeResource`；2 个无文字 embed 例按不适用通过；`fonts=outline`：5/5 PDF、6/6 EPS 无字体/无可提取文字。
   - `transparency_allowed=false`：33/33 例实测 `none`，PDF 无 `/SMask`、无半透明 `/ca`/`/CA`，TIFF 无 alpha，EPS 无 `setalpha`；半透明按白底公式拼合（包括 RGBA 图像、masked 数组、text bbox、Annotation 箭头）。

4. **预检报告是否真实准确**
   - `artwork_core.measure_file()` 重新打开成品：TIFF 用 Pillow + TIFF tag，PDF 用 PyMuPDF（页面/字体/绘图/位图），EPS 用 PostScript 文本解析；`build_preflight()` 不从要求 JSON 抄 `measured`。
   - 41 例中有 40 例全通过、1 例故意失败且只失败在真实超限的 `file_size_mb`；所有 41 例独立 `preflight_artwork.py` 复测的 `checks` 与导出报告一致。
   - 没有把 `transparency_allowed=true`、无文字图、EPS 位图等写成不存在的检查；无法测量时走 `null` + `pass=false`。README/SKILL 中未声称 Photoshop/Illustrator 验证。

## 与基线对照

基线 = 直接 `fig.savefig(file_name, dpi=300)`（Matplotlib 默认 rcParams；不读要求 JSON、不重排尺寸、不转曲、不拼合透明、不夹线宽、不生成 preflight）。实测记录在 `work/G3/v2_tests/baseline_out/baseline.json`，同一 `fig_plain.py`（原始 6×4 in，含 CJK/Greek/上标、半透明对象、0.06 pt 线条和 0.06 pt 文字框）。Skill 数据来自最终 41 例矩阵。

| 项目 | 基线直接 `savefig` | 本 Skill（`export_artwork.py`） |
|---|---|---|
| 字段覆盖 | 仅 `file_name`、`dpi` = **2/12** | 12 个字段全部解析并参与导出/检查 = **12/12** |
| `preflight.json` 必含键 | 无该文件，**0** 个键 | 10 个可用键全部实现；41/41 例键集合严格命中，无多/无少 |
| PDF 宽度（目标 89 mm） | 152.4 mm（6 in），超出 63.4 mm | 89.0 mm；TIFF 实测最大误差 0.015 mm（88.985 mm） |
| 最小描边线宽（要求 0.5 pt） | **0.06 pt**（0.06 的网格/等高线/边框原样保留） | 实测 **0.52 pt**；要求 0.25 的 14 例为 0.27 pt |
| PDF 字体 | 5 个 **Type3** 字体，`/FontType 3` 不可编辑；CJK 缺字 | 9 个有文字的 embed 例全部 Type0/TrueType、无 Type3、文字可提取；2 个无文字 embed 例按不适用通过；11 个 outline 例无字体/无可提取文字 |
| outline 后文字提取 | 基线未转曲，PDF 仍可提取 **144** 字符；没有 outline 模式 | 5 个 PDF outline 例提取长度 **0**、字体数 0；6 个 EPS outline 例无 `glyphshow/show`、`ps2ascii` 为空 |
| 透明度（`false`） | PDF 出现 `/ca`/`/CA` 0.25/0.35/0.4/0.5/0.55/0.6 等 13 个 alpha 项；TIFF 为 **RGBA** | 33/33 例 `transparency.measured="none"`；PDF 无 `/SMask`、无半透明 alpha；TIFF 无 alpha |
| TIFF 要求（89 mm、CMYK、LZW、不透明） | 152.4 mm、**RGBA**、compression tag **1**（未压缩）、约 8.24 MB | 89 mm 级、CMYK/Grayscale/RGB 按配置、tag 5 或 1、无 alpha；14 例全部通过 |
| 耗时（同一 PDF / TIFF 例） | PDF 0.52 s，TIFF 0.47 s | 代表 PDF embed 例 0.9 s、代表 TIFF RGB/LZW 例 0.8 s；41 例最大 **6.2 s**（EPS embed CJK 字体子集），峰值 RSS **1373 MB** |
| 真实失败处理 | 无法判断，因为没有预检；隐藏的尺寸/线宽/透明度/字体问题直接漏过 | 41 例中唯一失败例 `size_cap` 真实报 `file_size_mb` 0.2296 > 0.01，`all_pass=false`、`status=partial`；没有伪造通过 |

**对照结论**：基线的页面宽度、线条、字体、透明度和 TIFF 模式都直接违反 v2；它也没有任何预检结果。本 Skill 在同一图稿上把宽度误差压到 0.015 mm、最小线宽抬到 0.52 pt、33/33 透明关闭例清零 alpha、PDF embed 有文字例全部非 Type3、outline 文字提取为空，并把 41 例的预检逐项对回真实文件；代价是 EPS embed 的 CJK 字体子集和 1200 dpi 高图分别需要约 6 s 与约 1.3 GB 峰值内存，仍在 120 s / 2 GB 预算内。
