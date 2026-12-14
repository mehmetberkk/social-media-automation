import React from "react";
import {
  AbsoluteFill,
  Audio,
  Img,
  Sequence,
  Video,
  interpolate,
  useCurrentFrame,
} from "remotion";
import { BranchLogoLockup } from "../shared/BranchLogoLockup";
import { SafeZone } from "../shared/SafeZone";
import {
  CAVEAT_FONT_STACK,
  OSWALD_FONT_STACK,
  resolveFontFamily,
} from "../shared/fonts";
import {
  OverlayMode,
  resolveFontPreset,
  resolveThemeVariant,
} from "../shared/layoutOverrides";
import { useResolvedAssetSrc } from "../shared/resolveAssetSrc";
import { getThemePalette, ThemePalette } from "../shared/themePalette";
import {
  BrandProps,
  ConceptRenderProps,
  getStringParam,
  resolveMediaSrc,
} from "../types";

// Instagram Reels UI safe area (top 220px, bottom 420px, left 60px, right 140px)
const REELS_SAFE_ZONE_STYLE: React.CSSProperties = {
  zIndex: 10,
  paddingTop: 220,
  paddingBottom: 420,
  paddingLeft: 60,
  paddingRight: 140,
};

const NAVY_BG = "#071A52";
const YELLOW_ACCENT = "#FFD400";
const RED_ACCENT = "#D91E2A";

function parseMediaList(raw: unknown): string[] {
  if (Array.isArray(raw)) {
    return raw.filter(
      (item): item is string =>
        typeof item === "string" && item.trim().length > 0
    );
  }
  if (typeof raw === "string" && raw.trim()) {
    try {
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed)) {
        return parsed.filter(
          (item): item is string =>
            typeof item === "string" && item.trim().length > 0
        );
      }
    } catch {
      return [raw.trim()];
    }
  }
  return [];
}

function isVideoPath(path: string): boolean {
  const lower = path.toLowerCase();
  return (
    lower.endsWith(".mp4") ||
    lower.endsWith(".mov") ||
    lower.endsWith(".webm")
  );
}

function getThemeBackdropGradient(palette: ThemePalette): string {
  if (palette.variant === "yellow") {
    return "linear-gradient(160deg, #FFD400 0%, #FFE45E 55%, #F2C200 100%)";
  }
  if (palette.variant === "light") {
    return "linear-gradient(160deg, #F6F8FC 0%, #E6ECF7 55%, #D9E2F2 100%)";
  }
  return "linear-gradient(160deg, #071A52 0%, #0E2B7A 58%, #040E30 100%)";
}

function getScrimGradient(
  palette: ThemePalette,
  overlayMode: OverlayMode,
  hasPhoto: boolean
): string {
  if (!hasPhoto) {
    return "none";
  }
  if (overlayMode === "clean") {
    if (palette.variant === "yellow") {
      return "linear-gradient(180deg, rgba(255,212,0,0.22) 0%, rgba(7,26,82,0.16) 50%, rgba(7,26,82,0.48) 100%)";
    }
    if (palette.variant === "light") {
      return "linear-gradient(180deg, rgba(246,248,252,0.28) 0%, rgba(246,248,252,0.14) 50%, rgba(7,26,82,0.38) 100%)";
    }
    return "linear-gradient(180deg, rgba(7,26,82,0.34) 0%, rgba(7,26,82,0.16) 50%, rgba(4,12,42,0.58) 100%)";
  }
  // themed mode: richer brand wash for calm typography legibility
  if (palette.variant === "yellow") {
    return "linear-gradient(165deg, rgba(255,212,0,0.82) 0%, rgba(255,212,0,0.70) 55%, rgba(242,194,0,0.88) 100%)";
  }
  if (palette.variant === "light") {
    return "linear-gradient(165deg, rgba(246,248,252,0.84) 0%, rgba(235,241,250,0.74) 55%, rgba(246,248,252,0.90) 100%)";
  }
  return "linear-gradient(165deg, rgba(7,26,82,0.80) 0%, rgba(7,26,82,0.62) 52%, rgba(4,12,42,0.88) 100%)";
}

