import React, { useId } from "react";
import { AbsoluteFill, Img } from "remotion";
import { BranchLogoLockup } from "../shared/BranchLogoLockup";
import { SafeZone } from "../shared/SafeZone";
import { resolveFontFamily } from "../shared/fonts";
import {
  computeBlockStyle,
  computePhotoCropStyle,
} from "../shared/layoutOverrides";
import { useResolvedAssetSrc } from "../shared/resolveAssetSrc";
import {
  ConceptRenderProps,
  getStringParam,
} from "../types";

interface ScheduleRow {
  label: string;
  date: string;
}

interface ScheduleSection {
  title: string;
  rows: ScheduleRow[];
}

interface DensityMetrics {
  badgeHeight: number;
  badgeFontSize: number;
  cardPadding: string;
  rowMinHeight: number;
  rowGap: number;
  sectionGap: number;
  labelFontSize: number;
  dateFontSize: number;
  logoMaxHeight: number;
}

const ROYAL_RED = "#E30613";
const BADGE_RED = "#D50012";
const NAVY_TEXT = "#001258";
const ACCENT_YELLOW = "#FFE600";
const RED_RIBBON_GRADIENT =
  "linear-gradient(180deg, #F00A1B 0%, #DC0414 52%, #C50010 100%)";
const YELLOW_BADGE_GRADIENT =
  "linear-gradient(180deg, #FFE600 0%, #FFD600 58%, #FFC700 100%)";

const DEFAULT_FALLBACK_SECTIONS: ScheduleSection[] = [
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
];

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value && typeof value === "object" && !Array.isArray(value));
}

function pickFirstString(
  obj: Record<string, unknown>,
  keys: string[]
): string {
  for (const key of keys) {
    const val = obj[key];
    if (typeof val === "string" && val.trim()) {
      return val.trim();
    }
    if (typeof val === "number") {
      return String(val);
    }
  }
  return "";
}

function normalizeRowItem(
  item: unknown
): (ScheduleRow & { groupTitle?: string }) | null {
  if (typeof item === "string") {
    const trimmed = item.trim();
    if (!trimmed) return null;
    const colonIdx = trimmed.indexOf(":");
    const pipeIdx = trimmed.indexOf("|");
    const sepIdx =
      pipeIdx !== -1 ? pipeIdx : colonIdx !== -1 ? colonIdx : -1;
    if (sepIdx > 0 && sepIdx < trimmed.length - 1) {
      return {
        label: trimmed.slice(0, sepIdx).trim(),
        date: trimmed.slice(sepIdx + 1).trim(),
      };
    }
    return { label: "", date: trimmed };
  }

  if (!isRecord(item)) {
    return null;
  }

  const label = pickFirstString(item, [
    "label",
    "name",
    "title",
    "stage",
    "session",
    "event",
    "key",
    "left",
  ]);
  const date = pickFirstString(item, [
    "date",
    "value",
    "date_text",
    "when",
    "time",
    "schedule",
    "right",
    "text",
  ]);
  const groupTitle = pickFirstString(item, [
    "group",
    "exam",
    "section",
    "category",
    "group_title",
    "exam_title",
  ]);

  if (!label && !date) {
    return null;
  }
  return {
    label,
    date,
    groupTitle: groupTitle || undefined,
  };
}

function parsePlainTextSchedule(
  rawText: string,
  defaultTitle: string
): ScheduleSection[] {
  const lines = rawText
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean);
  if (lines.length === 0) {
    return [];
  }

  const sections: ScheduleSection[] = [];
  let currentSection: ScheduleSection | null = null;

  const ensureSection = (title: string): ScheduleSection => {
    const sec: ScheduleSection = { title: title || defaultTitle, rows: [] };
    sections.push(sec);
    currentSection = sec;
    return sec;
  };

  for (const line of lines) {
    const bracketMatch = line.match(/^\[(.+)\]$/);
    const hashMatch = line.match(/^#{1,3}\s+(.+)$/);
    if (bracketMatch) {
      ensureSection(bracketMatch[1].trim());
      continue;
    }
    if (hashMatch) {
      ensureSection(hashMatch[1].trim());
      continue;
    }

    const pipeParts = line.split(/\s*\|\s*/);
    if (pipeParts.length >= 2) {
      const target = currentSection ?? ensureSection(defaultTitle);
      target.rows.push({
        label: pipeParts[0].trim(),
        date: pipeParts.slice(1).join(" | ").trim(),
      });
      continue;
    }

    const colonMatch = line.match(/^([^:]{2,36}):\s*(.+)$/);
    if (colonMatch) {
      const target = currentSection ?? ensureSection(defaultTitle);
      target.rows.push({
        label: colonMatch[1].trim(),
        date: colonMatch[2].trim(),
      });
      continue;
    }

    const dashMatch = line.match(/^(.+?)\s+[—–-]\s+(.+)$/);
    if (dashMatch && /\d/.test(dashMatch[2])) {
      const target = currentSection ?? ensureSection(defaultTitle);
      target.rows.push({
        label: dashMatch[1].trim(),
        date: dashMatch[2].trim(),
      });
      continue;
    }

    if (!/\d/.test(line) && line.length <= 28 && !currentSection) {
      ensureSection(line);
    } else {
      const target = currentSection ?? ensureSection(defaultTitle);
      target.rows.push({ label: "", date: line });
    }
  }

  return sections.filter((s) => s.rows.length > 0);
}

