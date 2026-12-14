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
    return 36;
  }
  if (len <= 20) return 66;
  if (len <= 34) return 54;
  if (len <= 48) return 44;
  return 38;
}

function getFallbackGradient(theme: "navy" | "yellow" | "light"): string {
  if (theme === "yellow") {
    return "linear-gradient(155deg, #FFD400 0%, #FFE66D 55%, #F2C200 100%)";
  }
  if (theme === "light") {
    return "linear-gradient(155deg, #F6F8FC 0%, #E7ECF5 55%, #DDE5F2 100%)";
  }
  return `linear-gradient(155deg, ${NAVY} 0%, #13317B 55%, #071A52 100%)`;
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

  const dateBadge = getStringParam(shared_params, "date_badge").trim();
  const headline = (text_fields.headline || "BİLGİYİ KENDİ DİLİNE ÇEVİR.")
    .trim()
    .toLocaleUpperCase("tr-TR");
  const subheadline = (text_fields.subheadline || "").trim();
  const bodyOrQuote = (text_fields.body_or_quote || "").trim();
  const quoteAuthor = (text_fields.quote_author || "").trim();
  const pillTags = parsePillTags(text_fields.pill_tags || "");

  const corporateTitle =
    getStringParam(shared_params, "corporate_title").trim() ||
    (text_fields.corporate_title || "").trim() ||
    (brand_props.brand_tagline || "").trim() ||
    undefined;

  const baseFont = resolveFontFamily(brand_props.font_family);
  const headlineFont =
    fontPreset === "poster" || fontPreset === "modern" ? OSWALD_FONT_STACK : baseFont;
  const bodyFont =
    fontPreset === "editorial"
      ? CAVEAT_FONT_STACK
      : fontPreset === "poster"
        ? OSWALD_FONT_STACK
        : LOCAL_FONT_STACK;

  const isNavyTheme = themeVariant === "navy";
  const isYellowTheme = themeVariant === "yellow";

  const headlineLeadColor = isNavyTheme ? "#FFFFFF" : NAVY;
  const headlineAccentColor = isNavyTheme ? YELLOW : RED;
  const headlineTextShadow = isNavyTheme
    ? "0 6px 20px rgba(0, 0, 0, 0.45)"
    : "none";

  const quoteCardBg = isNavyTheme
    ? "rgba(7, 26, 82, 0.84)"
    : isYellowTheme
      ? "rgba(255, 255, 255, 0.90)"
      : "rgba(255, 255, 255, 0.92)";
  const quoteCardBorder = isNavyTheme
    ? `2px solid ${hexToRgba(YELLOW, 0.55)}`
    : `2px solid ${hexToRgba(NAVY, 0.22)}`;
  const quoteTextColor = isNavyTheme ? "#FFFFFF" : NAVY;
  const subheadlineTextColor = isNavyTheme ? "#E2E8F0" : "#1E293B";
  const authorColor = isNavyTheme ? YELLOW : RED;

  const themedScrimColor = isNavyTheme
    ? "rgba(7, 26, 82, 0.34)"
    : isYellowTheme
      ? "rgba(255, 212, 0, 0.26)"
      : "rgba(246, 248, 252, 0.32)";

  const scrimBaseRgb = isNavyTheme
    ? "4, 14, 48"
    : isYellowTheme
      ? "255, 212, 0"
      : "246, 248, 252";

  const { lead: headlineLead, accent: headlineAccent } =
    splitHeadlineTwoTone(headline);

  const renderDateBadge = (extraStyle?: React.CSSProperties) => {
    if (!dateBadge || !showTextOverlay) return null;
    return (
      <div
        style={{
          display: "inline-flex",
          alignItems: "center",
          justifyContent: "center",
          padding: "6px 18px",
          backgroundColor: isYellowTheme ? NAVY : RED,
          border: `2.5px solid ${YELLOW}`,
          borderRadius: 10,
          color: "#FFFFFF",
          fontFamily: OSWALD_FONT_STACK,
          fontSize: 20,
          fontWeight: 800,
          letterSpacing: 1.1,
          textTransform: "uppercase",
          boxShadow: "0 8px 18px rgba(0, 0, 0, 0.25)",
          ...extraStyle,
        }}
      >
        {dateBadge}
      </div>
    );
  };

  const renderHeadline = (
    align: "center" | "left",
    compact = false,
    maxWidth = 940,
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
          fontWeight: 900,
          lineHeight: 1.05,
          letterSpacing: 0.6,
          textTransform: "uppercase",
          textShadow: headlineTextShadow,
          textAlign: align,
          maxWidth,
          overflowWrap: "anywhere",
          wordBreak: "break-word",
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

  const renderEditorialBody = (
    align: "center" | "left",
    compact = false,
    maxWidth = 860,
  ) => {
    if (!showTextOverlay || (!subheadline && !bodyOrQuote && !quoteAuthor)) {
      return null;
    }
    const quoteText = bodyOrQuote || "";
    const isLongQuote = quoteText.length > 110;
    const subSize =
      fontPreset === "editorial"
        ? compact
          ? 27
          : 31
        : compact
          ? 21
          : 24;
    const quoteSize =
      fontPreset === "editorial"
        ? isLongQuote
          ? 27
          : 32
        : isLongQuote
          ? compact
            ? 20
            : 23
          : compact
            ? 23
            : 27;

    return (
      <div
        data-editor-block="subheadline"
        style={{
          ...computeBlockStyle(overrides, "subheadline"),
          display: "flex",
          flexDirection: "column",
          alignItems: align === "center" ? "center" : "flex-start",
          textAlign: align,
          gap: compact ? 8 : 12,
          maxWidth,
          width: "100%",
          boxSizing: "border-box",
          backgroundColor: quoteText ? quoteCardBg : "transparent",
          border: quoteText ? quoteCardBorder : "none",
          borderRadius: quoteText ? 16 : 0,
          padding: quoteText ? (compact ? "14px 20px" : "20px 28px") : 0,
          boxShadow: quoteText ? "0 10px 26px rgba(0, 0, 0, 0.22)" : "none",
        }}
      >
        {subheadline ? (
          <div
            style={{
              fontFamily: bodyFont,
              fontSize: subSize,
              fontWeight: 700,
              lineHeight: 1.28,
              color: quoteText ? authorColor : subheadlineTextColor,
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
              fontFamily:
                fontPreset === "editorial" ? CAVEAT_FONT_STACK : baseFont,
              fontSize: quoteSize,
              fontWeight: fontPreset === "editorial" ? 700 : 600,
              fontStyle: "italic",
              lineHeight: 1.36,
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
              fontFamily: OSWALD_FONT_STACK,
              fontSize: compact ? 18 : 21,
              fontWeight: 700,
              letterSpacing: 0.6,
              color: authorColor,
              textTransform: "uppercase",
            }}
          >
            — {quoteAuthor}
          </div>
        ) : null}
      </div>
    );
  };

  const renderPillTags = (align: "center" | "flex-start" = "center") => {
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
          gap: 10,
          maxWidth: "100%",
        }}
      >
        {pillTags.map((tag, idx) => (
          <div
            key={`${tag}-${idx}`}
            style={{
              backgroundColor: isNavyTheme ? RED : NAVY,
              border: `2px solid ${isNavyTheme ? YELLOW : RED}`,
              borderRadius: 999,
              padding: "7px 18px",
              boxShadow: "0 6px 16px rgba(0, 0, 0, 0.22)",
              display: "inline-flex",
              alignItems: "center",
              justifyContent: "center",
            }}
          >
            <span
              style={{
                color: "#FFFFFF",
                fontFamily: OSWALD_FONT_STACK,
                fontSize: 18,
                fontWeight: 700,
                letterSpacing: 0.8,
                lineHeight: 1.1,
              }}
            >
              {tag}
            </span>
          </div>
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
        width: "100%",
      }}
    >
      <BranchLogoLockup
        branch={{
          ...brand_props,
          name: brand_props.display_name,
          corporate_title: corporateTitle,
        }}
        tone={resolvedLogoTone}
        corporateTitle={corporateTitle}
        compact={compact}
        logoMaxHeight={compact ? 80 : 92}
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
      {/* Full-canvas background photo (zIndex: 0) */}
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

      {/* Optional themed veil and variant readability scrims (zIndex: 1) */}
      {overlayMode === "themed" ? (
        <div
          style={{
            position: "absolute",
            inset: 0,
            zIndex: 1,
            backgroundColor: themedScrimColor,
            pointerEvents: "none",
          }}
        />
      ) : null}

      {overlayMode === "themed" && designVariant === "top_hero" ? (
        <>
          <div
            style={{
              position: "absolute",
              top: 0,
              left: 0,
              right: 0,
              height: 540,
              zIndex: 1,
              background: `linear-gradient(180deg, rgba(${scrimBaseRgb}, 0.86) 0%, rgba(${scrimBaseRgb}, 0.48) 66%, rgba(${scrimBaseRgb}, 0) 100%)`,
              pointerEvents: "none",
            }}
          />
          <div
            style={{
              position: "absolute",
              bottom: 0,
              left: 0,
              right: 0,
              height: 360,
              zIndex: 1,
              background: `linear-gradient(0deg, rgba(${scrimBaseRgb}, 0.86) 0%, rgba(${scrimBaseRgb}, 0.44) 65%, rgba(${scrimBaseRgb}, 0) 100%)`,
              pointerEvents: "none",
            }}
          />
        </>
      ) : null}

      {overlayMode === "themed" && designVariant === "split_left" ? (
        <div
          style={{
            position: "absolute",
            top: 0,
            bottom: 0,
            left: 0,
            width: "64%",
            zIndex: 1,
            background: `linear-gradient(90deg, rgba(${scrimBaseRgb}, 0.90) 0%, rgba(${scrimBaseRgb}, 0.72) 76%, rgba(${scrimBaseRgb}, 0) 100%)`,
            pointerEvents: "none",
          }}
        />
      ) : null}

      {overlayMode === "themed" && designVariant === "center_stage" ? (
        <div
          style={{
            position: "absolute",
            inset: 0,
            zIndex: 1,
            background: `radial-gradient(circle at 50% 48%, rgba(${scrimBaseRgb}, 0.76) 0%, rgba(${scrimBaseRgb}, 0.44) 58%, rgba(${scrimBaseRgb}, 0.66) 100%)`,
            pointerEvents: "none",
          }}
        />
      ) : null}

      {/* DESIGN VARIANT 1: TOP HERO (zIndex: 10, 60px SafeZone) */}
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
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              textAlign: "center",
              gap: 16,
              width: "100%",
              maxHeight: "54%",
            }}
          >
            {renderDateBadge()}
            {renderHeadline("center", false, 920)}
            {renderEditorialBody("center", true, 860)}
          </div>

          <div
            style={{
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              gap: 14,
              width: "100%",
            }}
          >
            {renderPillTags("center")}
            {renderFooterLogo("center", true)}
          </div>
        </div>
      ) : null}

      {/* DESIGN VARIANT 2: SPLIT LEFT (Left 55% content, right 45% open photo) */}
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
              width: "55%",
              flex: 1,
              display: "flex",
              flexDirection: "column",
              alignItems: "flex-start",
              justifyContent: "space-between",
              gap: 18,
            }}
          >
            <div
              style={{
                display: "flex",
                flexDirection: "column",
                alignItems: "flex-start",
                gap: 18,
                width: "100%",
                paddingTop: 12,
              }}
            >
              {renderDateBadge()}
              {renderHeadline("left", true, 520)}
              {renderEditorialBody("left", true, 520)}
              {renderPillTags("flex-start")}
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
              width: "100%",
              display: "flex",
              justifyContent: "center",
              minHeight: 40,
            }}
          >
            {renderDateBadge()}
          </div>

          <div
            style={{
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              textAlign: "center",
              gap: 22,
              width: "100%",
              maxWidth: 820,
            }}
          >
            {renderHeadline("center", false, 820)}
            {renderEditorialBody("center", false, 780)}
            {renderPillTags("center")}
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
            {renderDateBadge()}
          </div>

          <div
            style={{
              position: "absolute",
              left: 0,
              right: 0,
              bottom: 0,
              minHeight: "40%",
              maxHeight: "48%",
              zIndex: 10,
              backgroundColor: hexToRgba(palette.background, 0.94),
              borderTop: `6px solid ${isYellowTheme ? RED : YELLOW}`,
              padding: "26px 60px 60px 60px",
              display: "flex",
              flexDirection: "column",
              justifyContent: "space-between",
              alignItems: "center",
              gap: 14,
              boxSizing: "border-box",
              boxShadow: "0 -12px 32px rgba(0, 0, 0, 0.25)",
            }}
          >
            {renderHeadline("center", true, 920)}
            {renderEditorialBody("center", true, 880)}
            {renderPillTags("center")}
            {renderFooterLogo("center", true)}
          </div>
        </>
      ) : null}
    </AbsoluteFill>
  );
};
