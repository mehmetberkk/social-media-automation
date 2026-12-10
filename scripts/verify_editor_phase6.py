"""T041 doğrulama betiği: SC-004, SC-003 ve İlke VII (D2) taşma kapısı.

Belirlenimci, ağsız. Gerekenler: .venv (Pillow), Node + renderer/node_modules,
Remotion chrome-headless-shell.  Kullanım:
    .\\.venv\\Scripts\\python.exe scripts\\verify_editor_phase6.py
"""
from __future__ import annotations

import base64
import io
import json
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops

ROOT = Path(__file__).resolve().parent.parent
RENDERER = ROOT / "renderer"
TMP = RENDERER / ".verify_tmp"
OUT = TMP / "out"
DB_PATH = ROOT / "data" / "studio.db"
W, H = 1080, 1350
SAFE = 60
MAE_LIMIT_PCT = 1.0
BBOX_LIMIT_PX = 1.0

TEMPLATES = [
    ("EditorialCardPost", "editorial_card_post"),
    ("ExamSchedulePost", "exam_schedule_post"),
    ("BrandOverlayPost", "brand_overlay_post"),
]
DENSE_WORDS = ["Çığlıkşöğüs", "İşçiğöl", "Üğşıçö", "Öğretişçi", "Ğüçlüşıİ", "Şüğöçıİ"]

MEASURE_TS = r"""
export async function measure(root: HTMLElement): Promise<any> {
  try { await (document as any).fonts.ready; } catch (e) {}
  const imgs = Array.from(root.querySelectorAll("img"));
  await Promise.all(imgs.map((i) => i.complete ? Promise.resolve() :
    new Promise((r) => { i.onload = () => r(null); i.onerror = () => r(null); })));
  await new Promise((r) => setTimeout(r, 300));
  const o = root.getBoundingClientRect();
  const rel = (r: DOMRect) => [r.left - o.left, r.top - o.top, r.right - o.left, r.bottom - o.top];
  const blocks: any = {}; const clipped: string[] = []; const texts: any[] = [];
  root.querySelectorAll<HTMLElement>("[data-editor-block]").forEach((b) => {
    const id = b.dataset.editorBlock as string;
    blocks[id] = rel(b.getBoundingClientRect());
    b.querySelectorAll<HTMLElement>("*").forEach((el) => {
      const cs = getComputedStyle(el);
      const hid = cs.overflow !== "visible" || cs.overflowX !== "visible" || cs.overflowY !== "visible";
      if ((hid || cs.textOverflow === "ellipsis") &&
          (el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1) &&
          (el.textContent || "").trim()) {
        clipped.push(id + ": kesilen/taşan öğe <" + el.tagName.toLowerCase() + "> '" + (el.textContent || "").trim().slice(0, 30) + "' scroll=" + el.scrollWidth + "x" + el.scrollHeight + " client=" + el.clientWidth + "x" + el.clientHeight);
      }
    });
    const walker = document.createTreeWalker(b, NodeFilter.SHOW_TEXT);
    let n: Node | null;
    while ((n = walker.nextNode())) {
      const t = (n.textContent || "").trim();
      if (!t) continue;
      const range = document.createRange(); range.selectNodeContents(n);
      const rr = range.getBoundingClientRect();
      if (rr.width === 0 && rr.height === 0) continue;
      texts.push({ block: id, text: t.slice(0, 24), box: rel(rr) });
      let a: HTMLElement | null = n.parentElement;
      while (a && a !== document.body) {
        const cs = getComputedStyle(a);
        if (cs.overflow !== "visible" || cs.overflowX !== "visible" || cs.overflowY !== "visible") {
          const ar = a.getBoundingClientRect();
          if (rr.left < ar.left - 1 || rr.right > ar.right + 1 || rr.top < ar.top - 1 || rr.bottom > ar.bottom + 1) {
            clipped.push(id + ": '" + t.slice(0, 24) + "' üst öğe sınırı dışında (kırpılır)");
            break;
          }
        }
        a = a.parentElement;
      }
    }
  });
  return { blocks, clipped, texts };
}
"""

