import React from "react";
import { AbsoluteFill, Img } from "remotion";
import { SafeZone } from "../shared/SafeZone";
import {
  computeBlockStyle,
  computePhotoCropStyle,
} from "../shared/layoutOverrides";
import { useResolvedAssetSrc } from "../shared/resolveAssetSrc";
import {
  ConceptRenderProps,
  FONT_STACK,
  getBoolParam,
  getStringParam,
} from "../types";

export const BrandOverlayPost: React.FC<ConceptRenderProps> = ({
  shared_params,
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
  const backgroundTone =
    getStringParam(shared_params, "background_tone", "dark") === "light"
      ? "light"
      : "dark";
  const showPhones = getBoolParam(shared_params, "show_phones", true);
  const showUrl = getBoolParam(shared_params, "show_url", true);
  const logoPosition = getStringParam(shared_params, "logo_position", "bottom_center");

  const primaryColor = brand_props.primary_color || "#1E3A8A";
  const secondaryColor = brand_props.secondary_color || "#F59E0B";
  const isLight = backgroundTone === "light";

  const chosenLogoPath =
    isLight && brand_props.logo_dark_path
      ? brand_props.logo_dark_path
      : brand_props.logo_path;
  const logoSrc = useResolvedAssetSrc(chosenLogoPath);

  const phone1 = (brand_props.phone_primary || brand_props.phone || "").trim();
  const phone2 = (brand_props.phone_secondary || "").trim();
  const appUrl = (brand_props.application_url || "").trim();
  const displayName = (brand_props.display_name || "").trim();

  const logoAlign =
    logoPosition === "bottom_left"
      ? "flex-start"
      : logoPosition === "bottom_right"
        ? "flex-end"
        : "center";

  const cardBg = isLight ? "rgba(255, 255, 255, 0.92)" : "rgba(15, 23, 42, 0.86)";
  const cardBorder = isLight
    ? "2px solid rgba(15, 23, 42, 0.14)"
    : "2px solid rgba(255, 255, 255, 0.2)";
  const cardText = isLight ? "#0F172A" : "#FFFFFF";
  const hasPhones = Boolean(showPhones && (phone1 || phone2));
  const hasUrl = Boolean(showUrl && appUrl);

  return (
    <AbsoluteFill
      style={{
        background: `linear-gradient(155deg, ${primaryColor} 0%, #0F172A 65%, ${secondaryColor} 100%)`,
        fontFamily: brand_props.font_family || FONT_STACK,
        overflow: "hidden",
      }}
    >
      {baseImageSrc ? (
        <Img
          src={baseImageSrc}
          style={{
            position: "absolute",
            inset: 0,
            width: "100%",
            height: "100%",
            objectFit: "cover",
            ...photoCropStyle,
          }}
        />
      ) : null}

      <AbsoluteFill
        style={{
          background: isLight
            ? "linear-gradient(180deg, rgba(255,255,255,0) 58%, rgba(248,250,252,0.88) 100%)"
            : "linear-gradient(180deg, rgba(15,23,42,0) 55%, rgba(15,23,42,0.88) 100%)",
        }}
      />

      <SafeZone
        format="post"
        style={{
          justifyContent: "flex-end",
          gap: 18,
        }}
      >
        {(hasPhones || hasUrl) ? (
          <div
            data-editor-block="media_block"
            style={{
              width: "100%",
              display: "flex",
              flexDirection: "column",
              gap: 18,
              ...computeBlockStyle(layout_overrides, "media_block"),
            }}
          >
        {hasPhones ? (
          <div
            style={{
              display: "flex",
              gap: 16,
              width: "100%",
              justifyContent: "center",
            }}
          >
            {phone1 ? (
              <div
                style={{
                  flex: 1,
                  backgroundColor: cardBg,
                  border: cardBorder,
                  borderRadius: 16,
                  padding: "16px 22px",
                  display: "flex",
                  flexDirection: "column",
                  alignItems: "center",
                  justifyContent: "center",
                  gap: 4,
                  boxSizing: "border-box",
                }}
              >
                <span
                  style={{
                    fontSize: 16,
                    fontWeight: 700,
                    color: secondaryColor,
                    letterSpacing: 1,
                    textTransform: "uppercase",
                  }}
                >
                  İletişim {phone2 ? "1" : ""}
                </span>
                <span
                  style={{
                    fontSize: 28,
                    fontWeight: 800,
                    color: cardText,
                    whiteSpace: "nowrap",
                  }}
                >
                  {phone1}
                </span>
              </div>
            ) : null}

            {phone2 ? (
              <div
                style={{
                  flex: 1,
                  backgroundColor: cardBg,
                  border: cardBorder,
                  borderRadius: 16,
                  padding: "16px 22px",
                  display: "flex",
                  flexDirection: "column",
                  alignItems: "center",
                  justifyContent: "center",
                  gap: 4,
                  boxSizing: "border-box",
                }}
              >
                <span
                  style={{
                    fontSize: 16,
                    fontWeight: 700,
                    color: secondaryColor,
                    letterSpacing: 1,
                    textTransform: "uppercase",
                  }}
                >
                  İletişim 2
                </span>
                <span
                  style={{
                    fontSize: 28,
                    fontWeight: 800,
                    color: cardText,
                    whiteSpace: "nowrap",
                  }}
                >
                  {phone2}
                </span>
              </div>
            ) : null}
          </div>
        ) : null}

        {hasUrl ? (
          <div
            style={{
              width: "100%",
              backgroundColor: primaryColor,
              color: "#FFFFFF",
              borderRadius: 14,
              padding: "14px 24px",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              fontSize: appUrl.length > 48 ? 20 : 24,
              fontWeight: 700,
              letterSpacing: 0.3,
              overflow: "hidden",
              textOverflow: "ellipsis",
              whiteSpace: "nowrap",
              boxSizing: "border-box",
            }}
          >
            {appUrl}
          </div>
        ) : null}
          </div>
        ) : null}

        <div
          data-editor-block="footer_logo"
          style={{
            width: "100%",
            display: "flex",
            justifyContent: logoAlign,
            alignItems: "center",
            ...computeBlockStyle(layout_overrides, "footer_logo"),
          }}
        >
          <div
            style={{
              backgroundColor: cardBg,
              border: cardBorder,
              borderRadius: 20,
              padding: "14px 24px",
              display: "flex",
              alignItems: "center",
              gap: 16,
              maxWidth: "100%",
              boxSizing: "border-box",
            }}
          >
            {logoSrc ? (
              <Img
                src={logoSrc}
                style={{
                  height: 64,
                  maxWidth: 220,
                  objectFit: "contain",
                  flexShrink: 0,
                }}
              />
            ) : (
              <div
                style={{
                  width: 54,
                  height: 54,
                  borderRadius: 12,
                  backgroundColor: primaryColor,
                  color: "#FFFFFF",
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  fontWeight: 800,
                  fontSize: 22,
                  flexShrink: 0,
                }}
              >
                {(displayName.slice(0, 2) || "ŞB").toUpperCase()}
              </div>
            )}
            <span
              style={{
                color: cardText,
                fontSize: displayName.length > 36 ? 20 : 25,
                fontWeight: 800,
                lineHeight: 1.2,
                overflowWrap: "anywhere",
                wordBreak: "break-word",
              }}
            >
              {displayName}
            </span>
          </div>
        </div>
      </SafeZone>
    </AbsoluteFill>
  );
};
