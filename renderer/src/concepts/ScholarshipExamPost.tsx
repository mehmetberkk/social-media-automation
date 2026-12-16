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
import type { ConceptRenderProps } from "../types";

const NAVY = "#071A52";
const YELLOW = "#FFD400";
const RED = "#D91E2A";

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

function formatPhoneLine(primary?: string, secondary?: string): string {
  const parts = [primary?.trim(), secondary?.trim()].filter(Boolean) as string[];
  return parts.join("  •  ");
}

function hexToRgba(hex: string, alpha: number): string {
  const clean = hex.replace("#", "");
  if (clean.length !== 6) return `rgba(7, 26, 82, ${alpha})`;
  const r = parseInt(clean.slice(0, 2), 16);
  const g = parseInt(clean.slice(2, 4), 16);
  const b = parseInt(clean.slice(4, 6), 16);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

export const ScholarshipExamPost: React.FC<ConceptRenderProps> = ({
  shared_params,
  text_fields,
  brand_props,
  background_image,
  layout_overrides,
}) => {
  const overrides = layout_overrides ?? null;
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

  const baseImageRaw =
    (typeof background_image === "string" && background_image.trim()) ||
    (typeof shared_params?.base_image_path === "string" &&
      shared_params.base_image_path.trim()) ||
    "";
  const bgSrc = useResolvedAssetSrc(baseImageRaw);
  const cropStyle = computePhotoCropStyle(overrides);

  const headline = (text_fields?.headline || "BURSLULUK SINAVI").trim();
  const examDate = (text_fields?.exam_date || "16 - 17 OCAK").trim();
  const examDays = (text_fields?.exam_days || "").trim();
  const targetGrades = (text_fields?.target_grades || "").trim();
  const badgeText = (text_fields?.badge_text || "").trim();
  const ctaText = (
    text_fields?.cta_text || "Başvuru için Hemen Bizi Arayın!"
  ).trim();
  const phoneLine = formatPhoneLine(
    brand_props?.phone_primary,
    brand_props?.phone_secondary,
  );

  const baseFont = resolveFontFamily(brand_props?.font_family);
  const headlineFont =
    fontPreset === "modern" ? OSWALD_FONT_STACK : fontPreset === "poster" ? OSWALD_FONT_STACK : baseFont;
  const bodyFont =
    fontPreset === "poster" ? OSWALD_FONT_STACK : baseFont;
  const ctaFont =
    fontPreset === "editorial"
      ? CAVEAT_FONT_STACK
      : fontPreset === "poster"
        ? OSWALD_FONT_STACK
        : LOCAL_FONT_STACK;

  const isLightTheme = themeVariant === "light" || themeVariant === "yellow";
  const isYellowTheme = themeVariant === "yellow";
  const isNavyTheme = themeVariant === "navy";
  const headlineLeadColor = isNavyTheme ? "#FFFFFF" : NAVY;
  const headlineAccentColor = isNavyTheme ? YELLOW : RED;
  const headlineTextShadow =
    isNavyTheme ? "0 6px 20px rgba(0, 0, 0, 0.45)" : "none";

  const themedScrimColor =
    themeVariant === "navy"
      ? "rgba(7, 26, 82, 0.36)"
      : themeVariant === "yellow"
        ? "rgba(255, 212, 0, 0.28)"
        : "rgba(246, 248, 252, 0.34)";

  const { lead: headlineLead, accent: headlineAccent } =
    splitHeadlineTwoTone(headline);

  const renderBadge = (extraStyle?: React.CSSProperties) => {
    if (!badgeText || !showTextOverlay) return null;
    return (
      <div
        data-editor-block="badge_text"
        style={{
          ...computeBlockStyle(overrides, "badge_text"),
          display: "inline-flex",
          alignItems: "center",
          justifyContent: "center",
          backgroundColor: themeVariant === "yellow" ? NAVY : RED,
          color: "#FFFFFF",
          fontFamily: fontPreset === "editorial" ? CAVEAT_FONT_STACK : OSWALD_FONT_STACK,
          fontSize: fontPreset === "editorial" ? 30 : 25,
          fontWeight: 800,
          letterSpacing: fontPreset === "editorial" ? 0.2 : 0.8,
          padding: "10px 22px",
          borderRadius: 12,
          border: `3px solid ${YELLOW}`,
          boxShadow: "0 10px 24px rgba(0, 0, 0, 0.32)",
          textTransform: fontPreset === "editorial" ? "none" : "uppercase",
          lineHeight: 1.15,
          textAlign: "center",
          maxWidth: 360,
          ...extraStyle,
        }}
      >
        {badgeText}
      </div>
    );
  };

  const renderContactPill = (compact = false) => {
    if (!showContactStrip || (!ctaText && !phoneLine)) return null;
    return (
      <div
        style={{
          display: "inline-flex",
          flexDirection: compact ? "column" : "row",
          alignItems: "center",
          justifyContent: "center",
          gap: compact ? 4 : 14,
          backgroundColor: isLightTheme ? NAVY : "rgba(7, 26, 82, 0.92)",
          color: "#FFFFFF",
          border: `2px solid ${YELLOW}`,
          borderRadius: 999,
          padding: compact ? "10px 22px" : "10px 26px",
          boxShadow: "0 8px 20px rgba(0, 0, 0, 0.28)",
          maxWidth: "100%",
        }}
      >
        {ctaText ? (
          <span
            style={{
              fontFamily: ctaFont,
              fontSize: fontPreset === "editorial" ? 27 : 20,
              fontWeight: fontPreset === "editorial" ? 700 : 700,
              color: YELLOW,
              lineHeight: 1.15,
            }}
          >
            {ctaText}
          </span>
        ) : null}
        {phoneLine ? (
          <span
            style={{
              fontFamily: OSWALD_FONT_STACK,
              fontSize: 23,
              fontWeight: 700,
              letterSpacing: 0.6,
              color: "#FFFFFF",
              lineHeight: 1.15,
            }}
          >
            {phoneLine}
          </span>
        ) : null}
      </div>
    );
  };

  const renderFooterLogo = (
    compact = true,
    align: "center" | "flex-start" = "center",
    includeContactPill = true,
    footerGap = 10,
  ) => (
    <div
      data-editor-block="footer_logo"
      style={{
        ...computeBlockStyle(overrides, "footer_logo"),
        display: "flex",
        flexDirection: "column",
        alignItems: align,
        justifyContent: "center",
        gap: footerGap,
        width: "100%",
      }}
    >
      {includeContactPill ? renderContactPill(false) : null}
      <BranchLogoLockup
        branch={brand_props}
        tone={resolvedLogoTone}
        compact={compact}
        logoMaxHeight={compact ? 84 : 96}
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
        fontFamily: bodyFont,
      }}
    >
      {/* Full-canvas background photo */}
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
              background: `linear-gradient(155deg, ${NAVY} 0%, #13317B 55%, #071A52 100%)`,
            }}
          />
        )}
      </div>

      {/* Optional theme veil */}
      {overlayMode === "themed" ? (
        <div
          style={{
            position: "absolute",
            inset: 0,
            backgroundColor: themedScrimColor,
            pointerEvents: "none",
          }}
        />
      ) : null}

      {/* Soft edge readability scrims for top_hero (keeps middle scene clear) */}
      {designVariant === "top_hero" ? (
        <>
          <div
            style={{
              position: "absolute",
              top: 0,
              left: 0,
              right: 0,
              height: overlayMode === "themed" ? 410 : 350,
              background:
                themeVariant === "navy"
                  ? `linear-gradient(180deg, rgba(4, 14, 48, ${overlayMode === "themed" ? 0.78 : 0.62}) 0%, rgba(4, 14, 48, ${overlayMode === "themed" ? 0.38 : 0.24}) 65%, rgba(4, 14, 48, 0) 100%)`
                  : themeVariant === "yellow"
                    ? "linear-gradient(180deg, rgba(255, 212, 0, 0.42) 0%, rgba(255, 212, 0, 0.14) 65%, rgba(255, 212, 0, 0) 100%)"
                    : "linear-gradient(180deg, rgba(246, 248, 252, 0.62) 0%, rgba(246, 248, 252, 0.22) 65%, rgba(246, 248, 252, 0) 100%)",
              pointerEvents: "none",
            }}
          />
          <div
            style={{
              position: "absolute",
              bottom: 0,
              left: 0,
              right: 0,
              height: overlayMode === "themed" ? 390 : 340,
              background:
                resolvedLogoTone === "dark"
                  ? `linear-gradient(0deg, rgba(246, 248, 252, ${overlayMode === "themed" ? 0.88 : 0.72}) 0%, rgba(246, 248, 252, ${overlayMode === "themed" ? 0.48 : 0.28}) 65%, rgba(246, 248, 252, 0) 100%)`
                  : `linear-gradient(0deg, rgba(4, 14, 48, ${overlayMode === "themed" ? 0.86 : 0.7}) 0%, rgba(4, 14, 48, ${overlayMode === "themed" ? 0.44 : 0.26}) 65%, rgba(4, 14, 48, 0) 100%)`,
              pointerEvents: "none",
            }}
          />
        </>
      ) : null}

      {overlayMode === "themed" && themeVariant === "navy" && designVariant === "split_left" ? (
        <>
          <div
            style={{
              position: "absolute",
              top: 0,
              bottom: 0,
              left: 0,
              width: "62%",
              background:
                "linear-gradient(90deg, rgba(5, 16, 56, 0.88) 0%, rgba(5, 16, 56, 0.68) 76%, rgba(5, 16, 56, 0) 100%)",
              pointerEvents: "none",
            }}
          />
          <div
            style={{
              position: "absolute",
              bottom: 0,
              left: 0,
              right: 0,
              height: 240,
              background:
                resolvedLogoTone === "dark"
                  ? "linear-gradient(0deg, rgba(246, 248, 252, 0.88) 0%, rgba(246, 248, 252, 0.45) 65%, rgba(246, 248, 252, 0) 100%)"
                  : "linear-gradient(0deg, rgba(4, 14, 48, 0.82) 0%, rgba(4, 14, 48, 0.4) 65%, rgba(4, 14, 48, 0) 100%)",
              pointerEvents: "none",
            }}
          />
        </>
      ) : null}

      {overlayMode === "themed" && themeVariant === "navy" && designVariant === "center_stage" ? (
        <div
          style={{
            position: "absolute",
            inset: 0,
            background:
              "radial-gradient(circle at 50% 48%, rgba(4, 14, 48, 0.74) 0%, rgba(4, 14, 48, 0.45) 55%, rgba(4, 14, 48, 0.62) 100%)",
            pointerEvents: "none",
          }}
        />
      ) : null}

      {/* DESIGN VARIANT 1: TOP HERO */}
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
          {/* Top header + date strip + optional tilted badge */}
          <div
            style={{
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              textAlign: "center",
              gap: 14,
              width: "100%",
              paddingTop: 12,
            }}
          >
            {renderBadge({
              fontSize: fontPreset === "editorial" ? 26 : 21,
              padding: "7px 18px",
              transform: `${computeBlockStyle(overrides, "badge_text").transform || ""} rotate(-1.5deg)`.trim(),
            })}

            {showTextOverlay ? (
              <div
                data-editor-block="headline"
                style={{
                  ...computeBlockStyle(overrides, "headline"),
                  fontFamily: headlineFont,
                  fontSize: headline.length > 26 ? 68 : 82,
                  fontWeight: 900,
                  lineHeight: 1.02,
                  letterSpacing: 1,
                  textTransform: "uppercase",
                  textShadow: headlineTextShadow,
                  textAlign: "center",
                  maxWidth: 940,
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
            ) : null}

            {showTextOverlay ? (
              <div
                data-editor-block="exam_date"
                style={{
                  ...computeBlockStyle(overrides, "exam_date"),
                  display: "inline-flex",
                  alignItems: "center",
                  justifyContent: "center",
                  gap: 16,
                  backgroundColor: themeVariant === "yellow" ? NAVY : YELLOW,
                  color: themeVariant === "yellow" ? "#FFFFFF" : NAVY,
                  padding: "12px 26px",
                  borderRadius: 14,
                  boxShadow: "0 10px 24px rgba(0, 0, 0, 0.28)",
                }}
              >
                <span
                  style={{
                    fontFamily: OSWALD_FONT_STACK,
                    fontSize: 42,
                    fontWeight: 800,
                    lineHeight: 1.05,
                    letterSpacing: 0.8,
                  }}
                >
                  {examDate}
                </span>
                {examDays ? (
                  <span
                    style={{
                      fontFamily: fontPreset === "editorial" ? CAVEAT_FONT_STACK : bodyFont,
                      fontSize: fontPreset === "editorial" ? 30 : 22,
                      fontWeight: 800,
                      color: themeVariant === "yellow" ? YELLOW : RED,
                      borderLeft: `3px solid ${themeVariant === "yellow" ? YELLOW : NAVY}`,
                      paddingLeft: 14,
                      lineHeight: 1.1,
                    }}
                  >
                    {examDays}
                  </span>
                ) : null}
              </div>
            ) : null}
          </div>

          {/* Bottom: target grades + contact pill + logo */}
          <div
            style={{
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              gap: 14,
            }}
          >
            {targetGrades && showTextOverlay ? (
              <div
                data-editor-block="target_grades"
                style={{
                  ...computeBlockStyle(overrides, "target_grades"),
                  backgroundColor: "rgba(255, 255, 255, 0.96)",
                  color: NAVY,
                  fontFamily: bodyFont,
                  fontSize: 25,
                  fontWeight: 800,
                  padding: "10px 28px",
                  borderRadius: 999,
                  boxShadow: "0 8px 20px rgba(0, 0, 0, 0.22)",
                  textAlign: "center",
                }}
              >
                {targetGrades}
              </div>
            ) : null}
            {renderFooterLogo(true, "center")}
          </div>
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
              width: "54%",
              flex: 1,
              display: "flex",
              flexDirection: "column",
              alignItems: "flex-start",
              justifyContent: "center",
              gap: 24,
            }}
          >
            {renderBadge()}

            {showTextOverlay ? (
              <div
                data-editor-block="headline"
                style={{
                  ...computeBlockStyle(overrides, "headline"),
                  fontFamily: headlineFont,
                  fontSize: headline.length > 24 ? 70 : 86,
                  fontWeight: 900,
                  lineHeight: 1.02,
                  textTransform: "uppercase",
                  textShadow: headlineTextShadow,
                }}
              >
                <span style={{ color: headlineLeadColor }}>{headlineLead}</span>
                {headlineAccent ? (
                  <>
                    <br />
                    <span style={{ color: headlineAccentColor }}>{headlineAccent}</span>
                  </>
                ) : null}
              </div>
            ) : null}

            {showTextOverlay ? (
              <div
                data-editor-block="exam_date"
                style={{
                  ...computeBlockStyle(overrides, "exam_date"),
                  display: "flex",
                  flexDirection: "column",
                  alignItems: "flex-start",
                  gap: 6,
                  backgroundColor: isYellowTheme ? RED : YELLOW,
                  color: isYellowTheme ? "#FFFFFF" : NAVY,
                  padding: "18px 30px",
                  borderRadius: 16,
                  boxShadow: "0 12px 26px rgba(0, 0, 0, 0.3)",
                }}
              >
                <span
                  style={{
                    fontFamily: OSWALD_FONT_STACK,
                    fontSize: 54,
                    fontWeight: 900,
                    lineHeight: 1.0,
                  }}
                >
                  {examDate}
                </span>
                {examDays ? (
                  <span
                    style={{
                      fontFamily: fontPreset === "editorial" ? CAVEAT_FONT_STACK : bodyFont,
                      fontSize: fontPreset === "editorial" ? 32 : 24,
                      fontWeight: 800,
                      opacity: 0.95,
                    }}
                  >
                    {examDays}
                  </span>
                ) : null}
              </div>
            ) : null}

            {targetGrades && showTextOverlay ? (
              <div
                data-editor-block="target_grades"
                style={{
                  ...computeBlockStyle(overrides, "target_grades"),
                  backgroundColor: "rgba(255, 255, 255, 0.95)",
                  color: NAVY,
                  fontFamily: bodyFont,
                  fontSize: 24,
                  fontWeight: 800,
                  padding: "11px 24px",
                  borderRadius: 12,
                  boxShadow: "0 6px 16px rgba(0, 0, 0, 0.22)",
                }}
              >
                {targetGrades}
              </div>
            ) : null}

            {renderContactPill(true)}
          </div>

          <div
            style={{
              width: "100%",
              display: "flex",
              justifyContent: "center",
            }}
          >
            {renderFooterLogo(true, "center", false)}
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
            paddingTop: 105,
            paddingBottom: 6,
            gap: 20,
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
              gap: 34,
              width: "100%",
              maxWidth: 800,
              paddingInline: 24,
            }}
          >
            {renderBadge({
              fontSize: fontPreset === "editorial" ? 28 : 23,
              padding: "9px 24px",
              maxWidth: 480,
              transform: `${computeBlockStyle(overrides, "badge_text").transform || ""} rotate(-1.5deg)`.trim(),
            })}

            {showTextOverlay ? (
              <div
                data-editor-block="headline"
                style={{
                  ...computeBlockStyle(overrides, "headline"),
                  fontFamily: headlineFont,
                  fontSize: headline.length > 26 ? 68 : headline.length > 14 ? 82 : 88,
                  fontWeight: 900,
                  lineHeight: 1.03,
                  textTransform: "uppercase",
                  textShadow: headlineTextShadow,
                  textAlign: "center",
                  overflowWrap: "break-word",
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
            ) : null}

            {showTextOverlay ? (
              <div
                data-editor-block="exam_date"
                style={{
                  ...computeBlockStyle(overrides, "exam_date"),
                  display: "flex",
                  flexDirection: "column",
                  alignItems: "center",
                  gap: 8,
                  backgroundColor: RED,
                  color: "#FFFFFF",
                  padding: "24px 56px",
                  borderRadius: 20,
                  border: `4px solid ${YELLOW}`,
                  boxShadow: "0 14px 32px rgba(0, 0, 0, 0.32)",
                }}
              >
                <span
                  style={{
                    fontFamily: OSWALD_FONT_STACK,
                    fontSize: 66,
                    fontWeight: 900,
                    lineHeight: 1.02,
                    letterSpacing: 1,
                  }}
                >
                  {examDate}
                </span>
                {examDays ? (
                  <span
                    style={{
                      fontFamily: fontPreset === "editorial" ? CAVEAT_FONT_STACK : bodyFont,
                      fontSize: fontPreset === "editorial" ? 34 : 26,
                      fontWeight: 700,
                      color: YELLOW,
                    }}
                  >
                    {examDays}
                  </span>
                ) : null}
              </div>
            ) : null}

            {targetGrades && showTextOverlay ? (
              <div
                data-editor-block="target_grades"
                style={{
                  ...computeBlockStyle(overrides, "target_grades"),
                  backgroundColor: "rgba(255, 255, 255, 0.96)",
                  color: NAVY,
                  fontFamily: bodyFont,
                  fontSize: 28,
                  fontWeight: 800,
                  padding: "15px 42px",
                  borderRadius: 999,
                  border: `2px solid ${hexToRgba(NAVY, 0.14)}`,
                  boxShadow: "0 8px 22px rgba(0, 0, 0, 0.22)",
                }}
              >
                {targetGrades}
              </div>
            ) : null}
          </div>

          {renderFooterLogo(true, "center", true, 16)}
        </div>
      ) : null}

      {/* DESIGN VARIANT 4: BOTTOM BAND */}
      {designVariant === "bottom_band" ? (
        <>
          {/* Top 52% open to photo with optional badge in corner */}
          <div
            style={{
              position: "absolute",
              top: 60,
              left: 60,
              right: 60,
              paddingTop: 12,
              zIndex: 10,
              display: "flex",
              justifyContent: "flex-end",
            }}
          >
            {renderBadge({
              transform: `${computeBlockStyle(overrides, "badge_text").transform || ""} rotate(-3deg)`.trim(),
            })}
          </div>

          {/* Bottom 48% corporate band */}
          <div
            style={{
              position: "absolute",
              left: 0,
              right: 0,
              bottom: 0,
              height: "48%",
              zIndex: 10,
              backgroundColor: hexToRgba(palette.background, 0.94),
              borderTop: `6px solid ${themeVariant === "yellow" ? RED : YELLOW}`,
              padding: "28px 60px 60px 60px",
              display: "flex",
              flexDirection: "column",
              justifyContent: "space-between",
              alignItems: "center",
              boxShadow: "0 -12px 32px rgba(0, 0, 0, 0.25)",
            }}
          >
            {showTextOverlay ? (
              <div
                data-editor-block="headline"
                style={{
                  ...computeBlockStyle(overrides, "headline"),
                  fontFamily: headlineFont,
                  fontSize: headline.length > 26 ? 58 : 70,
                  fontWeight: 900,
                  lineHeight: 1.04,
                  textTransform: "uppercase",
                  textAlign: "center",
                }}
              >
                <span style={{ color: headlineLeadColor }}>{headlineLead}</span>
                {headlineAccent ? (
                  <>
                    {" "}
                    <span style={{ color: headlineAccentColor }}>
                      {headlineAccent}
                    </span>
                  </>
                ) : null}
              </div>
            ) : null}

            {showTextOverlay ? (
              <div
                style={{
                  display: "flex",
                  flexDirection: "column",
                  alignItems: "center",
                  justifyContent: "center",
                  gap: 12,
                  width: "100%",
                  textAlign: "center",
                }}
              >
                <div
                  data-editor-block="exam_date"
                  style={{
                    ...computeBlockStyle(overrides, "exam_date"),
                    display: "inline-flex",
                    alignItems: "center",
                    justifyContent: "center",
                    gap: 14,
                    backgroundColor: themeVariant === "yellow" ? NAVY : YELLOW,
                    color: themeVariant === "yellow" ? "#FFFFFF" : NAVY,
                    padding: "12px 32px",
                    borderRadius: 14,
                    boxShadow: "0 8px 20px rgba(0, 0, 0, 0.2)",
                  }}
                >
                  <span
                    style={{
                      fontFamily: OSWALD_FONT_STACK,
                      fontSize: 44,
                      fontWeight: 800,
                      lineHeight: 1.05,
                    }}
                  >
                    {examDate}
                  </span>
                  {examDays ? (
                    <span
                      style={{
                        fontFamily: fontPreset === "editorial" ? CAVEAT_FONT_STACK : bodyFont,
                        fontSize: fontPreset === "editorial" ? 28 : 22,
                        fontWeight: 800,
                        color: themeVariant === "yellow" ? YELLOW : RED,
                        borderLeft: `3px solid ${themeVariant === "yellow" ? YELLOW : NAVY}`,
                        paddingLeft: 14,
                        lineHeight: 1.1,
                      }}
                    >
                      {examDays}
                    </span>
                  ) : null}
                </div>

                {targetGrades ? (
                  <div
                    data-editor-block="target_grades"
                    style={{
                      ...computeBlockStyle(overrides, "target_grades"),
                      fontFamily: bodyFont,
                      fontSize: 24,
                      fontWeight: 800,
                      color: palette.bodyColor,
                      padding: "9px 26px",
                      borderRadius: 999,
                      border: `2px solid ${hexToRgba(palette.titleColor, 0.28)}`,
                      textAlign: "center",
                    }}
                  >
                    {targetGrades}
                  </div>
                ) : null}
              </div>
            ) : null}

            {renderContactPill(false)}

            {renderFooterLogo(true, "center", false)}
          </div>
        </>
      ) : null}
    </AbsoluteFill>
  );
};
