import React from "react";
import {
  AbsoluteFill,
  Audio,
  Img,
  OffthreadVideo,
  Sequence,
  interpolate,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { BranchLogoLockup } from "../shared/BranchLogoLockup";
import { LOCAL_FONT_STACK, OSWALD_FONT_STACK, resolveFontFamily } from "../shared/fonts";
import { ThemeVariant } from "../shared/layoutOverrides";
import { useResolvedAssetSrc } from "../shared/resolveAssetSrc";
import { getThemePalette, ThemePalette } from "../shared/themePalette";
import {
  BrandProps,
  ConceptRenderProps,
  getBoolParam,
  getStringParam,
  resolveMediaSrc,
} from "../types";

// Instagram Reels UI safe area
const SAFE_TOP = 220;
const SAFE_BOTTOM = 420;
const SAFE_LEFT = 60;
const SAFE_RIGHT = 140;

const NAVY = "#071A52";
const YELLOW = "#FFD400";
const RED = "#D91E2A";

export type ReelOverlayStyle =
  | "minimal_bottom"
  | "top_title_and_bottom"
  | "frame_band";

function resolveOverlayStyle(raw: string): ReelOverlayStyle {
  if (raw === "top_title_and_bottom" || raw === "frame_band") {
    return raw;
  }
  return "minimal_bottom";
}

function getNumericParam(
  params: Record<string, unknown> | undefined,
  key: string,
  fallback: number,
): number {
  const value = params?.[key];
  if (typeof value === "number" && Number.isFinite(value)) {
    return value;
  }
  if (typeof value === "string" && value.trim()) {
    const parsed = Number(value);
    if (Number.isFinite(parsed)) {
      return parsed;
    }
  }
  return fallback;
}

function isThemeVariant(value: unknown): value is ThemeVariant {
  return value === "navy" || value === "yellow" || value === "light";
}

function resolveOverlayDefaultsObject(
  sharedParams: Record<string, unknown> | undefined,
): Record<string, unknown> | undefined {
  const raw = sharedParams?.overlay_defaults;
  if (typeof raw === "object" && raw !== null && !Array.isArray(raw)) {
    return raw as Record<string, unknown>;
  }
  return undefined;
}

function resolveStringWithOverlayDefaults(
  sharedParams: Record<string, unknown> | undefined,
  overlayDefaults: Record<string, unknown> | undefined,
  key: string,
  fallback: string,
): string {
  const explicit = getStringParam(sharedParams, key).trim();
  if (explicit) {
    return explicit;
  }
  const fromDefaults = getStringParam(overlayDefaults, key).trim();
  if (fromDefaults) {
    return fromDefaults;
  }
  return fallback;
}

function resolveBoolWithOverlayDefaults(
  sharedParams: Record<string, unknown> | undefined,
  overlayDefaults: Record<string, unknown> | undefined,
  key: string,
  fallback: boolean,
): boolean {
  const explicit = sharedParams?.[key];
  if (typeof explicit === "boolean") {
    return explicit;
  }
  if (typeof explicit === "string" && explicit.trim() !== "") {
    return getBoolParam(sharedParams, key, fallback);
  }
  const fromDefaults = overlayDefaults?.[key];
  if (typeof fromDefaults === "boolean") {
    return fromDefaults;
  }
  if (typeof fromDefaults === "string" && fromDefaults.trim() !== "") {
    return getBoolParam(overlayDefaults, key, fallback);
  }
  return fallback;
}

function getOutroBackdrop(palette: ThemePalette): string {
  if (palette.variant === "yellow") {
    return "linear-gradient(165deg, #FFD400 0%, #FFE66D 54%, #F2C200 100%)";
  }
  if (palette.variant === "light") {
    return "linear-gradient(165deg, #F8FAFC 0%, #E8EEF7 56%, #DCE5F4 100%)";
  }
  return "linear-gradient(165deg, #071A52 0%, #0D2973 58%, #040E30 100%)";
}

const OverlayLayer: React.FC<{
  brandProps: BrandProps;
  overlayStyle: ReelOverlayStyle;
  overlayTitle: string;
  autoHideTopTitle: boolean;
  mainDurationFrames: number;
  baseFontFamily: string;
  logoTone: "light" | "dark";
}> = ({
  brandProps,
  overlayStyle,
  overlayTitle,
  autoHideTopTitle,
  mainDurationFrames,
  baseFontFamily,
  logoTone,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const enterOpacity = interpolate(frame, [0, 12], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const enterY = interpolate(frame, [0, 14], [14, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  // Top title visibility: optional fade-out after 4 seconds so video stays unobstructed
  const hideStart = Math.min(Math.max(45, fps * 4), Math.max(45, mainDurationFrames - 18));
  const topTitleOpacity = autoHideTopTitle
    ? interpolate(frame, [0, 12, hideStart, hideStart + 18], [0, 1, 1, 0], {
        extrapolateLeft: "clamp",
        extrapolateRight: "clamp",
      })
    : enterOpacity;

  const showTopTitle =
    Boolean(overlayTitle) &&
    (overlayStyle === "top_title_and_bottom" || overlayStyle === "frame_band");
  const isFrameBand = overlayStyle === "frame_band";

  const phone = (brandProps.phone_primary || brandProps.phone || "").trim();
  const district = [brandProps.district, brandProps.city]
    .map((v) => (v || "").trim())
    .filter(Boolean)
    .join(" / ");
  const contactSegments = [phone, district].filter(Boolean);

  return (
    <AbsoluteFill style={{ pointerEvents: "none", fontFamily: baseFontFamily }}>
      {/* Soft bottom gradient scrim — center face area stays 100% open */}
      <div
        style={{
          position: "absolute",
          left: 0,
          right: 0,
          bottom: 0,
          height: isFrameBand ? 680 : 620,
          background:
            "linear-gradient(180deg, rgba(4, 12, 36, 0) 0%, rgba(4, 12, 36, 0.42) 38%, rgba(4, 12, 36, 0.80) 72%, rgba(4, 12, 36, 0.90) 100%)",
          zIndex: 5,
        }}
      />

      {/* Optional subtle top scrim ONLY when top title is visible */}
      {showTopTitle && topTitleOpacity > 0.01 ? (
        <div
          style={{
            position: "absolute",
            left: 0,
            right: 0,
            top: 0,
            height: 360,
            opacity: topTitleOpacity,
            background:
              "linear-gradient(180deg, rgba(4, 12, 36, 0.56) 0%, rgba(4, 12, 36, 0.24) 68%, rgba(4, 12, 36, 0) 100%)",
            zIndex: 5,
          }}
        />
      ) : null}

      {/* Frame Band accent strips strictly subtle along outer frame edges */}
      {isFrameBand ? (
        <>
          <div
            style={{
              position: "absolute",
              top: 0,
              left: 0,
              right: 0,
              height: 10,
              background: `linear-gradient(90deg, ${YELLOW} 0%, ${RED} 100%)`,
              zIndex: 12,
            }}
          />
          <div
            style={{
              position: "absolute",
              bottom: 0,
              left: 0,
              right: 0,
              height: 10,
              background: `linear-gradient(90deg, ${RED} 0%, ${YELLOW} 100%)`,
              zIndex: 12,
            }}
          />
        </>
      ) : null}

      {/* Top Topic Badge (below top 220px SafeZone, slim & unobtrusive) */}
      {showTopTitle && topTitleOpacity > 0.01 ? (
        <div
          style={{
            position: "absolute",
            top: SAFE_TOP,
            left: SAFE_LEFT,
            right: SAFE_RIGHT,
            display: "flex",
            justifyContent: "flex-start",
            zIndex: 10,
            opacity: topTitleOpacity,
          }}
        >
          <div
            style={{
              display: "inline-flex",
              alignItems: "center",
              gap: 12,
              maxWidth: "100%",
              padding: "10px 22px",
              borderRadius: "4px 12px 12px 4px",
              backgroundColor: "rgba(7, 26, 82, 0.78)",
              borderLeft: `4px solid ${YELLOW}`,
              backdropFilter: "blur(6px)",
              boxShadow: "0 8px 24px rgba(0, 0, 0, 0.28)",
            }}
          >
            <span
              style={{
                color: "#FFFFFF",
                fontFamily: LOCAL_FONT_STACK,
                fontSize: overlayTitle.length > 42 ? 23 : 27,
                fontWeight: 700,
                lineHeight: 1.2,
                letterSpacing: -0.2,
                overflow: "hidden",
                textOverflow: "ellipsis",
                whiteSpace: "nowrap",
              }}
            >
              {overlayTitle}
            </span>
          </div>
        </div>
      ) : null}

      {/* Bottom Corporate Overlay (above bottom 420px, right of left 60px, left of right 140px) */}
      <div
        style={{
          position: "absolute",
          bottom: SAFE_BOTTOM,
          left: SAFE_LEFT,
          right: SAFE_RIGHT,
          zIndex: 10,
          display: "flex",
          flexDirection: "column",
          alignItems: "flex-start",
          gap: 14,
          opacity: enterOpacity,
          transform: `translateY(${enterY}px)`,
        }}
      >
        <div
          style={{
            display: "flex",
            flexDirection: "column",
            alignItems: "flex-start",
            gap: 12,
            width: "100%",
            padding: isFrameBand ? "18px 22px" : "4px 0",
            borderRadius: isFrameBand ? 18 : 0,
            backgroundColor: isFrameBand ? "rgba(7, 26, 82, 0.72)" : "transparent",
            borderLeft: isFrameBand ? `4px solid ${YELLOW}` : "none",
            boxSizing: "border-box",
          }}
        >
          <BranchLogoLockup
            branch={{
              ...brandProps,
              name: brandProps.display_name,
            }}
            tone={logoTone === "dark" ? "light" : logoTone}
            compact
            logoMaxHeight={76}
            style={{ alignItems: "flex-start", width: "auto" }}
          />

          {contactSegments.length > 0 ? (
            <div
              style={{
                display: "inline-flex",
                alignItems: "center",
                flexWrap: "nowrap",
                gap: 10,
                maxWidth: "100%",
                paddingTop: 10,
                paddingRight: 8,
                borderTop: "1px solid rgba(255, 255, 255, 0.28)",
                overflow: "hidden",
              }}
            >
              {contactSegments.map((seg, idx) => (
                <React.Fragment key={`${seg}-${idx}`}>
                  {idx > 0 ? (
                    <span
                      style={{
                        color: YELLOW,
                        fontSize: 20,
                        fontWeight: 700,
                        lineHeight: 1,
                        flexShrink: 0,
                      }}
                    >
                      ·
                    </span>
                  ) : null}
                  <span
                    style={{
                      color: "rgba(255, 255, 255, 0.94)",
                      fontFamily: LOCAL_FONT_STACK,
                      fontSize: 21,
                      fontWeight: 600,
                      letterSpacing: 0.2,
                      whiteSpace: "nowrap",
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      textShadow: "0 2px 8px rgba(0, 0, 0, 0.45)",
                    }}
                  >
                    {seg}
                  </span>
                </React.Fragment>
              ))}
            </div>
          ) : null}
        </div>
      </div>
    </AbsoluteFill>
  );
};

const OutroCardScene: React.FC<{
  brandProps: BrandProps;
  palette: ThemePalette;
  logoTone: "light" | "dark";
  baseFontFamily: string;
}> = ({ brandProps, palette, logoTone, baseFontFamily }) => {
  const frame = useCurrentFrame();
  const opacity = interpolate(frame, [0, 12], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const scale = interpolate(frame, [0, 16], [0.94, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  const isNavy = palette.variant === "navy";
  const isYellow = palette.variant === "yellow";
  const phone = (brandProps.phone_primary || brandProps.phone || "").trim();
  const webUrl = (brandProps.application_url || "").trim();
  const district = [brandProps.district, brandProps.city]
    .map((v) => (v || "").trim())
    .filter(Boolean)
    .join(" / ");

  const accentColor = isNavy ? YELLOW : RED;
  const mutedTextColor = isNavy
    ? "rgba(255, 255, 255, 0.86)"
    : "rgba(7, 26, 82, 0.84)";
  const phonePillBg = isNavy ? YELLOW : NAVY;
  const phonePillColor = isNavy ? NAVY : "#FFFFFF";

  return (
    <AbsoluteFill
      style={{
        background: getOutroBackdrop(palette),
        fontFamily: baseFontFamily,
        opacity,
      }}
    >
      {/* Clean subtle geometric frame accent */}
      <div
        style={{
          position: "absolute",
          inset: 0,
          paddingTop: 220,
          paddingBottom: 420,
          paddingLeft: 60,
          paddingRight: 140,
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          justifyContent: "center",
          gap: 32,
          textAlign: "center",
          transform: `scale(${scale})`,
          boxSizing: "border-box",
        }}
      >
        <div
          style={{
            width: 72,
            height: 4,
            borderRadius: 999,
            backgroundColor: accentColor,
          }}
        />

        <BranchLogoLockup
          branch={{
            ...brandProps,
            name: brandProps.display_name,
          }}
          tone={isYellow ? "dark" : logoTone}
          corporateTitle={brandProps.brand_tagline || undefined}
          logoMaxHeight={148}
          style={{ alignItems: "center" }}
        />

        <div
          style={{
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            gap: 16,
            marginTop: 8,
            maxWidth: "100%",
          }}
        >
          {phone ? (
            <div
              style={{
                padding: "16px 38px",
                borderRadius: 999,
                backgroundColor: phonePillBg,
                color: phonePillColor,
                fontFamily: OSWALD_FONT_STACK,
                fontSize: 34,
                fontWeight: 700,
                letterSpacing: 1.0,
                boxShadow: "0 12px 30px rgba(4, 12, 42, 0.25)",
              }}
            >
              {phone}
            </div>
          ) : null}

          {webUrl ? (
            <div
              style={{
                color: isNavy ? "#FFFFFF" : NAVY,
                fontFamily: LOCAL_FONT_STACK,
                fontSize: 26,
                fontWeight: 600,
                letterSpacing: 0.3,
              }}
            >
              {webUrl}
            </div>
          ) : null}

          {district ? (
            <div
              style={{
                color: mutedTextColor,
                fontFamily: LOCAL_FONT_STACK,
                fontSize: 21,
                fontWeight: 500,
              }}
            >
              {district}
            </div>
          ) : null}
        </div>
      </div>
    </AbsoluteFill>
  );
};

export const BrandedReelVideo: React.FC<ConceptRenderProps> = ({
  shared_params,
  text_fields,
  brand_props,
  background_image,
  layout_overrides,
}) => {
  const { durationInFrames, fps } = useVideoConfig();
  const overrides = layout_overrides ?? null;
  const overlayDefaults = resolveOverlayDefaultsObject(shared_params);
  const themeVariant: ThemeVariant = isThemeVariant(overrides?.themeVariant)
    ? overrides.themeVariant
    : isThemeVariant(shared_params?.theme_variant)
      ? shared_params.theme_variant
      : isThemeVariant(overlayDefaults?.theme_variant)
        ? overlayDefaults.theme_variant
        : "navy";
  const palette = getThemePalette(themeVariant);
  const baseFontFamily = resolveFontFamily(brand_props.font_family);
  const resolvedLogoTone: "light" | "dark" =
    overrides?.logoTone === "light" || overrides?.logoTone === "dark"
      ? overrides.logoTone
      : palette.logoTone;

  const overlayStyle = resolveOverlayStyle(
    resolveStringWithOverlayDefaults(
      shared_params,
      overlayDefaults,
      "overlay_style",
      "minimal_bottom",
    ),
  );
  const includeOutro = resolveBoolWithOverlayDefaults(
    shared_params,
    overlayDefaults,
    "include_outro",
    true,
  );
  const keepOriginalAudio = resolveBoolWithOverlayDefaults(
    shared_params,
    overlayDefaults,
    "keep_original_audio",
    true,
  );
  const autoHideTopTitle = resolveBoolWithOverlayDefaults(
    shared_params,
    overlayDefaults,
    "auto_hide_top_title",
    true,
  );

  const rawSourceVideo = getStringParam(shared_params, "source_video_path");
  const sourceVideoSrc = resolveMediaSrc(rawSourceVideo || undefined);

  const rawFallbackBg =
    (typeof background_image === "string" && background_image.trim()
      ? background_image.trim()
      : "") ||
    getStringParam(shared_params, "background_image") ||
    getStringParam(shared_params, "background_asset_path");
  const fallbackBgSrc = useResolvedAssetSrc(rawFallbackBg || undefined);

  const audioSrc = resolveMediaSrc(getStringParam(shared_params, "audio_path"));

  const overlayTitle = (
    (text_fields?.overlay_title || "").trim() ||
    (text_fields?.intro_banner_text || "").trim()
  ).slice(0, 60);

  const outroFrames = includeOutro
    ? Math.min(
        Math.round(getNumericParam(shared_params, "outro_duration_frames", fps * 2)),
        Math.max(0, durationInFrames - fps),
      )
    : 0;
  const mainDurationFrames = Math.max(1, durationInFrames - outroFrames);

  return (
    <AbsoluteFill style={{ backgroundColor: NAVY, overflow: "hidden" }}>
      {audioSrc ? (
        <Audio
          src={audioSrc}
          volume={keepOriginalAudio && sourceVideoSrc ? 0.18 : 0.9}
        />
      ) : null}

      {/* Main video layer */}
      <Sequence from={0} durationInFrames={mainDurationFrames}>
        <AbsoluteFill style={{ backgroundColor: NAVY, overflow: "hidden" }}>
          {sourceVideoSrc ? (
            <OffthreadVideo
              src={sourceVideoSrc}
              muted={!keepOriginalAudio}
              style={{
                width: 1080,
                height: 1920,
                objectFit: "cover",
                objectPosition: "center center",
              }}
            />
          ) : fallbackBgSrc ? (
            <Img
              src={fallbackBgSrc}
              style={{
                width: 1080,
                height: 1920,
                objectFit: "cover",
                objectPosition: "center center",
              }}
            />
          ) : (
            <AbsoluteFill
              style={{
                background: getOutroBackdrop(palette),
              }}
            />
          )}

          <OverlayLayer
            brandProps={brand_props}
            overlayStyle={overlayStyle}
            overlayTitle={overlayTitle}
            autoHideTopTitle={autoHideTopTitle}
            mainDurationFrames={mainDurationFrames}
            baseFontFamily={baseFontFamily}
            logoTone="light"
          />
        </AbsoluteFill>
      </Sequence>

      {/* Optional 2-second corporate Outro card */}
      {includeOutro && outroFrames > 0 ? (
        <Sequence from={mainDurationFrames} durationInFrames={outroFrames}>
          <OutroCardScene
            brandProps={brand_props}
            palette={palette}
            logoTone={resolvedLogoTone}
            baseFontFamily={baseFontFamily}
          />
        </Sequence>
      ) : null}
    </AbsoluteFill>
  );
};