const AnimatedBackdrop: React.FC<{
  imageSrc: string | null;
  videoRaw?: string | null;
  videoSrc?: string | null;
  palette: ThemePalette;
  overlayMode: OverlayMode;
  durationFrames: number;
  direction?: "zoom_in" | "zoom_out" | "pan_up";
}> = ({
  imageSrc,
  videoRaw,
  videoSrc,
  palette,
  overlayMode,
  durationFrames,
  direction = "zoom_in",
}) => {
  const frame = useCurrentFrame();
  const scale =
    direction === "zoom_out"
      ? interpolate(frame, [0, durationFrames], [1.1, 1.02], {
          extrapolateRight: "clamp",
        })
      : interpolate(frame, [0, durationFrames], [1.0, 1.09], {
          extrapolateRight: "clamp",
        });
  const translateY =
    direction === "pan_up"
      ? interpolate(frame, [0, durationFrames], [18, -18], {
          extrapolateRight: "clamp",
        })
      : interpolate(frame, [0, durationFrames], [-12, 12], {
          extrapolateRight: "clamp",
        });

  const hasMedia = Boolean((videoSrc && videoRaw) || imageSrc);

  return (
    <>
      <AbsoluteFill
        style={{
          zIndex: 0,
          background: getThemeBackdropGradient(palette),
        }}
      >
        {videoSrc && videoRaw && isVideoPath(videoRaw) ? (
          <Video
            src={videoSrc}
            style={{ width: "100%", height: "100%", objectFit: "cover" }}
            muted
          />
        ) : imageSrc ? (
          <Img
            src={imageSrc}
            style={{
              position: "absolute",
              inset: 0,
              width: "100%",
              height: "100%",
              objectFit: "cover",
              transform: `scale(${scale}) translateY(${translateY}px)`,
              transformOrigin: "center center",
            }}
          />
        ) : null}
      </AbsoluteFill>

      {hasMedia ? (
        <AbsoluteFill
          style={{
            zIndex: 1,
            pointerEvents: "none",
            background: getScrimGradient(palette, overlayMode, true),
          }}
        />
      ) : null}
    </>
  );
};

