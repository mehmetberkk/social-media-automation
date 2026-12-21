import React, { useId } from "react";
import { AbsoluteFill, Img } from "remotion";
import { BranchLogoLockup } from "../shared/BranchLogoLockup";
import { SafeZone } from "../shared/SafeZone";
import {
  CAVEAT_FONT_STACK,
  LOCAL_FONT_STACK,
  OSWALD_FONT_STACK,
  resolveFontFamily,
} from "../shared/fonts";
import {
  computeBlockStyle,
  computePhotoCropStyle,
  resolveDesignVariant,
  resolveThemeVariant,
} from "../shared/layoutOverrides";
import { getThemePalette } from "../shared/themePalette";
import { useResolvedAssetSrc } from "../shared/resolveAssetSrc";
import { ConceptRenderProps, getStringParam } from "../types";

interface ScheduleRow {
  label: string;
  date: string;
}

interface ScheduleSection {
  title: string;
  rows: ScheduleRow[];
}

const TICKET_RED = "#D91E2A";
const TICKET_YELLOW = "#FFD400";
const NAVY_DARK = "#071A52";

const DEFAULT_FALLBACK_SECTIONS: ScheduleSection[] = [
  {
    title: "2026 MSÜ",
    rows: [
      { label: "Başvuru Tarihi", date: "02 OCAK - 27 OCAK 2026" },
      { label: "Sınav Tarihi", date: "01 MART 2026" },
    ],
  },
  {
    title: "2026 YKS",
    rows: [
      { label: "Başvuru Tarihi", date: "06 ŞUBAT - 02 MART 2026" },
      { label: "TYT Oturumu", date: "20 HAZİRAN 2026" },
      { label: "AYT Oturumu", date: "21 HAZİRAN 2026" },
    ],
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

function getTicketHeadlineFontSize(len: number, compactMode: boolean): number {
  const delta = compactMode ? 8 : 0;
  if (len <= 14) return 82 - delta;
  if (len <= 22) return 70 - delta;
  if (len <= 30) return 58 - delta;
  if (len <= 40) return 48 - delta;
  return 40 - Math.min(6, delta);
}

function getHeroDateFontSize(len: number): number {
  if (len <= 16) return 54;
  if (len <= 24) return 44;
  if (len <= 34) return 36;
  return 30;
}

function getDetailTextFontSize(len: number): number {
  if (len <= 34) return 30;
  if (len <= 52) return 26;
  return 22;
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
  } else if (tokens.length >= 2) {
    const keywordIdx = tokens.findIndex((t) =>
      /^(BURSLULUK|DENEME|SINAV|SINAVI|YKS|MSÜ|LGS|KPSS)$/.test(t)
    );
    if (keywordIdx !== -1) {
      highlightIndices.add(keywordIdx);
    } else {
      highlightIndices.add(0);
    }
  }

  return tokens.map((text, idx) => ({
    text,
    highlight: highlightIndices.has(idx),
  }));
}

function normalizeTitleTokens(raw: string): string[] {
  return raw
    .replace(/İ/g, "i")
    .replace(/I/g, "ı")
    .toLowerCase()
    .replace(/[^a-z0-9ğüşıöç]+/g, " ")
    .split(/\s+/)
    .filter(Boolean);
}

function getEffectiveSectionTitle(
  sectionTitle: string,
  mainHeadline: string
): string | null {
  const trimmedSection = sectionTitle.trim();
  if (!trimmedSection) return null;
  const secTokens = normalizeTitleTokens(trimmedSection);
  const headTokens = new Set(normalizeTitleTokens(mainHeadline));
  if (secTokens.length === 0) return null;

  const overlapCount = secTokens.filter((t) => headTokens.has(t)).length;
  const overlapRatio = overlapCount / secTokens.length;

  // If the section header mostly repeats the main headline (e.g. "2026 TYT • AYT DENEME TAKVİMİ" vs "2026 DENEME TAKVİMİ")
  if (overlapRatio >= 0.45 && headTokens.size > 0) {
    const rawParts = trimmedSection.split(/\s+/);
    const kept: string[] = [];
    for (const w of rawParts) {
      if (/^[•·|]$/.test(w)) {
        if (kept.length > 0 && kept[kept.length - 1] !== "•") {
          kept.push("•");
        }
        continue;
      }
      const cleaned = normalizeTitleTokens(w);
      if (cleaned.length > 0 && cleaned.some((tok) => !headTokens.has(tok))) {
        kept.push(w);
      }
    }
    while (kept.length > 0 && /^[•·|\-–—]$/.test(kept[0])) kept.shift();
    while (kept.length > 0 && /^[•·|\-–—]$/.test(kept[kept.length - 1])) kept.pop();
    const uniqueWords = kept.join(" ").trim();

    if (!uniqueWords) {
      return null;
    }
    return uniqueWords.toLocaleUpperCase("tr-TR").includes("OTURUM")
      ? uniqueWords
      : `${uniqueWords} OTURUMLARI`;
  }
  return trimmedSection;
}

function isDetailRow(label: string): boolean {
  return /sınıf|hedef|detay|açıklama|kapsam|katılım|not/i.test(label);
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
        primary_color: NAVY_DARK,
        secondary_color: TICKET_YELLOW,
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
  const overrides = props.layout_overrides ?? null;
  const photoCropStyle = computePhotoCropStyle(overrides);
  const themeVariant = resolveThemeVariant(overrides);
  const palette = getThemePalette(themeVariant);
  const isNavyTheme = themeVariant === "navy";
  const isYellowTheme = themeVariant === "yellow";

  const overlayMode = overrides?.overlayMode ?? (bgAssetSrc ? "clean" : "themed");
  const isCleanOverlay = overlayMode === "clean" && Boolean(bgAssetSrc);
  const rawDesignVariant = resolveDesignVariant(overrides);
  const effectiveLayout: "top_hero" | "center_stage" | "bottom_band" =
    rawDesignVariant === "bottom_band"
      ? "bottom_band"
      : rawDesignVariant === "top_hero"
        ? "top_hero"
        : "center_stage";

  const resolvedLogoTone: "light" | "dark" =
    overrides?.logoTone === "light" || overrides?.logoTone === "dark"
      ? overrides.logoTone
      : palette.logoTone;

  const showTextOverlay = overrides?.showTextOverlay !== false;
  const showContactStrip = overrides?.showContactStrip !== false;

  const fontPreset = overrides?.fontPreset ?? "poster";
  const baseFontFamily = resolveFontFamily(brand_props.font_family);
  const headlineFontFamily =
    fontPreset === "editorial"
      ? CAVEAT_FONT_STACK
      : fontPreset === "modern"
        ? baseFontFamily
        : OSWALD_FONT_STACK;

  const uid = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const grainFilterId = `exam-grain-${uid}`;
  const halftoneId = `exam-halftone-${uid}`;

  const headline = (text_fields.headline || "DENEME SINAV TAKVİMİ").trim();
  const badgeText = (
    (text_fields.badge_text || "").trim() ||
    getStringParam(shared_params, "date_badge").trim()
  );
  const allSections = resolveScheduleSections(props, headline);

  // Extract optional target-class / detail row if single-section poster mode
  const isSingleSectionPoster =
    allSections.length === 1 && allSections[0].rows.length <= 3;

  let ticketSections = allSections;
  let extractedDetailFromRows = "";
  if (isSingleSectionPoster) {
    const detailRow = allSections[0].rows.find((r) => isDetailRow(r.label));
    if (detailRow) {
      extractedDetailFromRows = detailRow.date || detailRow.label;
      const remainingRows = allSections[0].rows.filter((r) => r !== detailRow);
      if (remainingRows.length > 0) {
        ticketSections = [{ ...allSections[0], rows: remainingRows }];
      }
    }
  }

  const totalRows = ticketSections.reduce(
    (sum, sec) => sum + sec.rows.length,
    0
  );
  const isDenseMultiSection = ticketSections.length > 1 || totalRows > 3;

  const footerTaglineRaw = (text_fields.footer_tagline || "").trim();
  const explicitDetail =
    (text_fields.subheadline || "").trim() ||
    (text_fields.detail || "").trim() ||
    (text_fields.description || "").trim() ||
    getStringParam(shared_params, "detail") ||
    extractedDetailFromRows ||
    footerTaglineRaw;

  const brandTaglineRaw = (brand_props.brand_tagline || "").trim();
  const corporateTitleOverride =
    getStringParam(shared_params, "corporate_title") ||
    (text_fields.corporate_title || "").trim() ||
    (brandTaglineRaw &&
    brandTaglineRaw.toLocaleLowerCase("tr-TR") !==
      footerTaglineRaw.toLocaleLowerCase("tr-TR")
      ? brandTaglineRaw
      : undefined);

  const phoneRaw = (brand_props.phone_primary || brand_props.phone || "").trim();
  const appUrlRaw = (brand_props.application_url || "").trim();
  const hasContactBox = showContactStrip && Boolean(phoneRaw || appUrlRaw);

  const headlineTokens = splitHeadlineTokens(headline);
  const headlineFontSize = getTicketHeadlineFontSize(
    headline.length,
    isDenseMultiSection
  );

  // Corner decoration stroke/dot color matched to theme
  const decorColor = isNavyTheme
    ? "rgba(255, 255, 255, 0.14)"
    : isYellowTheme
      ? "rgba(7, 26, 82, 0.14)"
      : "rgba(7, 26, 82, 0.11)";
  const accentLineColor = isNavyTheme ? TICKET_YELLOW : TICKET_RED;

  // High-contrast ticket surface per theme (keeps table legible on navy, yellow & light)
  const ticketGradient = isNavyTheme
    ? `linear-gradient(170deg, #E72633 0%, ${TICKET_RED} 55%, #B6131E 100%)`
    : isYellowTheme
      ? "linear-gradient(170deg, #0E2A78 0%, #071A52 60%, #041038 100%)"
      : "linear-gradient(170deg, #0E2A78 0%, #071A52 58%, #051340 100%)";

  const sectionCardBg = isNavyTheme
    ? "rgba(7, 26, 82, 0.34)"
    : "rgba(255, 255, 255, 0.08)";
  const sectionCardBorder = "1px solid rgba(255, 255, 255, 0.16)";
  const zebraRowOddBg = isNavyTheme
    ? "rgba(255, 255, 255, 0.13)"
    : "rgba(255, 255, 255, 0.11)";
  const zebraRowEvenBg = isNavyTheme
    ? "rgba(7, 26, 82, 0.18)"
    : "rgba(255, 255, 255, 0.04)";
  const detailTextBg = isCleanOverlay
    ? isNavyTheme
      ? "rgba(7, 26, 82, 0.80)"
      : isYellowTheme
        ? "rgba(255, 212, 0, 0.92)"
        : "rgba(246, 248, 252, 0.92)"
    : "transparent";

  return (
    <AbsoluteFill
      style={{
        backgroundColor: palette.background,
        fontFamily: baseFontFamily,
        overflow: "hidden",
      }}
    >
      {/* zIndex: 0 — Full-Canvas Background Photo (Local Pool / AI / Shared Param) */}
      {bgAssetSrc ? (
        <Img
          src={bgAssetSrc}
          style={{
            position: "absolute",
            inset: 0,
            zIndex: 0,
            width: "100%",
            height: "100%",
            objectFit: "cover",
            opacity: isCleanOverlay ? 1 : isNavyTheme ? 0.28 : 0.16,
            filter: isCleanOverlay
              ? "none"
              : "grayscale(100%) contrast(1.15) brightness(1.02)",
            ...photoCropStyle,
          }}
        />
      ) : null}

      {/* zIndex: 1 — Optional Atmospheric Overlay / Contrast Scrim */}
      <AbsoluteFill
        style={{
          zIndex: 1,
          pointerEvents: "none",
          background: isCleanOverlay
            ? effectiveLayout === "bottom_band"
              ? isNavyTheme
                ? "linear-gradient(180deg, rgba(4, 14, 48, 0.16) 0%, rgba(7, 26, 82, 0.42) 50%, rgba(4, 15, 52, 0.88) 100%)"
                : isYellowTheme
                  ? "linear-gradient(180deg, rgba(255, 212, 0, 0.08) 0%, rgba(255, 212, 0, 0.36) 50%, rgba(255, 212, 0, 0.88) 100%)"
                  : "linear-gradient(180deg, rgba(246, 248, 252, 0.10) 0%, rgba(246, 248, 252, 0.38) 50%, rgba(246, 248, 252, 0.90) 100%)"
              : isNavyTheme
                ? "linear-gradient(180deg, rgba(4, 14, 48, 0.56) 0%, rgba(7, 26, 82, 0.34) 42%, rgba(4, 15, 52, 0.80) 100%)"
                : isYellowTheme
                  ? "linear-gradient(180deg, rgba(255, 212, 0, 0.36) 0%, rgba(255, 212, 0, 0.22) 45%, rgba(255, 212, 0, 0.72) 100%)"
                  : "linear-gradient(180deg, rgba(246, 248, 252, 0.42) 0%, rgba(246, 248, 252, 0.26) 45%, rgba(246, 248, 252, 0.84) 100%)"
            : bgAssetSrc
              ? isNavyTheme
                ? "linear-gradient(160deg, rgba(7, 26, 82, 0.84) 0%, rgba(7, 26, 82, 0.70) 52%, rgba(4, 15, 52, 0.90) 100%)"
                : isYellowTheme
                  ? "linear-gradient(160deg, rgba(255, 212, 0, 0.82) 0%, rgba(255, 212, 0, 0.90) 100%)"
                  : "linear-gradient(160deg, rgba(246, 248, 252, 0.82) 0%, rgba(246, 248, 252, 0.90) 100%)"
              : isNavyTheme
                ? "radial-gradient(ellipse 68% 52% at 50% 38%, rgba(36, 98, 232, 0.34) 0%, rgba(7, 26, 82, 0) 74%)"
                : isYellowTheme
                  ? "radial-gradient(ellipse 72% 52% at 50% 38%, rgba(255, 244, 150, 0.52) 0%, rgba(255, 212, 0, 0) 74%)"
                  : "radial-gradient(ellipse 72% 52% at 50% 38%, rgba(219, 234, 254, 0.55) 0%, rgba(246, 248, 252, 0) 74%)",
        }}
      />

      {!isCleanOverlay && isNavyTheme ? (
        <AbsoluteFill
          style={{
            zIndex: 1,
            pointerEvents: "none",
            background:
              "radial-gradient(ellipse 88% 85% at 50% 48%, rgba(7, 26, 82, 0) 48%, rgba(3, 12, 42, 0.65) 100%)",
          }}
        />
      ) : null}

      {/* Minimal Corner Halftone & Geometric SVG Decorations (Themed Mode) */}
      {!isCleanOverlay ? (
        <svg
          width="1080"
          height="1350"
          viewBox="0 0 1080 1350"
          style={{
            position: "absolute",
            inset: 0,
            zIndex: 1,
            pointerEvents: "none",
          }}
          aria-hidden="true"
        >
          <defs>
            <pattern
              id={halftoneId}
              width="16"
              height="16"
              patternUnits="userSpaceOnUse"
            >
              <circle cx="4" cy="4" r="2.2" fill={decorColor} />
            </pattern>
          </defs>
          {/* Top-left halftone corner */}
          <rect x="0" y="0" width="190" height="190" fill={`url(#${halftoneId})`} />
          {/* Bottom-right halftone corner */}
          <rect
            x="890"
            y="1160"
            width="190"
            height="190"
            fill={`url(#${halftoneId})`}
          />
          {/* Top-right geometric corner bracket */}
          <path
            d="M 960 32 L 1048 32 L 1048 120"
            fill="none"
            stroke={decorColor}
            strokeWidth="3"
          />
          <line
            x1="990"
            y1="52"
            x2="1032"
            y2="94"
            stroke={decorColor}
            strokeWidth="2.5"
          />
          {/* Bottom-left geometric corner bracket */}
          <path
            d="M 32 1230 L 32 1318 L 120 1318"
            fill="none"
            stroke={decorColor}
            strokeWidth="3"
          />
        </svg>
      ) : null}

      {/* Ultra-Fine SVG Noise / Grain Overlay */}
      {!isCleanOverlay ? (
        <AbsoluteFill
          style={{
            zIndex: 1,
            pointerEvents: "none",
            opacity: 0.035,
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
      ) : null}

      {/* zIndex: 10 — Foreground Content Strictly Inside 60px SafeZone */}
      <SafeZone
        format="post"
        style={{
          zIndex: 10,
          paddingTop: 64,
          paddingBottom: 56,
          paddingLeft: 60,
          paddingRight: 60,
          justifyContent:
            effectiveLayout === "bottom_band"
              ? "flex-end"
              : effectiveLayout === "top_hero"
                ? "flex-start"
                : "space-between",
          alignItems: "center",
          gap: isDenseMultiSection ? 22 : 24,
          fontFamily: baseFontFamily,
        }}
      >
        {/* Schedule Ticket / Table Card */}
        <div
          data-editor-block="media_block"
          style={{
            width: "100%",
            flex: effectiveLayout === "center_stage" ? 1 : "0 1 auto",
            minHeight: 0,
            marginTop: effectiveLayout === "bottom_band" ? "auto" : 0,
            display: "flex",
            flexDirection: "column",
            justifyContent:
              effectiveLayout === "top_hero"
                ? "flex-start"
                : effectiveLayout === "bottom_band"
                  ? "flex-end"
                  : "center",
            ...computeBlockStyle(overrides, "media_block"),
          }}
        >
          <div
            style={{
              width: "100%",
              background: ticketGradient,
              borderRadius: 28,
              border: `1.5px solid ${isNavyTheme ? "rgba(255, 212, 0, 0.30)" : "rgba(255, 212, 0, 0.42)"}`,
              boxShadow: isNavyTheme
                ? "0 26px 56px rgba(0, 5, 28, 0.58), inset 0 1.5px 0 rgba(255, 255, 255, 0.28)"
                : "0 22px 46px rgba(7, 26, 82, 0.30), inset 0 1.5px 0 rgba(255, 255, 255, 0.26)",
              display: "flex",
              flexDirection: "column",
              overflow: "hidden",
              position: "relative",
            }}
          >
            {/* Ticket Upper Half: Optional Badge + Main Exam Title */}
            {showTextOverlay ? (
              <div
                data-editor-block="headline"
                style={{
                  padding: isDenseMultiSection
                    ? "28px 40px 18px"
                    : "38px 44px 26px",
                  display: "flex",
                  flexDirection: "column",
                  alignItems: "center",
                  justifyContent: "center",
                  gap: 12,
                  textAlign: "center",
                  ...computeBlockStyle(overrides, "headline"),
                }}
              >
                {badgeText ? (
                  <div
                    style={{
                      display: "inline-flex",
                      alignItems: "center",
                      justifyContent: "center",
                      backgroundColor: isNavyTheme ? NAVY_DARK : TICKET_YELLOW,
                      color: isNavyTheme ? TICKET_YELLOW : NAVY_DARK,
                      fontFamily: OSWALD_FONT_STACK,
                      fontSize: 20,
                      fontWeight: 800,
                      letterSpacing: 1.0,
                      textTransform: "uppercase",
                      padding: "6px 20px",
                      borderRadius: 999,
                      border: `1px solid ${isNavyTheme ? "rgba(255, 212, 0, 0.45)" : "rgba(255, 255, 255, 0.55)"}`,
                      boxShadow: "0 6px 16px rgba(0, 0, 0, 0.22)",
                      whiteSpace: "nowrap",
                    }}
                  >
                    {badgeText}
                  </div>
                ) : null}
                <div
                  style={{
                    fontFamily: headlineFontFamily,
                    fontSize: headlineFontSize,
                    fontWeight: fontPreset === "editorial" ? 700 : 900,
                    lineHeight: fontPreset === "editorial" ? 1.08 : 1.04,
                    letterSpacing: fontPreset === "poster" ? 1.2 : -0.5,
                    textTransform: "uppercase",
                    textShadow: "0 4px 14px rgba(0, 0, 0, 0.28)",
                    overflowWrap: "anywhere",
                    wordBreak: "break-word",
                    maxWidth: "100%",
                  }}
                >
                  {headlineTokens.map((token, idx) => (
                    <React.Fragment key={`${token.text}-${idx}`}>
                      {idx > 0 ? " " : ""}
                      <span
                        style={{
                          color: token.highlight ? TICKET_YELLOW : "#FFFFFF",
                        }}
                      >
                        {token.text}
                      </span>
                    </React.Fragment>
                  ))}
                </div>
              </div>
            ) : null}

            {/* Perforated Ticket Cut (Clean Dashed Tear Line) */}
            {showTextOverlay ? (
              <div
                style={{
                  width: "100%",
                  height: 22,
                  position: "relative",
                  flexShrink: 0,
                  display: "flex",
                  alignItems: "center",
                  paddingInline: 32,
                  boxSizing: "border-box",
                }}
              >
                <div
                  style={{
                    width: "100%",
                    height: 0,
                    borderTop: "3px dashed rgba(255, 212, 0, 0.72)",
                  }}
                />
              </div>
            ) : null}

            {/* Ticket Lower Half: Date & Time / Schedule */}
            <div
              style={{
                padding: isDenseMultiSection
                  ? "18px 36px 26px"
                  : "22px 44px 38px",
                display: "flex",
                flexDirection: "column",
                alignItems: "center",
                justifyContent: "center",
                gap: isDenseMultiSection ? 12 : 16,
              }}
            >
              {!isDenseMultiSection && ticketSections.length === 1 ? (
                <div
                  style={{
                    display: "flex",
                    flexDirection: "column",
                    alignItems: "center",
                    gap: 10,
                    width: "100%",
                  }}
                >
                  {ticketSections[0].rows.map((row, idx) => {
                    const dateUpper = (row.date || row.label)
                      .trim()
                      .toLocaleUpperCase("tr-TR");
                    const labelText = row.date ? row.label.trim() : "";
                    const isPrimary = idx === 0;
                    return (
                      <div
                        key={`${dateUpper}-${idx}`}
                        style={{
                          display: "flex",
                          flexDirection: "column",
                          alignItems: "center",
                          gap: 4,
                          width: "100%",
                          textAlign: "center",
                        }}
                      >
                        {labelText ? (
                          <div
                            style={{
                              color: "rgba(255, 255, 255, 0.92)",
                              fontSize: isPrimary ? 21 : 18,
                              fontWeight: 800,
                              letterSpacing: 1.4,
                              textTransform: "uppercase",
                            }}
                          >
                            {labelText}
                          </div>
                        ) : null}
                        <div
                          style={{
                            fontFamily: OSWALD_FONT_STACK,
                            color: TICKET_YELLOW,
                            fontSize: isPrimary
                              ? getHeroDateFontSize(dateUpper.length)
                              : Math.max(
                                  26,
                                  getHeroDateFontSize(dateUpper.length) - 10
                                ),
                            fontWeight: 800,
                            lineHeight: 1.12,
                            letterSpacing: 0.8,
                            textShadow: "0 3px 10px rgba(0, 0, 0, 0.25)",
                            overflowWrap: "anywhere",
                            wordBreak: "break-word",
                          }}
                        >
                          {dateUpper}
                        </div>
                      </div>
                    );
                  })}
                </div>
              ) : (
                <div
                  style={{
                    display: "flex",
                    flexDirection: "column",
                    gap: totalRows > 6 ? 10 : 14,
                    width: "100%",
                  }}
                >
                  {ticketSections.map((section, secIdx) => {
                    const effectiveSectionTitle = getEffectiveSectionTitle(
                      section.title,
                      headline
                    );
                    return (
                    <div
                      key={`${section.title}-${secIdx}`}
                      style={{
                        backgroundColor: sectionCardBg,
                        border: sectionCardBorder,
                        borderRadius: 16,
                        padding: totalRows > 6 ? "12px 18px" : "16px 20px",
                        display: "flex",
                        flexDirection: "column",
                        gap: totalRows > 6 ? 6 : 8,
                        boxShadow: "inset 0 1px 0 rgba(255, 255, 255, 0.08)",
                      }}
                    >
                      {effectiveSectionTitle ? (
                        <div
                          style={{
                            fontFamily: OSWALD_FONT_STACK,
                            color: TICKET_YELLOW,
                            fontSize: totalRows > 6 ? 20 : 23,
                            fontWeight: 700,
                            letterSpacing: 1.0,
                            textTransform: "uppercase",
                            borderBottom: "1px solid rgba(255, 212, 0, 0.30)",
                            paddingBottom: 6,
                            marginBottom: 2,
                          }}
                        >
                          {effectiveSectionTitle}
                        </div>
                      ) : null}
                      {section.rows.map((row, rowIdx) => {
                        const dateUpper = row.date
                          .trim()
                          .toLocaleUpperCase("tr-TR");
                        const labelText = row.label.trim();
                        const rowFontSize =
                          totalRows > 7 ? 18 : totalRows > 5 ? 20 : 23;
                        const isOdd = rowIdx % 2 === 0;
                        return (
                          <div
                            key={`${labelText}-${rowIdx}`}
                            style={{
                              display: "flex",
                              alignItems: "center",
                              justifyContent: "space-between",
                              gap: 16,
                              backgroundColor: isOdd ? zebraRowOddBg : zebraRowEvenBg,
                              borderRadius: 10,
                              padding: totalRows > 6 ? "8px 14px" : "11px 16px",
                              border: "1px solid rgba(255, 255, 255, 0.08)",
                            }}
                          >
                            {labelText ? (
                              <span
                                style={{
                                  color: "#FFFFFF",
                                  fontSize: rowFontSize - 1,
                                  fontWeight: 700,
                                  flex: 1,
                                  minWidth: 0,
                                  lineHeight: 1.25,
                                  overflowWrap: "break-word",
                                }}
                              >
                                {labelText}
                              </span>
                            ) : null}
                            <span
                              style={{
                                fontFamily: OSWALD_FONT_STACK,
                                color: TICKET_YELLOW,
                                fontSize: rowFontSize + 1,
                                fontWeight: 800,
                                letterSpacing: 0.5,
                                textAlign: labelText ? "right" : "center",
                                flexShrink: labelText ? 0 : 1,
                                whiteSpace: labelText && dateUpper.length <= 28 ? "nowrap" : "normal",
                                fontVariantNumeric: "tabular-nums",
                                overflowWrap: "anywhere",
                              }}
                            >
                              {dateUpper || labelText.toLocaleUpperCase("tr-TR")}
                            </span>
                          </div>
                        );
                      })}
                    </div>
                    );
                  })}
                </div>
              )}
            </div>
          </div>
        </div>

        {/* Below-Card Detail Block */}
        {explicitDetail ? (
          <div
            style={{
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              gap: 10,
              width: "100%",
              flexShrink: 0,
              textAlign: "center",
              marginTop: effectiveLayout === "top_hero" ? "auto" : 0,
            }}
          >
            <div
              style={{
                color: palette.titleColor,
                backgroundColor: detailTextBg,
                padding: isCleanOverlay ? "8px 20px" : 0,
                borderRadius: isCleanOverlay ? 14 : 0,
                fontSize: getDetailTextFontSize(explicitDetail.length),
                fontWeight: 800,
                lineHeight: 1.24,
                letterSpacing: -0.2,
                maxWidth: 860,
                overflowWrap: "anywhere",
                wordBreak: "break-word",
                display: "-webkit-box",
                WebkitLineClamp: 2,
                WebkitBoxOrient: "vertical",
                overflow: "hidden",
              }}
            >
              {explicitDetail}
            </div>
            <div
              style={{
                width: 150,
                height: 4,
                borderRadius: 2,
                backgroundColor: accentLineColor,
              }}
            />
          </div>
        ) : null}

        {/* Application / Framed Phone Box */}
        {hasContactBox ? (
          <div
            style={{
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              gap: 8,
              width: "100%",
              flexShrink: 0,
            }}
          >
            <div
              style={{
                display: "flex",
                flexWrap: "wrap",
                alignItems: "center",
                justifyContent: "center",
                gap: 18,
                padding: "12px 28px",
                borderRadius: 999,
                border: `1.5px solid ${isNavyTheme ? "rgba(255, 212, 0, 0.48)" : "rgba(7, 26, 82, 0.24)"}`,
                backgroundColor: isNavyTheme
                  ? "rgba(7, 26, 82, 0.92)"
                  : "rgba(255, 255, 255, 0.94)",
                boxShadow: isNavyTheme
                  ? "0 10px 26px rgba(0, 5, 28, 0.40)"
                  : "0 8px 20px rgba(7, 26, 82, 0.14)",
              }}
            >
              <span
                style={{
                  fontFamily: LOCAL_FONT_STACK,
                  fontSize: 22,
                  fontWeight: 700,
                  letterSpacing: 0.2,
                  color: isNavyTheme ? TICKET_YELLOW : TICKET_RED,
                  lineHeight: 1.2,
                }}
              >
                Başvuru için Hemen Bizi Arayın!
              </span>

              {phoneRaw ? (
                <span
                  style={{
                    fontFamily: OSWALD_FONT_STACK,
                    fontSize: phoneRaw.length > 18 ? 30 : 36,
                    fontWeight: 800,
                    letterSpacing: 1.2,
                    color: palette.titleColor,
                    lineHeight: 1,
                  }}
                >
                  {phoneRaw}
                </span>
              ) : null}
            </div>

            {appUrlRaw ? (
              <div
                style={{
                  color: palette.bodyColor,
                  fontSize: 18,
                  fontWeight: 700,
                  letterSpacing: 0.3,
                  textAlign: "center",
                }}
              >
                {appUrlRaw}
              </div>
            ) : null}
          </div>
        ) : null}

        {/* Bottom Dynamic Branch Logo Lockup */}
        <div
          data-editor-block="footer_logo"
          style={{
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            width: "100%",
            flexShrink: 0,
            paddingTop: 6,
            ...computeBlockStyle(overrides, "footer_logo"),
          }}
        >
          <BranchLogoLockup
            branch={brand_props}
            tone={resolvedLogoTone}
            corporateTitle={corporateTitleOverride}
            logoMaxHeight={isDenseMultiSection ? 82 : 94}
          />
        </div>
      </SafeZone>
    </AbsoluteFill>
  );
};