LIVE_ENTRY_TS = r"""
import "@fontsource/inter/latin-400.css";
import "@fontsource/inter/latin-ext-400.css";
import "@fontsource/inter/latin-600.css";
import "@fontsource/inter/latin-ext-600.css";
import "@fontsource/inter/latin-700.css";
import "@fontsource/inter/latin-ext-700.css";
import "@fontsource/inter/latin-700-italic.css";
import "@fontsource/inter/latin-ext-700-italic.css";
import "@fontsource/inter/latin-800.css";
import "@fontsource/inter/latin-ext-800.css";
import "@fontsource/inter/latin-800-italic.css";
import "@fontsource/inter/latin-ext-800-italic.css";
import "@fontsource/inter/latin-900.css";
import "@fontsource/inter/latin-ext-900.css";
import "@fontsource/inter/latin-900-italic.css";
import "@fontsource/inter/latin-ext-900-italic.css";
import React from "react";
import { createRoot } from "react-dom/client";
import { Player } from "@remotion/player";
import { BrandOverlayPost } from "../src/concepts/BrandOverlayPost";
import { EditorialCardPost } from "../src/concepts/EditorialCardPost";
import { ExamSchedulePost } from "../src/concepts/ExamSchedulePost";
import { measure } from "./measure";

const COMPS: Record<string, React.FC<any>> = { EditorialCardPost, ExamSchedulePost, BrandOverlayPost };
const s = (window as any).__SCEN__;
const el = document.getElementById("root") as HTMLElement;
createRoot(el).render(
  <Player component={COMPS[s.comp]} inputProps={s.props} durationInFrames={1}
    compositionWidth={1080} compositionHeight={1350} fps={30} controls={false}
    acknowledgeRemotionLicense style={{ width: 1080, height: 1350 }} />
);
setTimeout(async () => {
  const m = await measure(el);
  const pre = document.createElement("pre");
  pre.id = "__metrics";
  pre.style.cssText = "position:absolute;left:-99999px;top:0";
  pre.textContent = JSON.stringify(m);
  document.body.appendChild(pre);
}, 1500);
"""

WRAPPER_ENTRY_TS = r"""
import React, { useEffect, useRef } from "react";
import { Composition, registerRoot, delayRender, continueRender } from "remotion";
import { BrandOverlayPost } from "../src/concepts/BrandOverlayPost";
import { EditorialCardPost } from "../src/concepts/EditorialCardPost";
import { ExamSchedulePost } from "../src/concepts/ExamSchedulePost";
import { measure } from "./measure";

const COMPS: Record<string, React.FC<any>> = { EditorialCardPost, ExamSchedulePost, BrandOverlayPost };
const wrap = (C: React.FC<any>): React.FC<any> => (props) => {
  const ref = useRef<HTMLDivElement>(null);
  const [h] = React.useState(() => delayRender("verify-measure"));
  useEffect(() => {
    (async () => {
      await new Promise((r) => setTimeout(r, 600));
      const m = await measure(ref.current as HTMLElement);
      console.log("__BBOX__" + JSON.stringify(m));
      continueRender(h);
    })();
  }, []);
  return <div ref={ref} style={{ position: "relative", width: 1080, height: 1350 }}><C {...props} /></div>;
};
const Root: React.FC = () => (
  <>
    {Object.entries(COMPS).map(([id, C]) => (
      <Composition key={id} id={"V-" + id} component={wrap(C)} width={1080} height={1350}
        fps={30} durationInFrames={1} defaultProps={{}} />
    ))}
  </>
);
registerRoot(Root);
"""

BUILD_LIVE_MJS = r"""
import * as esbuild from "esbuild";
await esbuild.build({
  entryPoints: { live_entry: "./live_entry.tsx" },
  bundle: true, format: "iife", platform: "browser", target: ["es2022"], jsx: "automatic",
  outdir: "./live", publicPath: "./", assetNames: "[name]-[hash]",
  loader: { ".woff2": "file", ".woff": "file", ".ttf": "file", ".svg": "dataurl", ".png": "dataurl" },
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  minify: false, logLevel: "error",
});
"""