const IntroScene: React.FC<{
  mediaList: string[];
  poolBgSrc: string | null;
  bannerText: string;
  displayName: string;
  palette: ThemePalette;
  overlayMode: OverlayMode;
  baseFontFamily: string;
  headlineFontFamily: string;
  fontPreset: string;
}> = ({
  mediaList,
  poolBgSrc,
  bannerText,
  displayName,
  palette,
  overlayMode,
  baseFontFamily,
  headlineFontFamily,
  fontPreset,
}) => {
  const frame = useCurrentFrame();
  const slideY = interpolate(frame, [0, 22], [54, 0], {
    extrapolateRight: "clamp",
  });
  const opacity = interpolate(frame, [0, 18], [0, 1], {
    extrapolateRight: "clamp",
  });

  const firstRaw = mediaList[0] || "";
  const firstSrc = firstRaw ? resolveMediaSrc(firstRaw) : null;
  const effectiveImageSrc =
    firstSrc && firstRaw && !isVideoPath(firstRaw) ? firstSrc : poolBgSrc;
  const effectiveVideoSrc =
    firstSrc && firstRaw && isVideoPath(firstRaw) ? firstSrc : null;

  const isNavy = palette.variant === "navy";
  const isYellow = palette.variant === "yellow";
  const pillBg = isNavy ? YELLOW_ACCENT : NAVY_BG;
  const pillColor = isNavy ? NAVY_BG : "#FFFFFF";
  const cardBg = isNavy
    ? "rgba(7, 26, 82, 0.86)"
    : isYellow
      ? "rgba(7, 26, 82, 0.90)"
      : "rgba(255, 255, 255, 0.92)";
  const cardTextColor = isNavy || isYellow ? "#FFFFFF" : NAVY_BG;
  const cardBorderAccent = isNavy ? YELLOW_ACCENT : RED_ACCENT;

  return (
    <AbsoluteFill style={{ fontFamily: baseFontFamily, overflow: "hidden" }}>
      <AnimatedBackdrop
        imageSrc={effectiveImageSrc}
        videoRaw={firstRaw || null}
        videoSrc={effectiveVideoSrc}
        palette={palette}
        overlayMode={overlayMode}
        durationFrames={210}
        direction="zoom_in"
      />

      <SafeZone
        format="reels"
        style={{
          ...REELS_SAFE_ZONE_STYLE,
          justifyContent: "space-between",
          fontFamily: baseFontFamily,
        }}
      >
        <div
          style={{
            alignSelf: "flex-start",
            padding: "12px 24px",
            borderRadius: 999,
            backgroundColor: pillBg,
            color: pillColor,
            fontSize: 25,
            fontWeight: 800,
            maxWidth: "100%",
            overflow: "hidden",
            textOverflow: "ellipsis",
            whiteSpace: "nowrap",
            boxShadow: "0 10px 24px rgba(4, 12, 42, 0.25)",
          }}
        >
          {displayName}
        </div>

        <div
          style={{
            transform: `translateY(${slideY}px)`,
            opacity,
            backgroundColor: cardBg,
            borderLeft: `12px solid ${cardBorderAccent}`,
            borderRadius: 26,
            padding: "36px 38px",
            color: cardTextColor,
            fontFamily: headlineFontFamily,
            fontSize: bannerText.length > 42 ? 42 : 52,
            fontWeight: fontPreset === "editorial" ? 700 : 900,
            lineHeight: 1.16,
            letterSpacing: fontPreset === "poster" ? 0.8 : -0.3,
            overflowWrap: "anywhere",
            wordBreak: "break-word",
            boxShadow: "0 20px 44px rgba(4, 12, 42, 0.34)",
          }}
        >
          {bannerText}
        </div>
      </SafeZone>
    </AbsoluteFill>
  );
};

const MidQuoteScene: React.FC<{
  midImageSrc: string | null;
  poolBgSrc: string | null;
  quoteText: string;
  quoteAuthor: string;
  palette: ThemePalette;
  overlayMode: OverlayMode;
  baseFontFamily: string;
  headlineFontFamily: string;
  fontPreset: string;
}> = ({
  midImageSrc,
  poolBgSrc,
  quoteText,
  quoteAuthor,
  palette,
  overlayMode,
  baseFontFamily,
  headlineFontFamily,
  fontPreset,
}) => {
  const frame = useCurrentFrame();
  const opacity = interpolate(frame, [0, 20], [0, 1], {
    extrapolateRight: "clamp",
  });
  const slideY = interpolate(frame, [0, 22], [32, 0], {
    extrapolateRight: "clamp",
  });

  const effectiveImageSrc = midImageSrc || poolBgSrc;
  const isNavy = palette.variant === "navy";
  const isYellow = palette.variant === "yellow";
  const cardBg = isNavy
    ? "rgba(7, 26, 82, 0.86)"
    : isYellow
      ? "rgba(7, 26, 82, 0.90)"
      : "rgba(255, 255, 255, 0.93)";
  const quoteColor = isNavy || isYellow ? "#FFFFFF" : NAVY_BG;
  const authorColor = isNavy || isYellow ? YELLOW_ACCENT : RED_ACCENT;
  const topBorderColor = isNavy ? YELLOW_ACCENT : RED_ACCENT;

  return (
    <AbsoluteFill style={{ fontFamily: baseFontFamily, overflow: "hidden" }}>
      <AnimatedBackdrop
        imageSrc={effectiveImageSrc}
        palette={palette}
        overlayMode={overlayMode}
        durationFrames={210}
        direction="pan_up"
      />

      <SafeZone
        format="reels"
        style={{
          ...REELS_SAFE_ZONE_STYLE,
          justifyContent: "center",
          fontFamily: baseFontFamily,
        }}
      >
        <div
          style={{
            opacity,
            transform: `translateY(${slideY}px)`,
            backgroundColor: cardBg,
            border: isNavy
              ? "2px solid rgba(255, 255, 255, 0.2)"
              : "2px solid rgba(7, 26, 82, 0.14)",
            borderTop: `10px solid ${topBorderColor}`,
            borderRadius: 28,
            padding: "42px 38px",
            display: "flex",
            flexDirection: "column",
            gap: 24,
            boxShadow: "0 24px 52px rgba(4, 12, 42, 0.34)",
          }}
        >
          <div
            style={{
              fontFamily:
                fontPreset === "editorial" ? CAVEAT_FONT_STACK : headlineFontFamily,
              color: quoteColor,
              fontSize: quoteText.length > 90 ? 36 : 44,
              fontWeight: 700,
              lineHeight: 1.3,
              overflowWrap: "anywhere",
              wordBreak: "break-word",
            }}
          >
            “{quoteText}”
          </div>

          {quoteAuthor ? (
            <div
              style={{
                color: authorColor,
                fontSize: 28,
                fontWeight: 800,
                textAlign: "right",
              }}
            >
              — {quoteAuthor}
            </div>
          ) : null}
        </div>
      </SafeZone>
    </AbsoluteFill>
  );
};

