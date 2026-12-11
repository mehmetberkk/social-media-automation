import React from "react";
import { AbsoluteFill, Img } from "remotion";
import { BranchLogoLockup } from "../shared/BranchLogoLockup";
import { SafeZone } from "../shared/SafeZone";
import {
  CAVEAT_FONT_STACK,
  OSWALD_FONT_STACK,
  resolveFontFamily,
} from "../shared/fonts";
import {
  computeBlockStyle,
  computePhotoCropStyle,
  resolveFontPreset,
  resolveThemeVariant,
} from "../shared/layoutOverrides";
import { useResolvedAssetSrc } from "../shared/resolveAssetSrc";
import { getThemePalette } from "../shared/themePalette";
import {
  ConceptRenderProps,
  getStringParam,
} from "../types";

function getHeadlineFontSize(len: number): number {
  if (len <= 28) return 82;
  if (len <= 52) return 68;
  return 54;
}

function getSubheadlineFontSize(len: number): number {
  if (len <= 70) return 30;
  if (len <= 105) return 26;
  return 22;
}

function renderHighlightedHeadline(
  text: string,
  accentColor: string,
): React.ReactNode {
  const words = text.trim().split(/\s+/).filter(Boolean);
  if (words.length < 2) return text;
  const accentCount = words.length >= 4 ? 2 : 1;
  const lead = words.slice(0, words.length - accentCount).join(" ");
  const tail = words.slice(words.length - accentCount).join(" ");
  return (
    <>
      {lead}{" "}
      <span style={{ color: accentColor }}>{tail}</span>
    </>
  );
}

