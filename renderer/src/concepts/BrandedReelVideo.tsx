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
import { SafeZone } from "../shared/SafeZone";
import {
  ConceptRenderProps,
  FONT_STACK,
  getStringParam,
  resolveMediaSrc,
} from "../types";

function parseMediaList(raw: unknown): string[] {
  if (Array.isArray(raw)) {
    return raw.filter((item): item is string => typeof item === "string" && item.trim().length > 0);
  }
  if (typeof raw === "string" && raw.trim()) {
    try {
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed)) {
        return parsed.filter(
          (item): item is string => typeof item === "string" && item.trim().length > 0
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
  return lower.endsWith(".mp4") || lower.endsWith(".mov") || lower.endsWith(".webm");
}

const IntroScene: React.FC<{
  mediaList: string[];
  bannerText: string;
  primaryColor: string;
  secondaryColor: string;
  displayName: string;
}> = ({ mediaList, bannerText, primaryColor, secondaryColor, displayName }) => {
  const frame = useCurrentFrame();
  const slideY = interpolate(frame, [0, 22], [60, 0], { extrapolateRight: "clamp" });
  const opacity = interpolate(frame, [0, 18], [0, 1], { extrapolateRight: "clamp" });
  const firstRaw = mediaList[0];
  const firstSrc = resolveMediaSrc(firstRaw);

  return (
    <AbsoluteFill
      style={{
        background: `linear-gradient(160deg, ${primaryColor} 0%, #090F24 70%, ${secondaryColor} 100%)`,
        fontFamily: FONT_STACK,
      }}
    >
      {firstSrc && firstRaw ? (
        isVideoPath(firstRaw) ? (
          <Video
            src={firstSrc}
            style={{ width: "100%", height: "100%", objectFit: "cover" }}
            muted
          />
        ) : (
          <Img
            src={firstSrc}
            style={{ width: "100%", height: "100%", objectFit: "cover" }}
          />
        )
      ) : null}

      <AbsoluteFill
        style={{
          background:
            "linear-gradient(180deg, rgba(9,15,36,0.55) 0%, rgba(9,15,36,0.25) 50%, rgba(9,15,36,0.8) 100%)",
        }}
      />

      <SafeZone
        format="story"
        style={{
          justifyContent: "space-between",
        }}
      >
        <div
          style={{
            alignSelf: "flex-start",
            padding: "12px 24px",
            borderRadius: 999,
            backgroundColor: secondaryColor,
            color: "#0F172A",
            fontSize: 26,
            fontWeight: 800,
            maxWidth: "100%",
            overflow: "hidden",
            textOverflow: "ellipsis",
            whiteSpace: "nowrap",
          }}
        >
          {displayName}
        </div>

        <div
          style={{
            transform: `translateY(${slideY}px)`,
            opacity,
            backgroundColor: "rgba(15, 23, 42, 0.86)",
            borderLeft: `12px solid ${secondaryColor}`,
            borderRadius: 24,
            padding: "36px 40px",
            color: "#FFFFFF",
            fontSize: bannerText.length > 42 ? 44 : 54,
            fontWeight: 900,
            lineHeight: 1.18,
            overflowWrap: "anywhere",
            wordBreak: "break-word",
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
  quoteText: string;
  quoteAuthor: string;
  primaryColor: string;
  secondaryColor: string;
}> = ({ midImageSrc, quoteText, quoteAuthor, primaryColor, secondaryColor }) => {
  const frame = useCurrentFrame();
  const scale = interpolate(frame, [0, 210], [1, 1.08], { extrapolateRight: "clamp" });
  const opacity = interpolate(frame, [0, 20], [0, 1], { extrapolateRight: "clamp" });

  return (
    <AbsoluteFill
      style={{
        background: `linear-gradient(155deg, #0F172A 0%, ${primaryColor} 100%)`,
        fontFamily: FONT_STACK,
      }}
    >
      {midImageSrc ? (
        <Img
          src={midImageSrc}
          style={{
            position: "absolute",
            inset: 0,
            width: "100%",
            height: "100%",
            objectFit: "cover",
            transform: `scale(${scale})`,
          }}
        />
      ) : null}

      <AbsoluteFill
        style={{
          backgroundColor: midImageSrc ? "rgba(15, 23, 42, 0.68)" : "transparent",
        }}
      />

      <SafeZone
        format="story"
        style={{
          justifyContent: "center",
        }}
      >
        <div
          style={{
            opacity,
            backgroundColor: "rgba(15, 23, 42, 0.82)",
            border: "2px solid rgba(255, 255, 255, 0.18)",
            borderTop: `10px solid ${secondaryColor}`,
            borderRadius: 28,
            padding: "44px 42px",
            display: "flex",
            flexDirection: "column",
            gap: 24,
          }}
        >
          <div
            style={{
              color: "#FFFFFF",
              fontSize: quoteText.length > 90 ? 38 : 46,
              fontWeight: 700,
              lineHeight: 1.32,
              overflowWrap: "anywhere",
              wordBreak: "break-word",
            }}
          >
            “{quoteText}”
          </div>

          {quoteAuthor ? (
            <div
              style={{
                color: secondaryColor,
                fontSize: 30,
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
  logoSrc: string | null;
  displayName: string;
  tagline: string;
  primaryColor: string;
  secondaryColor: string;
}> = ({ logoSrc, displayName, tagline, primaryColor, secondaryColor }) => {
  const frame = useCurrentFrame();
  const opacity = interpolate(frame, [0, 18], [0, 1], { extrapolateRight: "clamp" });
  const scale = interpolate(frame, [0, 24], [0.88, 1], { extrapolateRight: "clamp" });

  return (
    <AbsoluteFill
      style={{
        background: `linear-gradient(155deg, #090F24 0%, ${primaryColor} 70%, ${secondaryColor} 100%)`,
        fontFamily: FONT_STACK,
      }}
    >
      <SafeZone
        format="story"
        style={{
          justifyContent: "center",
          alignItems: "center",
          gap: 32,
        }}
      >
        <div
          style={{
            opacity,
            transform: `scale(${scale})`,
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            gap: 28,
            textAlign: "center",
            width: "100%",
          }}
        >
          {logoSrc ? (
            <div
              style={{
                padding: 28,
                borderRadius: 32,
                backgroundColor: "rgba(255, 255, 255, 0.12)",
                border: "2px solid rgba(255, 255, 255, 0.22)",
              }}
            >
              <Img
                src={logoSrc}
                style={{
                  maxWidth: 340,
                  maxHeight: 220,
                  objectFit: "contain",
                }}
              />
            </div>
          ) : (
            <div
              style={{
                width: 150,
                height: 150,
                borderRadius: 36,
                backgroundColor: secondaryColor,
                color: "#0F172A",
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                fontWeight: 900,
                fontSize: 56,
              }}
            >
              {(displayName.slice(0, 2) || "ŞB").toUpperCase()}
            </div>
          )}

          <div
            style={{
              color: "#FFFFFF",
              fontSize: displayName.length > 36 ? 40 : 52,
              fontWeight: 900,
              lineHeight: 1.18,
              overflowWrap: "anywhere",
              wordBreak: "break-word",
              maxWidth: "100%",
            }}
          >
            {displayName}
          </div>

          {tagline ? (
            <div
              style={{
                color: "rgba(255, 255, 255, 0.88)",
                fontSize: 30,
                fontWeight: 600,
                lineHeight: 1.3,
                overflowWrap: "anywhere",
                wordBreak: "break-word",
                maxWidth: "90%",
              }}
            >
              {tagline}
            </div>
          ) : null}
        </div>
      </SafeZone>
    </AbsoluteFill>
  );
};

export const BrandedReelVideo: React.FC<ConceptRenderProps> = ({
  shared_params,
  text_fields,
  brand_props,
}) => {
  const mediaList = parseMediaList(shared_params.intro_media_paths);
  const midImageSrc = resolveMediaSrc(getStringParam(shared_params, "mid_image_path"));
  const audioSrc = resolveMediaSrc(getStringParam(shared_params, "audio_path"));

  const introBannerText = (text_fields.intro_banner_text || "").trim();
  const midQuoteText = (text_fields.mid_quote_text || "").trim();
  const midQuoteAuthor = (text_fields.mid_quote_author || "").trim();

  const primaryColor = brand_props.primary_color || "#1E3A8A";
  const secondaryColor = brand_props.secondary_color || "#F59E0B";
  const logoSrc = resolveMediaSrc(brand_props.logo_path);
  const displayName = (brand_props.display_name || "").trim();
  const tagline = (brand_props.brand_tagline || "").trim();

  return (
    <AbsoluteFill>
      {audioSrc ? <Audio src={audioSrc} /> : null}

      <Sequence from={0} durationInFrames={210}>
        <IntroScene
          mediaList={mediaList}
          bannerText={introBannerText}
          primaryColor={primaryColor}
          secondaryColor={secondaryColor}
          displayName={displayName}
        />
      </Sequence>

      <Sequence from={210} durationInFrames={210}>
        <MidQuoteScene
          midImageSrc={midImageSrc}
          quoteText={midQuoteText}
          quoteAuthor={midQuoteAuthor}
          primaryColor={primaryColor}
          secondaryColor={secondaryColor}
        />
      </Sequence>

      <Sequence from={420} durationInFrames={120}>
        <OutroScene
          logoSrc={logoSrc}
          displayName={displayName}
          tagline={tagline}
          primaryColor={primaryColor}
          secondaryColor={secondaryColor}
        />
      </Sequence>
    </AbsoluteFill>
  );
};