const OutroScene: React.FC<{
  brandProps: BrandProps;
  poolBgSrc: string | null;
  displayName: string;
  tagline: string;
  palette: ThemePalette;
  overlayMode: OverlayMode;
  logoTone: "light" | "dark";
  baseFontFamily: string;
}> = ({
  brandProps,
  poolBgSrc,
  displayName,
  tagline,
  palette,
  overlayMode,
  logoTone,
  baseFontFamily,
}) => {
  const frame = useCurrentFrame();
  const opacity = interpolate(frame, [0, 18], [0, 1], {
    extrapolateRight: "clamp",
  });
  const scale = interpolate(frame, [0, 24], [0.9, 1], {
    extrapolateRight: "clamp",
  });

  const isNavy = palette.variant === "navy";
  const isYellow = palette.variant === "yellow";
  const cardBg = isNavy
    ? "rgba(7, 26, 82, 0.84)"
    : isYellow
      ? "rgba(255, 212, 0, 0.90)"
      : "rgba(255, 255, 255, 0.92)";
  const ctaBg = isNavy ? YELLOW_ACCENT : RED_ACCENT;
  const ctaColor = isNavy ? NAVY_BG : "#FFFFFF";
  const phoneText = (brandProps.phone_primary || brandProps.phone || "").trim();

  return (
    <AbsoluteFill style={{ fontFamily: baseFontFamily, overflow: "hidden" }}>
      <AnimatedBackdrop
        imageSrc={poolBgSrc}
        palette={palette}
        overlayMode={overlayMode}
        durationFrames={120}
        direction="zoom_out"
      />

      <SafeZone
        format="reels"
        style={{
          ...REELS_SAFE_ZONE_STYLE,
          justifyContent: "center",
          alignItems: "center",
          fontFamily: baseFontFamily,
        }}
      >
        <div
          style={{
            opacity,
            transform: `scale(${scale})`,
            width: "100%",
            backgroundColor: cardBg,
            borderRadius: 32,
            padding: "46px 36px",
            border: isNavy
              ? "2px solid rgba(255, 255, 255, 0.22)"
              : "2px solid rgba(7, 26, 82, 0.16)",
            boxShadow: "0 26px 56px rgba(4, 12, 42, 0.36)",
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            gap: 28,
            textAlign: "center",
          }}
        >
          <BranchLogoLockup
            branch={brandProps}
            tone={logoTone}
            corporateTitle={tagline || undefined}
            logoMaxHeight={130}
          />

          <div
            style={{
              padding: "14px 32px",
              borderRadius: 999,
              backgroundColor: ctaBg,
              color: ctaColor,
              fontFamily: OSWALD_FONT_STACK,
              fontSize: 28,
              fontWeight: 800,
              letterSpacing: 1,
              textTransform: "uppercase",
              maxWidth: "100%",
              overflowWrap: "anywhere",
            }}
          >
            {phoneText ? `BİLGİ VE KAYIT: ${phoneText}` : `BİLGİ VE KAYIT • ${displayName}`}
          </div>
        </div>
      </SafeZone>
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
  const overrides = layout_overrides ?? null;
  const themeVariant = resolveThemeVariant(overrides);
  const palette = getThemePalette(themeVariant);
  const fontPreset = resolveFontPreset(overrides);
  const baseFontFamily = resolveFontFamily(brand_props.font_family);
  const headlineFontFamily =
    fontPreset === "editorial"
      ? CAVEAT_FONT_STACK
      : fontPreset === "poster"
        ? OSWALD_FONT_STACK
        : baseFontFamily;

  const rawPoolBg =
    (typeof background_image === "string" && background_image.trim()
      ? background_image.trim()
      : "") ||
    getStringParam(shared_params, "background_image") ||
    getStringParam(shared_params, "background_asset_path");
  const poolBgSrc = useResolvedAssetSrc(rawPoolBg || undefined);

  const overlayMode: OverlayMode =
    overrides?.overlayMode ?? (poolBgSrc ? "clean" : "themed");
  const resolvedLogoTone: "light" | "dark" =
    overrides?.logoTone === "light" || overrides?.logoTone === "dark"
      ? overrides.logoTone
      : palette.logoTone;

  const mediaList = parseMediaList(shared_params.intro_media_paths);
  const midImageSrc = useResolvedAssetSrc(
    getStringParam(shared_params, "mid_image_path") || undefined
  );
  const audioSrc = resolveMediaSrc(getStringParam(shared_params, "audio_path"));

  const introBannerText = (
    text_fields.intro_banner_text || "Hayallerine giden yolda seninleyiz!"
  ).trim();
  const midQuoteText = (
    text_fields.mid_quote_text ||
    "Bugün attığın her adım yarının büyük başarısını kurar."
  ).trim();
  const midQuoteAuthor = (text_fields.mid_quote_author || "").trim();

  const displayName = (brand_props.display_name || "Eğitim Kurumları").trim();
  const tagline = (brand_props.brand_tagline || "").trim();

  return (
    <AbsoluteFill style={{ backgroundColor: palette.background }}>
      {audioSrc ? <Audio src={audioSrc} /> : null}

      <Sequence from={0} durationInFrames={210}>
        <IntroScene
          mediaList={mediaList}
          poolBgSrc={poolBgSrc}
          bannerText={introBannerText}
          displayName={displayName}
          palette={palette}
          overlayMode={overlayMode}
          baseFontFamily={baseFontFamily}
          headlineFontFamily={headlineFontFamily}
          fontPreset={fontPreset}
        />
      </Sequence>

      <Sequence from={210} durationInFrames={210}>
        <MidQuoteScene
          midImageSrc={midImageSrc}
          poolBgSrc={poolBgSrc}
          quoteText={midQuoteText}
          quoteAuthor={midQuoteAuthor}
          palette={palette}
          overlayMode={overlayMode}
          baseFontFamily={baseFontFamily}
          headlineFontFamily={headlineFontFamily}
          fontPreset={fontPreset}
        />
      </Sequence>

      <Sequence from={420} durationInFrames={120}>
        <OutroScene
          brandProps={brand_props}
          poolBgSrc={poolBgSrc}
          displayName={displayName}
          tagline={tagline}
          palette={palette}
          overlayMode={overlayMode}
          logoTone={resolvedLogoTone}
          baseFontFamily={baseFontFamily}
        />
      </Sequence>
    </AbsoluteFill>
  );
};
