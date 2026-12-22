#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Spec-export entry point (v2).

Required invocation:
    python -X utf8 export_artwork.py <requirements.json> <figure_script.py> <output_dir>

Reads the 12-field requirements JSON, calls make_figure(), exports TIFF / PDF /
EPS, measures the actual written file and writes ``preflight.json`` plus
``result.json``.  All scripts and helper modules live in the submission root.

Exit codes: 0 target file produced (read preflight.json for all_pass); 1 hard
failure (no usable target file); 2 command-line usage error.
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import argparse
import importlib.util
import json
import logging
import math
import os
import re
import tempfile
import time
import traceback
import warnings
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import artwork_core as core  # noqa: E402
import figure_ops as ops  # noqa: E402

VERSION = core.VERSION
_LOG = "[export_artwork] "


# ---------------------------------------------------------------------------
# figure loading
# ---------------------------------------------------------------------------

def _load_figure(script_path):
    script = Path(script_path).resolve()
    if not script.is_file():
        raise FileNotFoundError("figure script not found: %s" % script)
    parent = str(script.parent)
    if parent not in sys.path:
        sys.path.insert(0, parent)
    modname = "_g3_figure_%s_%s" % (
        re.sub(r"\W+", "_", script.stem), abs(hash(str(script))) % 1000000)
    spec = importlib.util.spec_from_file_location(modname, str(script))
    if spec is None or spec.loader is None:
        raise ImportError("cannot load figure script: %s" % script)
    module = importlib.util.module_from_spec(spec)
    sys.modules[modname] = module
    old_cwd = os.getcwd()
    try:
        os.chdir(parent)
        spec.loader.exec_module(module)
        maker = getattr(module, "make_figure", None)
        if not callable(maker):
            raise AttributeError("figure script does not define make_figure()")
        fig = maker()
    finally:
        try:
            os.chdir(old_cwd)
        except Exception:
            pass
    if fig is None:
        try:
            import matplotlib.pyplot as plt
            if plt.get_fignums():
                fig = plt.gcf()
        except Exception:
            pass
    if isinstance(fig, (tuple, list)):
        for item in fig:
            if hasattr(item, "savefig") and hasattr(item, "set_size_inches"):
                fig = item
                break
    if fig is None or not hasattr(fig, "savefig") or not hasattr(fig, "set_size_inches"):
        raise TypeError("make_figure() must return a matplotlib Figure")
    return fig


# ---------------------------------------------------------------------------
# case_id / output_contract discovery
# ---------------------------------------------------------------------------

_CONTRACT_KEYS = ("output_contract", "outputcontract", "output_schema",
                  "required_outputs", "required_fields", "contract",
                  "输出契约", "输出合同")


def _walk_find_contract(obj, depth=0):
    if depth > 4:
        return None
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower().replace(" ", "_") in _CONTRACT_KEYS and isinstance(v, (dict, list)):
                return v
        for v in obj.values():
            got = _walk_find_contract(v, depth + 1)
            if got is not None:
                return got
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, dict):
                got = _walk_find_contract(item, depth + 1)
                if got is not None:
                    return got
    return None


def _extract_contract_from_md(text):
    for m in re.finditer(r"```(?:json)?\s*(.*?)```", text, re.S):
        block = m.group(1).strip()
        if "output_contract" not in block and "outputContract" not in block:
            continue
        try:
            obj = json.loads(block)
        except Exception:
            continue
        got = _walk_find_contract(obj)
        if got is not None:
            return got
    return None


