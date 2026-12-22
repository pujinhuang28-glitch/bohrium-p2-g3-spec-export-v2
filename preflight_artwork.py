#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Independently re-measure an exported artwork file (TIFF/PDF/EPS).

Usage:
    python -X utf8 preflight_artwork.py <requirements.json> <artwork> [--out report.json]

The report uses the same v2 ``checks`` dictionary as export_artwork.py and is
built only from the file bytes.  Exit codes: 0 all checks pass; 2 report
produced but something failed; 1 input/config error.
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import argparse
import json
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import artwork_core as core  # noqa: E402

VERSION = core.VERSION


def evaluate(config_path, artwork_path, out_path=None, verbose=True):
    try:
        raw = core.read_json_file(config_path)
        req = core.normalize_requirements(raw, source=config_path)
    except Exception as exc:
        print("ERROR: cannot read requirements JSON: %s" % exc, file=sys.stderr)
        return 1, None
    meas = core.measure_file(artwork_path, expected_format=req.get("format"))
    preflight = core.build_preflight(req, meas)
    if out_path:
        try:
            core.write_json(out_path, preflight)
        except Exception as exc:
            print("ERROR: cannot write %s: %s" % (out_path, exc), file=sys.stderr)
            return 1, preflight
    if verbose:
        print(json.dumps(preflight, ensure_ascii=False, indent=2, default=str))
    return (0 if preflight.get("all_pass") else 2), preflight


def self_test():
    passed, failed = [], []

    def check(name, cond, detail=""):
        if cond:
            passed.append(name)
        else:
            failed.append("%s%s" % (name, (": " + detail) if detail else ""))

    tmp = Path(tempfile.mkdtemp(prefix="g3_preflight_v2_"))
    try:
        tif = tmp / "demo.tif"
        core._selftest_make_tiff(tif, mode="RGB", dpi=300, size=(1051, 787))
        cfg = tmp / "req.json"
        cfg.write_text(json.dumps({
            "journal": "Self Test", "file_name": "demo.tif", "format": "TIFF",
            "width_mm": 89, "max_height_mm": 240, "dpi": 300,
            "color_mode": "RGB", "compression": "LZW",
            "transparency_allowed": False, "fonts": None,
            "min_line_width_pt": None, "max_file_size_mb": 5,
        }), encoding="utf-8")
        code, pf = evaluate(cfg, tif, tmp / "report.json", verbose=False)
        check("TIFF report exit 0", code == 0, "code=%s" % code)
        check("TIFF report all_pass", pf and pf["all_pass"] is True, str(pf))
        if pf:
            check("format check", pf["checks"]["format"]["measured"] == "TIFF")
            check("width check", pf["checks"]["width_mm"]["pass"] is True)
            check("dpi check", pf["checks"]["dpi"]["pass"] is True)
            check("color check", pf["checks"]["color_mode"]["measured"] == "RGB")
            check("compression check", pf["checks"]["compression"]["measured"] == "LZW")
            check("transparency check", pf["checks"]["transparency"]["measured"] == "none")
        cfg2 = tmp / "req2.json"
        cfg2.write_text(json.dumps({
            "file_name": "demo.tif", "format": "TIFF", "width_mm": 50,
            "max_height_mm": 240, "dpi": 300, "color_mode": "CMYK",
            "compression": "LZW", "transparency_allowed": False,
            "fonts": None, "min_line_width_pt": None, "max_file_size_mb": 5,
        }), encoding="utf-8")
        code2, pf2 = evaluate(cfg2, tif, verbose=False)
        check("bad width exit 2", code2 == 2, "code=%s" % code2)
        if pf2:
            check("bad width all_pass false", pf2["all_pass"] is False)
    finally:
        import shutil
        shutil.rmtree(str(tmp), ignore_errors=True)
    if failed:
        print("SELF-TEST FAILED preflight_artwork %s" % VERSION)
        for f in failed:
            print("  FAIL " + f)
        return 1
    print("SELF-TEST OK preflight_artwork %s (%d checks passed)" % (VERSION, len(passed)))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Independently re-measure an exported artwork file and emit "
                    "the v2 preflight JSON.",
        epilog="Exit codes: 0 all checks pass; 2 report produced but not all "
               "pass; 1 input/config error. Example: python -X utf8 "
               "preflight_artwork.py requirements.json out/Fig2.pdf --out report.json",
    )
    ap.add_argument("config", nargs="?", help="requirements JSON")
    ap.add_argument("artwork", nargs="?", help="exported TIFF/PDF/EPS")
    ap.add_argument("--out", default=None, help="also write the preflight JSON here")
    ap.add_argument("--self-test", action="store_true", help="run built-in self-test")
    ap.add_argument("--version", action="store_true", help="print version")
    args = ap.parse_args(argv)
    if args.version:
        print("preflight_artwork %s" % VERSION)
        return 0
    if args.self_test:
        return self_test()
    if not args.config or not args.artwork:
        ap.error("requirements.json and artwork are required (or use --self-test)")
    code, _ = evaluate(args.config, args.artwork, args.out)
    return code


if __name__ == "__main__":
    sys.exit(main())
