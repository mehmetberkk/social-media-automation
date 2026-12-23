import React, { useEffect } from "react";
import { AbsoluteFill, Img, cancelRender, getRemotionEnvironment } from "remotion";
import { BranchLogoLockup } from "../shared/BranchLogoLockup";
import {
  CAVEAT_FONT_STACK,
  LOCAL_FONT_STACK,
  OSWALD_FONT_STACK,
  resolveFontFamily,
} from "../shared/fonts";
import {
  AgencyMode,
  FooterStyle,
  FreeLayoutSpec,
  HeadlineHighlight,
  ScrimDirection,
  computeBlockStyle,
  computePhotoCropStyle,
  resolveEngineMode,
  resolveFontPreset,
  resolveHeadlineHighlight,
} from "../shared/layoutOverrides";
import { useResolvedAssetSrc } from "../shared/resolveAssetSrc";
import { ConceptRenderProps, getStringParam } from "../types";

const DEFAULT_FREE_LAYOUT: FreeLayoutSpec = {
  text_box: {
    x_pct: 7,
    y_pct: 9,
    width_pct: 62,
    align: "left",
  },
  palette: {
    text_color: "#FFFFFF",
    accent_color: "#FFDE00",
    badge_bg: "#E30613",
    badge_text: "#FFFFFF",
    footer_tone: "light",
  },
  scrim: {
    direction: "radial",
    opacity: 0.34,
    color: "#001CA8",
  },
  subject_avoid_boxes: [],
  confidence: 0.8,
  reasoning_tr: "Varsayılan dengeli editoryal serbest yerleşim.",
};