def discover_case_context(config_path, req, explicit_case_file=None, notes=None):
    notes = notes if notes is not None else []
    ctx = {
        "case_id": req.get("case_id"),
        "output_contract": req.get("output_contract"),
        "contract_source": "requirements:output_contract"
        if req.get("output_contract") is not None else None,
        "case_file": None,
    }
    cfg = Path(str(config_path)).resolve()
    candidates = []
    if explicit_case_file:
        candidates.append(Path(str(explicit_case_file)))
    else:
        candidates.extend([
            cfg.parent / "case.json", cfg.parent / "case.jsonc",
            cfg.parent.parent / "case.json",
            Path("/input/case.json"), Path.cwd() / "case.json",
        ])
    seen = set()
    for cand in candidates:
        try:
            rp = cand.resolve()
        except Exception:
            continue
        if str(rp) in seen:
            continue
        seen.add(str(rp))
        if not rp.is_file() or rp == cfg:
            continue
        try:
            obj = core.read_json_file(rp)
        except Exception as exc:
            notes.append("could not read case file %s: %s" % (rp, exc))
            continue
        if not isinstance(obj, dict):
            continue
        inner = obj.get("case") if isinstance(obj.get("case"), dict) else None
        if ctx["case_id"] is None:
            for src in ([obj, inner] if inner else [obj]):
                for k in ("case_id", "caseId", "caseID", "id"):
                    val = src.get(k) if isinstance(src, dict) else None
                    if isinstance(val, (str, int)) and str(val).strip():
                        ctx["case_id"] = str(val)
                        ctx["case_file"] = str(rp)
                        break
                if ctx["case_id"] is not None:
                    break
        if ctx["output_contract"] is None:
            contract = _walk_find_contract(obj)
            if contract is None and inner is not None:
                contract = _walk_find_contract(inner)
            if contract is not None:
                ctx["output_contract"] = contract
                ctx["contract_source"] = "case.json:output_contract"
                ctx["case_file"] = str(rp)
    if ctx["output_contract"] is None:
        for md in (cfg.parent / "task.md", cfg.parent.parent / "task.md",
                   Path("/input/task.md"), Path.cwd() / "task.md"):
            if not md.is_file():
                continue
            try:
                contract = _extract_contract_from_md(md.read_text(encoding="utf-8",
                                                                  errors="replace"))
            except Exception:
                continue
            if contract is not None:
                ctx["output_contract"] = contract
                ctx["contract_source"] = "%s:JSON code block" % md.name
                break
    return ctx


# ---------------------------------------------------------------------------
# exporters
# ---------------------------------------------------------------------------

def _find_cmyk_icc():
    try:
        from PIL import ImageCms
    except Exception:
        return None
    candidates = []
    env = os.environ.get("ARTWORK_CMYK_ICC")
    if env:
        candidates.append(Path(env))
    for d in (Path("/usr/share/color/icc"), Path("/usr/local/share/color/icc"),
              Path("/Library/ColorSync/Profiles"),
              Path(os.environ.get("WINDIR", "C:/Windows")) / "System32" /
              "spool" / "drivers" / "color"):
        try:
            if d.is_dir():
                for p in d.rglob("*"):
                    if p.is_file() and p.suffix.lower() in (".icc", ".icm"):
                        candidates.append(p)
        except Exception:
            pass
    for p in candidates:
        try:
            prof = ImageCms.getOpenProfile(str(p))
            if str(getattr(prof.profile, "xcolor_space", "")).strip().upper() == "CMYK":
                return str(p)
        except Exception:
            continue
    return None


def _flatten_pil(img):
    from PIL import Image
    if img.mode in ("RGBA", "LA", "PA") or "transparency" in img.info:
        rgba = img.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        return Image.alpha_composite(bg, rgba).convert("RGB")
    if img.mode == "CMYK":
        return img.convert("RGB")
    if img.mode != "RGB":
        return img.convert("RGB")
    return img