function parseScheduleValue(
  raw: unknown,
  defaultGroupTitle: string
): ScheduleSection[] {
  if (raw == null) {
    return [];
  }

  let parsed: unknown = raw;
  if (typeof raw === "string") {
    const trimmed = raw.trim();
    if (!trimmed) {
      return [];
    }
    try {
      parsed = JSON.parse(trimmed);
    } catch {
      return parsePlainTextSchedule(trimmed, defaultGroupTitle);
    }
  }

  if (typeof parsed === "string") {
    return parsePlainTextSchedule(parsed, defaultGroupTitle);
  }

  if (isRecord(parsed)) {
    const nestedArray =
      parsed.exam_groups ??
      parsed.sections ??
      parsed.groups ??
      parsed.schedule_rows ??
      parsed.rows ??
      parsed.data;

    if (nestedArray !== undefined) {
      return parseScheduleValue(nestedArray, defaultGroupTitle);
    }

    const singleRows =
      parsed.rows ??
      parsed.items ??
      parsed.dates ??
      parsed.schedule_rows ??
      parsed.entries ??
      parsed.events ??
      parsed.sessions ??
      parsed.lines;

    if (Array.isArray(singleRows)) {
      const title =
        pickFirstString(parsed, [
          "title",
          "group_title",
          "exam_title",
          "header",
          "heading",
          "name",
          "exam_name",
          "badge",
        ]) || defaultGroupTitle;
      const rows = singleRows
        .map(normalizeRowItem)
        .filter((r): r is ScheduleRow => Boolean(r));
      return rows.length > 0 ? [{ title, rows }] : [];
    }

    const mapSections: ScheduleSection[] = [];
    for (const [k, v] of Object.entries(parsed)) {
      if (Array.isArray(v)) {
        const rows = v
          .map(normalizeRowItem)
          .filter((r): r is ScheduleRow => Boolean(r));
        if (rows.length > 0) {
          mapSections.push({ title: k.trim() || defaultGroupTitle, rows });
        }
      } else if (typeof v === "string" && v.trim()) {
        if (mapSections.length === 0) {
          mapSections.push({ title: defaultGroupTitle, rows: [] });
        }
        mapSections[0].rows.push({ label: k.trim(), date: v.trim() });
      }
    }
    return mapSections.filter((s) => s.rows.length > 0);
  }

  if (!Array.isArray(parsed) || parsed.length === 0) {
    return [];
  }

  const looksLikeSectionList = parsed.some(
    (item) =>
      isRecord(item) &&
      (Array.isArray(item.rows) ||
        Array.isArray(item.items) ||
        Array.isArray(item.dates) ||
        Array.isArray(item.schedule_rows) ||
        Array.isArray(item.entries) ||
        Array.isArray(item.events) ||
        Array.isArray(item.sessions) ||
        Array.isArray(item.lines))
  );

  if (looksLikeSectionList) {
    const sections: ScheduleSection[] = [];
    for (const item of parsed) {
      if (!isRecord(item)) continue;
      const title =
        pickFirstString(item, [
          "title",
          "group_title",
          "exam_title",
          "header",
          "heading",
          "name",
          "exam_name",
          "badge",
        ]) || defaultGroupTitle;
      const rawRows =
        item.rows ??
        item.items ??
        item.dates ??
        item.schedule_rows ??
        item.entries ??
        item.events ??
        item.sessions ??
        item.lines;
      if (!Array.isArray(rawRows)) continue;
      const rows = rawRows
        .map(normalizeRowItem)
        .filter((r): r is ScheduleRow => Boolean(r));
      if (rows.length > 0) {
        sections.push({ title, rows });
      }
    }
    return sections;
  }

  const flatRows = parsed
    .map(normalizeRowItem)
    .filter((r): r is ScheduleRow & { groupTitle?: string } => Boolean(r));

  if (flatRows.length === 0) {
    return [];
  }

  const grouped: ScheduleSection[] = [];
  const byTitle = new Map<string, ScheduleSection>();
  for (const row of flatRows) {
    const secTitle = row.groupTitle || defaultGroupTitle;
    let sec = byTitle.get(secTitle);
    if (!sec) {
      sec = { title: secTitle, rows: [] };
      byTitle.set(secTitle, sec);
      grouped.push(sec);
    }
    sec.rows.push({ label: row.label, date: row.date });
  }
  return grouped;
}

