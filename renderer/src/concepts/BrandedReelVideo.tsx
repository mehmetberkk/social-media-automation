import React from "react";
import {
  AbsoluteFill,
  Audio,
  Img,
  OffthreadVideo,
  Sequence,
  interpolate,
  spring,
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

// Final VIP Brand DNA electric palette (templates/agency_poster_post/brand_dna.json)
const ELECTRIC_BLUE = "#001CA8";
const ELECTRIC_BLUE_MID = "#0022B8";
const ELECTRIC_BLUE_DEEP = "#000B4F";
const VIVID_YELLOW = "#FFDE00";
const FLAG_RED = "#E30613";
const CLEAN_WHITE = "#FFFFFF";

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
    return `radial-gradient(circle at 18% 18%, rgba(255, 255, 255, 0.34) 0%, rgba(255, 222, 0, 0) 48%), linear-gradient(165deg, ${VIVID_YELLOW} 0%, #FFE84D 52%, #F5CE00 100%)`;
  }
  if (palette.variant === "light") {
    return "linear-gradient(165deg, #FFFFFF 0%, #F7F8FA 56%, #E8EEF9 100%)";
  }
  return `radial-gradient(circle at 22% 18%, rgba(0, 36, 196, 0.68) 0%, rgba(0, 28, 168, 0) 52%), linear-gradient(162deg, ${ELECTRIC_BLUE} 0%, ${ELECTRIC_BLUE_MID} 38%, ${ELECTRIC_BLUE_DEEP} 100%)`;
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

  // Top title kinetic spring entrance + optional fade-out after 4 seconds
  const topTitleSpring = spring({
    frame,
    fps,
    config: { damping: 16, stiffness: 155, mass: 0.72 },
  });
  const topTitleTranslateY = interpolate(topTitleSpring, [0, 1], [-22, 0]);
  const topTitleScale = interpolate(topTitleSpring, [0, 1], [0.95, 1]);

  const hideStart = Math.min(Math.max(45, fps * 4), Math.max(45, mainDurationFrames - 18));
  const topTitleFade = autoHideTopTitle
    ? interpolate(frame, [0, 10, hideStart, hideStart + 18], [0, 1, 1, 0], {
        extrapolateLeft: "clamp",
        extrapolateRight: "clamp",
      })
    : enterOpacity;
  const topTitleOpacity = Math.min(1, topTitleFade);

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
            "linear-gradient(180deg, rgba(0, 11, 79, 0) 0%, rgba(0, 11, 79, 0.44) 38%, rgba(0, 11, 79, 0.82) 72%, rgba(0, 11, 79, 0.92) 100%)",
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
            height: 390,
            opacity: topTitleOpacity,
            background:
              "linear-gradient(180deg, rgba(0, 11, 79, 0.62) 0%, rgba(0, 11, 79, 0.26) 68%, rgba(0, 11, 79, 0) 100%)",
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
              background: `linear-gradient(90deg, ${VIVID_YELLOW} 0%, ${FLAG_RED} 100%)`,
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
              background: `linear-gradient(90deg, ${FLAG_RED} 0%, ${VIVID_YELLOW} 100%)`,
              zIndex: 12,
            }}
          />
        </>
      ) : null}

      {/* Top Topic Headline (2-line wrapping agency highlight strip with spring entrance) */}
      {showTopTitle && topTitleOpacity > 0.01 ? (
        <div
          style={{
            position: "absolute",
            top: SAFE_TOP,
            left: SAFE_LEFT,
            right: SAFE_RIGHT,
            display: "flex",
            flexDirection: "column",
            alignItems: "flex-start",
            gap: 8,
            zIndex: 10,
            opacity: topTitleOpacity,
            transform: `translateY(${topTitleTranslateY}px) scale(${topTitleScale})`,
            transformOrigin: "left top",
          }}
        >
          {/* Kırmızı/Sarı ince marka DNA aksan çubuğu */}
          <div
            style={{
              display: "inline-flex",
              alignItems: "center",
              gap: 6,
            }}
          >
            <span
              style={{
                display: "block",
                width: 44,
                height: 6,
                borderRadius: 2,
                backgroundColor: FLAG_RED,
              }}
            />
            <span
              style={{
                display: "block",
                width: 24,
                height: 6,
                borderRadius: 2,
                backgroundColor: VIVID_YELLOW,
              }}
            />
          </div>

          <div
            style={{
              display: "inline-flex",
              alignItems: "center",
              maxWidth: "100%",
              padding: "12px 24px 14px 22px",
              borderRadius: "4px 10px 10px 4px",
              backgroundColor: isFrameBand ? FLAG_RED : "rgba(0, 28, 168, 0.90)",
              borderLeft: `6px solid ${isFrameBand ? VIVID_YELLOW : FLAG_RED}`,
              boxShadow: "0 10px 28px rgba(0, 8, 42, 0.36)",
              boxSizing: "border-box",
            }}
          >
            <span
              style={{
                color: CLEAN_WHITE,
                fontFamily: LOCAL_FONT_STACK,
                fontSize: overlayTitle.length > 44 ? 27 : 31,
                fontWeight: 900,
                lineHeight: 1.18,
                letterSpacing: "-0.02em",
                textTransform: "uppercase",
                display: "-webkit-box",
                WebkitLineClamp: 2,
                WebkitBoxOrient: "vertical",
                overflow: "hidden",
                overflowWrap: "break-word",
                wordBreak: "break-word",
                whiteSpace: "normal",
                textShadow: "0 2px 10px rgba(0, 8, 42, 0.32)",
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
            backgroundColor: isFrameBand ? "rgba(0, 28, 168, 0.78)" : "transparent",
            borderLeft: isFrameBand ? `5px solid ${VIVID_YELLOW}` : "none",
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
                borderTop: "1px solid rgba(255, 255, 255, 0.32)",
                overflow: "hidden",
              }}
            >
              {contactSegments.map((seg, idx) => (
                <React.Fragment key={`${seg}-${idx}`}>
                  {idx > 0 ? (
                    <span
                      style={{
                        color: VIVID_YELLOW,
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
                      color: "rgba(255, 255, 255, 0.96)",
                      fontFamily: LOCAL_FONT_STACK,
                      fontSize: 21,
                      fontWeight: 600,
                      letterSpacing: 0.2,
                      whiteSpace: "nowrap",
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      textShadow: "0 2px 8px rgba(0, 8, 42, 0.45)",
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
  ctaText: string;
}> = ({ brandProps, palette, logoTone, baseFontFamily, ctaText }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const backdropOpacity = interpolate(frame, [0, 8], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  // Staggered kinetic spring choreography
  const barProgress = spring({
    frame,
    fps,
    config: { damping: 18, stiffness: 180, mass: 0.6 },
  });
  const logoProgress = spring({
    frame: Math.max(0, frame - 4),
    fps,
    config: { damping: 14, stiffness: 145, mass: 0.75 },
  });
  const ctaProgress = spring({
    frame: Math.max(0, frame - 10),
    fps,
    config: { damping: 13, stiffness: 155, mass: 0.72 },
  });
  const metaProgress = spring({
    frame: Math.max(0, frame - 16),
    fps,
    config: { damping: 16, stiffness: 140, mass: 0.75 },
  });

  const isNavy = palette.variant === "navy";
  const isYellow = palette.variant === "yellow";
  const phone = (brandProps.phone_primary || brandProps.phone || "").trim();
  const webUrl = (brandProps.application_url || "")
    .trim()
    .replace(/^https?:\/\//i, "")
    .replace(/^www\./i, "")
    .replace(/\/+$/, "");
  const district = [brandProps.district, brandProps.city]
    .map((v) => (v || "").trim())
    .filter(Boolean)
    .join(" / ");

  const mutedTextColor = isNavy
    ? "rgba(255, 255, 255, 0.90)"
    : "rgba(0, 28, 168, 0.86)";
  const ctaStripBg = isNavy ? FLAG_RED : ELECTRIC_BLUE;
  const ctaStripColor = CLEAN_WHITE;
  const phonePillBg = isNavy ? VIVID_YELLOW : ELECTRIC_BLUE;
  const phonePillColor = isNavy ? ELECTRIC_BLUE : CLEAN_WHITE;
  const cardSurfaceBg = isNavy
    ? "rgba(0, 11, 79, 0.56)"
    : isYellow
      ? "rgba(255, 255, 255, 0.88)"
      : "rgba(255, 255, 255, 0.94)";
  const cardBorderColor = isNavy
    ? "rgba(255, 222, 0, 0.42)"
    : "rgba(0, 28, 168, 0.22)";

  const logoY = interpolate(logoProgress, [0, 1], [34, 0]);
  const logoScale = interpolate(logoProgress, [0, 1], [0.92, 1]);
  const ctaY = interpolate(ctaProgress, [0, 1], [28, 0]);
  const ctaScale = interpolate(ctaProgress, [0, 1], [0.9, 1]);
  const metaY = interpolate(metaProgress, [0, 1], [22, 0]);

  return (
    <AbsoluteFill
      style={{
        background: getOutroBackdrop(palette),
        fontFamily: baseFontFamily,
        opacity: backdropOpacity,
        overflow: "hidden",
      }}
    >
      {/* Final VIP elektrik mavisi derinlik aksanları */}
      <div
        style={{
          position: "absolute",
          top: -120,
          left: -90,
          width: 480,
          height: 480,
          borderRadius: 999,
          background: isNavy
            ? "radial-gradient(circle, rgba(255, 222, 0, 0.18) 0%, rgba(255, 222, 0, 0) 70%)"
            : "radial-gradient(circle, rgba(227, 6, 19, 0.14) 0%, rgba(227, 6, 19, 0) 70%)",
          pointerEvents: "none",
        }}
      />
      <div
        style={{
          position: "absolute",
          top: 0,
          left: 0,
          right: 0,
          height: 12,
          background: `linear-gradient(90deg, ${FLAG_RED} 0%, ${VIVID_YELLOW} 100%)`,
          transform: `scaleX(${barProgress})`,
          transformOrigin: "left center",
          pointerEvents: "none",
        }}
      />

      {/* SafeZone içinde kademeli giriş yapan kinetik kapanış kartı */}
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
          textAlign: "center",
          boxSizing: "border-box",
        }}
      >
        <div
          style={{
            position: "relative",
            width: "100%",
            padding: "56px 40px 52px 40px",
            borderRadius: 28,
            backgroundColor: cardSurfaceBg,
            border: `2px solid ${cardBorderColor}`,
            boxShadow: isNavy
              ? "0 24px 64px rgba(0, 4, 32, 0.52)"
              : "0 20px 52px rgba(0, 28, 168, 0.16)",
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            justifyContent: "center",
            gap: 36,
            boxSizing: "border-box",
          }}
        >
          {/* Üst çift renkli elektrik sarı / bayrak kırmızı vurgu çubuğu */}
          <div
            style={{
              display: "flex",
              alignItems: "center",
              gap: 12,
              transform: `scaleX(${barProgress})`,
              opacity: barProgress,
            }}
          >
            <div
              style={{
                width: 92,
                height: 8,
                borderRadius: 999,
                backgroundColor: isNavy ? VIVID_YELLOW : FLAG_RED,
              }}
            />
            <div
              style={{
                width: 38,
                height: 8,
                borderRadius: 999,
                backgroundColor: isNavy ? FLAG_RED : ELECTRIC_BLUE,
              }}
            />
          </div>

          {/* 1. Kademe: Kurumsal Şube Logosu */}
          <div
            style={{
              opacity: logoProgress,
              transform: `translateY(${logoY}px) scale(${logoScale})`,
              width: "100%",
              display: "flex",
              justifyContent: "center",
            }}
          >
            <BranchLogoLockup
              branch={{
                ...brandProps,
                name: brandProps.display_name,
              }}
              tone={isYellow ? "dark" : logoTone}
              corporateTitle={brandProps.brand_tagline || undefined}
              logoMaxHeight={164}
              style={{ alignItems: "center" }}
            />
          </div>

          {/* 2. Kademe: Dinamik Aksiyon Çağrısı Vurgu Şeridi */}
          <div
            style={{
              opacity: ctaProgress,
              transform: `translateY(${ctaY}px) scale(${ctaScale}) rotate(-1.2deg)`,
              display: "inline-flex",
              alignItems: "center",
              justifyContent: "center",
              padding: "18px 42px",
              borderRadius: 8,
              backgroundColor: ctaStripBg,
              color: ctaStripColor,
              fontFamily: LOCAL_FONT_STACK,
              fontSize: 34,
              fontWeight: 900,
              letterSpacing: "0.02em",
              textTransform: "uppercase",
              boxShadow: "0 14px 34px rgba(0, 8, 42, 0.36)",
              maxWidth: "100%",
              boxSizing: "border-box",
            }}
          >
            {ctaText}
          </div>

          {/* 3. Kademe: Telefon, Web & İlçe Bilgileri */}
          <div
            style={{
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              gap: 16,
              marginTop: 4,
              maxWidth: "100%",
              opacity: metaProgress,
              transform: `translateY(${metaY}px)`,
            }}
          >
            {phone ? (
              <div
                style={{
                  padding: "18px 48px",
                  borderRadius: 999,
                  backgroundColor: phonePillBg,
                  color: phonePillColor,
                  fontFamily: OSWALD_FONT_STACK,
                  fontSize: 40,
                  fontWeight: 700,
                  letterSpacing: 1.2,
                  boxShadow: "0 14px 34px rgba(0, 8, 42, 0.30)",
                }}
              >
                {phone}
              </div>
            ) : null}

            {webUrl ? (
              <div
                style={{
                  color: isNavy ? CLEAN_WHITE : ELECTRIC_BLUE,
                  fontFamily: LOCAL_FONT_STACK,
                  fontSize: 28,
                  fontWeight: 700,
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
                  fontSize: 23,
                  fontWeight: 600,
                }}
              >
                {district}
              </div>
            ) : null}
          </div>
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
  ).slice(0, 72);

  const ctaText = (
    (text_fields?.cta_text || "").trim() ||
    getStringParam(shared_params, "cta_text").trim() ||
    "Ücretsiz Bilgi Al"
  ).slice(0, 42);

  const outroFrames = includeOutro
    ? Math.min(
        Math.round(getNumericParam(shared_params, "outro_duration_frames", fps * 2)),
        Math.max(0, durationInFrames - fps),
      )
    : 0;
  const mainDurationFrames = Math.max(1, durationInFrames - outroFrames);

  return (
    <AbsoluteFill style={{ backgroundColor: ELECTRIC_BLUE_DEEP, overflow: "hidden" }}>
      {audioSrc ? (
        <Audio
          src={audioSrc}
          volume={keepOriginalAudio && sourceVideoSrc ? 0.18 : 0.9}
        />
      ) : null}

      {/* Main video layer */}
      <Sequence from={0} durationInFrames={mainDurationFrames}>
        <AbsoluteFill style={{ backgroundColor: ELECTRIC_BLUE_DEEP, overflow: "hidden" }}>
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

      {/* Optional 2-second kinetic corporate Outro card */}
      {includeOutro && outroFrames > 0 ? (
        <Sequence from={mainDurationFrames} durationInFrames={outroFrames}>
          <OutroCardScene
            brandProps={brand_props}
            palette={palette}
            logoTone={resolvedLogoTone}
            baseFontFamily={baseFontFamily}
            ctaText={ctaText}
          />
        </Sequence>
      ) : null}
    </AbsoluteFill>
  );
};