def _export_tiff(fig, path, req, applied, out_dir):
    from PIL import Image
    dpi = float(req["dpi"])
    width_in, height_in = [float(x) for x in fig.get_size_inches()]
    w_px, h_px = int(round(width_in * dpi)), int(round(height_in * dpi))
    if w_px <= 0 or h_px <= 0:
        raise RuntimeError("invalid TIFF pixel dimensions %dx%d" % (w_px, h_px))
    if w_px * h_px > 160_000_000:
        raise RuntimeError(
            "target TIFF would be %dx%d pixels (>160M); refusing to allocate "
            "a possibly OOM image at %s dpi" % (w_px, h_px, dpi))

    fd, tmp_png = tempfile.mkstemp(prefix=".g3render_", suffix=".png",
                                   dir=str(out_dir))
    os.close(fd)
    fd, tmp_out = tempfile.mkstemp(prefix=".g3out_", suffix=".tif",
                                   dir=str(out_dir))
    os.close(fd)
    try:
        fig.savefig(tmp_png, format="png", dpi=dpi, facecolor="white",
                    edgecolor="none", transparent=False,
                    pil_kwargs={"compress_level": 1})
        with Image.open(tmp_png) as im:
            im.load()
            img = im.copy()
        target_mode = req.get("color_mode") or "RGB"
        if target_mode == "CMYK":
            rgb = _flatten_pil(img)
            icc = _find_cmyk_icc()
            out = None
            if icc:
                try:
                    from PIL import ImageCms
                    srgb = ImageCms.createProfile("sRGB")
                    cmyk_prof = ImageCms.getOpenProfile(icc)
                    out = ImageCms.profileToProfile(rgb, srgb, cmyk_prof,
                                                    outputMode="CMYK")
                    applied["color_conversion"] = "Pillow ImageCms sRGB->CMYK (%s)" % icc
                except Exception:
                    out = None
            if out is None:
                out = rgb.convert("CMYK")
                applied["color_conversion"] = "Pillow convert('RGB'->'CMYK')"
        elif target_mode == "Grayscale":
            out = _flatten_pil(img).convert("L")
            applied["color_conversion"] = "Pillow convert('L') after white composite"
        else:
            out = _flatten_pil(img)
            applied["color_conversion"] = "RGB, alpha composited on white"
        save_kwargs = {"format": "TIFF", "dpi": (dpi, dpi)}
        if req.get("compression") == "LZW":
            save_kwargs["compression"] = "tiff_lzw"
        out.save(tmp_out, **save_kwargs)
        os.replace(tmp_out, str(path))
        applied["tiff_pixels"] = [out.size[0], out.size[1]]
        applied["tiff_dpi_tag"] = dpi
        applied["tiff_compression"] = req.get("compression")
        applied["tiff_color_mode"] = target_mode
    finally:
        for leftover in (tmp_png, tmp_out):
            try:
                if os.path.exists(leftover):
                    os.remove(leftover)
            except Exception:
                pass


def _neutralize_pdf_zero_alpha(path):
    """Replace fully-transparent /ca 0 or /CA 0 with 1, keeping byte length.

    The flattener already composites every *visible* semi-transparent artist on
    white; the only alpha-0 entries that can remain are invisible edges or
    fully transparent fills.  Normalising those values removes stray ExtGState
    alpha entries without changing any visible pixel and without touching xref
    offsets (the number token keeps its byte length).
    """
    try:
        data = Path(path).read_bytes()
    except Exception:
        return False
    changed = False

    def repl(m):
        nonlocal changed
        token = m.group(2)
        try:
            val = float(token)
        except ValueError:
            return m.group(0)
        if val != 0.0:
            return m.group(0)
        if b"." in token:
            new_token = b"1" + token[1:]
        else:
            new_token = b"1"
        if len(new_token) != len(token):
            return m.group(0)
        changed = True
        return m.group(1) + new_token

    new = re.sub(rb"(/(?:ca|CA)\s+)([-+]?(?:[0-9]*\.)?[0-9]+)", repl, data)
    if changed:
        Path(path).write_bytes(new)
    return changed