export const BrandOverlayPost: React.FC<ConceptRenderProps> = ({
  shared_params,
  text_fields,
  brand_props,
  background_image,
  layout_overrides,
}) => {
  const rawBgPath =
    (typeof background_image === "string" && background_image.trim()
      ? background_image.trim()
      : "") ||
    getStringParam(shared_params, "base_image_path") ||
    getStringParam(shared_params, "background_image") ||
    getStringParam(shared_params, "background_asset_path");
  const baseImageSrc = useResolvedAssetSrc(rawBgPath || undefined);
  const photoCropStyle = computePhotoCropStyle(layout_overrides);

  const themeVariant = resolveThemeVariant(layout_overrides);
  const palette = getThemePalette(themeVariant);
  const isNavyTheme = themeVariant === "navy";
  const isYellowTheme = themeVariant === "yellow";

  const isCleanOverlay = layout_overrides?.overlayMode === "clean";
  const showTextOverlay = layout_overrides?.showTextOverlay !== false;
  const showContactStrip = layout_overrides?.showContactStrip !== false;
  const effectiveLogoTone =
    layout_overrides?.logoTone === "light"
      ? "light"
      : layout_overrides?.logoTone === "dark"
        ? "dark"
        : palette.logoTone;

  const headline = (text_fields?.headline || "").trim().slice(0, 80);
  const subheadline = (text_fields?.subheadline || "").trim().slice(0, 140);

  const phone = (brand_props.phone_primary || brand_props.phone || "").trim();
  const webUrl = (brand_props.application_url || "").trim();
  const locationText = [brand_props.district, brand_props.city]
    .map((v) => (v || "").trim())
    .filter(Boolean)
    .join(" / ");

  const contactItems = [phone, webUrl, locationText].filter(Boolean);

  const fontFamily = resolveFontFamily(brand_props.font_family);
  const fontPreset = resolveFontPreset(layout_overrides);
  const isPosterOrEditorial =
    fontPreset === "poster" || fontPreset === "editorial";
  const isCaveatSubheadline = fontPreset === "editorial";
  const headlineFontFamily = isPosterOrEditorial
    ? OSWALD_FONT_STACK
    : fontFamily;
  const subheadlineFontFamily = isCaveatSubheadline
    ? CAVEAT_FONT_STACK
    : fontFamily;
  const headlineFontWeight = isPosterOrEditorial ? 700 : 900;
  const headlineLetterSpacing = isPosterOrEditorial ? 0.5 : -0.8;
  const subheadlineFontSize =
    getSubheadlineFontSize(subheadline.length) + (isCaveatSubheadline ? 6 : 0);

  const topScrim = isNavyTheme
    ? "linear-gradient(180deg, rgba(7, 26, 82, 0.88) 0%, rgba(7, 26, 82, 0.52) 34%, rgba(7, 26, 82, 0) 56%)"
    : isYellowTheme
      ? "linear-gradient(180deg, rgba(255, 212, 0, 0.72) 0%, rgba(255, 212, 0, 0.24) 24%, rgba(255, 212, 0, 0) 40%)"
      : "linear-gradient(180deg, rgba(246, 248, 252, 0.74) 0%, rgba(246, 248, 252, 0.26) 24%, rgba(246, 248, 252, 0) 40%)";

  const bottomScrim = isNavyTheme
    ? "linear-gradient(0deg, rgba(7, 26, 82, 0.94) 0%, rgba(7, 26, 82, 0.68) 28%, rgba(7, 26, 82, 0) 54%)"
    : isYellowTheme
      ? "linear-gradient(0deg, rgba(255, 212, 0, 0.78) 0%, rgba(255, 212, 0, 0.28) 20%, rgba(255, 212, 0, 0) 38%)"
      : "linear-gradient(0deg, rgba(246, 248, 252, 0.80) 0%, rgba(246, 248, 252, 0.30) 20%, rgba(246, 248, 252, 0) 38%)";

  const stripBg = isNavyTheme
    ? "rgba(255, 255, 255, 0.14)"
    : isYellowTheme
      ? "rgba(7, 26, 82, 0.10)"
      : "rgba(7, 26, 82, 0.07)";
  const stripBorder = isNavyTheme
    ? "1.5px solid rgba(255, 255, 255, 0.28)"
    : "1.5px solid rgba(7, 26, 82, 0.22)";
  const stripTextColor = isNavyTheme ? "#FFFFFF" : "#071A52";
  const headlineAccentColor = isNavyTheme ? "#FFD400" : "#D91E2A";
  const subheadlineRibbonBg = isNavyTheme ? "#FFD400" : "#071A52";
  const subheadlineRibbonColor = isNavyTheme ? "#071A52" : "#FFFFFF";

  return (
    <AbsoluteFill
      style={{
        backgroundColor: palette.background,
        fontFamily,
        overflow: "hidden",
      }}
    >
      {/* Full-Canvas Background Photo */}
      {baseImageSrc ? (
        <div
          data-editor-block="media_block"
          style={{
            position: "absolute",
            inset: 0,
            width: "100%",
            height: "100%",
            ...computeBlockStyle(layout_overrides, "media_block"),
          }}
        >
          <Img
            src={baseImageSrc}
            style={{
              width: "100%",
              height: "100%",
              objectFit: "cover",
              display: "block",
              ...photoCropStyle,
            }}
          />
        </div>
      ) : null}

      {/* Top & Bottom Theme-Aware Readability Scrims */}
      {!isCleanOverlay ? (
        <>
          <AbsoluteFill
            style={{
              pointerEvents: "none",
              background: topScrim,
            }}
          />
          <AbsoluteFill
            style={{
              pointerEvents: "none",
              background: bottomScrim,
            }}
          />
        </>
      ) : null}

      <SafeZone
        format="post"
        style={{
          justifyContent: "space-between",
          alignItems: "center",
          fontFamily,
          zIndex: 10,
        }}
      >
        {/* Top Corporate Headline & Subheadline */}
        <div
          style={{
            width: "100%",
            paddingTop: 8,
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            gap: 18,
            flexShrink: 0,
          }}
        >
          {showTextOverlay && headline ? (
            <div
              data-editor-block="headline"
              style={{
                width: "100%",
                textAlign: "center",
                color: palette.titleColor,
                fontFamily: headlineFontFamily,
                fontSize: getHeadlineFontSize(headline.length),
                fontWeight: headlineFontWeight,
                lineHeight: 1.06,
                letterSpacing: headlineLetterSpacing,
                textTransform: "uppercase",
                textShadow: isNavyTheme
                  ? "0 3px 14px rgba(0, 5, 32, 0.55)"
                  : "none",
                overflowWrap: "anywhere",
                wordBreak: "break-word",
                boxSizing: "border-box",
                ...computeBlockStyle(layout_overrides, "headline"),
              }}
            >
              {renderHighlightedHeadline(headline, headlineAccentColor)}
            </div>
          ) : null}

          {showTextOverlay && subheadline ? (
            <div
              data-editor-block="subheadline"
              style={{
                maxWidth: "100%",
                textAlign: "center",
                backgroundColor: subheadlineRibbonBg,
                color: subheadlineRibbonColor,
                fontFamily: subheadlineFontFamily,
                fontSize: subheadlineFontSize,
                fontWeight: 700,
                lineHeight: isCaveatSubheadline ? 1.18 : 1.28,
                borderRadius: 10,
                padding: "10px 22px",
                boxSizing: "border-box",
                boxShadow: isNavyTheme
                  ? "0 6px 18px rgba(0, 5, 32, 0.35)"
                  : "0 6px 18px rgba(7, 26, 82, 0.18)",
                overflowWrap: "anywhere",
                wordBreak: "break-word",
                ...computeBlockStyle(layout_overrides, "subheadline"),
              }}
            >
              {subheadline}
            </div>
          ) : null}
        </div>

        {/* Bottom Contact Strip + BranchLogoLockup */}
        <div
          data-editor-block="footer_logo"
          style={{
            width: "100%",
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            gap: 16,
            flexShrink: 0,
            ...computeBlockStyle(layout_overrides, "footer_logo"),
          }}
        >
          {showContactStrip && contactItems.length > 0 ? (
            <div
              style={{
                display: "flex",
                flexWrap: "wrap",
                alignItems: "center",
                justifyContent: "center",
                gap: "8px 18px",
                maxWidth: "100%",
                padding: "10px 22px",
                borderRadius: 999,
                backgroundColor: stripBg,
                border: stripBorder,
                boxSizing: "border-box",
              }}
            >
              {contactItems.map((item, idx) => (
                <React.Fragment key={`${item}-${idx}`}>
                  {idx > 0 ? (
                    <span
                      style={{
                        color: palette.accentColor,
                        fontWeight: 900,
                        fontSize: 18,
                        lineHeight: 1,
                      }}
                    >
                      •
                    </span>
                  ) : null}
                  <span
                    style={{
                      color: stripTextColor,
                      fontSize: 18,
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
          ) : null}

          <BranchLogoLockup
            branch={{
              ...brand_props,
              name: brand_props.display_name,
            }}
            tone={effectiveLogoTone}
            logoMaxHeight={92}
            compact
          />
        </div>
      </SafeZone>
    </AbsoluteFill>
  );
};
