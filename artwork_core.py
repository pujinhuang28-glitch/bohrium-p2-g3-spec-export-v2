#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shared core for the G3 spec-export Skill (v2 contract).

Standard library at import time.  Optional matplotlib / Pillow / PyMuPDF
are imported lazily so that measurement still works when a backend is absent.

Contents
--------
* normalisation of the 12-field requirements JSON
* real-file measurement for TIFF, PDF and EPS
* the v2 ``preflight.json`` (dict of named checks with required/measured/pass)
* output_contract helpers for ``result.json``
* environment probe

Every measured value is read from the exported file bytes.  Nothing is copied
from the requirements to make a check pass.
"""
from __future__ import annotations

import argparse
import copy
import importlib
import json
import math
import os
import platform
import re
import sys
import tempfile
from pathlib import Path

VERSION = "2.0.0"
TOOL_NAME = "spec-export-preflight"
MB = 1024 * 1024


class RequirementError(ValueError):
    """The requirements JSON cannot be interpreted."""


# ---------------------------------------------------------------------------
# basic helpers
# ---------------------------------------------------------------------------

def now_iso() -> str:
    from datetime import datetime
    return datetime.now().astimezone().isoformat(timespec="seconds")


def fmt_num(v) -> str:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    if abs(f - round(f)) < 1e-9:
        return str(int(round(f)))
    return ("%.6f" % f).rstrip("0").rstrip(".")


def _round(v, nd=4):
    if v is None:
        return None
    try:
        return round(float(v), nd)
    except (TypeError, ValueError):
        return v


def read_json_file(path):
    raw = Path(path).read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return json.loads(raw.decode(enc))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
    raise RequirementError("not valid JSON: %s" % path)


def write_json(path, obj) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(obj, ensure_ascii=False, indent=2, default=_json_default)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(text + "\n", encoding="utf-8")
    os.replace(str(tmp), str(p))


def _json_default(obj):
    if isinstance(obj, Path):
        return str(obj)
    if hasattr(obj, "item"):
        try:
            return obj.item()
        except Exception:
            pass
    return str(obj)


def norm_key(key) -> str:
    return re.sub(r"[\s_\-]+", "", str(key).strip().lower())


def safe_relative_name(name) -> str:
    s = str(name).replace("\\", "/").strip().strip("\"'")
    parts = []
    for part in s.split("/"):
        if part in ("", "."):
            continue
        if part == ".." or ":" in part:
            continue
        parts.append(part)
    if not parts:
        raise RequirementError("file_name is empty")
    return "/".join(parts)


def _to_float(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        m = re.search(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", v.replace(",", "."))
        if m:
            try:
                return float(m.group(0))
            except ValueError:
                return None
    if isinstance(v, dict):
        for k in ("value", "val", "amount", "size", "max", "limit"):
            if k in v:
                return _to_float(v[k])
    return None


def _to_bool(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)) and v in (0, 1):
        return bool(v)
    if isinstance(v, str):
        s = v.strip().lower().replace(" ", "")
        if s in ("true", "yes", "y", "1", "on", "是", "有", "需要", "开启", "允许", "allowed"):
            return True
        if s in ("false", "no", "n", "0", "off", "否", "无", "不需要", "关闭", "不允许", "forbidden"):
            return False
    return None


# ---------------------------------------------------------------------------
# requirements normalisation
# ---------------------------------------------------------------------------

ALIASES = {
    "journal": ["journal", "期刊", "期刊名称"],
    "file_name": ["file_name", "filename", "output_filename", "output_name",
                  "output_file", "figure_name", "target_file", "target_filename",
                  "文件名", "输出文件名", "文件名称", "目标文件名"],
    "format": ["format", "file_format", "file_type", "output_format", "fmt",
               "格式", "文件格式", "输出格式", "目标格式"],
    "width_mm": ["width_mm", "width", "width_millimeter", "宽度", "宽", "图宽"],
    "max_height_mm": ["max_height_mm", "maxheight_mm", "max_height",
                      "height_limit_mm", "height_max_mm", "最大高度", "高度上限",
                      "最大高度mm"],
    "dpi": ["dpi", "ppi", "resolution", "resolution_dpi", "dpi_value", "分辨率",
            "dpi值", "输出分辨率"],
    "color_mode": ["color_mode", "colour_mode", "color_space", "colour_space",
                   "colorspace", "color_model", "颜色模式", "色彩模式", "色彩空间",
                   "颜色空间"],
    "compression": ["compression", "tiff_compression", "compress",
                    "compression_scheme", "压缩", "压缩方式", "压缩格式"],
    "transparency_allowed": ["transparency_allowed", "transparency", "transparent",
                             "alpha_allowed", "allow_transparency", "透明度",
                             "是否透明", "透明背景", "允许透明", "透明度要求"],
    "fonts": ["fonts", "font_mode", "font_handling", "font_policy",
              "字体处理", "字体策略", "字体要求", "字体方式"],
    "min_line_width_pt": ["min_line_width_pt", "min_linewidth_pt",
                          "minimum_line_width_pt", "min_line_width",
                          "min_linewidth", "最小线宽", "线宽下限", "最小线宽pt"],
    "max_file_size_mb": ["max_file_size_mb", "file_size_mb", "max_filesize_mb",
                         "filesize_mb", "size_limit_mb", "max_size_mb",
                         "max_file_size", "file_size_limit_mb", "文件大小上限",
                         "文件大小限制", "最大文件大小", "文件大小上限mb"],
    "case_id": ["case_id", "caseid", "案例编号", "案例id"],
    "output_contract": ["output_contract", "outputcontract", "output_schema",
                        "contract", "输出契约", "输出合同"],
    "size_unit": ["unit", "size_unit", "length_unit", "单位", "尺寸单位"],
}

_ALIAS_INDEX = {}
for _canon, _names in ALIASES.items():
    for _n in _names:
        _ALIAS_INDEX[norm_key(_n)] = _canon

_CONTAINER_KEYS = {
    norm_key(x) for x in [
        "requirements", "requirement", "spec", "specification", "specs",
        "technical_requirements", "technical_spec", "export", "export_spec",
        "export_settings", "export_config", "artwork", "artwork_spec",
        "target", "constraints", "figure", "output", "settings", "config",
        "technical", "case",
    ]
}

_UNIT_TO_MM = {
    "mm": 1.0, "millimeter": 1.0, "millimeters": 1.0, "毫米": 1.0,
    "cm": 10.0, "centimeter": 10.0, "centimeters": 10.0, "厘米": 10.0,
    "in": 25.4, "inch": 25.4, "inches": 25.4, "英寸": 25.4,
    "pt": 25.4 / 72.0, "point": 25.4 / 72.0, "points": 25.4 / 72.0,
    "点": 25.4 / 72.0, "磅": 25.4 / 72.0,
    "m": 1000.0, "meter": 1000.0, "米": 1000.0,
}


def flatten_config(raw):
    if not isinstance(raw, dict):
        raise RequirementError("requirements JSON must be a JSON object")
    flat = {}

    def absorb(obj, depth=0):
        if not isinstance(obj, dict) or depth > 3:
            return
        for k, v in obj.items():
            if isinstance(v, dict) and norm_key(k) in _CONTAINER_KEYS:
                absorb(v, depth + 1)
        for k, v in obj.items():
            if isinstance(v, dict) and norm_key(k) in _CONTAINER_KEYS:
                continue
            flat[k] = v

    absorb(raw)
    return flat


def _unit_factor_mm(unit):
    if unit is None:
        return 1.0
    u = str(unit).strip().lower().replace(" ", "").replace(".", "")
    return _UNIT_TO_MM.get(u)


def _parse_length_mm(value, unit_hint, warnings_):
    if isinstance(value, dict):
        unit = value.get("unit") or value.get("units") or value.get("单位") or unit_hint
        for k in ("value", "val", "mm", "width", "height", "size"):
            if k in value:
                return _parse_length_mm(value[k], unit, warnings_)
        return None
    if isinstance(value, str):
        low = value.strip().lower()
        for token, u in (("mm", "mm"), ("毫米", "mm"), ("cm", "cm"), ("厘米", "cm"),
                         ("inch", "inch"), ("in", "inch"), ("英寸", "inch"),
                         ("pt", "pt"), ("点", "pt")):
            if token in low:
                unit_hint = u
                break
    num = _to_float(value)
    if num is None or not math.isfinite(num) or num <= 0:
        return None
    factor = _unit_factor_mm(unit_hint)
    if factor is None:
        warnings_.append("unsupported length unit '%s'; value ignored" % unit_hint)
        return None
    return num * factor


def _parse_color_mode(value):
    if value is None:
        return None
    s = str(value).strip().lower().replace("_", " ").replace("-", " ")
    c = s.replace(" ", "")
    if "cmyk" in c or "四色" in s:
        return "CMYK"
    if any(k in c for k in ("grayscale", "greyscale", "gray", "grey", "灰度",
                            "黑白", "monochrome", "mono")) or c in ("l", "1bit"):
        return "Grayscale"
    if "rgb" in c or "彩色" in s or "真彩" in s:
        return "RGB"
    return None


def _parse_compression(value):
    if value is None:
        return None
    s = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    if s in ("", "none", "null", "raw", "uncompressed", "no", "off", "不压缩", "无"):
        return None
    if "lzw" in s:
        return "LZW"
    return str(value).strip().upper()


def _parse_fonts_mode(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return "embed" if value else "outline"
    s = str(value).strip().lower().replace(" ", "")
    if s in ("embed", "embedded", "嵌入", "嵌入字体", "字体嵌入"):
        return "embed"
    if s in ("outline", "outlined", "path", "paths", "转曲", "文字转曲", "全部转曲"):
        return "outline"
    return None


def _get(flat, canonical):
    idx = {norm_key(k): v for k, v in flat.items() if v is not None}
    for alias in ALIASES[canonical]:
        key = norm_key(alias)
        if key in idx and idx[key] not in (None, "", [], {}):
            return idx[key]
    return None


def normalize_requirements(raw, source=None):
    flat = flatten_config(raw)
    idx = {norm_key(k): v for k, v in flat.items() if v is not None}
    warnings_ = []

    # ---- file name and format
    file_name_raw = _get(flat, "file_name")
    if isinstance(file_name_raw, dict):
        for k in ("name", "file_name", "value", "filename"):
            if k in file_name_raw:
                file_name_raw = file_name_raw[k]
                break
    file_name = safe_relative_name(file_name_raw) if file_name_raw is not None else None

    fmt_raw = _get(flat, "format")
    fmt = None
    if fmt_raw is not None:
        t = str(fmt_raw).strip().strip(".").lower()
        if t in ("tif", "tiff") or "tiff" in t:
            fmt = "TIFF"
        elif "pdf" in t:
            fmt = "PDF"
        elif t in ("eps", "epsf", "ps", "postscript") or "eps" in t:
            fmt = "EPS"
        else:
            warnings_.append("unrecognised format '%s'" % fmt_raw)
    ext_from_name = None
    if file_name and "." in file_name.split("/")[-1]:
        ext = file_name.rsplit(".", 1)[1].lower()
        ext_from_name = {"tif": "TIFF", "tiff": "TIFF", "pdf": "PDF",
                         "eps": "EPS", "ps": "EPS"}.get(ext)
    if fmt is None:
        fmt = ext_from_name
    if file_name is None:
        if fmt not in ("TIFF", "PDF", "EPS"):
            raise RequirementError(
                "cannot determine target file: file_name and a supported format "
                "(TIFF/PDF/EPS) are both missing")
        file_name = "figure." + {"TIFF": "tif", "PDF": "pdf", "EPS": "eps"}[fmt]
    if fmt is None:
        raise RequirementError("cannot determine target format from requirements")
    if ext_from_name and ext_from_name != fmt:
        warnings_.append("file_name extension disagrees with format=%s; explicit "
                         "format is used and file_name is preserved" % fmt)

    # ---- physical width (mm)
    unit_global = _get(flat, "size_unit")
    width_mm = None
    width_raw = _get(flat, "width_mm")
    if width_raw is not None:
        # width_mm is unambiguous; bare 'width' follows the global unit.
        key_unit = "mm"
        for k in flat:
            if norm_key(k) in {norm_key(a) for a in ALIASES["width_mm"]}:
                low = str(k).lower()
                if low.endswith("_mm") or "mm" in low:
                    key_unit = "mm"
                elif low.endswith("_cm"):
                    key_unit = "cm"
                elif low.endswith("_in") or low.endswith("_inch"):
                    key_unit = "inch"
                elif low.endswith("_pt"):
                    key_unit = "pt"
                else:
                    key_unit = unit_global or "mm"
                break
        width_mm = _parse_length_mm(width_raw, key_unit, warnings_)
    if width_mm is None:
        # fallback: [width, height] pair or physical_size
        for k in ("physical_size", "figsize", "size", "physical_size_mm", "尺寸", "物理尺寸"):
            if k in flat or norm_key(k) in idx:
                v = idx.get(norm_key(k))
                if isinstance(v, (list, tuple)) and len(v) >= 2:
                    width_mm = _parse_length_mm(v[0], unit_global or "mm", warnings_)
                    if width_mm:
                        break
    if width_mm is None:
        raise RequirementError("width_mm is missing or invalid")

    # ---- maximum height (mm)
    max_height_mm = None
    mh_raw = _get(flat, "max_height_mm")
    if mh_raw is not None:
        key_unit = "mm"
        for k in flat:
            if norm_key(k) in {norm_key(a) for a in ALIASES["max_height_mm"]}:
                low = str(k).lower()
                if low.endswith("_in") or low.endswith("_inch"):
                    key_unit = "inch"
                elif low.endswith("_cm"):
                    key_unit = "cm"
                elif low.endswith("_pt"):
                    key_unit = "pt"
                elif low.endswith("_mm") or "max_height" in low or "height_limit" in low:
                    key_unit = "mm"
                else:
                    key_unit = unit_global or "mm"
                break
        max_height_mm = _parse_length_mm(mh_raw, key_unit, warnings_)
    if max_height_mm is None:
        # If the legacy 'physical_size' pair is supplied, its height is a cap.
        for k in ("physical_size", "figsize", "size", "physical_size_mm", "尺寸", "物理尺寸"):
            if norm_key(k) in idx:
                v = idx.get(norm_key(k))
                if isinstance(v, (list, tuple)) and len(v) >= 2:
                    max_height_mm = _parse_length_mm(v[1], unit_global or "mm", warnings_)
                    if max_height_mm:
                        break
    if max_height_mm is None:
        max_height_mm = 1000000.0
        warnings_.append("max_height_mm missing; no practical height cap applied")

    # ---- dpi
    dpi = 300
    dpi_raw = _get(flat, "dpi")
    if dpi_raw is not None:
        d = _to_float(dpi_raw)
        if d and math.isfinite(d) and d > 0:
            dpi = int(round(d)) if abs(d - round(d)) < 1e-6 else d
        else:
            warnings_.append("invalid dpi '%s'; default 300 used" % dpi_raw)

    # ---- colour mode / compression
    color_mode = _parse_color_mode(_get(flat, "color_mode")) or "RGB"
    compression = _parse_compression(_get(flat, "compression"))

    # ---- transparency
    tr_raw = _get(flat, "transparency_allowed")
    transparency_allowed = _to_bool(tr_raw) if tr_raw is not None else False
    if tr_raw is not None and transparency_allowed is None:
        warnings_.append("unrecognised transparency_allowed '%s'; false used" % tr_raw)
        transparency_allowed = False
    # 'transparency_allowed' is permission, not a requirement; false is the
    # conservative default when the field is absent.

    # ---- fonts (embed / outline)
    fonts = _parse_fonts_mode(_get(flat, "fonts"))
    if fonts is None:
        if fmt in ("PDF", "EPS"):
            fonts = "embed"
            warnings_.append("fonts mode missing; 'embed' used for PDF/EPS")
    if fmt == "TIFF":
        fonts = None

    # ---- minimum line width
    min_lw = None
    lw_raw = _get(flat, "min_line_width_pt")
    if lw_raw is not None:
        lw = _to_float(lw_raw)
        if lw is not None and lw >= 0:
            min_lw = lw
        else:
            warnings_.append("invalid min_line_width_pt '%s'" % lw_raw)
    if fmt in ("PDF", "EPS") and min_lw is None:
        min_lw = 0.0
        warnings_.append("min_line_width_pt missing; 0 used for PDF/EPS")

    # ---- file size limit
    max_file_size_mb = 100.0
    size_raw = _get(flat, "max_file_size_mb")
    if size_raw is not None:
        s = _to_float(size_raw)
        if s is not None and s > 0:
            low = str(size_raw).strip().lower()
            if "kb" in low and "mb" not in low:
                s = s / 1024.0
            elif "gb" in low:
                s = s * 1024.0
            elif "byte" in low and "mb" not in low:
                s = s / float(MB)
            max_file_size_mb = s
        else:
            warnings_.append("invalid max_file_size_mb '%s'" % size_raw)

    # ---- journal / case / contract
    journal = _get(flat, "journal")
    case_id = _get(flat, "case_id")
    if case_id is not None:
        case_id = str(case_id)
    contract = _get(flat, "output_contract")

    known = set(_ALIAS_INDEX.keys()) | _CONTAINER_KEYS
    unknown = [k for k in idx if k not in known]

    return {
        "journal": str(journal) if journal is not None else None,
        "file_name": file_name,
        "format": fmt,
        "width_mm": float(width_mm),
        "max_height_mm": float(max_height_mm),
        "dpi": dpi,
        "color_mode": color_mode,
        "compression": compression,
        "transparency_allowed": bool(transparency_allowed),
        "fonts": fonts,
        "min_line_width_pt": min_lw,
        "max_file_size_mb": float(max_file_size_mb),
        "case_id": case_id,
        "output_contract": contract,
        "warnings": warnings_,
        "unknown_keys": unknown,
        "source": str(source) if source else None,
        "raw_keys": list(flat.keys()),
    }


def normalized_requirements_public(req):
    out = {}
    for k, v in req.items():
        if k == "raw_keys":
            continue
        out[k] = v
    return out


# ---------------------------------------------------------------------------
# environment / optional libraries
# ---------------------------------------------------------------------------

def _module_info(import_name):
    try:
        mod = importlib.import_module(import_name)
        ver = getattr(mod, "__version__", None) or getattr(mod, "version", None) or "unknown"
        return {"available": True, "version": str(ver)}
    except Exception as exc:
        return {"available": False, "version": None,
                "error": "%s: %s" % (type(exc).__name__, exc)}


def probe_environment():
    libs = {
        "matplotlib": _module_info("matplotlib"),
        "PIL": _module_info("PIL"),
        "fitz": _module_info("pymupdf"),
        "pypdf": _module_info("pypdf"),
        "numpy": _module_info("numpy"),
    }
    if not libs["fitz"]["available"]:
        libs["fitz"] = _module_info("fitz")
        if libs["fitz"]["available"]:
            libs["fitz"]["import"] = "fitz"
    return {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "libraries": libs,
        "checked_at": now_iso(),
    }


# ---------------------------------------------------------------------------
# TIFF measurement
# ---------------------------------------------------------------------------

_TIFF_COMPRESSION = {
    1: "NONE", 2: "CCITT", 3: "CCITT", 4: "CCITT", 5: "LZW", 6: "JPEG",
    7: "JPEG", 8: "DEFLATE", 32773: "PACKBITS", 32946: "DEFLATE",
    34712: "JPEG2000", 50000: "ZSTD", 50001: "WEBP",
}


def _tag_scalar(tags, tag):
    v = tags.get(tag)
    if isinstance(v, list) and v:
        return v[0]
    return v


def _tiff_read_tags_with_pillow(path):
    from PIL import Image
    im = Image.open(str(path))
    info = {}
    try:
        im.load()
        info["mode"] = im.mode
        info["size"] = tuple(int(x) for x in im.size)
        info["n_frames"] = int(getattr(im, "n_frames", 1) or 1)
        tags = getattr(im, "tag_v2", None)
        if tags is not None:
            for key in (256, 257, 258, 259, 262, 277, 282, 283, 296, 338):
                try:
                    info[key] = tags.get(key)
                except Exception:
                    pass
        dpi = im.info.get("dpi")
        if dpi:
            info["dpi_info"] = dpi
        info["has_transparency_key"] = "transparency" in im.info
        try:
            alpha = im.convert("RGBA").getchannel("A").getextrema()
            info["alpha_range"] = [int(alpha[0]), int(alpha[1])]
        except Exception:
            pass
        try:
            gray = im.convert("L").getextrema()
            info["nonblank"] = bool(gray[0] != gray[1])
        except Exception:
            pass
    finally:
        try:
            im.close()
        except Exception:
            pass
    return info


def _rational(v):
    if v is None:
        return None
    try:
        if isinstance(v, (tuple, list)) and len(v) == 2:
            return float(v[0]) / float(v[1])
        if hasattr(v, "numerator") and hasattr(v, "denominator"):
            return float(v.numerator) / float(v.denominator)
        return float(v)
    except Exception:
        return None


def _measure_tiff(path, data, notes, methods):
    m = {"format": "TIFF", "readable": False, "width_mm": None, "height_mm": None,
         "dpi": None, "color_mode": None, "compression": None,
         "transparency_present": None, "font_info": None, "line_width": None,
         "image_count": 0, "page_count": None, "info": {}, "notes": notes}
    info = None
    try:
        info = _tiff_read_tags_with_pillow(path)
        methods.append("Pillow pixel decode + TIFF tags")
    except Exception as exc:
        notes.append("Pillow could not decode TIFF: %s" % exc)
        info = None

    if info:
        width_px, height_px = info["size"]
        mode = info["mode"]
        tags = {k: info.get(k) for k in (256, 257, 258, 259, 262, 277, 282, 283, 296, 338)}
        compression = None
        if tags.get(259) is not None:
            try:
                compression = _TIFF_COMPRESSION.get(int(tags[259]), "UNKNOWN")
            except Exception:
                pass
        photo = tags.get(262)
        if mode in ("RGB", "RGBA"):
            color = "RGB"
        elif mode == "CMYK":
            color = "CMYK"
        elif mode in ("L", "LA", "1", "I", "F", "I;16", "I;16B", "I;16L", "I;16N"):
            color = "Grayscale"
        elif mode in ("P", "PA"):
            color = "RGB" if photo == 2 else "Grayscale"
        else:
            color = mode
        xdpi = _rational(tags.get(282))
        ydpi = _rational(tags.get(283))
        unit = tags.get(296)
        if xdpi and ydpi and unit == 3:
            xdpi *= 2.54
            ydpi *= 2.54
        if not xdpi or not ydpi:
            dpi_info = info.get("dpi_info")
            if dpi_info:
                if isinstance(dpi_info, (tuple, list)):
                    xdpi, ydpi = float(dpi_info[0]), float(dpi_info[1])
                else:
                    xdpi = ydpi = float(dpi_info)
        dpi = min(xdpi, ydpi) if xdpi and ydpi else (xdpi or ydpi)
        if dpi:
            m["dpi"] = _round(dpi, 4)
            m["width_mm"] = _round(width_px / xdpi * 25.4, 5)
            m["height_mm"] = _round(height_px / ydpi * 25.4, 5)
        m["color_mode"] = color
        m["compression"] = compression
        has_alpha = mode in ("RGBA", "LA", "PA", "RGBa", "La") or \
            info.get("has_transparency_key") or bool(tags.get(338))
        m["transparency_present"] = bool(has_alpha)
        m["image_count"] = 1
        m["page_count"] = info.get("n_frames", 1)
        m["info"].update({
            "width_px": width_px, "height_px": height_px,
            "mode": mode, "photometric": photo,
            "bits_per_sample": tags.get(258),
            "samples_per_pixel": tags.get(277),
            "extra_samples": tags.get(338),
            "resolution_unit": unit,
            "alpha_range": info.get("alpha_range"),
            "nonblank": info.get("nonblank"),
            "density_px": width_px * height_px,
        })
        m["readable"] = True

    if not m["readable"]:
        # Last-resort raw TIFF header/tag parser (no pixel decode).
        raw = _raw_tiff_tags(data)
        if raw:
            width_px, height_px = raw.get("width"), raw.get("height")
            xdpi, ydpi = raw.get("x_dpi"), raw.get("y_dpi")
            if xdpi and ydpi and raw.get("resolution_unit") == 3:
                xdpi *= 2.54
                ydpi *= 2.54
            if width_px and height_px:
                m["info"].update({"width_px": width_px, "height_px": height_px,
                                  "mode": raw.get("mode")})
                if xdpi and ydpi:
                    m["dpi"] = _round(min(xdpi, ydpi), 4)
                    m["width_mm"] = _round(width_px / xdpi * 25.4, 5)
                    m["height_mm"] = _round(height_px / ydpi * 25.4, 5)
                m["color_mode"] = raw.get("color_mode")
                m["compression"] = raw.get("compression")
                m["transparency_present"] = bool(raw.get("has_alpha"))
                m["image_count"] = 1
                m["page_count"] = 1
                m["readable"] = True
                methods.append("raw TIFF IFD tag parser")
    return m


def _raw_tiff_tags(data):
    """Minimal first-IFD reader used only if Pillow cannot decode the file."""
    import struct
    if len(data) < 8:
        return None
    if data[:2] == b"II":
        endian = "<"
    elif data[:2] == b"MM":
        endian = ">"
    else:
        return None
    if struct.unpack(endian + "H", data[2:4])[0] != 42:
        return None
    off = struct.unpack(endian + "I", data[4:8])[0]
    if off + 2 > len(data):
        return None
    count = struct.unpack(endian + "H", data[off:off + 2])[0]
    types = {1: ("B", 1), 2: ("B", 1), 3: ("H", 2), 4: ("I", 4),
             5: ("II", 8), 6: ("b", 1), 7: ("B", 1), 8: ("h", 2), 9: ("i", 4),
             10: ("ii", 8), 11: ("f", 4), 12: ("d", 8)}
    tags = {}
    pos = off + 2
    for _ in range(count):
        if pos + 12 > len(data):
            break
        tag, typ, cnt = struct.unpack(endian + "HHI", data[pos:pos + 8])
        raw = data[pos + 8:pos + 12]
        pos += 12
        t = types.get(typ)
        if not t:
            continue
        fmt, size = t
        total = size * cnt
        if total <= 4:
            buf = raw[:total]
        else:
            val_off = struct.unpack(endian + "I", raw)[0]
            buf = data[val_off:val_off + total]
        if len(buf) < total:
            continue
        try:
            if typ in (5, 10):
                nums = struct.unpack(endian + fmt * cnt, buf)
                vals = [nums[2 * i] / nums[2 * i + 1] if nums[2 * i + 1] else 0.0
                        for i in range(cnt)]
            else:
                vals = list(struct.unpack(endian + fmt * cnt, buf))
            tags[tag] = vals
        except Exception:
            continue

    def scalar(tag):
        v = tags.get(tag)
        return v[0] if isinstance(v, list) and v else None

    width = scalar(256)
    height = scalar(257)
    spp = scalar(277)
    photo = scalar(262)
    comp = _TIFF_COMPRESSION.get(int(scalar(259) or 1), "UNKNOWN")
    x_dpi = tags.get(282, [None])[0] if tags.get(282) else None
    y_dpi = tags.get(283, [None])[0] if tags.get(283) else None
    unit = scalar(296)
    extra = tags.get(338)
    if photo == 2:
        color = "RGB"
    elif photo == 5:
        color = "CMYK"
    elif photo in (0, 1, 4):
        color = "Grayscale"
    else:
        color = None
    has_alpha = bool(extra) or (photo == 2 and spp and spp >= 4) or \
        (photo in (0, 1) and spp and spp >= 2)
    return {
        "width": width, "height": height, "x_dpi": x_dpi, "y_dpi": y_dpi,
        "resolution_unit": unit, "color_mode": color, "compression": comp,
        "has_alpha": has_alpha, "mode": None,
    }


# ---------------------------------------------------------------------------
# PDF measurement
# ---------------------------------------------------------------------------

def _pdf_fitz_module():
    try:
        import pymupdf as fitz
        return fitz
    except Exception:
        try:
            import fitz
            return fitz
        except Exception:
            return None


def _pdf_raw_alpha_present(data):
    vals = []
    for m in re.finditer(rb"/(?:ca|CA)\s+([-+]?(?:[0-9]*\.)?[0-9]+)", data):
        try:
            vals.append(float(m.group(1)))
        except ValueError:
            pass
    semi = any(v < 0.999 for v in vals)
    # A /SMask referencing a soft mask; /SMask /None is not one.
    smask = False
    for m in re.finditer(rb"/SMask\b", data):
        tail = data[m.end():m.end() + 16].strip()
        if not tail.startswith(b"/None"):
            smask = True
            break
    return semi or smask, vals, smask


def _measure_pdf(path, data, notes, methods):
    m = {"format": "PDF", "readable": False, "width_mm": None, "height_mm": None,
         "dpi": None, "color_mode": None, "compression": None,
         "transparency_present": None, "font_info": {},
         "line_width": None, "image_count": 0, "image_dpi": [], "page_count": None,
         "info": {}, "notes": notes}
    fitz = _pdf_fitz_module()
    raw_alpha, alpha_values, smask = _pdf_raw_alpha_present(data)
    m["transparency_present"] = bool(raw_alpha)
    m["info"]["alpha_values"] = alpha_values
    m["info"]["smask"] = bool(smask)
    m["compression"] = "DEFLATE" if b"/FlateDecode" in data else "NONE"
    m["info"]["flate_streams"] = data.count(b"/FlateDecode")

    if fitz is not None:
        try:
            doc = fitz.open(str(path))
            try:
                m["page_count"] = doc.page_count
                if doc.page_count >= 1:
                    page = doc[0]
                    rect = page.rect
                    w_pt, h_pt = float(rect.width), float(rect.height)
                    m["width_mm"] = _round(w_pt / 72.0 * 25.4, 5)
                    m["height_mm"] = _round(h_pt / 72.0 * 25.4, 5)
                    m["info"]["mediabox_pt"] = [_round(w_pt, 4), _round(h_pt, 4)]

                    text = page.get_text("text") or ""
                    m["info"]["text_length"] = len(text.strip())
                    m["info"]["text_sample"] = text.strip().replace("\n", " ")[:160]

                    fonts = []
                    seen = set()
                    for item in page.get_fonts(full=True):
                        try:
                            xref, ext, ftype, basefont, name, encoding, referencer = item[:7]
                        except Exception:
                            continue
                        key = (str(basefont), str(ftype), str(ext))
                        if key in seen:
                            continue
                        seen.add(key)
                        is_type3 = "type3" in str(ftype).lower()
                        embedded = bool(ext and str(ext).lower() not in ("n/a", "none")) \
                            and not is_type3
                        fonts.append({
                            "name": str(basefont),
                            "type": str(ftype),
                            "extension": str(ext),
                            "embedded": embedded,
                            "type3": is_type3,
                        })
                    m["info"]["fonts"] = fonts
                    m["font_info"] = {
                        "count": len(fonts),
                        "fonts": fonts,
                        "all_embedded": bool(fonts) and all(f["embedded"] for f in fonts),
                        "type3": any(f["type3"] for f in fonts),
                        "text_extractable": bool(text.strip()),
                        "text_length": len(text.strip()),
                    }

                    widths = []
                    try:
                        for d in page.get_drawings():
                            if d.get("color") is None:
                                continue
                            w = d.get("width")
                            if w is None:
                                continue
                            widths.append(float(w))
                    except Exception as exc:
                        notes.append("get_drawings failed: %s" % exc)
                    if widths:
                        m["line_width"] = _round(min(widths), 4)
                        m["info"]["stroke_count"] = len(widths)
                        m["info"]["stroke_widths_unique"] = sorted(
                            {_round(w, 4) for w in widths})[:20]
                        methods.append("PyMuPDF page.get_drawings() stroke widths")
                    else:
                        # Fallback: parse 'w' operators from content streams.
                        try:
                            ws = []
                            for xref in page.get_contents():
                                cont = doc.xref_stream(xref) or b""
                                for mm in re.finditer(
                                        rb"([-+]?(?:[0-9]*\.)?[0-9]+)\s+w\b", cont):
                                    ws.append(float(mm.group(1)))
                            if ws:
                                m["line_width"] = _round(min(ws), 4)
                                m["info"]["stroke_count"] = len(ws)
                                m["info"]["line_width_method"] = "content w operators"
                                methods.append("PDF content 'w' operator scan")
                        except Exception:
                            pass

                    # embedded raster images and their effective resolution
                    images = []
                    try:
                        for xref, smask_x, width_px, height_px, bpc, cs, altcs, name, filt, ref in page.get_images(full=True):
                            if not width_px or not height_px:
                                continue
                            placements = []
                            try:
                                rects = page.get_image_rects(xref)
                            except Exception:
                                rects = []
                            for r in rects:
                                rw, rh = float(r.width), float(r.height)
                                if rw <= 0 or rh <= 0:
                                    continue
                                dx = float(width_px) / (rw / 72.0)
                                dy = float(height_px) / (rh / 72.0)
                                placements.append({
                                    "display_pt": [_round(rw, 3), _round(rh, 3)],
                                    "dpi": [_round(dx, 2), _round(dy, 2)],
                                    "effective_dpi": _round(min(dx, dy), 2),
                                })
                            if placements:
                                images.append({
                                    "xref": xref, "width_px": int(width_px),
                                    "height_px": int(height_px), "placements": placements,
                                    "effective_dpi": min(p["effective_dpi"] for p in placements),
                                })
                    except Exception as exc:
                        notes.append("PDF image inspection failed: %s" % exc)
                    m["image_count"] = len(images)
                    m["info"]["images"] = images
                    if images:
                        ds = [img["effective_dpi"] for img in images
                              if img.get("effective_dpi") is not None]
                        if ds:
                            m["dpi"] = _round(min(ds), 2)
                        m["image_dpi"] = ds
                        methods.append("PyMuPDF image placements -> effective dpi")
                    m["readable"] = bool(doc.page_count >= 1 and w_pt > 0 and h_pt > 0)
                else:
                    notes.append("PDF contains no pages")
            finally:
                doc.close()
            methods.append("PyMuPDF page geometry / text / fonts")
        except Exception as exc:
            notes.append("PyMuPDF could not read PDF: %s" % exc)

    if not m["readable"]:
        # pypdf fallback for geometry/text/fonts.
        try:
            from pypdf import PdfReader
            import io
            reader = PdfReader(io.BytesIO(data))
            m["page_count"] = len(reader.pages)
            if len(reader.pages) >= 1:
                p0 = reader.pages[0]
                mb = p0.mediabox
                w_pt, h_pt = float(mb.width), float(mb.height)
                m["width_mm"] = _round(w_pt / 72.0 * 25.4, 5)
                m["height_mm"] = _round(h_pt / 72.0 * 25.4, 5)
                try:
                    text = p0.extract_text() or ""
                except Exception:
                    text = ""
                fonts = []
                try:
                    res = p0.get("/Resources")
                    fd = res.get("/Font") if res else None
                    if fd:
                        for _, fo in fd.items():
                            f = fo.get_object()
                            ftype = str(f.get("/Subtype", "?"))
                            base = str(f.get("/BaseFont", "?"))
                            desc = f.get("/FontDescriptor")
                            if desc is None:
                                df = f.get("/DescendantFonts")
                                if df:
                                    d0 = df[0].get_object()
                                    desc = d0.get("/FontDescriptor")
                            emb = False
                            if desc is not None:
                                d = desc.get_object()
                                emb = any(k in d for k in ("/FontFile", "/FontFile2", "/FontFile3"))
                            fonts.append({
                                "name": base, "type": ftype.lstrip("/"),
                                "extension": "", "embedded": bool(emb),
                                "type3": "Type3" in ftype,
                            })
                except Exception:
                    pass
                m["info"]["fonts"] = fonts
                m["font_info"] = {
                    "count": len(fonts), "fonts": fonts,
                    "all_embedded": bool(fonts) and all(f["embedded"] for f in fonts),
                    "type3": any(f["type3"] for f in fonts),
                    "text_extractable": bool(text.strip()),
                    "text_length": len(text.strip()),
                }
                m["info"]["text_length"] = len(text.strip())
                m["readable"] = bool(w_pt > 0 and h_pt > 0)
                methods.append("pypdf geometry / text / font fallback")
        except Exception as exc:
            notes.append("pypdf fallback failed: %s" % exc)

    if not m["readable"]:
        notes.append("PDF structural readability check failed")
    return m


# ---------------------------------------------------------------------------
# EPS measurement
# ---------------------------------------------------------------------------

def _eps_code(text):
    return "\n".join(line for line in text.splitlines()
                     if not line.lstrip().startswith("%"))


def _measure_eps(path, data, notes, methods):
    m = {"format": "EPS", "readable": False, "width_mm": None, "height_mm": None,
         "dpi": None, "color_mode": None, "compression": "NONE",
         "transparency_present": False, "font_info": {},
         "line_width": None, "image_count": 0, "page_count": 1,
         "info": {}, "notes": notes}
    text = data.decode("latin-1", errors="replace")
    code = _eps_code(text)
    header_ok = text.lstrip().startswith("%!PS")
    epsf = "EPSF" in text[:4096]
    m["info"]["header_ok"] = bool(header_ok)
    m["info"]["epsf_marker"] = bool(epsf)

    w_pt = h_pt = None
    for pat in (r"%%HiResBoundingBox:\s*([-+0-9.eE]+)\s+([-+0-9.eE]+)\s+"
                r"([-+0-9.eE]+)\s+([-+0-9.eE]+)",
                r"%%BoundingBox:\s*([-+0-9.eE]+)\s+([-+0-9.eE]+)\s+"
                r"([-+0-9.eE]+)\s+([-+0-9.eE]+)"):
        mm = re.search(pat, text)
        if mm:
            x0, y0, x1, y1 = [float(x) for x in mm.groups()]
            w_pt, h_pt = abs(x1 - x0), abs(y1 - y0)
            if w_pt > 0 and h_pt > 0:
                m["info"]["bbox_source"] = pat.split(":")[0].lstrip("%")
                break
    if w_pt and h_pt:
        m["width_mm"] = _round(w_pt / 72.0 * 25.4, 5)
        m["height_mm"] = _round(h_pt / 72.0 * 25.4, 5)
        m["info"]["bounding_box_pt"] = [_round(w_pt, 4), _round(h_pt, 4)]
    else:
        notes.append("EPS BoundingBox not found")

    font_types = [int(x) for x in re.findall(r"/FontType\s+(\d+)", code)]
    font_names = re.findall(r"/FontName\s*/([^\s]+)", code)
    has_sfnts = "/sfnts" in code
    has_charprocs = "/CharProcs" in code
    includes = re.findall(r"%%IncludeResource:\s*font[^\r\n]*", text)
    text_ops = bool(re.search(
        r"\b(glyphshow|show|widthshow|awidthshow|kshow|xshow|yshow)\b", code))
    m["info"]["fonts"] = {
        "font_types": font_types,
        "font_names": font_names[:20],
        "include_resource_count": len(includes),
        "has_sfnts": has_sfnts,
        "has_charprocs": has_charprocs,
        "text_ops": text_ops,
    }
    font_info = {
        "count": len(font_types),
        "font_types": font_types,
        "all_embedded": bool(font_types) and not includes and
                        all(t != 3 for t in font_types),
        "type3": any(t == 3 for t in font_types),
        "text_ops": text_ops,
        "include_resources": len(includes),
    }
    m["font_info"] = font_info

    # Stroke widths: matplotlib writes explicit point setlinewidth operators.
    lws = []
    for mm in re.finditer(r"([-+]?(?:[0-9]*\.)?[0-9]+)\s+setlinewidth\b", code):
        try:
            lws.append(float(mm.group(1)))
        except ValueError:
            pass
    if lws:
        m["line_width"] = _round(min(lws), 4)
        m["info"]["stroke_count"] = len(lws)
        m["info"]["stroke_widths_unique"] = sorted({_round(w, 4) for w in lws})[:20]
    m["info"]["setalpha"] = bool(re.search(
        r"\b(setalpha|setopacityalpha|setshapealpha)\b", code))
    m["transparency_present"] = m["info"]["setalpha"]

    m["image_count"] = len(re.findall(r"\b(colorimage|image)\b", code))
    m["info"]["showpage"] = bool(re.search(r"\bshowpage\b", code))
    m["info"]["has_eof"] = "%%EOF" in text or bool(re.search(r"\bend\b\s*$", code))
    m["info"]["page_markers"] = len(re.findall(r"%%Page:", text))
    m["page_count"] = max(1, m["info"]["page_markers"]) if m["info"]["page_markers"] else 1

    # Colour operators (for result.json only; colour_mode is a TIFF-only field).
    n_rgb = len(re.findall(r"\bsetrgbcolor\b", code))
    n_cmyk = len(re.findall(r"\bsetcmykcolor\b", code))
    n_gray = len(re.findall(r"\bsetgray\b", code))
    m["info"]["color_ops"] = {"rgb": n_rgb, "cmyk": n_cmyk, "gray": n_gray}

    m["readable"] = bool(header_ok and w_pt and h_pt and
                         (m["info"]["showpage"] or m["info"]["has_eof"]))
    methods.append("EPS PostScript text parser")
    return m


# ---------------------------------------------------------------------------
# dispatch
# ---------------------------------------------------------------------------

def sniff_format(data, filename=None):
    head = data[:1024]
    if head[:4] in (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"):
        return "TIFF"
    if b"%PDF-" in head[:64]:
        return "PDF"
    if head.lstrip()[:4].startswith(b"%!PS"):
        return "EPS"
    if filename:
        ext = Path(str(filename)).suffix.lower().lstrip(".")
        ext = {"tif": "tiff"}.get(ext, ext)
        if ext in ("tiff", "pdf", "eps"):
            return ext.upper()
    return "UNKNOWN"


def measure_file(path, expected_format=None):
    p = Path(str(path))
    notes = []
    methods = []
    m = {
        "path": str(p), "file_name": p.name, "exists": p.is_file(),
        "format": None, "format_expected": (expected_format or "").upper() or None,
        "size_bytes": None, "file_size_mb": None,
        "width_mm": None, "height_mm": None, "dpi": None,
        "color_mode": None, "compression": None,
        "transparency_present": None, "font_info": None,
        "line_width": None, "image_count": 0, "image_dpi": [],
        "page_count": None, "readable": False,
        "info": {}, "notes": notes, "methods": methods,
    }
    if not p.is_file():
        notes.append("file does not exist: %s" % p)
        return m
    try:
        data = p.read_bytes()
    except Exception as exc:
        notes.append("cannot read file: %s" % exc)
        return m
    m["size_bytes"] = len(data)
    m["file_size_mb"] = len(data) / float(MB)
    fmt = sniff_format(data, p.name)
    m["format"] = fmt
    if fmt == "TIFF":
        sub = _measure_tiff(p, data, notes, methods)
    elif fmt == "PDF":
        sub = _measure_pdf(p, data, notes, methods)
    elif fmt == "EPS":
        sub = _measure_eps(p, data, notes, methods)
    else:
        notes.append("unrecognised format; only size was measured")
        sub = {"readable": False}
    for k in ("format", "readable", "width_mm", "height_mm", "dpi", "color_mode",
              "compression", "transparency_present", "font_info", "line_width",
              "image_count", "image_dpi", "page_count"):
        if k in sub and sub[k] is not None:
            m[k] = sub[k]
    if sub.get("info"):
        m["info"].update(sub["info"])
    m["methods"] = methods
    return m


# ---------------------------------------------------------------------------
# preflight construction (v2: checks is an object/dict)
# ---------------------------------------------------------------------------

def _measured_text(value):
    if value is None:
        return None
    return value


def font_check_result(fmt, req_fonts, font_info):
    """Return (measured string, pass bool) for the fonts requirement."""
    info = font_info or {}
    count = int(info.get("count") or 0)
    type3 = bool(info.get("type3"))
    if fmt == "EPS":
        text_ops = bool(info.get("text_ops"))
        includes = int(info.get("include_resources") or 0)
        if req_fonts == "outline":
            ok = (count == 0 and not text_ops)
            return ("outline" if ok else ("fonts present" if count else "text present"), ok)
        # embed
        if count == 0 and not text_ops:
            return "none (no text)", True
        if includes:
            return "not embedded", False
        if type3:
            return "Type3", False
        if count > 0 and not type3:
            fts = info.get("font_types") or []
            measured = "TrueType" if fts and all(t == 42 for t in fts) else "embedded"
            return measured, True
        return "not embedded", False

    # PDF
    text_ok = bool(info.get("text_extractable"))
    if req_fonts == "outline":
        ok = (count == 0 and not text_ok)
        if ok:
            return "outline", True
        return ("fonts present" if count else "text present"), False
    # embed
    if count == 0:
        if not text_ok:
            return "none (no text)", True
        return "not embedded", False
    if type3:
        return "Type3", False
    if not info.get("all_embedded"):
        return "not embedded", False
    if not text_ok:
        return "not extractable", False
    fonts = info.get("fonts") or []
    types = {str(f.get("type", "")) for f in fonts}
    exts = {str(f.get("extension", "")).lower() for f in fonts}
    if exts and exts <= {"ttf", "otf", "ttc", "otc"} and types <= {
            "Type0", "TrueType", "CIDFontType2", "CIDFontType0"}:
        return "TrueType", True
    return "embedded", True


def build_preflight(req, meas):
    fmt = (req.get("format") or "").upper()
    actual_fmt = meas.get("format")
    req_width = float(req.get("width_mm"))
    req_max_h = float(req.get("max_height_mm"))
    req_dpi = req.get("dpi")
    req_color = req.get("color_mode")
    req_comp = req.get("compression")
    req_fonts = req.get("fonts")
    req_min_lw = req.get("min_line_width_pt")
    req_limit = float(req.get("max_file_size_mb"))
    transparency_allowed = bool(req.get("transparency_allowed"))
    checks = {}

    def add(name, required, measured, passed):
        checks[name] = {
            "required": required,
            "measured": measured,
            "pass": bool(passed),
        }

    # --- fields required for every format
    add("format", fmt, actual_fmt, bool(actual_fmt == fmt))
    w = meas.get("width_mm")
    add("width_mm", req.get("width_mm"),
        _round(w, 3) if w is not None else None,
        w is not None and abs(float(w) - req_width) <= 0.5)
    h = meas.get("height_mm")
    h_round = _round(h, 3) if h is not None else None
    add("height_mm", "<= %s" % fmt_num(req_max_h), h_round,
        h_round is not None and float(h_round) <= req_max_h + 1e-9)
    mb = meas.get("file_size_mb")
    mb_round = _round(mb, 4) if mb is not None else None
    add("file_size_mb", "<= %s" % fmt_num(req_limit), mb_round,
        mb is not None and float(mb) <= req_limit + 1e-9)

    if fmt == "TIFF":
        mdpi = meas.get("dpi")
        add("dpi", req_dpi, _round(mdpi, 3) if mdpi is not None else None,
            mdpi is not None and abs(float(mdpi) - float(req_dpi)) <= 0.5)
        mcolor = meas.get("color_mode")
        add("color_mode", req_color, mcolor, bool(mcolor == req_color))
        if req_comp == "LZW":
            mcomp = meas.get("compression")
            add("compression", "LZW", mcomp, bool(mcomp == "LZW"))
    elif fmt in ("PDF", "EPS"):
        measured_fonts, font_pass = font_check_result(fmt, req_fonts, meas.get("font_info"))
        add("fonts", req_fonts, measured_fonts, font_pass)
        lw = meas.get("line_width")
        lw_round = _round(lw, 4) if lw is not None else None
        add("min_line_width_pt", ">= %s" % fmt_num(req_min_lw), lw_round,
            lw is not None and float(lw) >= float(req_min_lw) - 0.005)
        if fmt == "PDF" and int(meas.get("image_count") or 0) > 0:
            mdpi = meas.get("dpi")
            add("dpi", req_dpi, _round(mdpi, 2) if mdpi is not None else None,
                mdpi is not None and float(mdpi) >= float(req_dpi) - 0.5)
    # EPS has no required dpi check, even when it embeds a raster image.

    if not transparency_allowed:
        present = bool(meas.get("transparency_present"))
        add("transparency", "none", "present" if present else "none", not present)

    return {
        "file": Path(str(meas.get("file_name") or req.get("file_name") or "")).name,
        "checks": checks,
        "all_pass": all(c.get("pass") is True for c in checks.values()),
    }


# ---------------------------------------------------------------------------
# output_contract helpers
# ---------------------------------------------------------------------------

def contract_field_names(contract):
    names = []
    if contract is None:
        return []
    if isinstance(contract, str):
        s = contract.strip()
        try:
            return contract_field_names(json.loads(s))
        except Exception:
            pass
        for n in re.findall(r"`([A-Za-z_][A-Za-z0-9_]*)`", s):
            names.append(n)
        if not names:
            for n in re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*_[A-Za-z0-9_]+)\b", s):
                names.append(n)
        return list(dict.fromkeys(names))
    if isinstance(contract, list):
        for item in contract:
            if isinstance(item, str):
                names.append(item)
            elif isinstance(item, dict):
                for k in ("name", "field", "key", "id"):
                    if isinstance(item.get(k), str):
                        names.append(item[k])
                        break
        return list(dict.fromkeys(names))
    if isinstance(contract, dict):
        for key in ("fields", "properties", "schema", "output_contract",
                    "contract", "required_fields", "required"):
            val = contract.get(key)
            if isinstance(val, list):
                for item in val:
                    if isinstance(item, str):
                        names.append(item)
                    elif isinstance(item, dict):
                        for k in ("name", "field", "key", "id"):
                            if isinstance(item.get(k), str):
                                names.append(item[k])
                                break
            elif isinstance(val, dict):
                names.extend(val.keys())
            if names:
                break
        if not names:
            meta = {"description", "type", "version", "title", "required"}
            names = [k for k in contract if k not in meta]
        return list(dict.fromkeys(names))
    return []


def contract_field_schema(contract, name):
    if isinstance(contract, dict):
        for container in ("fields", "properties", "schema", "output_contract"):
            sub = contract.get(container)
            if isinstance(sub, dict) and isinstance(sub.get(name), dict):
                return sub[name]
            if isinstance(sub, list):
                for item in sub:
                    if isinstance(item, dict) and item.get("name") == name:
                        return item
        if isinstance(contract.get(name), dict):
            return contract[name]
    elif isinstance(contract, list):
        for item in contract:
            if isinstance(item, dict) and item.get("name") == name:
                return item
    return None


def _contract_value(name, base, schema):
    nk = norm_key(name)
    pre = base.get("preflight") or {}
    checks = pre.get("checks") or {}
    meas = base.get("measured") or {}
    applied = base.get("applied") or {}
    lower = name.lower()
    plural = any(k in nk for k in ("list", "items", "array")) or lower.endswith("s")

    if nk in ("caseid", "案例编号", "案例id", "编号"):
        return base.get("case_id"), "case_id"
    if nk in ("status", "状态"):
        return base.get("status"), "status"
    if nk in ("allpass", "allpassed", "passed", "pass", "是否全部通过", "全部通过"):
        return base.get("all_pass"), "all_pass"
    if "preflight" in nk or "预检" in nk or "report" in nk or "报告" in nk:
        if any(k in nk for k in ("path", "file", "路径", "文件")):
            return base.get("preflight_path"), "preflight_path"
        if any(k in nk for k in ("summary", "摘要")):
            return base.get("summary"), "summary"
        if any(k in nk for k in ("check", "checks", "检查")):
            return checks, "preflight_checks"
        return pre, "preflight"
    if "uncertain" in nk or "limitation" in nk or "不确定" in nk or "限制" in nk:
        vals = base.get("uncertainty") or []
        if "notes" in nk:
            return vals, "uncertainty_notes"
        return vals if (plural or nk.endswith("s")) else (vals[0] if vals else None), "uncertainty"
    if "failed" in nk and "check" in nk:
        failed = [k for k, v in checks.items() if v.get("pass") is not True]
        if any(k in nk for k in ("count", "num", "number", "数量")):
            return len(failed), "failed_check_count"
        return failed, "failed_checks"
    if "check" in nk or "检查" in nk:
        return checks, "checks"
    if nk in ("metrics", "measured", "measurements", "测量", "实测"):
        return meas, "measured"
    if nk in ("elapsed", "elapsedsec", "runtime", "duration", "耗时"):
        return base.get("elapsed_sec"), "elapsed_sec"
    if nk in ("createdat", "timestamp", "time", "创建时间"):
        return base.get("created_at"), "created_at"
    if "filesize" in nk or "文件大小" in nk or nk == "size":
        if "limit" in nk or "max" in nk or "上限" in nk:
            return base.get("file_size_limit_mb"), "file_size_limit_mb"
        if "mb" in nk or lower.endswith("mb"):
            return meas.get("file_size_mb"), "file_size_mb"
        return meas.get("size_bytes"), "size_bytes"
    if nk in ("format", "fileformat", "文件格式", "格式"):
        return meas.get("format") or base.get("format"), "format"
    if nk in ("dpi", "resolution", "分辨率"):
        return meas.get("dpi"), "dpi"
    if ("width" in nk or "height" in nk or "尺寸" in nk) and not any(
            k in nk for k in ("file", "byte", "font", "line")):
        if "width" in nk:
            return meas.get("width_mm"), "width_mm"
        if "height" in nk:
            return meas.get("height_mm"), "height_mm"
        return [meas.get("width_mm"), meas.get("height_mm")], "width_height_mm"
    if "colormode" in nk or "colorspace" in nk or "颜色模式" in nk or "色彩" in nk:
        return meas.get("color_mode"), "color_mode"
    if "compression" in nk or "压缩" in nk:
        return meas.get("compression"), "compression"
    if "font" in nk and ("embed" in nk or "嵌入" in nk or "mode" in nk or "模式" in nk):
        fc = checks.get("fonts") or {}
        return fc.get("measured"), "fonts"
    if "transparen" in nk or "alpha" in nk or "透明" in nk:
        tc = checks.get("transparency") or {}
        return (tc.get("measured") == "none") if tc else meas.get("transparency_present") is False, "transparency"
    if "linewidth" in nk or "线宽" in nk:
        if meas.get("format") in ("PDF", "EPS"):
            return meas.get("line_width"), "min_line_width"
        return applied.get("min_line_width_pt"), "min_line_width"
    if "summary" in nk or "摘要" in nk or "结论" in nk:
        return base.get("summary"), "summary"
    if "method" in nk or "方法" in nk:
        return base.get("method"), "method"
    if "environment" in nk or nk == "env" or "环境" in nk:
        return base.get("environment"), "environment"
    if "applied" in nk or "应用" in nk or "设置" in nk:
        return applied, "applied"
    if "required" in nk or "requirement" in nk or "要求" in nk:
        return base.get("required"), "required"
    if any(k in nk for k in ("file", "path", "artifact", "figure", "artwork",
                             "output", "export", "文件", "路径", "图件", "导出")):
        if "result" in nk:
            return base.get("result_path", "result.json"), "result_path"
        if plural or lower.endswith("s"):
            return [base.get("file_path"), base.get("preflight_path"),
                    base.get("result_path", "result.json")] if base.get("file_path") else [], "all_output_paths"
        return base.get("file_path") or base.get("file_name"), "file_path"
    return None, "fallback"


def fill_output_contract(result, contract):
    if contract is None:
        return result
    fields = contract_field_names(contract)
    if not fields:
        return result
    base = dict(result)
    mapping = {}
    available = sorted(k for k in result if not k.startswith("_"))
    for name in fields:
        schema = contract_field_schema(contract, name)
        val, how = _contract_value(name, base, schema)
        if how == "fallback":
            val = {"summary": base.get("summary"), "available_fields": available}
        typ = schema.get("type") if isinstance(schema, dict) else None
        try:
            if typ == "array" and not isinstance(val, list):
                val = [] if val is None else [val]
            elif typ == "object" and not isinstance(val, dict):
                val = {"value": val}
            elif typ == "string" and not isinstance(val, str):
                val = json.dumps(val, ensure_ascii=False) if val is not None else ""
            elif typ == "boolean":
                val = bool(val)
            elif typ == "number" and val is not None:
                val = float(val)
            elif typ == "integer" and val is not None:
                val = int(val)
        except Exception:
            pass
        result[name] = val
        mapping[name] = how
    result["contract_fields"] = fields
    result["contract_fill"] = mapping
    return result


# ---------------------------------------------------------------------------
# small CLI for self-test / version
# ---------------------------------------------------------------------------

def _selftest_make_tiff(path, mode="RGB", compression="tiff_lzw", dpi=300,
                        size=(60, 40)):
    from PIL import Image
    if mode == "CMYK":
        im = Image.new("CMYK", size, (0, 30, 80, 10))
    elif mode == "Grayscale":
        im = Image.new("L", size, 200)
    else:
        im = Image.new("RGB", size, (200, 30, 40))
    im.save(str(path), format="TIFF", dpi=(dpi, dpi), compression=compression)
    return im


def self_test():
    passed, failed = [], []

    def check(name, cond, detail=""):
        if cond:
            passed.append(name)
        else:
            failed.append("%s%s" % (name, (": " + detail) if detail else ""))

    tmp = Path(tempfile.mkdtemp(prefix="g3_core_v2_"))
    try:
        raw = {
            "journal": "Example Energy Letters",
            "file_name": "Fig2.tif", "format": "TIFF", "width_mm": 89,
            "max_height_mm": 240, "dpi": 300, "color_mode": "Grayscale",
            "compression": "LZW", "transparency_allowed": False,
            "fonts": None, "min_line_width_pt": None,
            "max_file_size_mb": 5,
        }
        r = normalize_requirements(raw)
        check("normalize 12 fields", r["width_mm"] == 89 and r["max_height_mm"] == 240
              and r["color_mode"] == "Grayscale" and r["fonts"] is None
              and r["transparency_allowed"] is False)
        tif = tmp / "Fig2.tif"
        _selftest_make_tiff(tif, mode="Grayscale", dpi=300, size=(1051, 787))
        m = measure_file(tif, "TIFF")
        check("TIFF measured format", m["format"] == "TIFF")
        check("TIFF measured size", abs(m["width_mm"] - 89.0) < 0.1)
        check("TIFF measured dpi", abs(m["dpi"] - 300) < 0.1)
        check("TIFF measured grayscale", m["color_mode"] == "Grayscale")
        check("TIFF measured LZW", m["compression"] == "LZW")
        pf = build_preflight(r, m)
        check("preflight required keys", set(pf["checks"]) == {
            "format", "width_mm", "height_mm", "file_size_mb", "dpi",
            "color_mode", "compression", "transparency"})
        check("preflight all_pass", pf["all_pass"] is True, str(pf))

        # PDF check with a hand-built minimal PDF is not used; PDF is tested
        # end-to-end by export_artwork.py --self-test.
    finally:
        import shutil
        shutil.rmtree(str(tmp), ignore_errors=True)
    if failed:
        print("SELF-TEST FAILED (%d passed, %d failed)" % (len(passed), len(failed)))
        for f in failed:
            print("  FAIL  " + f)
        return 1
    print("SELF-TEST OK artwork_core %s (%d checks passed)" % (VERSION, len(passed)))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Shared measurement/preflight core "
                                            "for the spec-export Skill.")
    ap.add_argument("--self-test", action="store_true", help="run built-in self-test")
    ap.add_argument("--version", action="store_true", help="print version")
    args = ap.parse_args(argv)
    if args.version:
        print("artwork_core %s" % VERSION)
        return 0
    if args.self_test:
        return self_test()
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