function hexToRgba(hex: string, alpha: number): string {
  const clean = (hex || "").replace("#", "").trim();
  if (clean.length !== 6) {
    return `rgba(7, 20, 48, ${alpha})`;
  }
  const r = Number.parseInt(clean.slice(0, 2), 16);
  const g = Number.parseInt(clean.slice(2, 4), 16);
  const b = Number.parseInt(clean.slice(4, 6), 16);
  if (Number.isNaN(r) || Number.isNaN(g) || Number.isNaN(b)) {
    return `rgba(7, 20, 48, ${alpha})`;
  }
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

function isLightHexColor(hex: string): boolean {
  const clean = (hex || "").replace("#", "").trim();
  if (clean.length !== 6) return true;
  const r = Number.parseInt(clean.slice(0, 2), 16);
  const g = Number.parseInt(clean.slice(2, 4), 16);
  const b = Number.parseInt(clean.slice(4, 6), 16);
  if (Number.isNaN(r) || Number.isNaN(g) || Number.isNaN(b)) return true;
  const luma = 0.299 * r + 0.587 * g + 0.114 * b;
  return luma >= 150;
}

function clamp(val: number, min: number, max: number): number {
  if (!Number.isFinite(val)) return min;
  return Math.max(min, Math.min(max, val));
}

function formatDisplayUrl(rawUrl: string): string {
  return rawUrl
    .trim()
    .replace(/^https?:\/\//i, "")
    .replace(/^www\./i, "")
    .replace(/\/+$/, "");
}

function buildScrimBackground(
  direction: ScrimDirection,
  color: string,
  opacity: number,
  textBox: FreeLayoutSpec["text_box"],
): string | null {
  const safeOpacity = clamp(opacity, 0, 0.60);
  if (direction === "none" || safeOpacity <= 0.01) {
    return null;
  }
  const strong = hexToRgba(color, safeOpacity);
  const mid = hexToRgba(color, safeOpacity * 0.48);
  const soft = hexToRgba(color, safeOpacity * 0.16);
  const zero = hexToRgba(color, 0);

  const cx = clamp(
    textBox.align === "right"
      ? textBox.x_pct + textBox.width_pct * 0.62
      : textBox.align === "left"
        ? textBox.x_pct + textBox.width_pct * 0.38
        : textBox.x_pct + textBox.width_pct * 0.5,
    14,
    86,
  );
  const cy = clamp(textBox.y_pct + 13, 14, 66);
  const rx = clamp(textBox.width_pct * 0.78, 38, 68);

  if (direction === "top") {
    return `linear-gradient(180deg, ${strong} 0%, ${mid} 26%, ${soft} 46%, ${zero} 62%)`;
  }
  if (direction === "bottom") {
    return `radial-gradient(ellipse ${rx}% 34% at ${cx}% ${cy}%, ${strong} 0%, ${mid} 52%, ${zero} 100%)`;
  }
  if (direction === "left") {
    return `linear-gradient(90deg, ${strong} 0%, ${mid} 34%, ${soft} 56%, ${zero} 72%)`;
  }
  if (direction === "right") {
    return `linear-gradient(270deg, ${strong} 0%, ${mid} 34%, ${soft} 56%, ${zero} 72%)`;
  }
  return `radial-gradient(ellipse ${rx}% 34% at ${cx}% ${cy}%, ${strong} 0%, ${mid} 54%, ${zero} 100%)`;
}

function getHeadlineFontSize(len: number, widthPct: number): number {
  const isWide = widthPct >= 54;
  if (len <= 18) return isWide ? 78 : 70;
  if (len <= 30) return isWide ? 72 : 64;
  if (len <= 44) return isWide ? 64 : 58;
  return 56;
}

function getHeadlineLineHeight(fontSize: number, isEditorial: boolean): number {
  if (isEditorial) return 1.12;
  if (fontSize >= 72) return 1.06;
  if (fontSize >= 64) return 1.08;
  return 1.11;
}

function getSubheadlineFontSize(len: number, widthPct: number): number {
  const isWide = widthPct >= 54;
  if (len <= 64) return isWide ? 25 : 23;
  if (len <= 105) return isWide ? 23 : 21;
  return 20;
}

interface HeadlineTiers {
  leadLine: string;
  focusLine: string;
  tailLine: string;
}

function splitHeadlineTiers(text: string): HeadlineTiers {
  const normalized = text.trim();
  if (!normalized) {
    return { leadLine: "", focusLine: "", tailLine: "" };
  }

  // Kullanıcı elle satır kırılımı verdiyse koru
  const explicitLines = normalized
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  if (explicitLines.length >= 3) {
    return {
      leadLine: explicitLines[0],
      focusLine: explicitLines[1],
      tailLine: explicitLines.slice(2).join(" "),
    };
  }
  if (explicitLines.length === 2) {
    return {
      leadLine: explicitLines[0],
      focusLine: explicitLines[1],
      tailLine: "",
    };
  }

  const words = normalized.split(/\s+/).filter(Boolean);
  if (words.length <= 1) {
    return { leadLine: "", focusLine: normalized, tailLine: "" };
  }
  if (words.length === 2) {
    return { leadLine: words[0], focusLine: words[1], tailLine: "" };
  }
  if (words.length === 3) {
    return {
      leadLine: words[0],
      focusLine: words.slice(1).join(" "),
      tailLine: "",
    };
  }
  if (words.length <= 5) {
    return {
      leadLine: words.slice(0, 2).join(" "),
      focusLine: words.slice(2).join(" "),
      tailLine: "",
    };
  }
  // 6+ kelime: 3 ritmik katman (hafif giriş + ana vurgu kancası + kısa kapanış)
  const leadCount = 2;
  const focusEnd = Math.min(words.length - 1, leadCount + 3);
  return {
    leadLine: words.slice(0, leadCount).join(" "),
    focusLine: words.slice(leadCount, focusEnd).join(" "),
    tailLine: words.slice(focusEnd).join(" "),
  };
}

function getTierFlexAlign(
  align: FreeLayoutSpec["text_box"]["align"],
): React.CSSProperties["alignItems"] {
  if (align === "center") return "center";
  if (align === "right") return "flex-end";
  return "flex-start";
}

function renderAccentHeadline(
  text: string,
  leadColor: string,
  accentColor: string,
  options: {
    fontSize: number;
    align: FreeLayoutSpec["text_box"]["align"];
    isEditorial: boolean;
    isPoster: boolean;
    leadFontFamily: string;
    focusFontFamily: string;
    textShadow: string;
  },
): React.ReactNode {
  const { leadLine, focusLine, tailLine } = splitHeadlineTiers(text);
  const {
    fontSize,
    align,
    isEditorial,
    isPoster,
    leadFontFamily,
    focusFontFamily,
    textShadow,
  } = options;

  const leadSize = Math.max(26, Math.round(fontSize * 0.56));
  const focusSize = Math.round(fontSize * 1.04);
  const tailSize = Math.max(30, Math.round(fontSize * 0.72));

  return (
    <div
      style={{
        display: "flex",
        flexDirection: "column",
        alignItems: getTierFlexAlign(align),
        gap: isEditorial ? 4 : 6,
        width: "100%",
      }}
    >
      {leadLine ? (
        <span
          style={{
            display: "block",
            color: leadColor,
            fontFamily: leadFontFamily,
            fontSize: leadSize,
            fontWeight: isEditorial ? 600 : 400,
            lineHeight: 1.16,
            letterSpacing: isEditorial ? "0.01em" : "0.06em",
            textTransform: isEditorial ? "none" : "uppercase",
            opacity: 0.94,
            textShadow,
          }}
        >
          {leadLine}
        </span>
      ) : null}

      {focusLine ? (
        <span
          style={{
            display: "block",
            color: tailLine ? leadColor : accentColor,
            fontFamily: focusFontFamily,
            fontSize: focusSize,
            fontWeight: isPoster || isEditorial ? 700 : 900,
            lineHeight: isEditorial ? 1.08 : 1.01,
            letterSpacing: isPoster ? "0.015em" : "-0.03em",
            textTransform: isEditorial ? "none" : "uppercase",
            textShadow,
          }}
        >
          {focusLine}
        </span>
      ) : null}

      {tailLine ? (
        <span
          style={{
            display: "block",
            color: accentColor,
            fontFamily: focusFontFamily,
            fontSize: tailSize,
            fontWeight: isPoster || isEditorial ? 700 : 800,
            lineHeight: 1.08,
            letterSpacing: isPoster ? "0.015em" : "-0.02em",
            textTransform: isEditorial ? "none" : "uppercase",
            textShadow,
          }}
        >
          {tailLine}
        </span>
      ) : null}
    </div>
  );
}

function renderHighlightedHeadline(
  text: string,
  highlight: Exclude<HeadlineHighlight, "none">,
  options: {
    leadColor: string;
    fontSize: number;
    align: FreeLayoutSpec["text_box"]["align"];
    isEditorial: boolean;
    isPoster: boolean;
    leadFontFamily: string;
    focusFontFamily: string;
    leadShadow: string;
  },
): React.ReactNode {
  const isRed = highlight === "red_strip";
  const backgroundColor = isRed ? "#E30613" : "#FFDE00";
  const color = isRed ? "#FFFFFF" : "#001CA8";
  const { leadLine, focusLine, tailLine } = splitHeadlineTiers(text);
  const {
    leadColor,
    fontSize,
    align,
    isEditorial,
    isPoster,
    leadFontFamily,
    focusFontFamily,
    leadShadow,
  } = options;

  const leadSize = Math.max(26, Math.round(fontSize * 0.56));
  const focusSize = Math.round(fontSize * 1.0);
  const tailSize = Math.max(30, Math.round(fontSize * 0.72));

  return (
    <div
      style={{
        display: "flex",
        flexDirection: "column",
        alignItems: getTierFlexAlign(align),
        gap: 10,
        width: "100%",
      }}
    >
      {leadLine ? (
        <span
          style={{
            display: "block",
            color: leadColor,
            fontFamily: leadFontFamily,
            fontSize: leadSize,
            fontWeight: isEditorial ? 600 : 400,
            lineHeight: 1.15,
            letterSpacing: isEditorial ? "0.01em" : "0.06em",
            textTransform: isEditorial ? "none" : "uppercase",
            opacity: 0.96,
            textShadow: leadShadow,
          }}
        >
          {leadLine}
        </span>
      ) : null}

      {focusLine ? (
        <span
          style={{
            display: "inline-block",
            backgroundColor,
            color,
            fontFamily: focusFontFamily,
            fontSize: focusSize,
            fontWeight: isPoster || isEditorial ? 700 : 900,
            lineHeight: 1.06,
            letterSpacing: isPoster ? "0.015em" : "-0.025em",
            textTransform: isEditorial ? "none" : "uppercase",
            padding: "8px 22px 10px 22px",
            borderRadius: 4,
            transform: "rotate(-1.2deg)",
            transformOrigin:
              align === "right"
                ? "right center"
                : align === "center"
                  ? "center center"
                  : "left center",
            boxShadow: "0 8px 22px rgba(0, 8, 42, 0.30)",
            maxWidth: "100%",
            boxSizing: "border-box",
          }}
        >
          {focusLine}
        </span>
      ) : null}

      {tailLine ? (
        <span
          style={{
            display: "block",
            color: leadColor,
            fontFamily: focusFontFamily,
            fontSize: tailSize,
            fontWeight: isPoster || isEditorial ? 700 : 800,
            lineHeight: 1.1,
            letterSpacing: isPoster ? "0.01em" : "-0.02em",
            textTransform: isEditorial ? "none" : "uppercase",
            textShadow: leadShadow,
            marginTop: 2,
          }}
        >
          {tailLine}
        </span>
      ) : null}
    </div>
  );
}

const AgencyEditorialAccentBar: React.FC<{
  align: FreeLayoutSpec["text_box"]["align"];
  isDarkText: boolean;
  accentColor: string;
  showPointerArrow: boolean;
}> = ({ align, isDarkText, accentColor, showPointerArrow }) => {
  const strokePrimary = isDarkText ? "#E30613" : accentColor || "#FFDE00";
  const strokeSecondary = isDarkText ? "#001CA8" : "#FFFFFF";
  const justifyContent =
    align === "center"
      ? "center"
      : align === "right"
        ? "flex-end"
        : "flex-start";

  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        justifyContent,
        gap: 10,
        width: "100%",
        marginTop: -2,
        marginBottom: -2,
        pointerEvents: "none",
      }}
    >
      {/* İnce el çizimi stilinde ajans vurgu çizgisi */}
      <svg
        width="88"
        height="14"
        viewBox="0 0 88 14"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
      >
        <path
          d="M2 10.5C22 5.5 54 3.5 85 6.5"
          stroke={strokePrimary}
          strokeWidth="4"
          strokeLinecap="round"
        />
        <path
          d="M12 12.2C32 9.4 58 8.8 76 10.2"
          stroke={strokeSecondary}
          strokeWidth="1.8"
          strokeLinecap="round"
          strokeOpacity="0.72"
        />
      </svg>

      {/* Minimal 4 uçlu parıltı yıldızı */}
      <svg
        width="16"
        height="16"
        viewBox="0 0 16 16"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
      >
        <path
          d="M8 0.8L9.7 6.3L15.2 8L9.7 9.7L8 15.2L6.3 9.7L0.8 8L6.3 6.3L8 0.8Z"
          fill={strokePrimary}
        />
      </svg>

      {/* Başlıktan alt mesaja zarif yön oku */}
      {showPointerArrow ? (
        <svg
          width="24"
          height="18"
          viewBox="0 0 24 18"
          fill="none"
          xmlns="http://www.w3.org/2000/svg"
          style={{
            transform: align === "right" ? "scaleX(-1)" : undefined,
            opacity: 0.9,
          }}
        >
          <path
            d="M3 3C11 3 16 6.5 17.5 14"
            stroke={strokeSecondary}
            strokeWidth="2.2"
            strokeLinecap="round"
          />
          <path
            d="M12.5 11.2L17.8 14.8L21 9.5"
            stroke={strokeSecondary}
            strokeWidth="2.2"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      ) : null}
    </div>
  );
};