function parseNumberedFields(
  sources: Array<Record<string, unknown>>,
  defaultTitle: string
): ScheduleSection[] {
  const merged: Record<string, unknown> = {};
  for (const src of sources) {
    for (const [k, v] of Object.entries(src)) {
      if (v !== undefined && v !== null && merged[k] === undefined) {
        merged[k] = v;
      }
    }
  }

  const sections: ScheduleSection[] = [];
  for (let i = 1; i <= 5; i++) {
    const title = pickFirstString(merged, [
      `group_${i}_title`,
      `exam_${i}_title`,
      `section_${i}_title`,
    ]);
    const rawGroupRows =
      merged[`group_${i}_rows`] ??
      merged[`exam_${i}_rows`] ??
      merged[`section_${i}_rows`];
    if (rawGroupRows !== undefined) {
      const parsed = parseScheduleValue(
        rawGroupRows,
        title || `${defaultTitle} ${i}`
      );
      if (parsed.length > 0) {
        if (title && parsed.length === 1) {
          parsed[0].title = title;
        }
        sections.push(...parsed);
      }
    }
  }
  if (sections.length > 0) {
    return sections;
  }

  const numberedRows: ScheduleRow[] = [];
  for (let i = 1; i <= 12; i++) {
    const label = pickFirstString(merged, [`row_${i}_label`, `label_${i}`]);
    const date = pickFirstString(merged, [`row_${i}_date`, `date_${i}`]);
    if (label || date) {
      numberedRows.push({ label, date });
    }
  }
  if (numberedRows.length > 0) {
    return [{ title: defaultTitle, rows: numberedRows }];
  }

  return [];
}

function resolveScheduleSections(
  props: ConceptRenderProps,
  headline: string
): ScheduleSection[] {
  const sharedParams: Record<string, unknown> = isRecord(props.shared_params)
    ? props.shared_params
    : {};
  const textFields: Record<string, unknown> = isRecord(props.text_fields)
    ? props.text_fields
    : {};
  const topLevel: Record<string, unknown> = isRecord(props)
    ? (props as unknown as Record<string, unknown>)
    : {};

  const defaultGroupTitle = headline.trim() || "SINAV TAKVİMİ";

  const candidates: unknown[] = [
    sharedParams.sections_json,
    sharedParams.exam_groups,
    sharedParams.sections,
    sharedParams.schedule_groups,
    topLevel.exam_groups,
    topLevel.sections_json,
    topLevel.sections,
    textFields.sections_json,
    textFields.exam_groups,
    textFields.sections,
    sharedParams.schedule_rows,
    topLevel.schedule_rows,
    textFields.schedule_rows,
    sharedParams.rows,
    topLevel.rows,
    sharedParams.schedule_text,
    textFields.schedule_text,
    textFields.body,
  ];

  for (const candidate of candidates) {
    const parsed = parseScheduleValue(candidate, defaultGroupTitle);
    if (parsed.length > 0) {
      return parsed;
    }
  }

  const numbered = parseNumberedFields(
    [sharedParams, textFields, topLevel],
    defaultGroupTitle
  );
  if (numbered.length > 0) {
    return numbered;
  }

  // Fallback for non-empty raw string/value that didn't match structured shapes
  for (const candidate of candidates) {
    if (typeof candidate === "string" && candidate.trim()) {
      return [
        {
          title: "TAKVİM BİLGİSİ",
          rows: [{ label: "", date: candidate.trim() }],
        },
      ];
    }
  }

  return DEFAULT_FALLBACK_SECTIONS;
}

function getDensityMetrics(
  sectionCount: number,
  totalRows: number
): DensityMetrics {
  if (sectionCount <= 2 && totalRows <= 5) {
    return {
      badgeHeight: 64,
      badgeFontSize: 39,
      cardPadding: "50px 28px 26px",
      rowMinHeight: 70,
      rowGap: 22,
      sectionGap: 30,
      labelFontSize: 26,
      dateFontSize: 27,
      logoMaxHeight: 112,
    };
  }
  if (sectionCount <= 3 && totalRows <= 6) {
    return {
      badgeHeight: 54,
      badgeFontSize: 34,
      cardPadding: "40px 26px 18px",
      rowMinHeight: 54,
      rowGap: 14,
      sectionGap: 16,
      labelFontSize: 23,
      dateFontSize: 24,
      logoMaxHeight: 96,
    };
  }
  if (sectionCount <= 4 && totalRows <= 9) {
    return {
      badgeHeight: 46,
      badgeFontSize: 29,
      cardPadding: "34px 22px 16px",
      rowMinHeight: 46,
      rowGap: 11,
      sectionGap: 12,
      labelFontSize: 20,
      dateFontSize: 21,
      logoMaxHeight: 84,
    };
  }
  return {
    badgeHeight: 42,
    badgeFontSize: 24,
    cardPadding: "30px 18px 14px",
    rowMinHeight: 40,
    rowGap: 9,
    sectionGap: 10,
    labelFontSize: 18,
    dateFontSize: 18.5,
    logoMaxHeight: 74,
  };
}

function getHeadlineFontSize(len: number): number {
  if (len <= 24) return 46;
  if (len <= 29) return 42.5;
  if (len <= 35) return 38;
  if (len <= 42) return 33;
  return 28;
}