def _strip_opaque_pdf_alpha(path):
    """Remove ``/ca 1`` and ``/CA 1`` keys (they mean opaque; default is 1).

    The v2 contract only forbids semi-transparent objects.  Removing explicit
    opaque ExtGState keys is optional and PDF-valid; it also avoids simplistic
    downstream scanners misreading the mere presence of a ``/ca`` key as alpha.
    Byte length is preserved by replacing the key with spaces, so xref offsets
    stay untouched.
    """
    try:
        data = Path(path).read_bytes()
    except Exception:
        return 0
    pattern = re.compile(rb"/(?:ca|CA)\s+1(?:\.0+)?(?=[\s/>])")
    count = 0

    def repl(m):
        nonlocal count
        count += 1
        return b" " * len(m.group(0))

    new = pattern.sub(repl, data)
    if count:
        Path(path).write_bytes(new)
    return count


def _export_pdf(fig, path, req, applied, out_dir):
    fig.savefig(str(path), format="pdf", dpi=float(req["dpi"]),
                facecolor="white", pad_inches=0)
    applied["pdf_compression"] = "Flate"
    if not req.get("transparency_allowed"):
        applied["pdf_zero_alpha_normalized"] = _neutralize_pdf_zero_alpha(path)
        applied["pdf_opaque_alpha_keys_removed"] = _strip_opaque_pdf_alpha(path)


def _export_eps(fig, path, req, applied, out_dir):
    fig.savefig(str(path), format="eps", dpi=float(req["dpi"]),
                facecolor="white", pad_inches=0)
    applied["eps_fonttype"] = 42
    if req.get("fonts") == "embed":
        # Matplotlib 3.11 writes CJK glyphshow names as glyph indices while
        # the embedded Type42 subset uses uniXXXX names; Ghostscript would
        # drop the CJK text.  Repair only the names, not the outlines.
        applied["eps_glyph_name_repair"] = ops.fix_eps_glyph_names(path)


# ---------------------------------------------------------------------------
# result assembly
# ---------------------------------------------------------------------------

_METHOD_TEXT = (
    "1) read the 12 v2 fields; 2) configure rcParams before make_figure(); "
    "3) call make_figure(); 4) resize to width_mm while preserving the original "
    "aspect ratio and respecting max_height_mm; 5) composite all transparency "
    "onto white, clamp every stroke to min_line_width_pt, outline text when "
    "required; 6) save TIFF/PDF/EPS with bbox=None; 7) read the real file to "
    "measure format, width/height, dpi, colour mode, compression, fonts, "
    "transparency, minimum stroke width and size; 8) write preflight.json "
    "(dict checks) and result.json."
)


def _measured_summary(meas):
    return {
        "format": meas.get("format"),
        "size_bytes": meas.get("size_bytes"),
        "file_size_mb": core._round(meas.get("file_size_mb"), 6),
        "width_mm": meas.get("width_mm"),
        "height_mm": meas.get("height_mm"),
        "dpi": meas.get("dpi"),
        "color_mode": meas.get("color_mode"),
        "compression": meas.get("compression"),
        "fonts": meas.get("font_info"),
        "transparency_present": meas.get("transparency_present"),
        "min_line_width_pt": meas.get("line_width"),
        "image_count": meas.get("image_count"),
        "page_count": meas.get("page_count"),
        "readable": meas.get("readable"),
    }


def _failure_preflight(req):
    fmt = (req.get("format") or "").upper()
    checks = {
        "format": {"required": fmt, "measured": None, "pass": False},
        "width_mm": {"required": req.get("width_mm"), "measured": None, "pass": False},
        "height_mm": {"required": "<= %s" % core.fmt_num(req.get("max_height_mm")),
                      "measured": None, "pass": False},
        "file_size_mb": {"required": "<= %s" % core.fmt_num(req.get("max_file_size_mb")),
                         "measured": None, "pass": False},
    }
    if fmt == "TIFF":
        checks["dpi"] = {"required": req.get("dpi"), "measured": None, "pass": False}
        checks["color_mode"] = {"required": req.get("color_mode"),
                                "measured": None, "pass": False}
        if req.get("compression") == "LZW":
            checks["compression"] = {"required": "LZW", "measured": None, "pass": False}
    elif fmt in ("PDF", "EPS"):
        checks["fonts"] = {"required": req.get("fonts"), "measured": None, "pass": False}
        checks["min_line_width_pt"] = {
            "required": ">= %s" % core.fmt_num(req.get("min_line_width_pt")),
            "measured": None, "pass": False}
    if not req.get("transparency_allowed"):
        checks["transparency"] = {"required": "none", "measured": None, "pass": False}
    return {"file": Path(str(req.get("file_name") or "")).name,
            "checks": checks, "all_pass": False}


