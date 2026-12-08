import React from "react";
import { AbsoluteFill, useVideoConfig } from "remotion";
import safeZonesData from "../../../templates/safe_zones.json";
import { FONT_STACK } from "../types";

export type SafeZoneProfileKey = "post_image" | "story_image" | "story_video" | "reels";

export interface SafeZoneSpec {
  width: number;
  height: number;
  top: number;
  bottom: number;
  left: number;
  right: number;
}

export const SAFE_ZONES: Record<SafeZoneProfileKey, SafeZoneSpec> = safeZonesData;

export interface SafeZoneProps {
  format?: "post" | "story" | SafeZoneProfileKey;
  children: React.ReactNode;
  style?: React.CSSProperties;
}

function resolveSafeZoneSpec(
  format: SafeZoneProps["format"],
  width: number,
  height: number,
  durationInFrames: number,
): SafeZoneSpec {
  if (format === "post_image" || format === "story_image" || format === "story_video" || format === "reels") {
    return SAFE_ZONES[format];
  }
  if (format === "post") {
    return SAFE_ZONES.post_image;
  }
  if (format === "story") {
    return durationInFrames > 1 ? SAFE_ZONES.story_video : SAFE_ZONES.story_image;
  }
  if (height >= 1800 && width === 1080) {
    return durationInFrames > 1 ? SAFE_ZONES.reels : SAFE_ZONES.story_image;
  }
  return SAFE_ZONES.post_image;
}

export const SafeZone: React.FC<SafeZoneProps> = ({
  format,
  children,
  style,
}) => {
  const { width, height, durationInFrames } = useVideoConfig();
  const zone = resolveSafeZoneSpec(format, width, height, durationInFrames);

  return (
    <AbsoluteFill
      style={{
        paddingTop: zone.top,
        paddingBottom: zone.bottom,
        paddingLeft: zone.left,
        paddingRight: zone.right,
        boxSizing: "border-box",
        display: "flex",
        flexDirection: "column",
        fontFamily: FONT_STACK,
        overflow: "hidden",
        ...style,
      }}
    >
      {children}
    </AbsoluteFill>
  );
};
