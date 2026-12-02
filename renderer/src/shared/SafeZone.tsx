import React from "react";
import { AbsoluteFill, useVideoConfig } from "remotion";
import { FONT_STACK } from "../types";

export interface SafeZoneProps {
  format?: "post" | "story";
  children: React.ReactNode;
  style?: React.CSSProperties;
}

export const SafeZone: React.FC<SafeZoneProps> = ({
  format,
  children,
  style,
}) => {
  const { width, height } = useVideoConfig();
  const isStory =
    format === "story" || (format === undefined && height >= 1800 && width === 1080);

  const paddingTop = isStory ? 220 : 48;
  const paddingBottom = isStory ? 320 : 48;
  const paddingLeft = isStory ? 60 : 48;
  const paddingRight = isStory ? 60 : 48;

  return (
    <AbsoluteFill
      style={{
        paddingTop,
        paddingBottom,
        paddingLeft,
        paddingRight,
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
