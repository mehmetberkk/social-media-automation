import fs from "node:fs";
import path from "node:path";
import zlib from "node:zlib";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const ROOT_DIR = path.resolve(__dirname, "..");
const RENDERER_DIR = path.join(ROOT_DIR, "renderer");
const EXPORTS_DIR = path.join(ROOT_DIR, "exports");
const BACKGROUNDS_DIR = path.join(
  ROOT_DIR,
  "data",
  "assets",
  "backgrounds",
  "exam_schedule_post"
);
const LOGOS_DIR = path.join(ROOT_DIR, "data", "assets", "logos");

const PNG_SIG = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]);

function crc32(buf) {
  let c = 0xffffffff;
  for (let i = 0; i < buf.length; i++) {
    c ^= buf[i];
    for (let k = 0; k < 8; k++) {
      c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    }
  }
  return (c ^ 0xffffffff) >>> 0;
}

function makeChunk(type, data) {
  const lenBuf = Buffer.alloc(4);
  lenBuf.writeUInt32BE(data.length, 0);
  const typeBuf = Buffer.from(type, "ascii");
  const crcBuf = Buffer.alloc(4);
  const combined = Buffer.concat([typeBuf, data]);
  crcBuf.writeUInt32BE(crc32(combined), 0);
  return Buffer.concat([lenBuf, combined, crcBuf]);
}

function decodePngRgba(buffer) {
  if (!buffer.subarray(0, 8).equals(PNG_SIG)) {
    throw new Error("Invalid PNG signature");
  }
  let pos = 8;
  let width = 0;
  let height = 0;
  let bitDepth = 0;
  let colorType = 0;
  const idatParts = [];

  while (pos < buffer.length) {
    const length = buffer.readUInt32BE(pos);
    const type = buffer.subarray(pos + 4, pos + 8).toString("ascii");
    const data = buffer.subarray(pos + 8, pos + 8 + length);
    if (type === "IHDR") {
      width = data.readUInt32BE(0);
      height = data.readUInt32BE(4);
      bitDepth = data[8];
      colorType = data[9];
    } else if (type === "IDAT") {
      idatParts.push(data);
    } else if (type === "IEND") {
      break;
    }
    pos += 12 + length;
  }

  if (bitDepth !== 8 || (colorType !== 6 && colorType !== 2)) {
    throw new Error(
      `Unsupported PNG format: bitDepth=${bitDepth}, colorType=${colorType}`
    );
  }

  const channels = colorType === 6 ? 4 : 3;
  const raw = zlib.inflateSync(Buffer.concat(idatParts));
  const stride = width * channels;
  const pixels = new Uint8Array(width * height * 4);
  const prevRow = new Uint8Array(stride);
  const curRow = new Uint8Array(stride);

  const paeth = (a, b, c) => {
    const p = a + b - c;
    const pa = Math.abs(p - a);
    const pb = Math.abs(p - b);
    const pc = Math.abs(p - c);
    if (pa <= pb && pa <= pc) return a;
    if (pb <= pc) return b;
    return c;
  };

  for (let y = 0; y < height; y++) {
    const rowStart = y * (stride + 1);
    const filter = raw[rowStart];
    for (let x = 0; x < stride; x++) {
      const val = raw[rowStart + 1 + x];
      const left = x >= channels ? curRow[x - channels] : 0;
      const up = prevRow[x];
      const upLeft = x >= channels ? prevRow[x - channels] : 0;
      let recon = val;
      if (filter === 1) recon = (val + left) & 0xff;
      else if (filter === 2) recon = (val + up) & 0xff;
      else if (filter === 3) recon = (val + ((left + up) >> 1)) & 0xff;
      else if (filter === 4) recon = (val + paeth(left, up, upLeft)) & 0xff;
      curRow[x] = recon;
    }

    for (let x = 0; x < width; x++) {
      const dst = (y * width + x) * 4;
      const src = x * channels;
      pixels[dst] = curRow[src];
      pixels[dst + 1] = curRow[src + 1];
      pixels[dst + 2] = curRow[src + 2];
      pixels[dst + 3] = channels === 4 ? curRow[src + 3] : 255;
    }
    prevRow.set(curRow);
  }

  return { width, height, pixels };
}

function encodePngRgba(width, height, pixels) {
  const stride = width * 4;
  const raw = Buffer.alloc((stride + 1) * height);
  for (let y = 0; y < height; y++) {
    const rowOffset = y * (stride + 1);
    raw[rowOffset] = 0;
    Buffer.from(
      pixels.buffer,
      pixels.byteOffset + y * stride,
      stride
    ).copy(raw, rowOffset + 1);
  }

  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(width, 0);
  ihdr.writeUInt32BE(height, 4);
  ihdr[8] = 8;
  ihdr[9] = 6;
  ihdr[10] = 0;
  ihdr[11] = 0;
  ihdr[12] = 0;

  const compressed = zlib.deflateSync(raw, { level: 6 });
  return Buffer.concat([
    PNG_SIG,
    makeChunk("IHDR", ihdr),
    makeChunk("IDAT", compressed),
    makeChunk("IEND", Buffer.alloc(0)),
  ]);
}

