# 输入 JSON：v2 的 12 个字段

入口读取的是一份 JSON 对象。下表是 `export_artwork.py` 实际使用并检查的字段；值均为该文件导出后的实测来源。键名支持 `normalize_requirements()` 中的英文别名和少量中文别名，但请优先使用本表列出的精确键名。

| 字段 | 类型 / 取值 | Skill 做什么 | 预检如何体现 |
|---|---|---|---|
| `journal` | string | 仅作为备注，不参与导出 | 不生成检查项 |
| `file_name` | string，含扩展名 | 输出文件写到 `<输出目录>/<file_name>`；文件名保持不变 | `file` 字段为 basename；`format` 检查由文件头实测决定 |
| `format` | `"TIFF"` / `"PDF"` / `"EPS"` | 选择对应导出器；最终格式必须与之一致且单页 | `format` |
| `width_mm` | 正数（mm） | `fig.set_size_inches(width_in, height_in)`；宽度硬约束 | `width_mm`：实测与要求相差 ≤ 0.5 mm |
| `max_height_mm` | 正数（mm） | 保持原图纵横比计算高度；超过上限时只压高度到上限；TIFF 预留像素取整余量，EPS 预留整数 BoundingBox 余量 | `height_mm`：`measured <= max_height_mm` |
| `dpi` | 300–1200 | TIFF 以该 dpi 真实光栅化并写入 dpi 标签；PDF/EPS 以该 dpi 嵌入位图；矢量文字/线条仍为矢量 | TIFF 必查 `dpi`；PDF 含位图时追加 `dpi`；EPS 不必含 `dpi` 键 |
| `color_mode` | `"RGB"` / `"CMYK"` / `"Grayscale"`；仅 TIFF | TIFF 在光栅化后转换为目标模式；PDF/EPS 不做颜色模式转换 | 仅 TIFF 有 `color_mode` |
| `compression` | `"LZW"` 或 `null`；仅 TIFF | `"LZW"` 用 Pillow `tiff_lzw`；`null` 存未压缩（TIFF tag 1） | 仅当要求为 `"LZW"` 时追加 `compression` |
| `transparency_allowed` | boolean | `false`：所有半透明颜色按 `c_out = a*c + (1-a)*1.0` 在白底拼合，文件中无 alpha 通道、`/SMask`、半透明 `/ca`/`/CA`；`true` 是允许而非必须，本实现仍导出不透明文件（视觉在白底上等价，颜色模式更确定） | `false` 时必查 `transparency`，通过值为 `"none"` |
| `fonts` | PDF/EPS：`"embed"` / `"outline"`；TIFF 为 `null` | `embed`：`pdf.fonttype=42` / `ps.fonttype=42`，非 Type 3 嵌入并保证可提取；EPS 额外修复 Matplotlib 3.11 的 CJK/Arial glyphshow 名与嵌入子集不一致问题。`outline`：所有 `Text` 用 `TextPath` 转成矢量路径，原字体与文字对象全部移除 | PDF/EPS 必查 `fonts` |
| `min_line_width_pt` | 非负数值；仅 PDF/EPS；TIFF 为 `null` | 绘图前设置 rcParams；绘图后遍历 `Line2D`/`Patch`/`Collection`/`Text` bbox/Annotation 箭头，把所有低于要求的描边抬到 `min + 0.02 pt` | PDF/EPS 必查 `min_line_width_pt`，从成品描边实测最小值 |
| `max_file_size_mb` | 正数（MB） | 实测字节数 ÷ 1048576；不通过时不伪造 dpi、不重采样放大 | `file_size_mb`：`measured <= max` |

## 额外可选字段（不属于 12 字段）

- `case_id`：若存在，写入 `result.json`；否则从同目录/上级/`/input` 的 `case.json` 发现。
- `output_contract`：可从要求 JSON 或 `case.json` 读取；`fill_output_contract()` 把字段提升到 `result.json` 顶层，并在 `contract_fields`/`contract_fill` 记录映射。

## 格式默认值与保守解释

- `fonts` 对 TIFF 强制为 `null`；对 PDF/EPS 若缺失则按 `"embed"` 并写 warning。
- `min_line_width_pt` 对 PDF/EPS 若缺失按 `0` 并写 warning；对 TIFF 强制为 `null`。
- `color_mode` 缺失按 `"RGB"`；`compression` 缺失按 `null`；`transparency_allowed` 缺失按 `false`。
- `max_height_mm` 缺失时不设实际高度上限（内部用很大的值），并写 warning。
- 这些默认值不会出现在正常 v2 输入里；如输入与要求冲突，以文件实测为准，不用要求值伪造实测。
