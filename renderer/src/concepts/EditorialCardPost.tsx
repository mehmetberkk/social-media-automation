import React, { useId } from "react";
import { AbsoluteFill, Img } from "remotion";
import { BranchLogoLockup } from "../shared/BranchLogoLockup";
import { SafeZone } from "../shared/SafeZone";
import { resolveFontFamily } from "../shared/fonts";
import {
  computeBlockStyle,
  computePhotoCropStyle,
  resolveThemeVariant,
} from "../shared/layoutOverrides";
import { getThemePalette } from "../shared/themePalette";
import { useResolvedAssetSrc } from "../shared/resolveAssetSrc";
import {
  ConceptRenderProps,
  getStringParam,
} from "../types";

const ROYAL_BLUE_RADIAL =
  "radial-gradient(64% 56% at 50% 48%, #002ECA 0%, #0026A8 42%, #00177A 76%, #000E52 100%)";
const VIGNETTE_OVERLAY =
  "radial-gradient(78% 74% at 50% 48%, rgba(0, 38, 168, 0) 54%, rgba(0, 7, 40, 0.48) 100%)";

const ACCENT_YELLOW = "#FFDE00";
const ACCENT_RED = "#E30613";
const NAVY_INK = "#001258";
const GUIDE_LINE_COLOR = "#F5E46B";

const LOCAL_MONO_FONT_STACK =
  '"Consolas", "Courier New", "Lucida Console", "DejaVu Sans Mono", ui-monospace, monospace';

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value && typeof value === "object" && !Array.isArray(value));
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

function getHeadlineFontSize(len: number): number {
  if (len <= 28) return 45;
  if (len <= 36) return 39;
  if (len <= 48) return 33;
  return 28;
}