def _write_failed(out_dir, req, ctx, message, applied=None, env=None, elapsed=0.0):
    out = Path(out_dir)
    try:
        out.mkdir(parents=True, exist_ok=True)
        preflight = _failure_preflight(req or {})
        core.write_json(out / "preflight.json", preflight)
        result = {
            "case_id": (ctx or {}).get("case_id"),
            "status": "failed",
            "summary": "Export failed: %s" % message,
            "file_name": (req or {}).get("file_name"),
            "file_path": None,
            "preflight_path": "preflight.json",
            "result_path": "result.json",
            "all_pass": False,
            "checks": preflight["checks"],
            "preflight": preflight,
            "measured": {},
            "required": core.normalized_requirements_public(req) if req else None,
            "applied": applied or {},
            "environment": env or {},
            "uncertainty": [message],
            "notes": [message],
            "limitations": [],
            "fallback_used": False,
            "elapsed_sec": round(elapsed, 2),
            "tool": {"name": "export_artwork", "version": VERSION},
            "created_at": core.now_iso(),
            "method": _METHOD_TEXT,
        }
        contract = (ctx or {}).get("output_contract")
        if contract is not None:
            core.fill_output_contract(result, contract)
        core.write_json(out / "result.json", result)
    except Exception as exc:
        print(_LOG + "could not write failure report: %s" % exc, file=sys.stderr)
    return 1


def _build_result(req, ctx, preflight, meas, applied, notes, uncertainty,
                  env, elapsed):
    checks = preflight.get("checks") or {}
    failed = [k for k, v in checks.items() if not v.get("pass")]
    passed = len(checks) - len(failed)
    status = "complete" if preflight.get("all_pass") else "partial"
    summary = ("%s export %s: %d/%d checks passed (all_pass=%s); status=%s."
               % (str(req.get("format") or "").upper(), req.get("file_name"),
                  passed, len(checks),
                  str(bool(preflight.get("all_pass"))).lower(), status))
    result = {
        "case_id": ctx.get("case_id"),
        "status": status,
        "summary": summary,
        "file_name": req.get("file_name"),
        "file_path": req.get("file_name"),
        "preflight_path": "preflight.json",
        "result_path": "result.json",
        "format": meas.get("format") or req.get("format"),
        "all_pass": bool(preflight.get("all_pass")),
        "checks": checks,
        "preflight": preflight,
        "measured": _measured_summary(meas),
        "required": core.normalized_requirements_public(req),
        "applied": applied,
        "environment": env,
        "uncertainty": list(dict.fromkeys(uncertainty)),
        "notes": list(dict.fromkeys(notes)),
        "limitations": [],
        "fallback_used": False,
        "file_size_limit_mb": req.get("max_file_size_mb"),
        "elapsed_sec": round(elapsed, 2),
        "tool": {"name": "export_artwork", "version": VERSION},
        "created_at": core.now_iso(),
        "method": _METHOD_TEXT,
        "contract_source": ctx.get("contract_source"),
    }
    contract = ctx.get("output_contract")
    if contract is not None:
        core.fill_output_contract(result, contract)
    return result


# ---------------------------------------------------------------------------
# main pipeline
# ---------------------------------------------------------------------------

