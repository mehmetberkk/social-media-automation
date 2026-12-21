import React from "react";
import { AbsoluteFill, Img } from "remotion";
import { BranchLogoLockup } from "../shared/BranchLogoLockup";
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
  resolveFontPreset,
  resolveThemeVariant,
} from "../shared/layoutOverrides";
import { useResolvedAssetSrc } from "../shared/resolveAssetSrc";
import { getThemePalette } from "../shared/themePalette";
import { ConceptRenderProps, getStringParam } from "../types";

const NAVY = "#071A52";
const YELLOW = "#FFD400";
const RED = "#D91E2A";

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value && typeof value === "object" && !Array.isArray(value));
}

function hexToRgba(hex: string, alpha: number): string {
  const clean = hex.replace("#", "");
  if (clean.length !== 6) return `rgba(7, 26, 82, ${alpha})`;
  const r = parseInt(clean.slice(0, 2), 16);
  const g = parseInt(clean.slice(2, 4), 16);
  const b = parseInt(clean.slice(4, 6), 16);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

function parsePillTags(raw: string): string[] {
  const trimmed = raw.trim();
  if (!trimmed) {
    return [];
  }
  const hasExplicitSeparator = /[•,|·;\n]/.test(trimmed);
  const parts = hasExplicitSeparator
    ? trimmed.split(/[•,|·;\n]+/)
    : trimmed.split(/\s+(?=#)|\s{2,}/);

  return parts
    .map((item) => item.replace(/^#+/, "").trim().toLocaleUpperCase("tr-TR"))
    .filter(Boolean)
    .slice(0, 4);
}

function splitHeadlineTwoTone(headline: string): { lead: string; accent: string } {
  const words = headline.trim().split(/\s+/).filter(Boolean);
  if (words.length <= 1) {
    return { lead: headline.trim(), accent: "" };
  }
  const splitIdx = Math.max(1, words.length - 1);
  return {
    lead: words.slice(0, splitIdx).join(" "),
    accent: words.slice(splitIdx).join(" "),
  };
}

function getHeadlineFontSize(len: number, compact = false): number {
  if (compact) {
    if (len <= 24) return 54;
    if (len <= 38) return 44;
    return 38;
  }
  if (len <= 20) return 68;
  if (len <= 34) return 56;
  if (len <= 48) return 46;
  return 40;
}

function getFallbackGradient(theme: "navy" | "yellow" | "light"): string {
  if (theme === "yellow") {
    return "linear-gradient(155deg, #FFD400 0%, #FFE66D 56%, #F2C200 100%)";
  }
  if (theme === "light") {
    return "linear-gradient(155deg, #F8FAFC 0%, #EDF2F9 56%, #DCE5F2 100%)";
  }
  return `radial-gradient(ellipse 80% 60% at 80% 18%, rgba(30, 64, 175, 0.45) 0%, rgba(7, 26, 82, 0) 70%), linear-gradient(160deg, #09205F 0%, ${NAVY} 54%, #041033 100%)`;
}

export const EditorialCardPost: React.FC<ConceptRenderProps> = (props) => {
  const shared_params = isRecord(props.shared_params) ? props.shared_params : {};
  const text_fields = isRecord(props.text_fields)
    ? (props.text_fields as Record<string, string>)
    : {};
  const brand_props = isRecord(props.brand_props)
    ? props.brand_props
    : {
        display_name: "",
        primary_color: "#0026A8",
        secondary_color: "#FFDE00",
      };

  const overrides = props.layout_overrides ?? null;
  const designVariant = resolveDesignVariant(overrides);
  const themeVariant = resolveThemeVariant(overrides);
  const palette = getThemePalette(themeVariant);
  const fontPreset = resolveFontPreset(overrides);
  const overlayMode = overrides?.overlayMode ?? "clean";

  const resolvedLogoTone: "light" | "dark" =
    overrides?.logoTone === "light" || overrides?.logoTone === "dark"
      ? overrides.logoTone
      : palette.logoTone;

  const showTextOverlay = overrides?.showTextOverlay !== false;
  const showContactStrip = overrides?.showContactStrip !== false;

  const topLevel = props as unknown as Record<string, unknown>;
  const rawBgPath =
    (typeof topLevel.background_image === "string" && topLevel.background_image.trim()
      ? topLevel.background_image.trim()
      : "") ||
    (typeof topLevel.background_image_path === "string" &&
    topLevel.background_image_path.trim()
      ? topLevel.background_image_path.trim()
      : "") ||
    getStringParam(shared_params, "background_image") ||
    getStringParam(shared_params, "background_asset_path") ||
    getStringParam(shared_params, "base_image_path");

  const bgSrc = useResolvedAssetSrc(rawBgPath || undefined);
  const cropStyle = computePhotoCropStyle(overrides);

  const dateBadge = (
    getStringParam(shared_params, "date_badge").trim() ||
    (text_fields.badge_text || "").trim()
  );
  const headline = (text_fields.headline || "BİLGİYİ KENDİ DİLİNE ÇEVİR.")
    .trim()
    .toLocaleUpperCase("tr-TR");
  const subheadline = (text_fields.subheadline || "").trim();
  const bodyOrQuote = (text_fields.body_or_quote || "").trim();
  const quoteAuthor = (text_fields.quote_author || "").trim();
  const pillTags = parsePillTags(text_fields.pill_tags || "");
  const ctaText = (text_fields.cta_text || "").trim();
  const phoneLine =
    [brand_props.phone_primary, brand_props.phone]
      .map((v) => (v || "").trim())
      .find(Boolean) || "";
  const contactItems = [ctaText, phoneLine].filter(Boolean);

  const corporateTitle =
    getStringParam(shared_params, "corporate_title").trim() ||
    (text_fields.corporate_title || "").trim() ||
    (brand_props.brand_tagline || "").trim() ||
    undefined;

  const baseFont = resolveFontFamily(brand_props.font_family);
  const headlineFont =
    fontPreset === "poster" || fontPreset === "modern"
      ? OSWALD_FONT_STACK
      : baseFont;
  const bodyFont =
    fontPreset === "editorial"
      ? CAVEAT_FONT_STACK
      : LOCAL_FONT_STACK;

  const isNavyTheme = themeVariant === "navy";
  const isYellowTheme = themeVariant === "yellow";

  const headlineLeadColor = isNavyTheme ? "#FFFFFF" : NAVY;
  const headlineAccentColor = isNavyTheme ? YELLOW : RED;
  const accentBarColor = isNavyTheme ? YELLOW : RED;

  const cardBg = isNavyTheme
    ? "rgba(255, 255, 255, 0.08)"
    : isYellowTheme
      ? "rgba(255, 255, 255, 0.80)"
      : "rgba(255, 255, 255, 0.90)";
  const cardBorderSubtle = isNavyTheme
    ? "rgba(255, 255, 255, 0.14)"
    : "rgba(7, 26, 82, 0.10)";
  const quoteTextColor = isNavyTheme ? "rgba(255, 255, 255, 0.94)" : "#0F172A";
  const subheadlineColor = isNavyTheme ? YELLOW : RED;
  const authorColor = isNavyTheme ? "rgba(255, 255, 255, 0.72)" : "#334155";

  const scrimBaseRgb = isNavyTheme
    ? "4, 14, 48"
    : isYellowTheme
      ? "255, 212, 0"
      : "246, 248, 252";

  const { lead: headlineLead, accent: headlineAccent } =
    splitHeadlineTwoTone(headline);

  const renderCategoryLabel = () => {
    if (!dateBadge || !showTextOverlay) return null;
    return (
      <div
        style={{
          display: "inline-flex",
          alignItems: "center",
          gap: 10,
          padding: "7px 18px",
          borderRadius: 999,
          backgroundColor: isNavyTheme
            ? "rgba(255, 255, 255, 0.10)"
            : "rgba(7, 26, 82, 0.08)",
          border: `1px solid ${
            isNavyTheme
              ? "rgba(255, 255, 255, 0.22)"
              : "rgba(7, 26, 82, 0.18)"
          }`,
          color: isNavyTheme ? YELLOW : NAVY,
          fontFamily: LOCAL_FONT_STACK,
          fontSize: 17,
          fontWeight: 700,
          letterSpacing: 1.6,
          textTransform: "uppercase",
          whiteSpace: "nowrap",
          maxWidth: "100%",
        }}
      >
        <span
          style={{
            width: 7,
            height: 7,
            borderRadius: 999,
            backgroundColor: accentBarColor,
            flexShrink: 0,
          }}
        />
        <span>{dateBadge}</span>
      </div>
    );
  };

  const renderHeadline = (
    align: "center" | "left",
    compact = false,
    maxWidth = 900,
  ) => {
    if (!showTextOverlay) return null;
    const fontSize = getHeadlineFontSize(headline.length, compact);
    return (
      <div
        data-editor-block="headline"
        style={{
          ...computeBlockStyle(overrides, "headline"),
          fontFamily: headlineFont,
          fontSize,
          fontWeight: 800,
          lineHeight: 1.12,
          letterSpacing: 0.4,
          textTransform: "uppercase",
          textAlign: align,
          maxWidth,
          overflowWrap: "anywhere",
          wordBreak: "break-word",
          textShadow: isNavyTheme ? "0 4px 18px rgba(0, 0, 0, 0.30)" : "none",
        }}
      >
        <span style={{ color: headlineLeadColor }}>{headlineLead}</span>
        {headlineAccent ? (
          <>
            {" "}
            <span style={{ color: headlineAccentColor }}>{headlineAccent}</span>
          </>
        ) : null}
      </div>
    );
  };

  const renderEditorialBlock = (
    align: "center" | "left",
    compact = false,
    maxWidth = 840,
  ) => {
    if (!showTextOverlay || (!subheadline && !bodyOrQuote && !quoteAuthor)) {
      return null;
    }
    const quoteText = bodyOrQuote || "";
    const isLongQuote = quoteText.length > 110;
    const quoteSize =
      fontPreset === "editorial"
        ? isLongQuote
          ? 30
          : 34
        : isLongQuote
          ? compact
            ? 22
            : 25
          : compact
            ? 25
            : 30;

    return (
      <div
        data-editor-block="subheadline"
        style={{
          ...computeBlockStyle(overrides, "subheadline"),
          display: "flex",
          flexDirection: "column",
          alignItems: "flex-start",
          textAlign: "left",
          gap: compact ? 10 : 14,
          maxWidth,
          width: "100%",
          boxSizing: "border-box",
          backgroundColor: cardBg,
          border: `1px solid ${cardBorderSubtle}`,
          borderLeft: `5px solid ${accentBarColor}`,
          borderRadius: "4px 18px 18px 4px",
          padding: compact ? "22px 26px" : "30px 34px",
          backdropFilter: "blur(8px)",
          boxShadow: isNavyTheme
            ? "0 16px 40px rgba(0, 6, 28, 0.28)"
            : "0 12px 30px rgba(7, 26, 82, 0.08)",
        }}
      >
        {subheadline ? (
          <div
            style={{
              fontFamily: LOCAL_FONT_STACK,
              fontSize: compact ? 19 : 21,
              fontWeight: 700,
              letterSpacing: 0.4,
              lineHeight: 1.3,
              color: subheadlineColor,
              overflowWrap: "anywhere",
              wordBreak: "break-word",
            }}
          >
            {subheadline}
          </div>
        ) : null}

        {quoteText ? (
          <div
            style={{
              fontFamily: bodyFont,
              fontSize: quoteSize,
              fontWeight: fontPreset === "editorial" ? 700 : 500,
              lineHeight: 1.48,
              color: quoteTextColor,
              overflowWrap: "anywhere",
              wordBreak: "break-word",
            }}
          >
            “{quoteText}”
          </div>
        ) : null}

        {quoteAuthor ? (
          <div
            style={{
              fontFamily: LOCAL_FONT_STACK,
              fontSize: compact ? 17 : 18,
              fontWeight: 600,
              letterSpacing: 0.8,
              color: authorColor,
              textTransform: "uppercase",
              marginTop: 4,
              alignSelf: align === "center" ? "flex-end" : "flex-start",
            }}
          >
            — {quoteAuthor}
          </div>
        ) : null}
      </div>
    );
  };

  const renderEditorialTags = (align: "center" | "flex-start" = "center") => {
    if (!showTextOverlay || !showContactStrip || pillTags.length === 0) {
      return null;
    }
    return (
      <div
        data-editor-block="pill_tags"
        style={{
          ...computeBlockStyle(overrides, "pill_tags"),
          display: "flex",
          flexWrap: "wrap",
          alignItems: "center",
          justifyContent: align,
          gap: "8px 14px",
          maxWidth: "100%",
        }}
      >
        {pillTags.map((tag, idx) => (
          <React.Fragment key={`${tag}-${idx}`}>
            {idx > 0 ? (
              <span
                style={{
                  color: accentBarColor,
                  fontSize: 18,
                  fontWeight: 800,
                  lineHeight: 1,
                }}
              >
                ·
              </span>
            ) : null}
            <span
              style={{
                color: isNavyTheme
                  ? "rgba(255, 255, 255, 0.84)"
                  : "rgba(7, 26, 82, 0.82)",
                fontFamily: LOCAL_FONT_STACK,
                fontSize: 17,
                fontWeight: 700,
                letterSpacing: 1.8,
                lineHeight: 1.2,
              }}
            >
              {tag}
            </span>
          </React.Fragment>
        ))}
      </div>
    );
  };

  const renderContactLine = (align: "center" | "flex-start" = "center") => {
    if (!showContactStrip || contactItems.length === 0) return null;
    return (
      <div
        style={{
          display: "flex",
          flexWrap: "wrap",
          alignItems: "center",
          justifyContent: align,
          gap: "6px 14px",
          paddingBottom: 14,
          marginBottom: 4,
          borderBottom: `1px solid ${
            isNavyTheme
              ? "rgba(255, 255, 255, 0.16)"
              : "rgba(7, 26, 82, 0.14)"
          }`,
          maxWidth: "100%",
        }}
      >
        {contactItems.map((item, idx) => (
          <React.Fragment key={`${item}-${idx}`}>
            {idx > 0 ? (
              <span
                style={{
                  color: accentBarColor,
                  fontWeight: 700,
                  fontSize: 18,
                }}
              >
                ·
              </span>
            ) : null}
            <span
              style={{
                fontFamily: LOCAL_FONT_STACK,
                fontSize: 20,
                fontWeight: idx === contactItems.length - 1 && phoneLine ? 700 : 500,
                color: isNavyTheme
                  ? "rgba(255, 255, 255, 0.92)"
                  : NAVY,
                letterSpacing: 0.3,
              }}
            >
              {item}
            </span>
          </React.Fragment>
        ))}
      </div>
    );
  };

  const renderFooterLogo = (
    align: "center" | "flex-start" = "center",
    compact = true,
  ) => (
    <div
      data-editor-block="footer_logo"
      style={{
        ...computeBlockStyle(overrides, "footer_logo"),
        display: "flex",
        flexDirection: "column",
        alignItems: align,
        justifyContent: "center",
        gap: 10,
        width: "100%",
        flexShrink: 0,
      }}
    >
      {renderContactLine(align)}
      <BranchLogoLockup
        branch={{
          ...brand_props,
          name: brand_props.display_name,
          corporate_title: corporateTitle,
        }}
        tone={resolvedLogoTone}
        corporateTitle={corporateTitle}
        compact={compact}
        logoMaxHeight={compact ? 82 : 94}
        style={{ alignItems: align }}
      />
    </div>
  );

  return (
    <AbsoluteFill
      style={{
        width: 1080,
        height: 1350,
        backgroundColor: palette.background,
        overflow: "hidden",
        fontFamily: baseFont,
      }}
    >
      {/* Full-canvas background photo or clean editorial gradient (zIndex: 0) */}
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
        {bgSrc ? (
          <Img
            src={bgSrc}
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
              background: getFallbackGradient(themeVariant),
            }}
          />
        )}
      </div>

      {/* Subtle architectural accent lines when no photo is used */}
      {!bgSrc ? (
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
          <circle
            cx="940"
            cy="190"
            r="260"
            fill="none"
            stroke={
              isNavyTheme
                ? "rgba(255, 255, 255, 0.05)"
                : "rgba(7, 26, 82, 0.06)"
            }
            strokeWidth="1.5"
          />
          <circle
            cx="120"
            cy="1180"
            r="320"
            fill="none"
            stroke={
              isNavyTheme
                ? "rgba(255, 212, 0, 0.06)"
                : "rgba(217, 30, 42, 0.05)"
            }
            strokeWidth="1.5"
          />
          <line
            x1="60"
            y1="60"
            x2="180"
            y2="60"
            stroke={isNavyTheme ? "rgba(255, 212, 0, 0.35)" : "rgba(217, 30, 42, 0.35)"}
            strokeWidth="2"
          />
        </svg>
      ) : null}

      {/* Single balanced readability scrim when a background photo is present */}
      {bgSrc ? (
        <div
          style={{
            position: "absolute",
            inset: 0,
            zIndex: 1,
            pointerEvents: "none",
            background:
              designVariant === "split_left"
                ? `linear-gradient(90deg, rgba(${scrimBaseRgb}, ${overlayMode === "themed" ? 0.90 : 0.78}) 0%, rgba(${scrimBaseRgb}, ${overlayMode === "themed" ? 0.72 : 0.56}) 62%, rgba(${scrimBaseRgb}, 0.14) 100%)`
                : `linear-gradient(180deg, rgba(${scrimBaseRgb}, ${overlayMode === "themed" ? 0.80 : 0.62}) 0%, rgba(${scrimBaseRgb}, ${overlayMode === "themed" ? 0.72 : 0.58}) 52%, rgba(${scrimBaseRgb}, ${overlayMode === "themed" ? 0.92 : 0.82}) 100%)`,
          }}
        />
      ) : null}

      {/* DESIGN VARIANT 1: TOP HERO (default clean balanced editorial poster) */}
      {designVariant === "top_hero" ? (
        <div
          style={{
            position: "absolute",
            inset: 60,
            zIndex: 10,
            display: "flex",
            flexDirection: "column",
            justifyContent: "space-between",
          }}
        >
          <div
            style={{
              flex: 1,
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              justifyContent: "center",
              textAlign: "center",
              gap: 30,
              width: "100%",
              paddingBottom: 24,
            }}
          >
            {renderCategoryLabel()}
            {renderHeadline("center", false, 900)}
            {renderEditorialBlock("center", false, 840)}
            {renderEditorialTags("center")}
          </div>

          {renderFooterLogo("center", true)}
        </div>
      ) : null}

      {/* DESIGN VARIANT 2: SPLIT LEFT */}
      {designVariant === "split_left" ? (
        <div
          style={{
            position: "absolute",
            inset: 60,
            zIndex: 10,
            display: "flex",
            flexDirection: "column",
            justifyContent: "space-between",
          }}
        >
          <div
            style={{
              width: "58%",
              flex: 1,
              display: "flex",
              flexDirection: "column",
              alignItems: "flex-start",
              justifyContent: "space-between",
              gap: 20,
            }}
          >
            <div
              style={{
                display: "flex",
                flexDirection: "column",
                alignItems: "flex-start",
                gap: 20,
                width: "100%",
                paddingTop: 28,
              }}
            >
              {renderCategoryLabel()}
              {renderHeadline("left", true, 540)}
              {renderEditorialBlock("left", true, 540)}
              {renderEditorialTags("flex-start")}
            </div>

            {renderFooterLogo("flex-start", true)}
          </div>
        </div>
      ) : null}

      {/* DESIGN VARIANT 3: CENTER STAGE */}
      {designVariant === "center_stage" ? (
        <div
          style={{
            position: "absolute",
            inset: 60,
            zIndex: 10,
            display: "flex",
            flexDirection: "column",
            justifyContent: "space-between",
            alignItems: "center",
          }}
        >
          <div
            style={{
              flex: 1,
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              justifyContent: "center",
              textAlign: "center",
              gap: 28,
              width: "100%",
              maxWidth: 860,
            }}
          >
            {renderCategoryLabel()}
            {renderHeadline("center", false, 860)}
            {renderEditorialBlock("center", false, 820)}
            {renderEditorialTags("center")}
          </div>

          {renderFooterLogo("center", true)}
        </div>
      ) : null}

      {/* DESIGN VARIANT 4: BOTTOM BAND */}
      {designVariant === "bottom_band" ? (
        <>
          <div
            style={{
              position: "absolute",
              top: 60,
              left: 60,
              right: 60,
              zIndex: 10,
              display: "flex",
              justifyContent: "flex-end",
            }}
          >
            {renderCategoryLabel()}
          </div>

          <div
            style={{
              position: "absolute",
              left: 0,
              right: 0,
              bottom: 0,
              minHeight: "44%",
              maxHeight: "58%",
              zIndex: 10,
              backgroundColor: hexToRgba(palette.background, 0.96),
              borderTop: `3px solid ${accentBarColor}`,
              padding: "32px 60px 60px 60px",
              display: "flex",
              flexDirection: "column",
              justifyContent: "space-between",
              alignItems: "center",
              gap: 16,
              boxSizing: "border-box",
              boxShadow: "0 -12px 32px rgba(0, 0, 0, 0.22)",
            }}
          >
            {renderHeadline("center", true, 900)}
            {renderEditorialBlock("center", true, 860)}
            {renderEditorialTags("center")}
            {renderFooterLogo("center", true)}
          </div>
        </>
      ) : null}
    </AbsoluteFill>
  );
};
