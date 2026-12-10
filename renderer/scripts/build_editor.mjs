import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import * as esbuild from "esbuild";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const rendererDir = path.resolve(__dirname, "..");
const repoRoot = path.resolve(rendererDir, "..");

const entryPoint = path.resolve(rendererDir, "src", "editor", "editorEntry.tsx");
const outDir = path.resolve(repoRoot, "app", "static", "editor");

if (!fs.existsSync(entryPoint)) {
  console.error(
    `[build_editor] Giriş noktası bulunamadı: ${entryPoint}`
  );
  process.exit(1);
}

fs.mkdirSync(outDir, { recursive: true });

await esbuild.build({
  entryPoints: { editor_bundle: entryPoint },
  bundle: true,
  format: "iife",
  platform: "browser",
  target: ["es2022"],
  jsx: "automatic",
  outdir: outDir,
  publicPath: "/static/editor/",
  assetNames: "[name]-[hash]",
  loader: {
    ".woff2": "file",
    ".woff": "file",
    ".ttf": "file",
    ".svg": "dataurl",
    ".png": "dataurl",
  },
  define: {
    "process.env.NODE_ENV": JSON.stringify("production"),
  },
  sourcemap: false,
  minify: true,
  logLevel: "info",
});