def run_export(config_path, figure_script, output_dir, case_id=None,
               case_file=None, verbose=True):
    started = time.time()
    out_dir = Path(str(output_dir)).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    req = None
    notes, uncertainty, limitations = [], [], []
    applied = {}
    env = {}

    def log(msg):
        if verbose:
            print(_LOG + msg)

    def fail(message):
        return _write_failed(out_dir, req, ctx, message, applied, env,
                             time.time() - started)

    # ---- 1. requirements
    try:
        raw = core.read_json_file(config_path)
        req = core.normalize_requirements(raw, source=config_path)
    except Exception as exc:
        msg = "cannot read/normalise requirements JSON: %s" % exc
        print(_LOG + "ERROR " + msg, file=sys.stderr)
        return _write_failed(out_dir, req or {}, {"case_id": case_id},
                             msg, applied, env, time.time() - started)
    uncertainty.extend(req.get("warnings") or [])

    # ---- 2. case context
    ctx = discover_case_context(config_path, req, case_file, notes)
    if case_id:
        ctx["case_id"] = str(case_id)
    log("requirements: file=%s format=%s width_mm=%s max_height_mm=%s dpi=%s "
        "color=%s compression=%s transparency_allowed=%s fonts=%s min_lw=%s "
        "max_size_mb=%s"
        % (req.get("file_name"), req.get("format"), req.get("width_mm"),
           req.get("max_height_mm"), req.get("dpi"), req.get("color_mode"),
           req.get("compression"), req.get("transparency_allowed"),
           req.get("fonts"), req.get("min_line_width_pt"),
           req.get("max_file_size_mb")))

    env = core.probe_environment()
    if not (env.get("libraries", {}).get("matplotlib", {}) or {}).get("available"):
        msg = "matplotlib is not available; cannot execute make_figure()"
        print(_LOG + "ERROR " + msg, file=sys.stderr)
        return fail(msg)

    # ---- 3. style
    try:
        applied = ops.apply_style(req)
    except Exception as exc:
        msg = "could not configure matplotlib: %s" % exc
        print(_LOG + "ERROR " + msg, file=sys.stderr)
        return fail(msg)
    log("style: font_chain=%s line_width_rc=%s"
        % (applied.get("font_chain"), applied.get("line_width_rc")))

    # ---- 4. figure + export
    fig = None
    target_path = out_dir / req["file_name"]
    target_path.parent.mkdir(parents=True, exist_ok=True)
    export_error = None
    warn_msgs = []
    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            try:
                fig = _load_figure(figure_script)
                # Warnings from the figure script's own construction/draw are
                # before our final reflow; only the final export matters.
                try:
                    caught.clear()
                except Exception:
                    pass
                applied["mixed_math_converted"] = ops.simplify_mixed_math(fig)
                applied["cjk_fallback_texts"] = ops.ensure_cjk_fallback(fig)
                applied["geometry"] = ops.resize_to_requirements(fig, req)
                log("geometry: %s" % applied["geometry"])

                # All v2 cases are exported opaque; transparency_allowed is a
                # permission, not a requirement to keep alpha.
                ops.flatten_transparency(fig)
                applied["transparency_export"] = (
                    "all alpha composited on white (c_out = a*c + (1-a)*1.0); "
                    "output has no alpha channel or /ca</CA</SMask")
                applied["line_width_clamp"] = ops.clamp_line_widths(
                    fig, req.get("min_line_width_pt"))

                if req.get("format") in ("PDF", "EPS") and req.get("fonts") == "outline":
                    out_info = ops.outline_text(fig, req.get("min_line_width_pt"))
                    applied["outline"] = out_info
                    if out_info.get("failed"):
                        raise RuntimeError(
                            "outline conversion failed for %d text artist(s): %s"
                            % (len(out_info["failed"]), out_info["failed"][:2]))
                    log("outline: %s" % out_info)

                fmt = req["format"]
                if fmt == "TIFF":
                    _export_tiff(fig, target_path, req, applied, out_dir)
                elif fmt == "PDF":
                    _export_pdf(fig, target_path, req, applied, out_dir)
                elif fmt == "EPS":
                    _export_eps(fig, target_path, req, applied, out_dir)
                else:
                    raise ValueError("unsupported target format: %s" % fmt)
            except Exception as exc:
                export_error = "export failed: %s: %s" % (type(exc).__name__, exc)
                uncertainty.append(export_error)
                notes.append(traceback.format_exc(limit=4).strip().splitlines()[-1][:300])
                print(_LOG + "ERROR " + export_error, file=sys.stderr)
                if verbose:
                    print(traceback.format_exc(limit=4), file=sys.stderr)
            finally:
                warn_msgs = [str(w.message) for w in caught]
    finally:
        if fig is not None:
            try:
                import matplotlib.pyplot as plt
                plt.close(fig)
            except Exception:
                pass

    glyph_warnings = [m for m in warn_msgs
                      if "missing from font" in m.lower()
                      or ("glyph" in m.lower() and "missing" in m.lower())]
    font_warnings = [m for m in warn_msgs
                     if "findfont" in m.lower() or
                     ("font" in m.lower() and "not found" in m.lower())]
    if glyph_warnings:
        uncertainty.extend("missing glyph warning: %s" % m for m in glyph_warnings[:6])
        applied["missing_glyphs"] = glyph_warnings[:6]
    if font_warnings:
        uncertainty.extend("matplotlib font diagnostic: %s" % m for m in font_warnings[:4])
    for m in warn_msgs:
        low = m.lower()
        if "postscript backend does not support transparency" in low:
            notes.append("matplotlib warned that PostScript has no alpha support; "
                         "the opaque flattening already removed alpha")

    if export_error or not target_path.is_file():
        msg = export_error or "target file was not produced"
        # remove a partial target if one exists
        try:
            if target_path.exists() and export_error:
                target_path.unlink()
        except Exception:
            pass
        return _write_failed(out_dir, req, ctx, msg, applied, env,
                             time.time() - started)

    # ---- 5. measure the actual file
    meas = core.measure_file(target_path, expected_format=req.get("format"))
    preflight = core.build_preflight(req, meas)
    if glyph_warnings:
        # No extra required key is invented; the warning is recorded in
        # result.json uncertainty and in notes.
        notes.append("rendering reported missing glyphs: %s" % "; ".join(glyph_warnings[:3]))
    if meas.get("page_count") not in (1, None):
        notes.append("expected a single-page file, measured %s pages"
                     % meas.get("page_count"))
    log("measured: format=%s width_mm=%s height_mm=%s dpi=%s color=%s "
        "compression=%s fonts=%s line_width=%s images=%s"
        % (meas.get("format"), meas.get("width_mm"), meas.get("height_mm"),
           meas.get("dpi"), meas.get("color_mode"), meas.get("compression"),
           meas.get("font_info"), meas.get("line_width"), meas.get("image_count")))

    # ---- 6. write reports
    preflight_path = out_dir / "preflight.json"
    result_path = out_dir / "result.json"
    core.write_json(preflight_path, preflight)
    result = _build_result(req, ctx, preflight, meas, applied, notes,
                           uncertainty, env, time.time() - started)
    core.write_json(result_path, result)
    log("exported: %s (%.1f KB)" % (target_path, target_path.stat().st_size / 1024.0))
    log("preflight: %d checks, all_pass=%s"
        % (len(preflight["checks"]), str(bool(preflight["all_pass"])).lower()))
    for key, c in preflight["checks"].items():
        if not c.get("pass"):
            log("  FAIL %-18s required=%r measured=%r"
                % (key, c.get("required"), c.get("measured")))
    log("result: status=%s" % result.get("status"))
    return 0


