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

function hexToRgba(hex: string, alpha: number): string {
  const clean = hex.replace("#", "");
  if (clean.length !== 6) return `rgba(7, 26, 82, ${alpha})`;
  const r = parseInt(clean.slice(0, 2), 16);
  const g = parseInt(clean.slice(2, 4), 16);
  const b = parseInt(clean.slice(4, 6), 16);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

function getHeadlineFontSize(len: number, compact = false): number {
  if (compact) {
    if (len <= 26) return 60;
    if (len <= 44) return 48;
    return 40;
  }
  if (len <= 26) return 78;
  if (len <= 42) return 62;
  if (len <= 56) return 54;
  return 48;
}

function getSubheadlineFontSize(len: number, compact = false): number {
  if (compact) {
    if (len <= 70) return 24;
    if (len <= 110) return 21;
    return 19;
  }
  if (len <= 70) return 29;
  if (len <= 105) return 25;
  return 21;
}

function renderHighlightedHeadline(
  text: string,
  leadColor: string,
  accentColor: string,
): React.ReactNode {
  const words = text.trim().split(/\s+/).filter(Boolean);
  if (words.length < 2) {
    return <span style={{ color: leadColor }}>{text}</span>;
  }
  const accentCount = words.length >= 4 ? 2 : 1;
  const lead = words.slice(0, words.length - accentCount).join(" ");
  const tail = words.slice(words.length - accentCount).join(" ");
  return (
    <>
      <span style={{ color: leadColor }}>{lead}</span>{" "}
      <span style={{ color: accentColor }}>{tail}</span>
    </>
  );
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

export const BrandOverlayPost: React.FC<ConceptRenderProps> = ({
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

  const rawBgPath =
    (typeof background_image === "string" && background_image.trim()
      ? background_image.trim()
      : "") ||
    getStringParam(shared_params, "base_image_path") ||
    getStringParam(shared_params, "background_image") ||
    getStringParam(shared_params, "background_asset_path");
  const baseImageSrc = useResolvedAssetSrc(rawBgPath || undefined);
  const cropStyle = computePhotoCropStyle(overrides);

  const headline = (text_fields?.headline || "BAŞARIYA GİDEN YOLDA YERİNİZİ ALIN.")
    .trim()
    .slice(0, 80);
  const subheadline = (text_fields?.subheadline || "").trim().slice(0, 140);
  const badgeText = (
    (text_fields?.badge_text || "").trim() ||
    getStringParam(shared_params, "date_badge").trim()
  );

  const phone = (brand_props.phone_primary || brand_props.phone || "").trim();
  const webUrl = (brand_props.application_url || "").trim();
  const locationText = [brand_props.district, brand_props.city]
    .map((v) => (v || "").trim())
    .filter(Boolean)
    .join(" / ");
  const contactItems = [phone, webUrl, locationText].filter(Boolean);

  const baseFont = resolveFontFamily(brand_props.font_family);
  const isPosterOrEditorial =
    fontPreset === "poster" || fontPreset === "editorial";
  const isCaveatSubheadline = fontPreset === "editorial";
  const headlineFontFamily =
    fontPreset === "modern" || isPosterOrEditorial ? OSWALD_FONT_STACK : baseFont;
  const subheadlineFontFamily = isCaveatSubheadline
    ? CAVEAT_FONT_STACK
    : fontPreset === "poster"
      ? OSWALD_FONT_STACK
      : LOCAL_FONT_STACK;

  const isNavyTheme = themeVariant === "navy";
  const isYellowTheme = themeVariant === "yellow";

  const headlineLeadColor = isNavyTheme ? "#FFFFFF" : NAVY;
  const headlineAccentColor = isNavyTheme ? YELLOW : RED;
  const headlineTextShadow = isNavyTheme
    ? "0 5px 18px rgba(0, 5, 32, 0.55)"
    : "none";

  const subheadlineRibbonBg = isYellowTheme ? NAVY : isNavyTheme ? YELLOW : NAVY;
  const subheadlineRibbonColor = isYellowTheme
    ? "#FFFFFF"
    : isNavyTheme
      ? NAVY
      : "#FFFFFF";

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

  const renderBadge = (extraStyle?: React.CSSProperties) => {
    if (!showTextOverlay || !badgeText) return null;
    return (
      <div
        data-editor-block="badge_text"
        style={{
          ...computeBlockStyle(overrides, "badge_text"),
          display: "inline-flex",
          alignItems: "center",
          justifyContent: "center",
          backgroundColor: isYellowTheme ? NAVY : RED,
          color: "#FFFFFF",
          fontFamily: OSWALD_FONT_STACK,
          fontSize: 22,
          fontWeight: 800,
          letterSpacing: 1.0,
          textTransform: "uppercase",
          whiteSpace: "nowrap",
          maxWidth: "100%",
          padding: "8px 22px",
          borderRadius: 999,
          border: "1px solid rgba(255, 255, 255, 0.22)",
          boxShadow: "0 8px 20px rgba(0, 0, 0, 0.24)",
          lineHeight: 1.1,
          ...extraStyle,
        }}
      >
        {badgeText}
      </div>
    );
  };

  const renderHeadline = (
    align: "center" | "left",
    compact = false,
    maxWidth = 940,
  ) => {
    if (!showTextOverlay || !headline) return null;
    return (
      <div
        data-editor-block="headline"
        style={{
          ...computeBlockStyle(overrides, "headline"),
          width: "100%",
          maxWidth,
          textAlign: align,
          fontFamily: headlineFontFamily,
          fontSize: getHeadlineFontSize(headline.length, compact),
          fontWeight: isPosterOrEditorial ? 800 : 900,
          lineHeight: 1.12,
          letterSpacing: isPosterOrEditorial ? 0.6 : -0.4,
          textTransform: "uppercase",
          textShadow: headlineTextShadow,
          overflowWrap: "anywhere",
          wordBreak: "break-word",
          textWrap: "balance" as React.CSSProperties["textWrap"],
          boxSizing: "border-box",
        }}
      >
        {renderHighlightedHeadline(
          headline,
          headlineLeadColor,
          headlineAccentColor,
        )}
      </div>
    );
  };

  const renderSubheadline = (
    align: "center" | "left",
    compact = false,
    maxWidth = 860,
  ) => {
    if (!showTextOverlay || !subheadline) return null;
    const size =
      getSubheadlineFontSize(subheadline.length, compact) +
      (isCaveatSubheadline ? 6 : 0);
    return (
      <div
        data-editor-block="subheadline"
        style={{
          ...computeBlockStyle(overrides, "subheadline"),
          maxWidth,
          textAlign: align,
          backgroundColor: subheadlineRibbonBg,
          color: subheadlineRibbonColor,
          fontFamily: subheadlineFontFamily,
          fontSize: size,
          fontWeight: 700,
          lineHeight: isCaveatSubheadline ? 1.18 : 1.28,
          borderRadius: 12,
          padding: compact ? "10px 20px" : "12px 26px",
          boxSizing: "border-box",
          boxShadow: isNavyTheme
            ? "0 8px 20px rgba(0, 5, 32, 0.35)"
            : "0 8px 20px rgba(7, 26, 82, 0.18)",
          overflowWrap: "anywhere",
          wordBreak: "break-word",
        }}
      >
        {subheadline}
      </div>
    );
  };

  const renderContactStrip = (
    align: "center" | "flex-start" = "center",
    compact = false,
  ) => {
    if (!showContactStrip || contactItems.length === 0) return null;
    return (
      <div
        style={{
          display: "flex",
          flexWrap: "wrap",
          alignItems: "center",
          justifyContent: align,
          gap: compact ? "6px 12px" : "8px 18px",
          maxWidth: "100%",
          padding: compact ? "8px 18px" : "10px 24px",
          borderRadius: 999,
          backgroundColor: isNavyTheme
            ? "rgba(7, 26, 82, 0.88)"
            : "rgba(7, 26, 82, 0.94)",
          border: "1px solid rgba(255, 212, 0, 0.36)",
          boxShadow: "0 8px 20px rgba(0, 0, 0, 0.22)",
          boxSizing: "border-box",
        }}
      >
        {contactItems.map((item, idx) => (
          <React.Fragment key={`${item}-${idx}`}>
            {idx > 0 ? (
              <span
                style={{
                  color: YELLOW,
                  fontWeight: 900,
                  fontSize: compact ? 16 : 18,
                  lineHeight: 1,
                }}
              >
                •
              </span>
            ) : null}
            <span
              style={{
                color: "#FFFFFF",
                fontFamily: LOCAL_FONT_STACK,
                fontSize: compact ? 17 : 19,
                fontWeight: 700,
                lineHeight: 1.2,
                letterSpacing: 0.2,
                overflowWrap: "anywhere",
                wordBreak: "break-word",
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
    includeContact = true,
    compact = true,
  ) => (
    <div
      data-editor-block="footer_logo"
      style={{
        ...computeBlockStyle(overrides, "footer_logo"),
        width: "100%",
        display: "flex",
        flexDirection: "column",
        alignItems: align,
        justifyContent: "center",
        gap: 14,
        flexShrink: 0,
      }}
    >
      {includeContact ? renderContactStrip(align, compact) : null}
      <BranchLogoLockup
        branch={{
          ...brand_props,
          name: brand_props.display_name,
        }}
        tone={resolvedLogoTone}
        logoMaxHeight={compact ? 84 : 92}
        compact={compact}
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
        fontFamily: baseFont,
        overflow: "hidden",
      }}
    >
      {/* Full-Canvas Background Photo (zIndex: 0) */}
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

      {/* Readability scrims for BOTH themed and clean modes (zIndex: 1) */}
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

      {designVariant === "top_hero" ? (
        <>
          <div
            style={{
              position: "absolute",
              top: 0,
              left: 0,
              right: 0,
              height: overlayMode === "themed" ? 480 : 410,
              zIndex: 1,
              background: `linear-gradient(180deg, rgba(${scrimBaseRgb}, ${overlayMode === "themed" ? 0.90 : 0.72}) 0%, rgba(${scrimBaseRgb}, ${overlayMode === "themed" ? 0.52 : 0.34}) 60%, rgba(${scrimBaseRgb}, 0) 100%)`,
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
              zIndex: 1,
              background: `linear-gradient(0deg, rgba(${scrimBaseRgb}, ${overlayMode === "themed" ? 0.90 : 0.78}) 0%, rgba(${scrimBaseRgb}, ${overlayMode === "themed" ? 0.48 : 0.32}) 60%, rgba(${scrimBaseRgb}, 0) 100%)`,
              pointerEvents: "none",
            }}
          />
        </>
      ) : null}

      {designVariant === "split_left" ? (
        <>
          <div
            style={{
              position: "absolute",
              top: 0,
              bottom: 0,
              left: 0,
              width: "66%",
              zIndex: 1,
              background: `linear-gradient(90deg, rgba(${scrimBaseRgb}, ${overlayMode === "themed" ? 0.92 : 0.80}) 0%, rgba(${scrimBaseRgb}, ${overlayMode === "themed" ? 0.74 : 0.56}) 74%, rgba(${scrimBaseRgb}, 0) 100%)`,
              pointerEvents: "none",
            }}
          />
          <div
            style={{
              position: "absolute",
              bottom: 0,
              left: 0,
              right: 0,
              height: 260,
              zIndex: 1,
              background: `linear-gradient(0deg, rgba(${scrimBaseRgb}, ${overlayMode === "themed" ? 0.84 : 0.66}) 0%, rgba(${scrimBaseRgb}, 0) 100%)`,
              pointerEvents: "none",
            }}
          />
        </>
      ) : null}

      {designVariant === "center_stage" ? (
        <div
          style={{
            position: "absolute",
            inset: 0,
            zIndex: 1,
            background: `linear-gradient(180deg, rgba(${scrimBaseRgb}, ${overlayMode === "themed" ? 0.72 : 0.50}) 0%, rgba(${scrimBaseRgb}, ${overlayMode === "themed" ? 0.52 : 0.36}) 50%, rgba(${scrimBaseRgb}, ${overlayMode === "themed" ? 0.88 : 0.74}) 100%)`,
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
            alignItems: "center",
          }}
        >
          <div
            style={{
              width: "100%",
              paddingTop: 8,
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              gap: 16,
              flexShrink: 0,
            }}
          >
            {renderBadge()}
            {renderHeadline("center", false, 940)}
            {renderSubheadline("center", false, 880)}
          </div>

          {renderFooterLogo("center", true, true)}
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
              gap: 20,
            }}
          >
            <div
              style={{
                width: "100%",
                display: "flex",
                flexDirection: "column",
                alignItems: "flex-start",
                gap: 18,
                paddingTop: 18,
              }}
            >
              {renderBadge()}
              {renderHeadline("left", true, 520)}
              {renderSubheadline("left", true, 520)}
            </div>

            {renderFooterLogo("flex-start", true, true)}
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
              flex: 1,
              maxWidth: 820,
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              justifyContent: "center",
              gap: 22,
            }}
          >
            {renderBadge()}
            {renderHeadline("center", false, 820)}
            {renderSubheadline("center", false, 780)}
          </div>

          {renderFooterLogo("center", true, true)}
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
            {renderBadge()}
          </div>

          <div
            style={{
              position: "absolute",
              left: 0,
              right: 0,
              bottom: 0,
              minHeight: "40%",
              maxHeight: "52%",
              zIndex: 10,
              backgroundColor: hexToRgba(palette.background, 0.95),
              borderTop: `6px solid ${isYellowTheme ? RED : YELLOW}`,
              padding: "26px 60px 60px 60px",
              display: "flex",
              flexDirection: "column",
              justifyContent: "space-between",
              alignItems: "center",
              gap: 16,
              boxSizing: "border-box",
              boxShadow: "0 -12px 32px rgba(0, 0, 0, 0.28)",
            }}
          >
            <div
              style={{
                width: "100%",
                display: "flex",
                flexDirection: "column",
                alignItems: "center",
                gap: 14,
              }}
            >
              {renderHeadline("center", true, 920)}
              {renderSubheadline("center", true, 880)}
            </div>

            {renderFooterLogo("center", true, true)}
          </div>
        </>
      ) : null}
    </AbsoluteFill>
  );
};
