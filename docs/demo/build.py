#!/usr/bin/env python3
"""Assemble the static GitHub Pages demo under docs/demo/.

The demo is the real frontend (static/) driven by pre-generated demo data via a
fetch shim (demo-shim.js) — no backend at runtime. This regenerates:
  - demo-data.js   the app's /api/* responses, baked from the demo backend
  - index.html     static/index.html + a demo banner + the shim/data scripts
  - app.js, style.css   copied from static/ (Pages serves only /docs)

Run:  python3 docs/demo/build.py
"""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
DOCS = os.path.dirname(HERE)
ROOT = os.path.dirname(DOCS)
sys.path.insert(0, ROOT)
sys.path.insert(0, DOCS)  # for demo_data

REPO = "https://github.com/rtravellin/meraki-fw-manager"


def build_demo_data(data_dir):
    os.environ["MFM_DATA_DIR"] = data_dir
    os.environ.setdefault("MERAKI_API_KEY", "demo")
    import demo_data
    pair = demo_data.main(data_dir)  # the one FAIL-diff capture pair the demo ships

    import collector, verify, server
    snap = collector.load_snapshot()
    diff = verify.diff(verify.load_capture(pair["pre"]), verify.load_capture(pair["post"]))

    server._seed_demo_job()
    org = snap.get("org") or {}
    demo = {
        "config": {"allowWrites": False,
                   "writeMode": "read-only mode (writes disabled)"},
        "orgs": [{"id": org.get("id"), "name": org.get("name")}] if org else [],
        "snapshot": snap, "captures": verify.list_captures(), "live": server._demo_live(),
        "auto": [server._job_public(j) for j in server._jobs.values()],
        "diff": diff, "diffPair": pair,
    }
    with open(os.path.join(HERE, "demo-data.js"), "w", encoding="utf-8") as f:
        f.write("window.DEMO = " + json.dumps(demo, separators=(",", ":")) + ";\n")


BANNER_CSS = """<style>
#demo-banner{display:flex;gap:14px;align-items:center;justify-content:center;flex-wrap:wrap;
  background:#12241f;color:#a9d6cc;border-bottom:1px solid #2b4b45;
  padding:9px 16px;font:13px/1.45 -apple-system,"Segoe UI",Helvetica,Arial,sans-serif;text-align:center}
#demo-banner b{color:#4fb6a6}
#demo-banner a{color:#4fb6a6;font-weight:600;text-decoration:none;white-space:nowrap}
#demo-banner a:hover{text-decoration:underline}
</style>
"""
BANNER_HTML = ('<div id="demo-banner"><span><b>Live demo</b> — synthetic data, read-only. '
               'Fleet, Advisories, History, captures and the Planner are live; Compare shows '
               f'the sample result.</span><a href="{REPO}">Get the tool ›</a></div>\n')


def build_page():
    src = open(os.path.join(ROOT, "static", "index.html"), encoding="utf-8").read()
    src = src.replace("</head>", BANNER_CSS + "</head>", 1)
    src = src.replace("<body>", "<body>\n" + BANNER_HTML, 1)
    src = src.replace(
        '<script src="app.js"></script>',
        '<script src="demo-data.js"></script>\n'
        '<script src="planner-port.js"></script>\n'
        '<script src="demo-shim.js"></script>\n'
        '<script src="app.js"></script>', 1)
    with open(os.path.join(HERE, "index.html"), "w", encoding="utf-8") as f:
        f.write(src)
    for name in ("app.js", "style.css"):
        shutil.copyfile(os.path.join(ROOT, "static", name), os.path.join(HERE, name))


def main():
    with tempfile.TemporaryDirectory() as tmp:
        build_demo_data(tmp)
    build_page()
    print("demo built ->", HERE)


if __name__ == "__main__":
    main()