RENDER_MJS = r"""
import fs from "node:fs";
import path from "node:path";
import { bundle } from "@remotion/bundler";
import { renderStill, selectComposition } from "@remotion/renderer";

const jobs = JSON.parse(fs.readFileSync(process.argv[2], "utf-8"));
const result = {};
const bundles = {};
async function serve(entry) {
  if (!bundles[entry]) bundles[entry] = await bundle({ entryPoint: path.resolve(entry) });
  return bundles[entry];
}
for (const job of jobs) {
  const serveUrl = await serve(job.entry);
  const inputProps = JSON.parse(fs.readFileSync(job.propsFile, "utf-8"));
  const logs = [];
  const composition = await selectComposition({ serveUrl, id: job.comp, inputProps });
  await renderStill({
    composition, serveUrl, inputProps, output: job.out, imageFormat: "jpeg", jpegQuality: 95,
    overwrite: true, onBrowserLog: (l) => logs.push(l.text),
  });
  const line = logs.find((t) => t.startsWith("__BBOX__"));
  result[job.key] = { bbox: line ? JSON.parse(line.slice(8)) : null };
}
fs.writeFileSync(process.argv[3], JSON.stringify(result));
"""


def run(cmd: list[str], cwd: Path, timeout: int = 900) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd, cwd=str(cwd), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout,
    )


