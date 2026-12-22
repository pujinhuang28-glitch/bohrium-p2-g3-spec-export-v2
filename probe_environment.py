#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read-only probe of the libraries used by the spec-export Skill.

Usage: python -X utf8 probe_environment.py [--json] [--out env.json]
The probe never installs packages and never raises when a package is absent.
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import argparse
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import artwork_core as core  # noqa: E402

VERSION = core.VERSION


def _human(env):
    lines = [
        "python: %s" % env.get("python"),
        "platform: %s" % env.get("platform"),
        "libraries:",
    ]
    for name, info in (env.get("libraries") or {}).items():
        if info.get("available"):
            lines.append("  %-12s available  %s" % (name, info.get("version")))
        else:
            lines.append("  %-12s MISSING" % name)
    return "\n".join(lines)


def self_test():
    env = core.probe_environment()
    ok = isinstance(env, dict) and all(
        k in env for k in ("python", "platform", "libraries", "checked_at"))
    if ok:
        try:
            json.dumps(env, ensure_ascii=False)
        except Exception:
            ok = False
    print("SELF-TEST OK probe_environment %s" % VERSION if ok else
          "SELF-TEST FAILED probe_environment %s" % VERSION)
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Probe matplotlib / Pillow / PyMuPDF / pypdf availability "
                    "(read-only).",
        epilog="Example: python -X utf8 probe_environment.py --json",
    )
    ap.add_argument("--json", action="store_true", help="print JSON")
    ap.add_argument("--out", default=None, help="also write JSON to this path")
    ap.add_argument("--self-test", action="store_true", help="run built-in self-test")
    ap.add_argument("--version", action="store_true", help="print version")
    args = ap.parse_args(argv)
    if args.version:
        print("probe_environment %s" % VERSION)
        return 0
    if args.self_test:
        return self_test()
    env = core.probe_environment()
    if args.out:
        try:
            core.write_json(args.out, env)
        except Exception as exc:
            print("ERROR: cannot write %s: %s" % (args.out, exc), file=sys.stderr)
            return 1
    if args.json:
        print(json.dumps(env, ensure_ascii=False, indent=2))
    else:
        print(_human(env))
    return 0


if __name__ == "__main__":
    sys.exit(main())