const NON_CARD_LIST_SHARED_KEYS = new Set([
  "engine_mode",
  "agency_mode",
  "headline_highlight",
  "footer_style",
  "lock_brand_palette",
  "art_preset",
  "style_reference_ids",
  "use_style_references",
  "base_image_path",
  "background_image",
  "background_asset_path",
  "background_tone",
  "overlay_defaults",
  "shared_headline",
  "shared_subtext",
  "shared_badge",
  "campaign_detail",
  "creative_brief",
  "art_direction_tr",
  "art_direction_en",
  "intro_media_paths",
]);

function parseListItems(raw: unknown): string[] {
  if (Array.isArray(raw)) {
    return raw
      .map((item) => String(item ?? "").trim())
      .filter(Boolean);
  }
  if (typeof raw === "string") {
    const trimmed = raw.trim();
    if (!trimmed) return [];
    if (trimmed.startsWith("[") && trimmed.endsWith("]")) {
      try {
        const parsed = JSON.parse(trimmed);
        if (Array.isArray(parsed)) {
          return parsed.map((item) => String(item ?? "").trim()).filter(Boolean);
        }
      } catch {
        // Satır bazlı ayrıştırmaya düş
      }
    }
    return trimmed
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean);
  }
  return [];
}

function extractStructuredCardRows(
  sharedParams: Record<string, unknown> | undefined,
): string[] {
  if (!sharedParams) return [];
  const preferredKeys = [
    "bullet_list",
    "rows",
    "items",
    "list_items",
    "program_items",
    "schedule_rows",
  ];
  for (const key of preferredKeys) {
    const items = parseListItems(sharedParams[key]);
    if (items.length > 0) {
      return items.slice(0, 6);
    }
  }
  for (const [key, val] of Object.entries(sharedParams)) {
    if (NON_CARD_LIST_SHARED_KEYS.has(key)) continue;
    if (Array.isArray(val) || (typeof val === "string" && val.includes("\n"))) {
      const items = parseListItems(val);
      if (items.length > 0) {
        return items.slice(0, 6);
      }
    }
  }
  return [];
}