function buildTransparentFinalEmblem(srcPath, destPath) {
  const { width, height, pixels } = decodePngRgba(fs.readFileSync(srcPath));
  const total = width * height;
  const isWhiteBg = new Uint8Array(total);
  const exterior = new Uint8Array(total);

  for (let i = 0; i < total; i++) {
    const off = i * 4;
    const r = pixels[off];
    const g = pixels[off + 1];
    const b = pixels[off + 2];
    const a = pixels[off + 3];
    if (a < 16 || (r >= 238 && g >= 238 && b >= 238)) {
      isWhiteBg[i] = 1;
    }
  }

  const queue = new Int32Array(total);
  let head = 0;
  let tail = 0;

  const tryEnqueueEdge = (idx) => {
    if (isWhiteBg[idx] && !exterior[idx]) {
      exterior[idx] = 1;
      queue[tail++] = idx;
    }
  };

  for (let x = 0; x < width; x++) {
    tryEnqueueEdge(x);
    tryEnqueueEdge((height - 1) * width + x);
  }
  for (let y = 1; y < height - 1; y++) {
    tryEnqueueEdge(y * width);
    tryEnqueueEdge(y * width + (width - 1));
  }

  while (head < tail) {
    const idx = queue[head++];
    const x = idx % width;
    const y = (idx / width) | 0;
    if (x > 0) tryEnqueueEdge(idx - 1);
    if (x + 1 < width) tryEnqueueEdge(idx + 1);
    if (y > 0) tryEnqueueEdge(idx - width);
    if (y + 1 < height) tryEnqueueEdge(idx + width);
  }

  // Keep a crisp thin white diamond outline (~30px at 2000px source -> ~1.6px at 106px)
  const outlineRadius = Math.max(4, Math.round(Math.max(width, height) * 0.015));
  const dist = new Int16Array(total);
  dist.fill(-1);
  head = 0;
  tail = 0;

  for (let i = 0; i < total; i++) {
    if (!exterior[i]) {
      dist[i] = 0;
      queue[tail++] = i;
    }
  }

  while (head < tail) {
    const idx = queue[head++];
    const d = dist[idx];
    if (d >= outlineRadius) continue;
    const x = idx % width;
    const y = (idx / width) | 0;
    const nextD = d + 1;
    if (x > 0 && dist[idx - 1] === -1) {
      dist[idx - 1] = nextD;
      queue[tail++] = idx - 1;
    }
    if (x + 1 < width && dist[idx + 1] === -1) {
      dist[idx + 1] = nextD;
      queue[tail++] = idx + 1;
    }
    if (y > 0 && dist[idx - width] === -1) {
      dist[idx - width] = nextD;
      queue[tail++] = idx - width;
    }
    if (y + 1 < height && dist[idx + width] === -1) {
      dist[idx + width] = nextD;
      queue[tail++] = idx + width;
    }
  }

  let minX = width;
  let minY = height;
  let maxX = -1;
  let maxY = -1;
  const featherStart = Math.max(1, outlineRadius - 3);

  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      const idx = y * width + x;
      const off = idx * 4;
      if (exterior[idx]) {
        const d = dist[idx];
        if (d === -1 || d > outlineRadius) {
          pixels[off + 3] = 0;
        } else {
          if (d >= featherStart) {
            const t = (outlineRadius - d) / (outlineRadius - featherStart + 1);
            pixels[off + 3] = Math.round(255 * Math.max(0, Math.min(1, t)));
          }
          pixels[off] = 255;
          pixels[off + 1] = 255;
          pixels[off + 2] = 255;
        }
      }
      if (pixels[off + 3] > 0) {
        if (x < minX) minX = x;
        if (y < minY) minY = y;
        if (x > maxX) maxX = x;
        if (y > maxY) maxY = y;
      }
    }
  }

  if (maxX < minX || maxY < minY) {
    fs.copyFileSync(srcPath, destPath);
    return;
  }

  const pad = 4;
  minX = Math.max(0, minX - pad);
  minY = Math.max(0, minY - pad);
  maxX = Math.min(width - 1, maxX + pad);
  maxY = Math.min(height - 1, maxY + pad);

  const cropW = maxX - minX + 1;
  const cropH = maxY - minY + 1;
  const cropped = new Uint8Array(cropW * cropH * 4);
  for (let y = 0; y < cropH; y++) {
    const srcStart = ((minY + y) * width + minX) * 4;
    const dstStart = y * cropW * 4;
    cropped.set(pixels.subarray(srcStart, srcStart + cropW * 4), dstStart);
  }

  fs.mkdirSync(path.dirname(destPath), { recursive: true });
  fs.writeFileSync(destPath, encodePngRgba(cropW, cropH, cropped));
}