function splitHeadlineTokens(
  headline: string
): Array<{ text: string; highlight: boolean }> {
  const tokens = headline.toLocaleUpperCase("tr-TR").split(/\s+/).filter(Boolean);
  if (tokens.length === 0) {
    return [];
  }

  const highlightIndices = new Set<number>();
  const numIdx = tokens.findIndex((t) => /\d+/.test(t));

  if (numIdx !== -1) {
    highlightIndices.add(numIdx);
    if (numIdx + 1 < tokens.length - 1) {
      highlightIndices.add(numIdx + 1);
    }
  } else if (tokens.length >= 2) {
    const keywordIdx = tokens.findIndex((t) =>
      /^(SINAV|DENEME|YKS|MSÜ|LGS|KPSS)$/.test(t)
    );
    if (keywordIdx !== -1) {
      highlightIndices.add(keywordIdx);
    } else {
      highlightIndices.add(Math.floor(tokens.length / 2));
    }
  }

  return tokens.map((text, idx) => ({
    text,
    highlight: highlightIndices.has(idx),
  }));
}

function renderSectionBadgeTitle(
  title: string,
  baseFontSize: number
): React.ReactNode {
  const upper = title.trim().toLocaleUpperCase("tr-TR") || "TAKVİM";
  const tokens = upper.split(/\s+/).filter(Boolean);
  const yearIdx = tokens.findIndex((t) => /^\d{4}$/.test(t));

  const fontSize =
    upper.length > 14
      ? Math.max(
          20,
          baseFontSize - Math.min(12, Math.round((upper.length - 14) * 1.15))
        )
      : baseFontSize;

  return (
    <div
      style={{
        fontSize,
        lineHeight: 1.2,
        padding: "2px 0",
        letterSpacing: -0.5,
        whiteSpace: "nowrap",
        overflow: "hidden",
        textOverflow: "ellipsis",
        maxWidth: "100%",
        textAlign: "center",
        textShadow: "0 1px 0 rgba(255, 255, 255, 0.35)",
      }}
    >
      {tokens.map((token, idx) => {
        const isYear = yearIdx !== -1 && idx === yearIdx;
        const isFirstOfMulti = yearIdx === -1 && tokens.length >= 2 && idx === 0;
        const isRed = isYear || isFirstOfMulti;
        const weight = isYear ? 600 : 900;

        return (
          <React.Fragment key={`${token}-${idx}`}>
            {idx > 0 ? " " : ""}
            <span
              style={{
                color: isRed ? BADGE_RED : NAVY_TEXT,
                fontWeight: weight,
              }}
            >
              {token}
            </span>
          </React.Fragment>
        );
      })}
    </div>
  );
}

function getRowLabelFontSize(base: number, len: number): number {
  if (len > 26) return Math.max(15, base - 4.5);
  if (len > 19) return Math.max(16.5, base - 2.5);
  return base;
}

function getRowDateFontSize(base: number, len: number): number {
  if (len > 36) return Math.max(15, base - 4.5);
  if (len > 28) return Math.max(16.5, base - 2.5);
  return base;
}