const ScissorsGraphic: React.FC<{
  x: number;
  y: number;
  scale?: number;
  direction?: "up" | "down";
  color?: string;
  pivotColor?: string;
}> = ({
  x,
  y,
  scale = 1,
  direction = "up",
  color = "#FFFFFF",
  pivotColor = "#001675",
}) => {
  const rotation = direction === "down" ? 180 : 0;
  const armPath =
    "M -1.8 7 L -2.6 -43 C -2.6 -47 1.4 -44 3.4 -34 L 4.4 7 L 3.8 23 L -1.6 23 Z";

  return (
    <g transform={`translate(${x}, ${y}) rotate(${rotation}) scale(${scale})`}>
      <g transform="rotate(22)">
        <path d={armPath} fill={color} />
        <ellipse
          cx={3.8}
          cy={35}
          rx={7.6}
          ry={12.8}
          fill="none"
          stroke={color}
          strokeWidth={5.2}
        />
      </g>
      <g transform="scale(-1, 1) rotate(22)">
        <path d={armPath} fill={color} />
        <ellipse
          cx={3.8}
          cy={35}
          rx={7.6}
          ry={12.8}
          fill="none"
          stroke={color}
          strokeWidth={5.2}
        />
      </g>
      <circle cx={0} cy={0} r={2.3} fill={pivotColor} />
    </g>
  );
};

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

  const grainFilterId = `editorial-grain-${useId().replace(/[^a-zA-Z0-9_-]/g, "")}`;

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
    getStringParam(shared_params, "background_asset_path");

  const bgAssetSrc = useResolvedAssetSrc(rawBgPath || undefined);
  const photoCropStyle = computePhotoCropStyle(props.layout_overrides);
  const themeVariant = resolveThemeVariant(props.layout_overrides);
  const palette = getThemePalette(themeVariant);
  const isNavyTheme = themeVariant === "navy";

  const cardMode = getStringParam(shared_params, "card_mode", "motivation");
  const dateBadge = getStringParam(shared_params, "date_badge").trim();

  const headline = (text_fields.headline || "").trim();
  const subheadline = (text_fields.subheadline || "").trim();
  const bodyOrQuote = (text_fields.body_or_quote || "").trim();
  const quoteAuthor = (text_fields.quote_author || "").trim();
  const pillTags = parsePillTags(text_fields.pill_tags || "");

  const corporateTitle =
    getStringParam(shared_params, "corporate_title").trim() ||
    (text_fields.corporate_title || "").trim() ||
    (brand_props.brand_tagline || "").trim() ||
    undefined;

  const displayFont = resolveFontFamily(brand_props.font_family);
  const headlineText = (headline || "BİLGİYİ KENDİ DİLİNE ÇEVİR.").toLocaleUpperCase(
    "tr-TR"
  );
  const headlineFontSize = getHeadlineFontSize(headlineText.length);
  const headlineColor = isNavyTheme
    ? cardMode === "special_day"
      ? NAVY_INK
      : ACCENT_RED
    : "#FFFFFF";
  const headlineBannerBg = isNavyTheme ? ACCENT_YELLOW : "#071A52";
  const guideStrokeColor = isNavyTheme ? GUIDE_LINE_COLOR : "#071A52";
  const scissorsColor = isNavyTheme ? "#FFFFFF" : "#071A52";
  const scissorsPivotColor = isNavyTheme ? "#001675" : palette.background;

  const hasBothCopyFields = Boolean(bodyOrQuote && subheadline);
  const topBodyText = bgAssetSrc
    ? bodyOrQuote || subheadline
    : hasBothCopyFields
      ? subheadline
      : "";
  const fallbackQuoteText = bodyOrQuote || subheadline || headlineText;
  const isLongBody = topBodyText.length > 105;

  return (
    <AbsoluteFill
      style={{
        backgroundColor: isNavyTheme ? "#000E52" : palette.background,
        backgroundImage: isNavyTheme ? ROYAL_BLUE_RADIAL : "none",
        fontFamily: displayFont,
        overflow: "hidden",
      }}
    >
      {/* Vignette depth layer */}
      {isNavyTheme ? (
        <AbsoluteFill
          style={{
            pointerEvents: "none",
            background: VIGNETTE_OVERLAY,
          }}
        />
      ) : null}

      {/* Subtle tactile SVG grain texture */}
      <AbsoluteFill
        style={{
          pointerEvents: "none",
          opacity: 0.045,
          mixBlendMode: "overlay",
        }}
      >
        <svg width="1080" height="1350" viewBox="0 0 1080 1350">
          <filter id={grainFilterId}>
            <feTurbulence
              type="fractalNoise"
              baseFrequency="0.78"
              numOctaves={3}
              stitchTiles="stitch"
            />
            <feColorMatrix type="saturate" values="0" />
          </filter>
          <rect
            width="1080"
            height="1350"
            filter={`url(#${grainFilterId})`}
            opacity="0.9"
          />
        </svg>
      </AbsoluteFill>

      {/* Collage vertical dashed cut guides + 2 white scissors */}
      <AbsoluteFill style={{ pointerEvents: "none" }}>
        <svg width="1080" height="1350" viewBox="0 0 1080 1350">
          <line
            x1={58}
            y1={0}
            x2={58}
            y2={1148}
            stroke={guideStrokeColor}
            strokeWidth={2.2}
            strokeDasharray="10 7"
            strokeLinecap="round"
            opacity={0.88}
          />
          <ScissorsGraphic
            x={58}
            y={1208}
            scale={0.92}
            direction="up"
            color={scissorsColor}
            pivotColor={scissorsPivotColor}
          />

          <line
            x1={1022}
            y1={496}
            x2={1022}
            y2={1350}
            stroke={guideStrokeColor}
            strokeWidth={2.2}
            strokeDasharray="10 7"
            strokeLinecap="round"
            opacity={0.88}
          />
          <ScissorsGraphic
            x={1022}
            y={444}
            scale={0.8}
            direction="down"
            color={scissorsColor}
            pivotColor={scissorsPivotColor}
          />
        </svg>
      </AbsoluteFill>

      {/* SafeZone foreground composition */}
      <SafeZone
        format="post"
        style={{
          alignItems: "center",
          justifyContent: "space-between",
          paddingTop: 68,
          paddingBottom: 66,
          paddingLeft: 72,
          paddingRight: 72,
          gap: 14,
          fontFamily: displayFont,
        }}
      >
        {/* Top Highlight Banner + Monospace Editorial Body */}
        <div
          style={{
            width: "100%",
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            flexShrink: 0,
          }}
        >
          {dateBadge ? (
            <div
              style={{
                marginBottom: 10,
                padding: "4px 14px",
                backgroundColor: ACCENT_RED,
                border: `1.8px solid ${ACCENT_YELLOW}`,
                color: "#FFFFFF",
                fontSize: 16,
                fontWeight: 800,
                letterSpacing: 1.1,
                textTransform: "uppercase",
              }}
            >
              {dateBadge}
            </div>
          ) : null}

          <div
            data-editor-block="headline"
            style={{
              backgroundColor: headlineBannerBg,
              width: 886,
              maxWidth: "100%",
              padding: "18px 36px",
              boxShadow: isNavyTheme
                ? `8px 8px 0px ${ACCENT_RED}, 0 14px 28px rgba(0, 5, 32, 0.34)`
                : `8px 8px 0px ${ACCENT_RED}, 0 14px 28px rgba(7, 26, 82, 0.18)`,
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              boxSizing: "border-box",
              ...computeBlockStyle(props.layout_overrides, "headline"),
            }}
          >
            <div
              style={{
                color: headlineColor,
                fontSize: headlineFontSize,
                fontWeight: 900,
                lineHeight: 1.08,
                letterSpacing: -0.5,
                textAlign: "center",
                overflowWrap: "anywhere",
                wordBreak: "break-word",
              }}
            >
              {headlineText}
            </div>
          </div>

          {topBodyText ? (
            <div
              data-editor-block="subheadline"
              style={{
                marginTop: 24,
                maxWidth: isLongBody ? 760 : 680,
                fontFamily: LOCAL_MONO_FONT_STACK,
                fontWeight: 700,
                fontStyle: "italic",
                fontSize: isLongBody ? 23 : 26,
                lineHeight: 1.38,
                color: isNavyTheme ? "#FFFFFF" : palette.bodyColor,
                textAlign: "center",
                textShadow: isNavyTheme ? "0 2px 10px rgba(0, 6, 36, 0.42)" : "none",
                overflowWrap: "anywhere",
                wordBreak: "break-word",
                ...computeBlockStyle(props.layout_overrides, "subheadline"),
              }}
            >
              {topBodyText}
            </div>
          ) : null}
        </div>

        {/* Center Editorial Photo Collage Card or Dark Glass Quote Fallback */}
        <div
          style={{
            flex: 1,
            width: "100%",
            minHeight: 0,
            position: "relative",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            padding: "10px 0",
          }}
        >
          <div
            data-editor-block="media_block"
            style={{
              maxWidth: "100%",
              maxHeight: "100%",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              flexShrink: 0,
              ...computeBlockStyle(props.layout_overrides, "media_block"),
            }}
          >
            {bgAssetSrc ? (
            <div
              style={{
                position: "relative",
                width: 820,
                height: 514,
                maxWidth: "100%",
                maxHeight: "100%",
                transform: "rotate(-1.2deg)",
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                flexShrink: 0,
              }}
            >
              {/* Clean geometric dashed white collage frame (12px offset) */}
              <svg
                viewBox="0 0 844 538"
                preserveAspectRatio="none"
                style={{
                  position: "absolute",
                  inset: -12,
                  width: "calc(100% + 24px)",
                  height: "calc(100% + 24px)",
                  pointerEvents: "none",
                  overflow: "visible",
                  zIndex: 1,
                }}
              >
                <rect
                  x={1.5}
                  y={1.5}
                  width={841}
                  height={535}
                  rx={20}
                  ry={20}
                  fill="none"
                  stroke={isNavyTheme ? "rgba(255, 255, 255, 0.86)" : "rgba(7, 26, 82, 0.65)"}
                  strokeWidth={2.4}
                  strokeDasharray="14 9"
                  strokeLinecap="round"
                />
              </svg>

              {/* Thin red offset corner accent (bottom-right) */}
              <div
                style={{
                  position: "absolute",
                  right: -6,
                  bottom: -6,
                  width: 184,
                  height: 124,
                  borderRadius: 11,
                  backgroundColor: ACCENT_RED,
                  boxShadow: "0 10px 22px rgba(0, 4, 24, 0.36)",
                  pointerEvents: "none",
                  zIndex: 1,
                }}
              />

              {/* Thick 12px white photo frame + prominent bottom-right depth shadow */}
              <div
                style={{
                  position: "relative",
                  width: "100%",
                  height: "100%",
                  backgroundColor: "#FFFFFF",
                  borderRadius: 10,
                  padding: 12,
                  boxSizing: "border-box",
                  boxShadow:
                    "14px 20px 38px rgba(0, 3, 22, 0.62), 0 6px 16px rgba(0, 6, 36, 0.34)",
                  zIndex: 2,
                }}
              >
                <div
                  style={{
                    position: "relative",
                    width: "100%",
                    height: "100%",
                    borderRadius: 3,
                    overflow: "hidden",
                    backgroundColor: "#0A1854",
                  }}
                >
                  <Img
                    src={bgAssetSrc}
                    style={{
                      width: "100%",
                      height: "100%",
                      objectFit: "cover",
                      objectPosition: "center",
                      display: "block",
                      filter: "contrast(1.04) saturate(1.06)",
                      ...photoCropStyle,
                    }}
                  />
                  {/* Subtle inner hairline & edge depth so bright photos stay crisp against the white border */}
                  <div
                    style={{
                      position: "absolute",
                      inset: 0,
                      borderRadius: 3,
                      boxShadow:
                        "inset 0 0 0 1px rgba(0, 18, 88, 0.12), inset 0 -24px 44px rgba(0, 8, 42, 0.12)",
                      pointerEvents: "none",
                    }}
                  />
                </div>
              </div>

              {/* Translucent yellow editorial tape accent at top-center */}
              <div
                style={{
                  position: "absolute",
                  top: -6,
                  left: "50%",
                  transform: "translateX(-50%) rotate(1.4deg)",
                  width: 132,
                  height: 20,
                  borderRadius: 2,
                  background:
                    "linear-gradient(90deg, rgba(255, 222, 0, 0.80) 0%, rgba(255, 232, 72, 0.90) 50%, rgba(255, 222, 0, 0.80) 100%)",
                  border: "1px solid rgba(255, 255, 255, 0.38)",
                  boxShadow: "0 2px 6px rgba(0, 8, 40, 0.22)",
                  pointerEvents: "none",
                  zIndex: 3,
                }}
              />
            </div>
          ) : (
            <div
              style={{
                position: "relative",
                width: 800,
                maxWidth: "100%",
                transform: "rotate(-0.8deg)",
                padding: "42px 50px",
                borderRadius: 12,
                background: isNavyTheme
                  ? "linear-gradient(145deg, rgba(0, 22, 108, 0.74) 0%, rgba(0, 10, 54, 0.86) 100%)"
                  : "#FFFFFF",
                backdropFilter: isNavyTheme ? "blur(14px)" : "none",
                border: isNavyTheme
                  ? "1.8px solid rgba(255, 255, 255, 0.26)"
                  : "2px solid #071A52",
                boxShadow: isNavyTheme
                  ? `10px 10px 0px ${ACCENT_RED}, 0 22px 44px rgba(0, 4, 24, 0.56)`
                  : `10px 10px 0px ${ACCENT_RED}, 0 18px 36px rgba(7, 26, 82, 0.16)`,
                boxSizing: "border-box",
                display: "flex",
                flexDirection: "column",
                alignItems: "center",
                gap: 18,
              }}
            >
              <div
                style={{
                  position: "absolute",
                  inset: -12,
                  borderRadius: 20,
                  border: isNavyTheme
                    ? "2.2px dashed rgba(255, 255, 255, 0.78)"
                    : "2.2px dashed rgba(7, 26, 82, 0.55)",
                  pointerEvents: "none",
                }}
              />
              <div
                style={{
                  width: 64,
                  height: 5,
                  borderRadius: 3,
                  backgroundColor: isNavyTheme ? ACCENT_YELLOW : ACCENT_RED,
                }}
              />
              <div
                style={{
                  fontFamily: LOCAL_MONO_FONT_STACK,
                  fontWeight: 700,
                  fontStyle: "italic",
                  fontSize: fallbackQuoteText.length > 120 ? 27 : 31,
                  lineHeight: 1.42,
                  color: isNavyTheme ? "#FFFFFF" : "#071A52",
                  textAlign: "center",
                  overflowWrap: "anywhere",
                  wordBreak: "break-word",
                }}
              >
                {fallbackQuoteText}
              </div>

              {quoteAuthor ? (
                <div
                  style={{
                    color: isNavyTheme ? ACCENT_YELLOW : ACCENT_RED,
                    fontSize: 22,
                    fontWeight: 800,
                    letterSpacing: 0.4,
                    textAlign: "center",
                  }}
                >
                  — {quoteAuthor}
                </div>
              ) : null}
            </div>
          )}
          </div>
        </div>

        {/* Bottom Tag Badges + Corporate Branch Signature */}
        <div
          style={{
            width: "100%",
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            gap: 20,
            flexShrink: 0,
          }}
        >
          {pillTags.length > 0 ? (
            <div
              data-editor-block="pill_tags"
              style={{
                display: "flex",
                flexWrap: "wrap",
                alignItems: "center",
                justifyContent: "center",
                gap: pillTags.length > 3 ? 18 : 28,
                ...computeBlockStyle(props.layout_overrides, "pill_tags"),
              }}
            >
              {pillTags.map((tag, idx) => (
                <div
                  key={`${tag}-${idx}`}
                  style={{
                    backgroundColor: isNavyTheme ? ACCENT_RED : "#071A52",
                    border: isNavyTheme
                      ? `2.4px solid ${ACCENT_YELLOW}`
                      : `2.4px solid ${ACCENT_RED}`,
                    padding: pillTags.length > 3 ? "8px 18px" : "9px 24px",
                    minWidth: pillTags.length > 3 ? 136 : 168,
                    boxShadow: isNavyTheme
                      ? "0 6px 16px rgba(0, 4, 26, 0.4)"
                      : "0 6px 16px rgba(7, 26, 82, 0.2)",
                    boxSizing: "border-box",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                  }}
                >
                  <span
                    style={{
                      color: isNavyTheme ? "#FFFFFF" : "#071A52",
                      fontSize: pillTags.length > 3 ? 21 : 25,
                      fontWeight: 900,
                      letterSpacing: 0.8,
                      lineHeight: 1.1,
                      textAlign: "center",
                    }}
                  >
                    {tag}
                  </span>
                </div>
              ))}
            </div>
          ) : null}

          <div
            data-editor-block="footer_logo"
            style={{
              width: "100%",
              ...computeBlockStyle(props.layout_overrides, "footer_logo"),
            }}
          >
            <BranchLogoLockup
              branch={{
                ...brand_props,
                name: brand_props.display_name,
                corporate_title: corporateTitle,
              }}
              tone={isNavyTheme ? "dark" : palette.logoTone}
              corporateTitle={corporateTitle}
              logoMaxHeight={106}
            />
          </div>
        </div>
      </SafeZone>
    </AbsoluteFill>
  );
};