def to_data_uri(path: Path, max_side: int = 1400) -> str:
    img = Image.open(path).convert("RGB")
    img.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=88)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def first_image(directory: Path) -> Path | None:
    if not directory.is_dir():
        return None
    files = sorted(p for p in directory.iterdir()
                   if p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"})
    return files[0] if files else None


def dense_text(length: int, seed: int = 0) -> str:
    out = ""
    i = seed
    while len(out) < length:
        out += DENSE_WORDS[i % len(DENSE_WORDS)] + " "
        i += 1
    return out[:length].rstrip().ljust(length, "ş")


def load_branch() -> dict[str, Any]:
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    row = con.execute(
        "SELECT * FROM branch_accounts ORDER BY length(display_name) DESC, id LIMIT 1"
    ).fetchone()
    con.close()
    if row is None:
        raise SystemExit("branch_accounts boş; en uzun şube adı alınamadı.")
    return dict(row)


def build_props(code: str, manifest: dict[str, Any], branch: dict[str, Any],
                overflow: bool, layout: Any) -> dict[str, Any]:
    bg = first_image(ROOT / "data" / "assets" / "backgrounds" / code) or first_image(
        ROOT / "data" / "assets" / "backgrounds" / "editorial_card_post")
    if bg is None:
        raise SystemExit(f"{code}: arka plan görseli bulunamadı.")
    logo_src: Path | None = None
    for key in ("logo_path", "logo_dark_path"):
        raw = branch.get(key)
        if raw and (ROOT / raw).is_file():
            logo_src = ROOT / raw
            break
    if logo_src is None:
        logo_src = first_image(ROOT / "data" / "assets" / "logos")
    logo_uri = to_data_uri(logo_src, 600) if logo_src else ""
    bg_uri = to_data_uri(bg)

    shared: dict[str, Any] = {}
    for f in manifest.get("shared_fields", []):
        if "default" in f:
            shared[f["name"]] = f["default"]
    shared.setdefault("background_tone", "dark")
    if code == "exam_schedule_post":
        ph = next(f for f in manifest["shared_fields"] if f["name"] == "sections_json")
        shared["sections_json"] = json.loads(ph["placeholder"])
    shared.update({"background_image": bg_uri, "background_asset_path": bg_uri})
    if code == "brand_overlay_post":
        shared["base_image_path"] = bg_uri
    texts: dict[str, str] = {}
    seed = 0
    for f in manifest.get("text_fields", []):
        if overflow:
            texts[f["name"]] = dense_text(int(f.get("max_chars", 60)), seed)
            seed += 1
        else:
            texts[f["name"]] = str(f.get("placeholder", "Örnek metin"))[: int(f.get("max_chars", 60))]
    if overflow and "date_badge" in shared:
        shared["date_badge"] = dense_text(24, 3)
    name = branch["display_name"]
    brand = {
        "display_name": name, "city": branch.get("city", ""), "district": branch.get("district", ""),
        "handle": branch.get("handle", ""), "phone_primary": branch.get("phone_primary", ""),
        "phone_secondary": branch.get("phone_secondary", ""),
        "application_url": branch.get("application_url", ""),
        "brand_tagline": branch.get("brand_tagline", ""),
        "primary_color": branch["primary_color"], "secondary_color": branch["secondary_color"],
        "logo_path": logo_uri, "logo_dark_path": logo_uri, "effective_logo_path": logo_uri,
    }
    props: dict[str, Any] = {
        "shared_params": shared, "text_fields": texts, "brand_props": brand,
        "background_image": bg_uri,
    }
    if layout is not None:
        props["layout_overrides"] = layout
    return props


def editable_blocks(manifest: dict[str, Any]) -> list[str]:
    return list(manifest.get("editor", {}).get("editable_blocks", []))


def override_layout(blocks: list[str]) -> dict[str, Any]:
    moves = [(24, -18, 1.10), (-30, 22, 0.90), (16, 28, 1.15), (-12, -20, 1.05), (20, 10, 0.95)]
    layout: dict[str, Any] = {
        "version": 1, "photoCrop": {"focalX": 35, "focalY": 40, "zoom": 1.4}, "blocks": {},
    }
    for i, b in enumerate(blocks[:5]):
        dx, dy, sc = moves[i]
        layout["blocks"][b] = {"dx": dx, "dy": dy, "scale": sc}
    return layout


def max_layout(blocks: list[str]) -> dict[str, Any]:
    return {"version": 1, "blocks": {b: {"dx": 0, "dy": 0, "scale": 1.2} for b in blocks}}


def write_scenario(key: str, comp: str, props: dict[str, Any]) -> Path:
    (TMP / f"{key}.props.json").write_text(json.dumps(props, ensure_ascii=False), encoding="utf-8")
    (TMP / f"{key}.scen.js").write_text(
        "window.__SCEN__=" + json.dumps({"comp": comp, "props": props}, ensure_ascii=False) + ";",
        encoding="utf-8")
    html = TMP / f"{key}.html"
    html.write_text(
        '<!doctype html><html><head><meta charset="utf-8"><link rel="stylesheet" href="live/live_entry.css">'
        "<style>html,body{margin:0;padding:0;background:#fff;overflow:hidden}</style></head><body>"
        f'<div id="root" style="width:{W}px;height:{H}px;position:relative"></div>'
        f'<script src="{key}.scen.js"></script><script src="live/live_entry.js"></script></body></html>',
        encoding="utf-8")
    return html


def chrome_exe() -> Path:
    found = sorted((RENDERER / "node_modules" / ".remotion").rglob("chrome-headless-shell.exe"))
    if not found:
        raise SystemExit("Remotion chrome-headless-shell bulunamadı.")
    return found[0]


CDP_MJS = r"""
import { spawn } from "node:child_process";
import fs from "node:fs";
const [chromePath, url, outPng, outJson] = process.argv.slice(2);
const ch = spawn(chromePath, ["--headless", "--no-sandbox", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=1",
  "--allow-file-access-from-files", "--remote-debugging-port=0", "--window-size=1080,1350", "about:blank"]);
const port = await new Promise((res, rej) => {
  let buf = "";
  const t = setTimeout(() => rej(new Error("chrome başlamadı")), 30000);
  ch.stderr.on("data", (d) => { buf += d; const m = buf.match(/ws:\/\/127\.0\.0\.1:(\d+)\//); if (m) { clearTimeout(t); res(m[1]); } });
});
try {
  const list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  const page = list.find((x) => x.type === "page");
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((r) => (ws.onopen = r));
  let id = 0; const pend = new Map();
  ws.onmessage = (e) => { const m = JSON.parse(e.data); if (m.id && pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); } };
  const send = (method, params = {}) => new Promise((r) => { const i = ++id; pend.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
  await send("Emulation.setDeviceMetricsOverride", { width: 1080, height: 1350, deviceScaleFactor: 1, mobile: false });
  await send("Page.navigate", { url });
  let metrics = null;
  for (let k = 0; k < 120 && !metrics; k++) {
    await new Promise((r) => setTimeout(r, 500));
    const r = await send("Runtime.evaluate", { expression: "document.getElementById('__metrics') && document.getElementById('__metrics').textContent", returnByValue: true });
    metrics = r.result?.result?.value || null;
  }
  if (!metrics) throw new Error("metrik yok");
  fs.writeFileSync(outJson, metrics);
  if (outPng) {
    const s = await send("Page.captureScreenshot", { format: "png", clip: { x: 0, y: 0, width: 1080, height: 1350, scale: 1 } });
    fs.writeFileSync(outPng, Buffer.from(s.result.data, "base64"));
  }
  ws.close();
} finally { ch.kill(); }
process.exit(0);
"""


def live_run(chrome: Path, html: Path, png: Path | None) -> dict[str, Any]:
    js = TMP / "cdp.mjs"
    js.write_text(CDP_MJS, encoding="utf-8")
    out_json = TMP / (html.stem + ".metrics.json")
    node = shutil.which("node") or "node"
    r = run([node, str(js), str(chrome), html.as_uri(), str(png) if png else "", str(out_json)], TMP, 180)
    if r.returncode != 0 or not out_json.is_file():
        raise RuntimeError(f"Canlı ölçüm/ekran görüntüsü alınamadı ({html.name}): {(r.stdout + r.stderr)[-500:]}")
    return json.loads(out_json.read_text(encoding="utf-8"))

def mae_pct_imgs(ia: Image.Image, ib: Image.Image) -> float:
    if ia.size != ib.size:
        return 100.0
    w, h = ia.size
    diff = ImageChops.difference(ia, ib)
    hist = diff.histogram()
    total = sum(v * (i % 256) for i, v in enumerate(hist))
    return total / (w * h * 3 * 255) * 100.0


def mae_pct(a: Path, b: Path) -> float:
    ia = Image.open(a).convert("RGB")
    ib = Image.open(b).convert("RGB")
    if ia.size != (W, H) or ib.size != (W, H):
        return 100.0
    return mae_pct_imgs(ia, ib)


def diagnose_mae(live_png: Path, real_jpg: Path) -> dict[str, Any]:
    ia = Image.open(live_png).convert("RGB")
    ib = Image.open(real_jpg).convert("RGB")
    diff = ImageChops.difference(ia, ib)
    overall_max = max(hi for _, hi in diff.getextrema())
    band_h = H // 3
    bands: dict[str, dict[str, float | int]] = {}
    for name, y0, y1 in (("ust", 0, band_h), ("orta", band_h, band_h * 2), ("alt", band_h * 2, H)):
        crop = diff.crop((0, y0, W, y1))
        hist = crop.histogram()
        total = sum(v * (i % 256) for i, v in enumerate(hist))
        b_mae = total / (W * (y1 - y0) * 3 * 255) * 100.0
        b_max = max(hi for _, hi in crop.getextrema())
        bands[name] = {"mae_pct": b_mae, "max_diff": b_max}
    reencoded: dict[int, float] = {}
    for q in (90, 80):
        buf = io.BytesIO()
        ia.save(buf, "JPEG", quality=q)
        buf.seek(0)
        ia_q = Image.open(buf).convert("RGB")
        reencoded[q] = mae_pct_imgs(ia_q, ib)
    return {"overall_max": overall_max, "bands": bands, "reencoded_mae": reencoded}


def max_pixel_diff(a: Path, b: Path) -> int:
    diff = ImageChops.difference(Image.open(a).convert("RGB"), Image.open(b).convert("RGB"))
    return max(hi for _, hi in diff.getextrema())


def bbox_dev(a: dict[str, list[float]], b: dict[str, list[float]]) -> tuple[float, dict[str, float]]:
    per: dict[str, float] = {}
    for k in a:
        if k in b:
            per[k] = max(abs(x - y) for x, y in zip(a[k], b[k]))
    return (max(per.values()) if per else float("inf")), per


def is_full_bleed(box: list[float]) -> bool:
    x0, y0, x1, y1 = box
    return x0 <= 1.0 and y0 <= 1.0 and x1 >= W - 1.0 and y1 >= H - 1.0


def safe_violations(metrics: dict[str, Any], exclude_full_bleed: bool = True) -> list[str]:
    lo, hi_x, hi_y = SAFE, W - SAFE, H - SAFE
    out: list[str] = []
    for t in metrics["texts"]:
        x0, y0, x1, y1 = t["box"]
        if x0 < lo - 0.5 or y0 < lo - 0.5 or x1 > hi_x + 0.5 or y1 > hi_y + 0.5:
            out.append(f"metin[{t['block']}] '{t['text']}' kutu=({x0:.0f},{y0:.0f},{x1:.0f},{y1:.0f})")
    for bid, box in metrics["blocks"].items():
        if exclude_full_bleed and is_full_bleed(box):
            continue
        x0, y0, x1, y1 = box
        if x0 < lo - 0.5 or y0 < lo - 0.5 or x1 > hi_x + 0.5 or y1 > hi_y + 0.5:
            out.append(f"blok[{bid}] kutu=({x0:.0f},{y0:.0f},{x1:.0f},{y1:.0f})")
    return out


def main() -> int:
    if TMP.exists():
        shutil.rmtree(TMP)
    OUT.mkdir(parents=True)
    node = shutil.which("node")
    if not node:
        raise SystemExit("node bulunamadı.")
    (TMP / "measure.ts").write_text(MEASURE_TS, encoding="utf-8")
    (TMP / "live_entry.tsx").write_text(LIVE_ENTRY_TS, encoding="utf-8")
    (TMP / "wrapper_entry.tsx").write_text(WRAPPER_ENTRY_TS, encoding="utf-8")
    (TMP / "build_live.mjs").write_text(BUILD_LIVE_MJS, encoding="utf-8")
    (TMP / "render.mjs").write_text(RENDER_MJS, encoding="utf-8")

    r = run([node, "build_live.mjs"], TMP)
    if r.returncode != 0:
        print(r.stdout, r.stderr)
        return 2
    chrome = chrome_exe()
    branch = load_branch()
    print(f"En uzun şube adı ({len(branch['display_name'])} krk): {branch['display_name']}")

    jobs: list[dict[str, Any]] = []
    plan: dict[str, dict[str, Any]] = {}
    for comp, code in TEMPLATES:
        manifest = json.loads((ROOT / "templates" / code / "template.json").read_text(encoding="utf-8"))
        blocks = editable_blocks(manifest)
        layout = override_layout(blocks)
        p_ref = build_props(code, manifest, branch, False, None)
        p_empty = build_props(code, manifest, branch, False, {})
        p_ovr = build_props(code, manifest, branch, False, layout)
        p_vii = build_props(code, manifest, branch, True, {})
        p_l119 = build_props(code, manifest, branch, True, max_layout(blocks))
        plan[comp] = {
            "blocks": blocks,
            "html_ovr": write_scenario(f"{code}_ovr", comp, p_ovr),
            "html_vii": write_scenario(f"{code}_vii", comp, p_vii),
            "html_l119": write_scenario(f"{code}_l119", comp, p_l119),
            "code": code,
        }
        for tag, props in (("ref", p_ref), ("empty", p_empty), ("ovr", p_ovr)):
            key = f"{code}_{tag}_real"
            (TMP / f"{key}.props.json").write_text(json.dumps(props, ensure_ascii=False), encoding="utf-8")
            jobs.append({"key": key, "entry": "src/index.ts", "comp": comp,
                         "propsFile": str(TMP / f"{key}.props.json"), "out": str(OUT / f"{key}.jpg")})
        keyw = f"{code}_ovr_wrap"
        (TMP / f"{keyw}.props.json").write_text(json.dumps(p_ovr, ensure_ascii=False), encoding="utf-8")
        jobs.append({"key": keyw, "entry": ".verify_tmp/wrapper_entry.tsx", "comp": "V-" + comp,
                     "propsFile": str(TMP / f"{keyw}.props.json"), "out": str(OUT / f"{keyw}.jpg")})

    (TMP / "jobs.json").write_text(json.dumps(jobs), encoding="utf-8")
    r = run([node, ".verify_tmp/render.mjs", ".verify_tmp/jobs.json", ".verify_tmp/render_result.json"], RENDERER, 1800)
    if r.returncode != 0:
        print("Remotion render hatası:\n", (r.stdout + r.stderr)[-1500:])
        return 2
    rres = json.loads((TMP / "render_result.json").read_text(encoding="utf-8"))

    rows: list[dict[str, Any]] = []
    for comp, code in TEMPLATES:
        pl = plan[comp]
        row: dict[str, Any] = {"comp": comp, "notes": []}
        # SC-004
        d = max_pixel_diff(OUT / f"{code}_ref_real.jpg", OUT / f"{code}_empty_real.jpg")
        row["sc004_maxdiff"] = d
        row["sc004"] = d == 0
        # SC-003
        png = OUT / f"{code}_ovr_live.png"
        lm = live_run(chrome, pl["html_ovr"], png)
        mae = mae_pct(png, OUT / f"{code}_ovr_real.jpg")
        wrap_bbox = rres[f"{code}_ovr_wrap"]["bbox"]
        if wrap_bbox is None:
            raise RuntimeError(f"{comp}: Remotion bbox günlüğü alınamadı")
        dev, per = bbox_dev(lm["blocks"], wrap_bbox["blocks"])
        row.update(mae=mae, bbox=dev, bbox_per=per, nblocks=len(pl["blocks"]))
        row["sc003"] = mae < MAE_LIMIT_PCT and dev <= BBOX_LIMIT_PX
        if comp == "ExamSchedulePost":
            row["mae_diag"] = diagnose_mae(png, OUT / f"{code}_ovr_real.jpg")
        min_blocks = 2 if comp == "BrandOverlayPost" else 3
        if len(pl["blocks"]) < min_blocks:
            row["notes"].append(f"şablon yalnızca {len(pl['blocks'])} düzenlenebilir blok sunuyor ({', '.join(pl['blocks'])})")
        # Principle VII (@100% default layout_overrides = {})
        om_vii = live_run(chrome, pl["html_vii"], None)
        vii_viol = safe_violations(om_vii, exclude_full_bleed=True) + om_vii["clipped"]
        row["vii"] = not vii_viol and bool(om_vii["blocks"])
        row["vii_viol"] = vii_viol
        # Edge Case L119 (@120% scale warning detection)
        om_l119 = live_run(chrome, pl["html_l119"], None)
        l119_viol = safe_violations(om_l119, exclude_full_bleed=False) + om_l119["clipped"]
        row["l119"] = bool(l119_viol)
        row["l119_viol"] = l119_viol
        rows.append(row)

    print("\n| Şablon | SC-004 (maks px farkı) | SC-003 MAE % | SC-003 blok sapma px | İlke VII @100% | L119 @120% uyarı |")
    print("|---|---|---|---|---|---|")
    ok_all = True
    for r_ in rows:
        ok_all &= r_["sc004"] and r_["sc003"] and r_["vii"] and r_["l119"]
        print(f"| {r_['comp']} | {'GEÇTİ' if r_['sc004'] else 'KALDI'} ({r_['sc004_maxdiff']}) "
              f"| {'GEÇTİ' if r_['mae'] < MAE_LIMIT_PCT else 'KALDI'} ({r_['mae']:.4f}) "
              f"| {'GEÇTİ' if r_['bbox'] <= BBOX_LIMIT_PX else 'KALDI'} ({r_['bbox']:.2f}) "
              f"| {'GEÇTİ' if r_['vii'] else 'KALDI'} ({len(r_['vii_viol'])} ihlal) "
              f"| {'GEÇTİ' if r_['l119'] else 'KALDI'} ({len(r_['l119_viol'])} uyarı) |")
    for r_ in rows:
        for n in r_["notes"]:
            print(f"NOT [{r_['comp']}]: {n}")
        if r_["bbox"] > BBOX_LIMIT_PX:
            print(f"DETAY [{r_['comp']}] blok sapmaları: {r_['bbox_per']}")
        for v in r_["vii_viol"][:12]:
            print(f"İHLAL @100% [{r_['comp']}]: {v}")
        if "mae_diag" in r_:
            d_ = r_["mae_diag"]
            b_ = d_["bands"]
            re_ = d_["reencoded_mae"]
            print(
                f"TEŞHİS [{r_['comp']}] MAE: genel_maks_px={d_['overall_max']} | "
                f"üst(0..450)={b_['ust']['mae_pct']:.4f}% (maks={b_['ust']['max_diff']}) | "
                f"orta(450..900)={b_['orta']['mae_pct']:.4f}% (maks={b_['orta']['max_diff']}) | "
                f"alt(900..1350)={b_['alt']['mae_pct']:.4f}% (maks={b_['alt']['max_diff']}) | "
                f"JPG q90 MAE={re_[90]:.4f}%, q80 MAE={re_[80]:.4f}%"
            )
    print("\nGENEL:", "GEÇTİ" if ok_all else "KALDI")
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())