function pickExamBackground() {
  const preferred = path.join(BACKGROUNDS_DIR, "Adsız Tasarımss.png");
  if (fs.existsSync(preferred)) {
    return preferred;
  }
  if (!fs.existsSync(BACKGROUNDS_DIR)) {
    return null;
  }
  const files = fs
    .readdirSync(BACKGROUNDS_DIR)
    .filter((f) => /\.(png|jpe?g|webp)$/i.test(f));
  return files.length > 0 ? path.join(BACKGROUNDS_DIR, files[0]) : null;
}

function resolveLogoAsset() {
  const finalEmblem = path.join(LOGOS_DIR, "final_emblem.png");
  const baseLogo = path.join(LOGOS_DIR, "logo.png");
  if (!fs.existsSync(finalEmblem) && fs.existsSync(baseLogo)) {
    console.log("Generating transparent final_emblem.png from logo.png...");
    buildTransparentFinalEmblem(baseLogo, finalEmblem);
  }
  if (fs.existsSync(finalEmblem)) return finalEmblem;
  if (fs.existsSync(baseLogo)) return baseLogo;
  return null;
}

function main() {
  fs.mkdirSync(EXPORTS_DIR, { recursive: true });

  const bgPath = pickExamBackground();
  const logoPath = resolveLogoAsset();

  const stagingDir = path.join(RENDERER_DIR, "public", "_preview_assets");
  const tempPropsFilename = `.tmp_preview_exam_props_${Date.now()}.json`;
  const tempPropsPath = path.join(RENDERER_DIR, tempPropsFilename);
  const outPath = path.join(EXPORTS_DIR, "_preview_exam.jpg");
  const outRelFromRenderer = "../exports/_preview_exam.jpg";

  fs.mkdirSync(stagingDir, { recursive: true });

  try {
    let stagedBgRel = "";
    if (bgPath) {
      const bgExt = path.extname(bgPath) || ".png";
      const bgName = `exam_bg${bgExt}`;
      fs.copyFileSync(bgPath, path.join(stagingDir, bgName));
      stagedBgRel = `_preview_assets/${bgName}`;
    }

    let stagedLogoRel = "";
    if (logoPath) {
      const logoExt = path.extname(logoPath) || ".png";
      const logoName = `final_emblem${logoExt}`;
      fs.copyFileSync(logoPath, path.join(stagingDir, logoName));
      stagedLogoRel = `_preview_assets/${logoName}`;
    }

    const renderProps = {
      shared_params: {
        background_asset_path: stagedBgRel,
        sections_json: [
          {
            title: "2027 MSÜ",
            rows: [
              { label: "Başvuru Tarihi", date: "13 OCAK - 10 ŞUBAT 2027" },
              { label: "Sınav Tarihi", date: "27 MART 2027" },
            ],
          },
          {
            title: "2027 YKS",
            rows: [
              { label: "Başvuru Tarihi", date: "4 ŞUBAT - 2 MART 2027" },
              { label: "TYT Tarihi", date: "19 HAZİRAN CUMARTESİ 2027" },
              { label: "AYT Tarihi", date: "20 HAZİRAN PAZAR 2027" },
            ],
          },
          {
            title: "YKS SONUÇ",
            rows: [{ label: "Sonuç Tarihi", date: "27 TEMMUZ 2027" }],
          },
        ],
      },
      text_fields: {
        headline: "ÖSYM’NİN 2027 SINAV TAKVİMİ",
        footer_tagline: "Türkiye’nin eğitim markası final",
      },
      brand_props: {
        display_name: "Natavega Final VIP Kurs",
        brand_tagline: "final eğitim kurumları",
        logo_path: stagedLogoRel || null,
        logo_dark_path: stagedLogoRel || null,
        primary_color: "#001266",
        secondary_color: "#FFE600",
      },
    };

    fs.writeFileSync(tempPropsPath, JSON.stringify(renderProps, null, 2), "utf-8");

    const npxCmd = process.platform === "win32" ? "npx.cmd" : "npx";
    const result = spawnSync(
      npxCmd,
      [
        "remotion",
        "still",
        "src/index.ts",
        "ExamSchedulePost",
        outRelFromRenderer,
        `--props=${tempPropsFilename}`,
        "--image-format=jpeg",
        "--jpeg-quality=92",
      ],
      {
        cwd: RENDERER_DIR,
        stdio: "inherit",
        shell: process.platform === "win32",
      }
    );

    if (result.status !== 0) {
      process.exit(result.status ?? 1);
    }
    console.log(`Preview rendered to: ${outPath}`);
  } finally {
    fs.rmSync(stagingDir, { recursive: true, force: true });
    fs.rmSync(tempPropsPath, { force: true });
  }
}

main();