export const AgencyPosterPost: React.FC<ConceptRenderProps> = ({
  shared_params,
  text_fields,
  brand_props,
  background_image,
  layout_overrides,
}) => {
  const overrides = layout_overrides ?? null;

  // Mod çözümü: override > shared_params > varsayılan (vision_layout)
  const engineMode = resolveEngineMode(overrides, shared_params);
  const isStructuredCard = engineMode === "structured_card";
  const agencyMode: AgencyMode =
    engineMode === "ai_full_art" ? "ai_full_art" : "vision_layout";
  const headlineHighlight = resolveHeadlineHighlight(overrides, shared_params);
  const structuredCardRows = isStructuredCard
    ? extractStructuredCardRows(shared_params)
    : [];

  // Alt imza stili: override > shared_params > YENİ VARSAYILAN (centered_emblem)
  const rawFooterStyle =
    overrides?.footerStyle ||
    getStringParam(shared_params, "footer_style", "centered_emblem");
  const footerStyle: FooterStyle =
    rawFooterStyle === "solid_bar" ||
    rawFooterStyle === "floating_pill" ||
    rawFooterStyle === "minimal_transparent"
      ? rawFooterStyle
      : "centered_emblem";

  // Serbest yerleşim (FreeLayoutSpec)
  const rawFreeLayout = overrides?.freeLayout;
  const freeLayout: FreeLayoutSpec = {
    text_box: {
      x_pct: clamp(
        Number(rawFreeLayout?.text_box?.x_pct ?? DEFAULT_FREE_LAYOUT.text_box.x_pct),
        6,
        60,
      ),
      y_pct: clamp(
        Number(rawFreeLayout?.text_box?.y_pct ?? DEFAULT_FREE_LAYOUT.text_box.y_pct),
        6,
        62,
      ),
      width_pct: clamp(
        Number(
          rawFreeLayout?.text_box?.width_pct ??
            (isStructuredCard ? 86 : DEFAULT_FREE_LAYOUT.text_box.width_pct),
        ),
        24,
        88,
      ),
      align:
        rawFreeLayout?.text_box?.align === "center" ||
        rawFreeLayout?.text_box?.align === "right"
          ? rawFreeLayout.text_box.align
          : "left",
    },
    palette: {
      text_color:
        rawFreeLayout?.palette?.text_color || DEFAULT_FREE_LAYOUT.palette.text_color,
      accent_color:
        rawFreeLayout?.palette?.accent_color || DEFAULT_FREE_LAYOUT.palette.accent_color,
      badge_bg:
        rawFreeLayout?.palette?.badge_bg || DEFAULT_FREE_LAYOUT.palette.badge_bg,
      badge_text:
        rawFreeLayout?.palette?.badge_text || DEFAULT_FREE_LAYOUT.palette.badge_text,
      footer_tone:
        rawFreeLayout?.palette?.footer_tone === "dark" ? "dark" : "light",
    },
    scrim: {
      direction:
        rawFreeLayout?.scrim?.direction === "top" ||
        rawFreeLayout?.scrim?.direction === "bottom" ||
        rawFreeLayout?.scrim?.direction === "left" ||
        rawFreeLayout?.scrim?.direction === "right" ||
        rawFreeLayout?.scrim?.direction === "radial" ||
        rawFreeLayout?.scrim?.direction === "none"
          ? rawFreeLayout.scrim.direction
          : DEFAULT_FREE_LAYOUT.scrim.direction,
      opacity: clamp(
        Number(rawFreeLayout?.scrim?.opacity ?? DEFAULT_FREE_LAYOUT.scrim.opacity),
        0,
        0.65,
      ),
      color: rawFreeLayout?.scrim?.color || DEFAULT_FREE_LAYOUT.scrim.color,
    },
    subject_avoid_boxes: rawFreeLayout?.subject_avoid_boxes ?? [],
    confidence: rawFreeLayout?.confidence,
    reasoning_tr: rawFreeLayout?.reasoning_tr,
  };

  // Logo kontrast tonu (BranchLogoLockup: "light" = koyu zeminde beyaz yazı, "dark" = açık zeminde koyu lacivert yazı)
  const sharedBgTone = getStringParam(shared_params, "background_tone").trim().toLowerCase();
  const fallbackFooterTone: "light" | "dark" =
    rawFreeLayout?.palette?.footer_tone === "dark" ||
    rawFreeLayout?.palette?.footer_tone === "light"
      ? rawFreeLayout.palette.footer_tone
      : sharedBgTone === "light" || sharedBgTone === "yellow"
        ? "dark"
        : freeLayout.palette.footer_tone;
  const effectiveFooterTone: "light" | "dark" =
    overrides?.logoTone === "light" || overrides?.logoTone === "dark"
      ? overrides.logoTone
      : fallbackFooterTone;
  const isLightLogoText = effectiveFooterTone === "light";

  // Görsel kaynağı
  const rawBgPath =
    (typeof background_image === "string" && background_image.trim()
      ? background_image.trim()
      : "") ||
    getStringParam(shared_params, "base_image_path") ||
    getStringParam(shared_params, "background_image") ||
    getStringParam(shared_params, "background_asset_path");
  const baseImageSrc = useResolvedAssetSrc(rawBgPath || undefined);
  const cropStyle = computePhotoCropStyle(overrides);
  const isRendering = getRemotionEnvironment().isRendering;

  useEffect(() => {
    if (isRendering && !isStructuredCard && !baseImageSrc) {
      cancelRender(
        new Error(
          `AgencyPosterPost: Arka plan/afiş görseli eksik (mod: ${agencyMode}). ` +
            "Düz lacivert ekranla sessiz render engellendi.",
        ),
      );
    }
  }, [isRendering, isStructuredCard, baseImageSrc, agencyMode]);

  // Tipografi
  const fontPreset = resolveFontPreset(overrides);
  const baseFont = resolveFontFamily(brand_props.font_family);
  const headlineFontFamily =
    fontPreset === "poster"
      ? OSWALD_FONT_STACK
      : fontPreset === "editorial"
        ? CAVEAT_FONT_STACK
        : baseFont;
  const subheadlineFontFamily =
    fontPreset === "editorial" ? LOCAL_FONT_STACK : baseFont;

  const headline = (
    (text_fields?.headline || "").trim() ||
    getStringParam(shared_params, "shared_headline").trim()
  ).slice(0, 80);
  const subheadline = (
    (text_fields?.subheadline || "").trim() ||
    getStringParam(shared_params, "shared_subtext").trim()
  ).slice(0, 140);
  const badgeText = (
    (text_fields?.badge_text || "").trim() ||
    getStringParam(shared_params, "shared_badge").trim()
  ).slice(0, 36);

  const showTextOverlay =
    agencyMode === "vision_layout" && overrides?.showTextOverlay !== false;
  const showContactStrip = overrides?.showContactStrip !== false;

  // İletişim bilgileri: sağ altta temiz küçük tipografiyle telefon · web · ilçe
  const phone = (brand_props.phone_primary || brand_props.phone || "").trim();
  const webUrl = formatDisplayUrl(brand_props.application_url || "");
  const districtClean = (brand_props.district || "").trim();
  const cityClean = (brand_props.city || "").trim();
  const locationLabel =
    phone || webUrl
      ? districtClean || cityClean
      : [districtClean, cityClean].filter(Boolean).join(" · ");
  const signatureMetaItems = [phone, webUrl, locationLabel].filter(Boolean);

  // Scrim (yalnızca Mod A)
  const scrimBackground =
    agencyMode === "vision_layout"
      ? buildScrimBackground(
          freeLayout.scrim.direction,
          freeLayout.scrim.color,
          freeLayout.scrim.opacity,
          freeLayout.text_box,
        )
      : null;

  const textBoxAlignItems: React.CSSProperties["alignItems"] =
    freeLayout.text_box.align === "center"
      ? "center"
      : freeLayout.text_box.align === "right"
        ? "flex-end"
        : "flex-start";

  const clampedWidthPct = clamp(
    freeLayout.text_box.width_pct,
    24,
    Math.max(24, 94 - freeLayout.text_box.x_pct),
  );

  const headlineFontSize = getHeadlineFontSize(headline.length, clampedWidthPct);
  const baseHeadlineLineHeight = getHeadlineLineHeight(
    headlineFontSize,
    fontPreset === "editorial",
  );
  const headlineLineHeight =
    headlineHighlight === "none"
      ? baseHeadlineLineHeight
      : Math.max(baseHeadlineLineHeight, 1.38);

  // Alt %14 ince ajans imza alanı = 189px (1350 * 0.14)
  const footerBandHeight = 189;
  const contactPrimaryColor = isLightLogoText
    ? "rgba(255, 255, 255, 0.96)"
    : "rgba(0, 28, 168, 0.96)";
  const contactMutedColor = isLightLogoText
    ? "rgba(255, 255, 255, 0.80)"
    : "rgba(0, 28, 168, 0.78)";
  const separatorDotColor = isLightLogoText
    ? "rgba(255, 255, 255, 0.48)"
    : "rgba(0, 28, 168, 0.42)";
  const isDarkTextColor = !isLightHexColor(freeLayout.palette.text_color);

  const renderCenteredContactBadge = () => {
    if (!showContactStrip || signatureMetaItems.length === 0) return null;
    const compactText = signatureMetaItems.slice(0, 2).join("  ·  ");
    return (
      <div
        style={{
          marginTop: 4,
          display: "inline-flex",
          alignItems: "center",
          justifyContent: "center",
          padding: "3px 12px",
          borderRadius: 999,
          backgroundColor: isLightLogoText
            ? "rgba(0, 11, 79, 0.56)"
            : "rgba(255, 255, 255, 0.86)",
          border: isLightLogoText
            ? "1px solid rgba(255, 255, 255, 0.22)"
            : "1px solid rgba(0, 28, 168, 0.18)",
          color: isLightLogoText ? "#FFFFFF" : "#001CA8",
          fontFamily: LOCAL_FONT_STACK,
          fontSize: 12.5,
          fontWeight: 700,
          letterSpacing: "0.02em",
          lineHeight: 1.25,
          maxWidth: 460,
          whiteSpace: "nowrap",
          overflow: "hidden",
          textOverflow: "ellipsis",
        }}
      >
        {compactText}
      </div>
    );
  };

  const renderContactSignature = () => {
    if (!showContactStrip || signatureMetaItems.length === 0) return null;
    return (
      <div
        style={{
          display: "flex",
          flexWrap: "wrap",
          alignItems: "center",
          justifyContent: "flex-end",
          columnGap: 9,
          rowGap: 3,
          maxWidth: 450,
          textAlign: "right",
        }}
      >
        {signatureMetaItems.map((item, idx) => {
          const isPhoneItem = idx === 0 && Boolean(phone);
          return (
            <React.Fragment key={`${item}-${idx}`}>
              {idx > 0 ? (
                <span
                  style={{
                    color: separatorDotColor,
                    fontSize: 15,
                    fontWeight: 700,
                    lineHeight: 1,
                    userSelect: "none",
                  }}
                >
                  ·
                </span>
              ) : null}
              <span
                style={{
                  color: isPhoneItem ? contactPrimaryColor : contactMutedColor,
                  fontFamily: LOCAL_FONT_STACK,
                  fontSize: isPhoneItem ? 17.5 : 15.5,
                  fontWeight: isPhoneItem ? 700 : 600,
                  lineHeight: 1.3,
                  letterSpacing: "0.015em",
                  textShadow: isLightLogoText
                    ? "0 1px 8px rgba(0, 0, 0, 0.5)"
                    : "none",
                }}
              >
                {item}
              </span>
            </React.Fragment>
          );
        })}
      </div>
    );
  };

  return (
    <AbsoluteFill
      style={{
        width: 1080,
        height: 1350,
        backgroundColor: "#071430",
        fontFamily: baseFont,
        overflow: "hidden",
      }}
    >
      {/* Tam ekran arka plan / tam sanat afiş görseli */}
      <div
        data-editor-block="media_block"
        style={{
          position: "absolute",
          inset: 0,
          width: "100%",
          height: "100%",
          overflow: "hidden",
          zIndex: 0,
          ...computeBlockStyle(overrides, "media_block"),
        }}
      >
        {baseImageSrc ? (
          <Img
            src={baseImageSrc}
            onError={() => {
              if (isRendering && !isStructuredCard) {
                cancelRender(
                  new Error(
                    `AgencyPosterPost: Arka plan/afiş görseli yüklenemedi (${rawBgPath}).`,
                  ),
                );
              }
            }}
            style={{
              width: "100%",
              height: "100%",
              objectFit: "cover",
              display: "block",
              ...cropStyle,
            }}
          />
        ) : (
          <div
            style={{
              width: "100%",
              height: "100%",
              background: isStructuredCard
                ? "linear-gradient(155deg, #001CA8 0%, #0B2A8E 52%, #071430 100%)"
                : "linear-gradient(155deg, #071A52 0%, #163A8A 52%, #0B1942 100%)",
            }}
          />
        )}
      </div>

      {/* Mod A: Görseli öldürmeyen yumuşak yerel okunurluk perdesi */}
      {scrimBackground ? (
        <div
          style={{
            position: "absolute",
            inset: 0,
            zIndex: 2,
            background: scrimBackground,
            pointerEvents: "none",
          }}
        />
      ) : null}

      {/* Mod A: Editoryal dinamik tipografi bloğu (Mod B'de HİÇBİR metin kutusu basılmaz) */}
      {showTextOverlay ? (
        <div
          style={{
            position: "absolute",
            left: `${freeLayout.text_box.x_pct}%`,
            top: `${freeLayout.text_box.y_pct}%`,
            width: `${clampedWidthPct}%`,
            maxHeight: `calc(83% - ${freeLayout.text_box.y_pct}%)`,
            zIndex: 10,
            display: "flex",
            flexDirection: "column",
            alignItems: textBoxAlignItems,
            gap: 18,
            boxSizing: "border-box",
          }}
        >
          {badgeText ? (
            <div
              data-editor-block="badge_text"
              style={{
                ...computeBlockStyle(overrides, "badge_text"),
                display: "inline-flex",
                alignItems: "center",
                gap: 8,
                padding: "7px 18px",
                borderRadius: 4,
                backgroundColor:
                  freeLayout.palette.badge_bg ||
                  (isDarkTextColor ? "#001CA8" : "#E30613"),
                color: freeLayout.palette.badge_text || "#FFFFFF",
                boxShadow: isDarkTextColor
                  ? "0 4px 14px rgba(0, 28, 168, 0.22)"
                  : "0 4px 16px rgba(0, 0, 0, 0.28)",
                fontFamily: LOCAL_FONT_STACK,
                fontSize: 16,
                fontWeight: 800,
                letterSpacing: "0.08em",
                textTransform: "uppercase",
                lineHeight: 1.2,
                maxWidth: "100%",
                boxSizing: "border-box",
              }}
            >
              <span>{badgeText}</span>
            </div>
          ) : null}

          {headline ? (
            <div
              data-editor-block="headline"
              style={{
                ...computeBlockStyle(overrides, "headline"),
                width: "100%",
                textAlign: freeLayout.text_box.align,
                fontFamily: headlineFontFamily,
                fontSize: headlineFontSize,
                fontWeight: fontPreset === "editorial" ? 700 : 900,
                lineHeight: headlineLineHeight,
                letterSpacing: fontPreset === "poster" ? "0.015em" : "-0.025em",
                textTransform: fontPreset === "editorial" ? "none" : "uppercase",
                overflowWrap: "break-word",
                wordBreak: "normal",
                boxSizing: "border-box",
              }}
            >
              {headlineHighlight !== "none"
                ? renderHighlightedHeadline(headline, headlineHighlight, {
                    leadColor: freeLayout.palette.text_color,
                    fontSize: headlineFontSize,
                    align: freeLayout.text_box.align,
                    isEditorial: fontPreset === "editorial",
                    isPoster: fontPreset === "poster",
                    leadFontFamily:
                      fontPreset === "editorial" ? CAVEAT_FONT_STACK : LOCAL_FONT_STACK,
                    focusFontFamily: headlineFontFamily,
                    leadShadow: isDarkTextColor
                      ? "0 1px 10px rgba(255, 255, 255, 0.35)"
                      : "0 3px 16px rgba(0, 4, 24, 0.45)",
                  })
                : renderAccentHeadline(
                    headline,
                    freeLayout.palette.text_color,
                    freeLayout.palette.accent_color,
                    {
                      fontSize: headlineFontSize,
                      align: freeLayout.text_box.align,
                      isEditorial: fontPreset === "editorial",
                      isPoster: fontPreset === "poster",
                      leadFontFamily:
                        fontPreset === "editorial" ? CAVEAT_FONT_STACK : LOCAL_FONT_STACK,
                      focusFontFamily: headlineFontFamily,
                      textShadow: isDarkTextColor
                        ? "0 1px 12px rgba(255, 255, 255, 0.35)"
                        : "0 4px 22px rgba(0, 4, 24, 0.46)",
                    },
                  )}
            </div>
          ) : null}

          {/* Minimal Ajans Grafik Aksanı — Yalnızca Mod A (vision_layout), ai_full_art & structured_card'a sızmaz */}
          {!isStructuredCard && agencyMode === "vision_layout" && headline ? (
            <AgencyEditorialAccentBar
              align={freeLayout.text_box.align}
              isDarkText={isDarkTextColor}
              accentColor={freeLayout.palette.accent_color}
              showPointerArrow={Boolean(subheadline)}
            />
          ) : null}

          {subheadline ? (
            <div
              data-editor-block="subheadline"
              style={{
                ...computeBlockStyle(overrides, "subheadline"),
                width: "100%",
                maxWidth: freeLayout.text_box.align === "center" ? "88%" : "94%",
                textAlign: freeLayout.text_box.align,
                fontFamily: subheadlineFontFamily,
                fontSize: getSubheadlineFontSize(subheadline.length, clampedWidthPct),
                fontWeight: 500,
                lineHeight: 1.44,
                letterSpacing: "-0.005em",
                color: isDarkTextColor
                  ? hexToRgba(freeLayout.palette.text_color, 0.88)
                  : "rgba(255, 255, 255, 0.91)",
                textShadow: isDarkTextColor
                  ? "0 1px 8px rgba(255, 255, 255, 0.35)"
                  : "0 2px 14px rgba(0, 4, 24, 0.48)",
                display: "-webkit-box",
                WebkitLineClamp: isStructuredCard ? 2 : 3,
                WebkitBoxOrient: "vertical",
                overflow: "hidden",
                overflowWrap: "break-word",
                boxSizing: "border-box",
              }}
            >
              {subheadline}
            </div>
          ) : null}

          {isStructuredCard && structuredCardRows.length > 0 ? (
            <div
              data-editor-block="structured_card_list"
              style={{
                width: "100%",
                marginTop: 6,
                display: "flex",
                flexDirection: "column",
                gap: structuredCardRows.length >= 5 ? 10 : 14,
                overflow: "hidden",
                boxSizing: "border-box",
              }}
            >
              {structuredCardRows.map((itemText, idx) => {
                const isCompact = structuredCardRows.length >= 5;
                const rowBg = isDarkTextColor
                  ? "rgba(7, 26, 82, 0.92)"
                  : "rgba(255, 255, 255, 0.95)";
                const rowFg = isDarkTextColor ? "#FFFFFF" : "#071A52";
                const indexBg = isDarkTextColor ? "#FFDE00" : "#E30613";
                const indexFg = isDarkTextColor ? "#001CA8" : "#FFFFFF";
                return (
                  <div
                    key={`${idx}-${itemText.slice(0, 24)}`}
                    style={{
                      display: "flex",
                      alignItems: "center",
                      gap: 16,
                      width: "100%",
                      padding: isCompact ? "11px 18px" : "14px 20px",
                      borderRadius: 12,
                      backgroundColor: rowBg,
                      borderLeft: "6px solid #E30613",
                      borderTop: "1px solid rgba(255, 222, 0, 0.45)",
                      borderRight: "1px solid rgba(255, 222, 0, 0.25)",
                      borderBottom: "1px solid rgba(255, 222, 0, 0.25)",
                      boxShadow: "0 8px 20px rgba(0, 8, 42, 0.22)",
                      boxSizing: "border-box",
                    }}
                  >
                    <span
                      style={{
                        display: "inline-flex",
                        alignItems: "center",
                        justifyContent: "center",
                        width: isCompact ? 30 : 34,
                        height: isCompact ? 30 : 34,
                        borderRadius: 999,
                        backgroundColor: indexBg,
                        color: indexFg,
                        fontFamily: LOCAL_FONT_STACK,
                        fontSize: isCompact ? 15 : 17,
                        fontWeight: 800,
                        flexShrink: 0,
                      }}
                    >
                      {idx + 1}
                    </span>
                    <span
                      style={{
                        color: rowFg,
                        fontFamily: LOCAL_FONT_STACK,
                        fontSize: isCompact ? 21 : 24,
                        fontWeight: 700,
                        lineHeight: 1.28,
                        letterSpacing: "-0.01em",
                        overflow: "hidden",
                        display: "-webkit-box",
                        WebkitLineClamp: 2,
                        WebkitBoxOrient: "vertical",
                        overflowWrap: "break-word",
                      }}
                    >
                      {itemText}
                    </span>
                  </div>
                );
              })}
            </div>
          ) : null}
        </div>
      ) : null}

      {/* Alt %14 İnce Ajans Kurumsal İmzası (Kutulu kaba çerçeve ve kalın sarı çizgi YOK) */}
      <div
        data-editor-block="footer_logo"
        style={{
          ...computeBlockStyle(overrides, "footer_logo"),
          position: "absolute",
          left: 0,
          right: 0,
          bottom: 0,
          height: footerBandHeight,
          zIndex: 12,
          display: "flex",
          flexDirection: "column",
          justifyContent: "flex-end",
          alignItems: "center",
          boxSizing: "border-box",
          pointerEvents: "auto",
        }}
      >
        {footerStyle === "centered_emblem" ? (
          <div
            style={{
              width: "100%",
              height: "100%",
              display: "flex",
              flexDirection: "column",
              justifyContent: "flex-end",
              alignItems: "center",
              padding: "12px 48px 26px 48px",
              boxSizing: "border-box",
              background: isLightLogoText
                ? "radial-gradient(ellipse 46% 85% at 50% 92%, rgba(0, 8, 56, 0.56) 0%, rgba(0, 8, 56, 0.20) 56%, rgba(0, 8, 56, 0) 100%)"
                : "radial-gradient(ellipse 46% 85% at 50% 92%, rgba(255, 255, 255, 0.72) 0%, rgba(255, 255, 255, 0.24) 56%, rgba(255, 255, 255, 0) 100%)",
            }}
          >
            <div
              style={{
                display: "flex",
                flexDirection: "column",
                alignItems: "center",
                justifyContent: "center",
                maxWidth: 540,
                filter: isLightLogoText
                  ? "drop-shadow(0 4px 16px rgba(0, 4, 32, 0.55))"
                  : "drop-shadow(0 2px 10px rgba(255, 255, 255, 0.75))",
              }}
            >
              <BranchLogoLockup
                branch={{ ...brand_props, name: brand_props.display_name }}
                tone={effectiveFooterTone}
                logoMaxHeight={66}
                compact
                direction="column"
              />
              {phone || webUrl ? renderCenteredContactBadge() : null}
            </div>
          </div>
        ) : null}

        {footerStyle === "minimal_transparent" ? (
          <div
            style={{
              width: "100%",
              height: "100%",
              display: "flex",
              flexDirection: "column",
              justifyContent: "flex-end",
              padding: "20px 64px 30px 64px",
              boxSizing: "border-box",
              background: isLightLogoText
                ? "linear-gradient(180deg, rgba(0, 0, 0, 0) 0%, rgba(0, 0, 0, 0.32) 48%, rgba(0, 0, 0, 0.72) 100%)"
                : "linear-gradient(180deg, rgba(255, 255, 255, 0) 0%, rgba(255, 255, 255, 0.46) 48%, rgba(255, 255, 255, 0.88) 100%)",
            }}
          >
            <div
              style={{
                width: "100%",
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                gap: 24,
              }}
            >
              <div style={{ flex: "0 1 auto", maxWidth: 500 }}>
                <BranchLogoLockup
                  branch={{ ...brand_props, name: brand_props.display_name }}
                  tone={effectiveFooterTone}
                  logoMaxHeight={62}
                  compact
                  direction="row"
                />
              </div>
              {renderContactSignature()}
            </div>
          </div>
        ) : null}

        {footerStyle === "floating_pill" ? (
          <div
            style={{
              width: "100%",
              padding: "0 56px 26px 56px",
              boxSizing: "border-box",
              display: "flex",
              justifyContent: "center",
            }}
          >
            <div
              style={{
                width: "100%",
                maxHeight: 106,
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                gap: 20,
                padding: "14px 28px",
                borderRadius: 18,
                backgroundColor: isLightLogoText
                  ? "rgba(8, 16, 40, 0.55)"
                  : "rgba(255, 255, 255, 0.55)",
                border: isLightLogoText
                  ? "1px solid rgba(255, 255, 255, 0.16)"
                  : "1px solid rgba(7, 26, 82, 0.16)",
                boxShadow: "0 10px 28px rgba(0, 0, 0, 0.18)",
                backdropFilter: "blur(12px)",
                WebkitBackdropFilter: "blur(12px)",
                boxSizing: "border-box",
              }}
            >
              <div style={{ flex: "0 1 auto", maxWidth: 480 }}>
                <BranchLogoLockup
                  branch={{ ...brand_props, name: brand_props.display_name }}
                  tone={effectiveFooterTone}
                  logoMaxHeight={52}
                  compact
                  direction="row"
                />
              </div>
              {renderContactSignature()}
            </div>
          </div>
        ) : null}

        {footerStyle === "solid_bar" ? (
          <div
            style={{
              width: "100%",
              height: 115,
              minHeight: 115,
              backgroundColor: isLightLogoText ? "#071433" : "#F8FAFC",
              borderTop: isLightLogoText
                ? "1px solid rgba(255, 255, 255, 0.14)"
                : "1px solid rgba(7, 26, 82, 0.12)",
              padding: "16px 64px 20px 64px",
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: 24,
              boxSizing: "border-box",
            }}
          >
            <div style={{ flex: "0 1 auto", maxWidth: 490 }}>
              <BranchLogoLockup
                branch={{ ...brand_props, name: brand_props.display_name }}
                tone={effectiveFooterTone}
                logoMaxHeight={54}
                compact
                direction="row"
              />
            </div>
            {renderContactSignature()}
          </div>
        ) : null}
      </div>
    </AbsoluteFill>
  );
};