function parseSlogan(raw: string): { prefix: string; accentWord: string } {
  const cleaned = raw
    .replace(/^[\s"“”'‘’«»]+/, "")
    .replace(/[\s"“”'‘’«»]+$/, "")
    .trim();
  if (!cleaned) {
    return { prefix: "", accentWord: "" };
  }
  const normalized = cleaned.replace(
    /([A-Za-zÇĞİÖŞÜçğıöşü])'([A-Za-zÇĞİÖŞÜçğıöşü])/g,
    "$1’$2"
  );
  const parts = normalized.split(/\s+/).filter(Boolean);
  if (parts.length === 1) {
    return { prefix: "", accentWord: parts[0] };
  }
  const accentWord = parts[parts.length - 1];
  const prefix = parts.slice(0, -1).join(" ");
  return { prefix, accentWord };
}

export const ExamSchedulePost: React.FC<ConceptRenderProps> = (props) => {
  const shared_params = isRecord(props.shared_params) ? props.shared_params : {};
  const text_fields = isRecord(props.text_fields)
    ? (props.text_fields as Record<string, string>)
    : {};
  const brand_props = isRecord(props.brand_props)
    ? props.brand_props
    : {
        display_name: "",
        primary_color: "#001266",
        secondary_color: "#FFE600",
      };

  const topLevelBg = (props as unknown as Record<string, unknown>)
    .background_image;
  const rawBgPath =
    (typeof topLevelBg === "string" && topLevelBg.trim()
      ? topLevelBg.trim()
      : "") ||
    getStringParam(shared_params, "background_image") ||
    getStringParam(shared_params, "background_asset_path");
  const bgAssetSrc = useResolvedAssetSrc(rawBgPath || undefined);
  const photoCropStyle = computePhotoCropStyle(props.layout_overrides);
  const grainFilterId = `exam-grain-${useId().replace(/[^a-zA-Z0-9_-]/g, "")}`;

  const headline = (text_fields.headline || "SINAV TAKVİMİ").trim();
  const sections = resolveScheduleSections(props, headline);

  const footerTaglineRaw = (text_fields.footer_tagline || "").trim();
  const brandTaglineRaw = (brand_props.brand_tagline || "").trim();
  const sloganRaw = footerTaglineRaw;
  const corporateTitleOverride =
    getStringParam(shared_params, "corporate_title") ||
    (text_fields.corporate_title || "").trim() ||
    (brandTaglineRaw &&
    brandTaglineRaw.toLocaleLowerCase("tr-TR") !==
      footerTaglineRaw.toLocaleLowerCase("tr-TR")
      ? brandTaglineRaw
      : undefined);

  const totalRows = sections.reduce((sum, sec) => sum + sec.rows.length, 0);
  const metrics = getDensityMetrics(sections.length, totalRows);
  const headlineTokens = splitHeadlineTokens(headline);
  const headlineFontSize = getHeadlineFontSize(headline.length);
  const slogan = parseSlogan(sloganRaw);

  return (
    <AbsoluteFill
      style={{
        backgroundColor: "#001266",
        backgroundImage:
          "linear-gradient(155deg, #001266 0%, #002099 44%, #0028B5 72%, #000F52 100%)",
        fontFamily: resolveFontFamily(brand_props.font_family),
        overflow: "hidden",
      }}
    >
      {/* Optional Full-Canvas Background Photo + Royal Blue Atmospheric Blending */}
      {bgAssetSrc ? (
        <>
          <Img
            src={bgAssetSrc}
            style={{
              position: "absolute",
              inset: 0,
              width: "100%",
              height: "100%",
              objectFit: "cover",
              opacity: 0.3,
              filter: "grayscale(100%) contrast(1.22) brightness(1.06)",
              ...photoCropStyle,
            }}
          />
          <AbsoluteFill
            style={{
              pointerEvents: "none",
              background:
                "linear-gradient(152deg, rgba(0, 18, 102, 0.72) 0%, rgba(0, 40, 181, 0.44) 54%, rgba(0, 18, 102, 0.76) 100%)",
              mixBlendMode: "multiply",
            }}
          />
          <AbsoluteFill
            style={{
              pointerEvents: "none",
              background:
                "linear-gradient(160deg, rgba(0, 18, 102, 0.46) 0%, rgba(0, 40, 181, 0.24) 56%, rgba(0, 15, 84, 0.54) 100%)",
            }}
          />
        </>
      ) : null}

      {/* Right/Center Soft Luminous Glow */}
      <AbsoluteFill
        style={{
          pointerEvents: "none",
          background:
            "radial-gradient(ellipse 62% 48% at 66% 52%, rgba(56, 132, 255, 0.36) 0%, rgba(14, 74, 228, 0.16) 54%, rgba(0, 18, 102, 0) 100%)",
        }}
      />
      <AbsoluteFill
        style={{
          pointerEvents: "none",
          background:
            "radial-gradient(ellipse 72% 34% at 50% 14%, rgba(42, 110, 250, 0.16) 0%, transparent 70%)",
        }}
      />

      {/* Soft Dark Navy Edge Vignette */}
      <AbsoluteFill
        style={{
          pointerEvents: "none",
          background:
            "radial-gradient(ellipse 84% 82% at 50% 48%, rgba(0, 12, 64, 0) 46%, rgba(0, 9, 52, 0.45) 78%, rgba(0, 5, 34, 0.80) 100%)",
        }}
      />

      {/* Ultra-Fine SVG Noise / Grain Overlay */}
      <AbsoluteFill
        style={{
          pointerEvents: "none",
          opacity: 0.042,
          mixBlendMode: "overlay",
        }}
      >
        <svg
          width="100%"
          height="100%"
          xmlns="http://www.w3.org/2000/svg"
          aria-hidden="true"
        >
          <defs>
            <filter id={grainFilterId}>
              <feTurbulence
                type="fractalNoise"
                baseFrequency="0.75"
                numOctaves={3}
                seed={11}
                stitchTiles="stitch"
              />
              <feColorMatrix type="saturate" values="0" />
            </filter>
          </defs>
          <rect width="100%" height="100%" filter={`url(#${grainFilterId})`} />
        </svg>
      </AbsoluteFill>

      <SafeZone
        format="post"
        style={{
          paddingTop: 62,
          paddingBottom: 64,
          paddingLeft: 64,
          paddingRight: 64,
          justifyContent: "space-between",
          alignItems: "center",
          gap: 10,
          fontFamily: resolveFontFamily(brand_props.font_family),
        }}
      >
        {/* Top White Headline Banner */}
        <div
          data-editor-block="headline"
          style={{
            width: "100%",
            background: "linear-gradient(180deg, #FFFFFF 0%, #F5F8FF 100%)",
            borderRadius: 6,
            boxShadow:
              "0 16px 38px rgba(0, 6, 38, 0.46), 0 4px 12px rgba(0, 6, 38, 0.24)",
            position: "relative",
            overflow: "hidden",
            flexShrink: 0,
            ...computeBlockStyle(props.layout_overrides, "headline"),
          }}
        >
          <div
            style={{
              height: 7,
              width: "100%",
              background:
                "linear-gradient(90deg, #C50010 0%, #F00A1B 50%, #C50010 100%)",
            }}
          />
          <div
            style={{
              padding: "13px 26px 14px",
              textAlign: "center",
              fontSize: headlineFontSize,
              fontWeight: 900,
              letterSpacing: -0.6,
              lineHeight: 1.1,
              overflowWrap: "anywhere",
              wordBreak: "break-word",
            }}
          >
            {headlineTokens.map((token, idx) => (
              <React.Fragment key={`${token.text}-${idx}`}>
                {idx > 0 ? " " : ""}
                <span style={{ color: token.highlight ? ROYAL_RED : NAVY_TEXT }}>
                  {token.text}
                </span>
              </React.Fragment>
            ))}
          </div>
        </div>

        {/* Dynamic Exam Block Cards */}
        <div
          data-editor-block="media_block"
          style={{
            width: "100%",
            flex: 1,
            display: "flex",
            flexDirection: "column",
            justifyContent: "center",
            gap: metrics.sectionGap,
            minHeight: 0,
            ...computeBlockStyle(props.layout_overrides, "media_block"),
          }}
        >
          {sections.map((section, secIdx) => (
            <div
              key={`${section.title}-${secIdx}`}
              style={{
                position: "relative",
                paddingTop: Math.round(metrics.badgeHeight / 2),
              }}
            >
              {/* Overlapping Yellow Trapezoid Header Badge */}
              <div
                style={{
                  position: "absolute",
                  top: 0,
                  left: "50%",
                  transform: "translateX(-50%)",
                  zIndex: 4,
                  filter:
                    "drop-shadow(0 10px 20px rgba(0, 7, 42, 0.48)) drop-shadow(0 2px 6px rgba(0, 0, 0, 0.22))",
                }}
              >
                <div
                  style={{
                    background: YELLOW_BADGE_GRADIENT,
                    height: metrics.badgeHeight,
                    minWidth: 360,
                    maxWidth: 680,
                    padding: "0 52px",
                    clipPath: "polygon(0 0, 100% 0, 91% 100%, 9% 100%)",
                    display: "flex",
                    flexDirection: "column",
                    alignItems: "center",
                    justifyContent: "center",
                    position: "relative",
                    boxSizing: "border-box",
                  }}
                >
                  <div
                    style={{
                      position: "absolute",
                      top: 0,
                      left: 0,
                      right: 0,
                      height: 4.5,
                      background:
                        "linear-gradient(90deg, #C50010 0%, #F00A1B 50%, #C50010 100%)",
                    }}
                  />
                  {renderSectionBadgeTitle(
                    section.title,
                    metrics.badgeFontSize
                  )}
                </div>
              </div>

              {/* Elevated Dark Glass Card Frame */}
              <div
                style={{
                  border: "1.6px solid rgba(255, 255, 255, 0.48)",
                  borderRadius: 20,
                  backgroundColor: "rgba(0, 16, 82, 0.28)",
                  backgroundImage:
                    "linear-gradient(180deg, rgba(255, 255, 255, 0.07) 0%, rgba(255, 255, 255, 0) 42%)",
                  boxShadow:
                    "0 18px 42px rgba(0, 5, 32, 0.40), inset 0 1px 0 rgba(255, 255, 255, 0.16)",
                  backdropFilter: "blur(3px)",
                  WebkitBackdropFilter: "blur(3px)",
                  padding: metrics.cardPadding,
                  display: "flex",
                  flexDirection: "column",
                  gap: metrics.rowGap,
                  boxSizing: "border-box",
                }}
              >
                {section.rows.map((row, rowIdx) => {
                  const dateUpper = row.date.trim().toLocaleUpperCase("tr-TR");
                  const labelText = row.label.trim();
                  const hasBoth = Boolean(labelText && dateUpper);
                  const singleText = dateUpper || labelText.toLocaleUpperCase("tr-TR");

                  if (!hasBoth) {
                    return (
                      <div
                        key={`${singleText}-${rowIdx}`}
                        style={{
                          display: "flex",
                          alignItems: "stretch",
                          paddingLeft: 10,
                          paddingRight: 10,
                        }}
                      >
                        <div
                          style={{
                            position: "relative",
                            flex: 1,
                            minWidth: 0,
                            transform: "skewX(-12deg)",
                            minHeight: metrics.rowMinHeight,
                            display: "flex",
                          }}
                        >
                          <div
                            style={{
                              position: "absolute",
                              top: 6,
                              left: -3.5,
                              right: 2,
                              bottom: -3.5,
                              borderLeft: "1.2px solid rgba(255, 255, 255, 0.88)",
                              borderBottom:
                                "1.2px solid rgba(255, 255, 255, 0.88)",
                              pointerEvents: "none",
                            }}
                          />
                          <div
                            style={{
                              position: "absolute",
                              top: 10,
                              left: -7,
                              right: -4.5,
                              bottom: -7,
                              borderLeft: `1.5px solid ${ACCENT_YELLOW}`,
                              borderBottom: `1.5px solid ${ACCENT_YELLOW}`,
                              pointerEvents: "none",
                            }}
                          >
                            <div
                              style={{
                                position: "absolute",
                                right: -1.5,
                                bottom: -1.5,
                                height: 18,
                                borderRight: `1.5px solid ${ACCENT_YELLOW}`,
                              }}
                            />
                          </div>
                          <div
                            style={{
                              position: "absolute",
                              top: -3,
                              left: -4,
                              width: 8,
                              height: 8,
                              backgroundColor: ACCENT_YELLOW,
                              zIndex: 3,
                            }}
                          />
                          <div
                            style={{
                              position: "absolute",
                              bottom: 8,
                              right: -8.5,
                              width: 8,
                              height: 8,
                              backgroundColor: ACCENT_YELLOW,
                              zIndex: 3,
                            }}
                          />
                          <div
                            style={{
                              position: "relative",
                              zIndex: 2,
                              flex: 1,
                              background: RED_RIBBON_GRADIENT,
                              boxShadow:
                                "inset 0 1px 0 rgba(255, 255, 255, 0.36), 0 10px 20px rgba(0, 5, 32, 0.36), 0 3px 8px rgba(140, 0, 10, 0.26)",
                              display: "flex",
                              alignItems: "center",
                              justifyContent: "center",
                              padding: "8px 24px",
                              boxSizing: "border-box",
                              minWidth: 0,
                            }}
                          >
                            <span
                              style={{
                                transform: "skewX(12deg)",
                                color: "#FFFFFF",
                                fontWeight: 900,
                                fontSize: getRowDateFontSize(
                                  metrics.dateFontSize,
                                  singleText.length
                                ),
                                lineHeight: 1.24,
                                padding: "2px 0",
                                letterSpacing: 0.15,
                                textAlign: "center",
                                textShadow: "0 1px 3px rgba(0, 0, 0, 0.28)",
                                overflowWrap: "anywhere",
                                wordBreak: "break-word",
                                display: "-webkit-box",
                                WebkitLineClamp: 2,
                                WebkitBoxOrient: "vertical",
                                overflow: "hidden",
                              }}
                            >
                              {singleText}
                            </span>
                          </div>
                        </div>
                      </div>
                    );
                  }

                  return (
                    <div
                      key={`${row.label}-${rowIdx}`}
                      style={{
                        display: "flex",
                        alignItems: "stretch",
                        gap: 18,
                        paddingLeft: 10,
                        paddingRight: 10,
                      }}
                    >
                      {/* Left Skewed Label Parallelogram */}
                      <div
                        style={{
                          position: "relative",
                          width: "34%",
                          flexShrink: 0,
                          transform: "skewX(-12deg)",
                          minHeight: metrics.rowMinHeight,
                          display: "flex",
                        }}
                      >
                        <div
                          style={{
                            position: "absolute",
                            top: 6,
                            left: -7,
                            right: 4,
                            bottom: -7,
                            borderLeft: `1.5px solid ${ACCENT_YELLOW}`,
                            borderBottom: `1.5px solid ${ACCENT_YELLOW}`,
                            pointerEvents: "none",
                          }}
                        />
                        <div
                          style={{
                            position: "absolute",
                            top: 10,
                            left: -3.5,
                            right: -3.5,
                            bottom: -3.5,
                            borderLeft: "1.2px solid rgba(255, 255, 255, 0.88)",
                            borderBottom:
                              "1.2px solid rgba(255, 255, 255, 0.88)",
                            pointerEvents: "none",
                          }}
                        >
                          <div
                            style={{
                              position: "absolute",
                              right: -1.2,
                              bottom: -1.2,
                              height: 14,
                              borderRight:
                                "1.2px solid rgba(255, 255, 255, 0.88)",
                            }}
                          />
                        </div>
                        <div
                          style={{
                            position: "absolute",
                            top: -3,
                            left: -4,
                            width: 8,
                            height: 8,
                            backgroundColor: ACCENT_YELLOW,
                            zIndex: 3,
                          }}
                        />
                        <div
                          style={{
                            position: "relative",
                            zIndex: 2,
                            flex: 1,
                            background: RED_RIBBON_GRADIENT,
                            boxShadow:
                              "inset 0 1px 0 rgba(255, 255, 255, 0.36), 0 10px 20px rgba(0, 5, 32, 0.36), 0 3px 8px rgba(140, 0, 10, 0.26)",
                            display: "flex",
                            alignItems: "center",
                            padding: "8px 18px 8px 24px",
                            boxSizing: "border-box",
                          }}
                        >
                          <span
                            style={{
                              transform: "skewX(12deg)",
                              color: ACCENT_YELLOW,
                              fontWeight: 800,
                              fontSize: getRowLabelFontSize(
                                metrics.labelFontSize,
                                labelText.length
                              ),
                              lineHeight: 1.24,
                              padding: "2px 0",
                              letterSpacing: -0.15,
                              textShadow: "0 1px 2px rgba(0, 0, 0, 0.26)",
                              overflowWrap: "anywhere",
                              wordBreak: "break-word",
                              display: "-webkit-box",
                              WebkitLineClamp: 2,
                              WebkitBoxOrient: "vertical",
                              overflow: "hidden",
                            }}
                          >
                            {labelText}
                          </span>
                        </div>
                      </div>

                      {/* Right Skewed Date Parallelogram */}
                      <div
                        style={{
                          position: "relative",
                          flex: 1,
                          minWidth: 0,
                          transform: "skewX(-12deg)",
                          minHeight: metrics.rowMinHeight,
                          display: "flex",
                        }}
                      >
                        <div
                          style={{
                            position: "absolute",
                            top: 6,
                            left: -3.5,
                            right: 2,
                            bottom: -3.5,
                            borderLeft: "1.2px solid rgba(255, 255, 255, 0.88)",
                            borderBottom:
                              "1.2px solid rgba(255, 255, 255, 0.88)",
                            pointerEvents: "none",
                          }}
                        />
                        <div
                          style={{
                            position: "absolute",
                            top: 10,
                            left: -7,
                            right: -4.5,
                            bottom: -7,
                            borderLeft: `1.5px solid ${ACCENT_YELLOW}`,
                            borderBottom: `1.5px solid ${ACCENT_YELLOW}`,
                            pointerEvents: "none",
                          }}
                        >
                          <div
                            style={{
                              position: "absolute",
                              right: -1.5,
                              bottom: -1.5,
                              height: 18,
                              borderRight: `1.5px solid ${ACCENT_YELLOW}`,
                            }}
                          />
                        </div>
                        <div
                          style={{
                            position: "absolute",
                            bottom: 8,
                            right: -8.5,
                            width: 8,
                            height: 8,
                            backgroundColor: ACCENT_YELLOW,
                            zIndex: 3,
                          }}
                        />
                        <div
                          style={{
                            position: "relative",
                            zIndex: 2,
                            flex: 1,
                            background: RED_RIBBON_GRADIENT,
                            boxShadow:
                              "inset 0 1px 0 rgba(255, 255, 255, 0.36), 0 10px 20px rgba(0, 5, 32, 0.36), 0 3px 8px rgba(140, 0, 10, 0.26)",
                            display: "flex",
                            alignItems: "center",
                            padding: "8px 22px 8px 26px",
                            boxSizing: "border-box",
                            minWidth: 0,
                          }}
                        >
                          <span
                            style={{
                              transform: "skewX(12deg)",
                              color: "#FFFFFF",
                              fontWeight: 900,
                              fontSize: getRowDateFontSize(
                                metrics.dateFontSize,
                                dateUpper.length
                              ),
                              lineHeight: 1.24,
                              padding: "2px 0",
                              letterSpacing: 0.15,
                              textShadow: "0 1px 3px rgba(0, 0, 0, 0.28)",
                              overflowWrap: "anywhere",
                              wordBreak: "break-word",
                              display: "-webkit-box",
                              WebkitLineClamp: 2,
                              WebkitBoxOrient: "vertical",
                              overflow: "hidden",
                            }}
                          >
                            {dateUpper}
                          </span>
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          ))}
        </div>

        {/* Bottom Centered Slogan + Dynamic Branch Logo Lockup */}
        <div
          data-editor-block="footer_logo"
          style={{
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            gap: 12,
            width: "100%",
            flexShrink: 0,
            ...computeBlockStyle(props.layout_overrides, "footer_logo"),
          }}
        >
          {slogan.accentWord ? (
            <div
              style={{
                fontSize: sloganRaw.length > 48 ? 20 : 23.5,
                fontStyle: "italic",
                textAlign: "center",
                lineHeight: 1.25,
                letterSpacing: 0.15,
                color: "#FFFFFF",
                textShadow: "0 2px 10px rgba(0, 6, 36, 0.45)",
                overflowWrap: "anywhere",
                wordBreak: "break-word",
                padding: "0 12px",
                display: "-webkit-box",
                WebkitLineClamp: 2,
                WebkitBoxOrient: "vertical",
                overflow: "hidden",
              }}
            >
              <span
                style={{ fontWeight: 400, color: "rgba(255, 255, 255, 0.94)" }}
              >
                {"\u201C"}
                {slogan.prefix ? `${slogan.prefix} ` : ""}
              </span>
              <span
                style={{
                  color: ACCENT_YELLOW,
                  fontWeight: 900,
                  paddingRight: 2,
                }}
              >
                {slogan.accentWord}
              </span>
              <span
                style={{ fontWeight: 400, color: "rgba(255, 255, 255, 0.94)" }}
              >
                {"\u201D"}
              </span>
            </div>
          ) : null}

          <BranchLogoLockup
            branch={brand_props}
            tone="dark"
            corporateTitle={corporateTitleOverride}
            logoMaxHeight={metrics.logoMaxHeight}
          />
        </div>
      </SafeZone>
    </AbsoluteFill>
  );
};