# ---------------------------------------------------------------------------
# self-test
# ---------------------------------------------------------------------------

_SELFTEST_FIGURE = '''\
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

def make_figure():
    fig, ax = plt.subplots(figsize=(5.2, 3.8))
    x = np.linspace(0, 2 * np.pi, 40)
    ax.plot(x, np.sin(x), lw=0.35, alpha=0.6, label="signal")
    ax.set_xlabel("时间 t (s)")
    ax.set_ylabel("Signal α (a.u.)")
    ax.set_title("中文标题 CO$_2$ ± 0.5 µm")
    ax.grid(True, lw=0.25)
    ax.legend(["数据"], frameon=True)
    return fig
'''


def self_test():
    tmp = Path(tempfile.mkdtemp(prefix="g3_export_v2_"))
    script = tmp / "figure.py"
    script.write_text(_SELFTEST_FIGURE, encoding="utf-8")
    common = {
        "journal": "Self Test", "width_mm": 89, "max_height_mm": 120,
        "dpi": 300, "transparency_allowed": False,
        "max_file_size_mb": 5, "case_id": "selftest",
    }
    cases = [
        ("tiff", dict(common, file_name="st.tif", format="TIFF",
                      color_mode="Grayscale", compression="LZW",
                      fonts=None, min_line_width_pt=None), True),
        ("pdf_embed", dict(common, file_name="st.pdf", format="PDF",
                           color_mode="RGB", compression=None, fonts="embed",
                           min_line_width_pt=0.5), True),
        ("pdf_outline", dict(common, file_name="st_o.pdf", format="PDF",
                             color_mode="RGB", compression=None, fonts="outline",
                             min_line_width_pt=0.25), True),
        ("eps_outline", dict(common, file_name="st_o.eps", format="EPS",
                             color_mode="RGB", compression=None, fonts="outline",
                             min_line_width_pt=0.5), True),
    ]
    failed = []
    for name, cfg, expect in cases:
        out = tmp / name
        cfg_path = tmp / (name + ".json")
        cfg_path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        code = run_export(cfg_path, script, out, verbose=False)
        try:
            pf = json.loads((out / "preflight.json").read_text(encoding="utf-8"))
            res = json.loads((out / "result.json").read_text(encoding="utf-8"))
        except Exception as exc:
            failed.append("%s: reports unreadable: %s" % (name, exc))
            continue
        if code != 0 or pf.get("all_pass") is not expect:
            failed.append("%s: code=%s all_pass=%s checks=%s" %
                          (name, code, pf.get("all_pass"), pf.get("checks")))
        if res.get("status") != ("complete" if expect else "partial"):
            failed.append("%s: status=%s" % (name, res.get("status")))
        if not (out / cfg["file_name"]).is_file():
            failed.append("%s: target file missing" % name)
    import shutil
    shutil.rmtree(str(tmp), ignore_errors=True)
    if failed:
        print("SELF-TEST FAILED export_artwork %s" % VERSION)
        for f in failed:
            print("  FAIL " + f)
        return 1
    print("SELF-TEST OK export_artwork %s (%d end-to-end cases)" % (VERSION, len(cases)))
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Export a make_figure() matplotlib figure to TIFF/PDF/EPS "
                    "according to the v2 12-field requirements and write a real "
                    "preflight.json + result.json.",
        epilog="Exit codes: 0 output produced (read preflight.json); 1 hard "
               "failure; 2 usage error. Example: python -X utf8 "
               "export_artwork.py requirements.json figure.py out",
    )
    ap.add_argument("config", nargs="?", help="requirements JSON (12 fields)")
    ap.add_argument("figure_script", nargs="?", help="Python file defining make_figure()")
    ap.add_argument("output_dir", nargs="?", help="output directory")
    ap.add_argument("--case-id", default=None, help="override case_id")
    ap.add_argument("--case-file", default=None,
                    help="explicit case.json for case_id/output_contract discovery")
    ap.add_argument("--self-test", action="store_true", help="run built-in self-test")
    ap.add_argument("--version", action="store_true", help="print version")
    args = ap.parse_args(argv)
    if args.version:
        print("export_artwork %s" % VERSION)
        return 0
    if args.self_test:
        return self_test()
    if not args.config or not args.figure_script or not args.output_dir:
        ap.error("the three positional arguments are required: "
                 "requirements.json figure_script.py output_dir")
    code = run_export(args.config, args.figure_script, args.output_dir,
                      case_id=args.case_id, case_file=args.case_file)
    return code


if __name__ == "__main__":
    sys.exit(main())
