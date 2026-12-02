import React from "react";
import { AbsoluteFill, Img } from "remotion";
import { BranchFooter } from "../shared/BranchFooter";
import { SafeZone } from "../shared/SafeZone";
import {
  ConceptRenderProps,
  FONT_STACK,
  getStringParam,
  resolveMediaSrc,
} from "../types";

export const EditorialCardPost: React.FC<ConceptRenderProps> = ({
  shared_params,
  text_fields,
  brand_props,
}) => {
  const cardMode = getStringParam(shared_params, "card_mode", "motivation");
  const backgroundTone =
    getStringParam(shared_params, "background_tone", "dark") === "light"
      ? "light"
      : "dark";
  const dateBadge = getStringParam(shared_params, "date_badge").trim();
  const bgAssetSrc = resolveMediaSrc(
    getStringParam(shared_params, "background_asset_path")
  );

  const headline = (text_fields.headline || "").trim();
  const subheadline = (text_fields.subheadline || "").trim();
  const bodyOrQuote = (text_fields.body_or_quote || "").trim();
  const quoteAuthor = (text_fields.quote_author || "").trim();
  const pillTagsRaw = (text_fields.pill_tags || "").trim();
  const pillTags = pillTagsRaw
    ? pillTagsRaw
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean)
        .slice(0, 5)
    : [];

  const primaryColor = brand_props.primary_color || "#1E3A8A";
  const secondaryColor = brand_props.secondary_color || "#F59E0B";
  const isLight = backgroundTone === "light";

  const modeLabel =
    cardMode === "special_day"
      ? "ÖZEL GÜN"
      : cardMode === "awareness"
        ? "REHBERLİK"
        : "MOTİVASYON";

  const baseGradient = isLight
    ? `linear-gradient(155deg, #F8FAFC 0%, #E2E8F0 65%, ${secondaryColor}33 100%)`
    : `linear-gradient(155deg, #0B132B 0%, ${primaryColor} 65%, #1E293B 100%)`;

  const mainTextColor = isLight ? "#0F172A" : "#FFFFFF";
  const subTextColor = isLight ? "#334155" : "rgba(255, 255, 255, 0.86)";
  const quoteCardBg = isLight
    ? "rgba(255, 255, 255, 0.9)"
    : "rgba(15, 23, 42, 0.68)";
  const quoteBorder = isLight
    ? `2px solid ${primaryColor}33`
    : "2px solid rgba(255, 255, 255, 0.16)";

  const headlineFontSize =
    headline.length > 36 ? 48 : headline.length > 24 ? 56 : 64;
  const bodyFontSize =
    bodyOrQuote.length > 130 ? 30 : bodyOrQuote.length > 90 ? 34 : 40;

  return (
    <AbsoluteFill
      style={{
        background: baseGradient,
        fontFamily: brand_props.font_family || FONT_STACK,
      }}
    >
      {bgAssetSrc ? (
        <Img
          src={bgAssetSrc}
          style={{
            position: "absolute",
            inset: 0,
            width: "100%",
            height: "100%",
            objectFit: "cover",
          }}
        />
      ) : null}

      <AbsoluteFill
        style={{
          background: bgAssetSrc
            ? isLight
              ? "rgba(248, 250, 252, 0.78)"
              : "rgba(11, 19, 43, 0.72)"
            : "transparent",
        }}
      />

      <SafeZone
        format="post"
        style={{
          justifyContent: "space-between",
          gap: 24,
        }}
      >
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            gap: 16,
          }}
        >
          <div
            style={{
              padding: "10px 22px",
              borderRadius: 999,
              backgroundColor: secondaryColor,
              color: "#0F172A",
              fontSize: 20,
              fontWeight: 800,
              letterSpacing: 1.2,
            }}
          >
            {modeLabel}
          </div>

          {dateBadge ? (
            <div
              style={{
                padding: "10px 22px",
                borderRadius: 999,
                backgroundColor: isLight ? primaryColor : "rgba(255,255,255,0.16)",
                color: "#FFFFFF",
                fontSize: 22,
                fontWeight: 700,
                maxWidth: 360,
                overflow: "hidden",
                textOverflow: "ellipsis",
                whiteSpace: "nowrap",
              }}
            >
              {dateBadge}
            </div>
          ) : null}
        </div>

        <div
          style={{
            flex: 1,
            display: "flex",
            flexDirection: "column",
            justifyContent: "center",
            gap: 24,
            minHeight: 0,
          }}
        >
          <div
            style={{
              color: mainTextColor,
              fontSize: headlineFontSize,
              fontWeight: 900,
              lineHeight: 1.12,
              overflowWrap: "anywhere",
              wordBreak: "break-word",
            }}
          >
            {headline}
          </div>

          {subheadline ? (
            <div
              style={{
                color: subTextColor,
                fontSize: 30,
                fontWeight: 600,
                lineHeight: 1.28,
                overflowWrap: "anywhere",
                wordBreak: "break-word",
              }}
            >
              {subheadline}
            </div>
          ) : null}

          <div
            style={{
              backgroundColor: quoteCardBg,
              border: quoteBorder,
              borderLeft: `10px solid ${secondaryColor}`,
              borderRadius: 24,
              padding: "32px 34px",
              display: "flex",
              flexDirection: "column",
              gap: 16,
              boxSizing: "border-box",
            }}
          >
            <div
              style={{
                color: mainTextColor,
                fontSize: bodyFontSize,
                fontWeight: 600,
                lineHeight: 1.38,
                overflowWrap: "anywhere",
                wordBreak: "break-word",
              }}
            >
              {bodyOrQuote}
            </div>

            {quoteAuthor ? (
              <div
                style={{
                  color: secondaryColor,
                  fontSize: 24,
                  fontWeight: 800,
                  textAlign: "right",
                  overflowWrap: "anywhere",
                  wordBreak: "break-word",
                }}
              >
                — {quoteAuthor}
              </div>
            ) : null}
          </div>

          {pillTags.length > 0 ? (
            <div
              style={{
                display: "flex",
                flexWrap: "wrap",
                gap: 10,
              }}
            >
              {pillTags.map((tag, idx) => (
                <span
                  key={`${tag}-${idx}`}
                  style={{
                    padding: "8px 18px",
                    borderRadius: 999,
                    backgroundColor: isLight
                      ? "rgba(15, 23, 42, 0.08)"
                      : "rgba(255, 255, 255, 0.14)",
                    color: mainTextColor,
                    fontSize: 20,
                    fontWeight: 700,
                  }}
                >
                  {tag}
                </span>
              ))}
            </div>
          ) : null}
        </div>

        <BranchFooter brand={brand_props} backgroundTone={backgroundTone} />
      </SafeZone>
    </AbsoluteFill>
  );
};
