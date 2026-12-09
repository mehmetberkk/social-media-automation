import React, { useId } from "react";
import { AbsoluteFill } from "remotion";
import {
  DEFAULT_PRIMARY,
  DEFAULT_SECONDARY,
  RADII,
  SHADOWS,
  TEXT_LIGHT,
  getAutoTextColor,
  hexToRgba,
  normalizeHex,
} from "./designSystem";
import { LOCAL_FONT_STACK } from "./fonts";

/* -------------------------------------------------------------------------- */
/* 1. GradientScrim                                                           */
/* -------------------------------------------------------------------------- */

export type ScrimDirection = "bottom" | "top" | "both" | "radial" | "left";
export type ScrimIntensity = "subtle" | "medium" | "strong";

export interface GradientScrimProps {
  direction?: ScrimDirection;
  tintColor?: string;
  intensity?: ScrimIntensity;
  opacity?: number;
  style?: React.CSSProperties;
}

const INTENSITY_ALPHA: Record<
  ScrimIntensity,
  { peak: number; mid: number; ambient: number }
> = {
  subtle: { peak: 0.64, mid: 0.34, ambient: 0.1 },
  medium: { peak: 0.82, mid: 0.48, ambient: 0.16 },
  strong: { peak: 0.94, mid: 0.64, ambient: 0.24 },
};

function buildScrimLayers(
  direction: ScrimDirection,
  tintHex: string,
  intensity: ScrimIntensity
): string {
  const { peak, mid, ambient } = INTENSITY_ALPHA[intensity];
  const baseWash = `linear-gradient(180deg, ${hexToRgba(tintHex, ambient)} 0%, ${hexToRgba(
    tintHex,
    ambient * 0.75
  )} 100%)`;

  if (direction === "top") {
    const topLayer = `linear-gradient(180deg, ${hexToRgba(tintHex, peak)} 0%, ${hexToRgba(
      tintHex,
      mid
    )} 38%, ${hexToRgba(tintHex, 0.06)} 78%, transparent 100%)`;
    return `${topLayer}, ${baseWash}`;
  }

  if (direction === "both") {
    const dualLayer = `linear-gradient(180deg, ${hexToRgba(
      tintHex,
      peak * 0.88
    )} 0%, ${hexToRgba(tintHex, mid * 0.6)} 28%, ${hexToRgba(
      tintHex,
      ambient
    )} 50%, ${hexToRgba(tintHex, mid * 0.72)} 72%, ${hexToRgba(
      tintHex,
      peak
    )} 100%)`;
    return `${dualLayer}, ${baseWash}`;
  }

  if (direction === "radial") {
    const radialLayer = `radial-gradient(circle at 50% 44%, ${hexToRgba(
      tintHex,
      ambient * 0.6
    )} 0%, ${hexToRgba(tintHex, mid)} 58%, ${hexToRgba(tintHex, peak)} 100%)`;
    return `${radialLayer}, ${baseWash}`;
  }

  if (direction === "left") {
    const leftLayer = `linear-gradient(90deg, ${hexToRgba(tintHex, peak)} 0%, ${hexToRgba(
      tintHex,
      mid
    )} 48%, ${hexToRgba(tintHex, ambient)} 100%)`;
    return `${leftLayer}, ${baseWash}`;
  }

  // Default: "bottom" — ideal for editorial cards and Reels lower-third readability.
  const bottomLayer = `linear-gradient(180deg, ${hexToRgba(
    tintHex,
    ambient * 1.2
  )} 0%, ${hexToRgba(tintHex, mid * 0.55)} 44%, ${hexToRgba(
    tintHex,
    mid
  )} 68%, ${hexToRgba(tintHex, peak)} 100%)`;
  return `${bottomLayer}, ${baseWash}`;
}

/**
 * Multi-layered gradient scrim placed over photography or video backgrounds
 * to guarantee crisp text legibility without flattening the entire visual.
 */
export const GradientScrim: React.FC<GradientScrimProps> = ({
  direction = "bottom",
  tintColor = "#060B18",
  intensity = "medium",
  opacity = 1,
  style,
}) => {
  const safeTint = normalizeHex(tintColor, "#060B18");
  const backgroundImage = buildScrimLayers(direction, safeTint, intensity);

  return (
    <AbsoluteFill
      style={{
        pointerEvents: "none",
        backgroundImage,
        opacity,
        ...style,
      }}
    />
  );
};

/* -------------------------------------------------------------------------- */
/* 2. GeometricPattern                                                        */
/* -------------------------------------------------------------------------- */

export type PatternVariant = "dots" | "grid" | "cross" | "diagonal";

export interface GeometricPatternProps {
  variant?: PatternVariant;
  color?: string;
  opacity?: number;
  spacing?: number;
  size?: number;
  /** Softly fades the pattern toward the edges so focus stays on center content. */
  fadeMask?: boolean;
  patternId?: string;
  style?: React.CSSProperties;
}

/**
 * Subtle geometric SVG pattern overlay that enriches flat dark or light gradients.
 */
export const GeometricPattern: React.FC<GeometricPatternProps> = ({
  variant = "dots",
  color = TEXT_LIGHT,
  opacity = 0.08,
  spacing = 36,
  size = 1.6,
  fadeMask = true,
  patternId,
  style,
}) => {
  const reactId = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const resolvedId = patternId || `geo-pattern-${variant}-${reactId}`;
  const safeColor = normalizeHex(color, TEXT_LIGHT);
  const step = Math.max(12, spacing);
  const half = step / 2;

  return (
    <AbsoluteFill
      style={{
        pointerEvents: "none",
        opacity,
        ...(fadeMask
          ? {
              maskImage:
                "radial-gradient(ellipse at 50% 45%, rgba(0,0,0,1) 20%, rgba(0,0,0,0.45) 70%, rgba(0,0,0,0.12) 100%)",
              WebkitMaskImage:
                "radial-gradient(ellipse at 50% 45%, rgba(0,0,0,1) 20%, rgba(0,0,0,0.45) 70%, rgba(0,0,0,0.12) 100%)",
            }
          : {}),
        ...style,
      }}
    >
      <svg
        width="100%"
        height="100%"
        xmlns="http://www.w3.org/2000/svg"
        aria-hidden="true"
      >
        <defs>
          <pattern
            id={resolvedId}
            width={step}
            height={step}
            patternUnits="userSpaceOnUse"
          >
            {variant === "dots" ? (
              <circle cx={half} cy={half} r={size} fill={safeColor} />
            ) : null}

            {variant === "grid" ? (
              <path
                d={`M ${step} 0 L 0 0 0 ${step}`}
                fill="none"
                stroke={safeColor}
                strokeWidth={Math.max(0.8, size * 0.7)}
              />
            ) : null}

            {variant === "cross" ? (
              <path
                d={`M ${half - size * 2} ${half} H ${half + size * 2} M ${half} ${
                  half - size * 2
                } V ${half + size * 2}`}
                fill="none"
                stroke={safeColor}
                strokeWidth={Math.max(1, size * 0.75)}
                strokeLinecap="round"
              />
            ) : null}

            {variant === "diagonal" ? (
              <path
                d={`M 0 ${step} L ${step} 0 M -${half} ${half} L ${half} -${half} M ${half} ${
                  step + half
                } L ${step + half} ${half}`}
                fill="none"
                stroke={safeColor}
                strokeWidth={Math.max(0.8, size * 0.7)}
              />
            ) : null}
          </pattern>
        </defs>
        <rect width="100%" height="100%" fill={`url(#${resolvedId})`} />
      </svg>
    </AbsoluteFill>
  );
};

/* -------------------------------------------------------------------------- */
/* 3. AccentBadge                                                             */
/* -------------------------------------------------------------------------- */

export type AccentBadgeVariant = "pill" | "sharp" | "outline" | "glass";
export type AccentBadgeSize = "sm" | "md" | "lg";

export interface AccentBadgeProps {
  label: string;
  variant?: AccentBadgeVariant;
  accentColor?: string;
  textColor?: string;
  icon?: React.ReactNode;
  showDot?: boolean;
  size?: AccentBadgeSize;
  maxWidth?: number | string;
  style?: React.CSSProperties;
}

const BADGE_SIZES: Record<
  AccentBadgeSize,
  { padding: string; fontSize: number; dotSize: number; radiusSharp: number }
> = {
  sm: { padding: "6px 14px", fontSize: 15, dotSize: 7, radiusSharp: 7 },
  md: { padding: "9px 18px", fontSize: 18, dotSize: 8, radiusSharp: 9 },
  lg: { padding: "11px 24px", fontSize: 21, dotSize: 9, radiusSharp: 11 },
};

/**
 * Pill, sharp, outline, or glassmorphic category/status badge with automatic WCAG contrast.
 */
export const AccentBadge: React.FC<AccentBadgeProps> = ({
  label,
  variant = "pill",
  accentColor = DEFAULT_SECONDARY,
  textColor,
  icon,
  showDot = false,
  size = "md",
  maxWidth = "100%",
  style,
}) => {
  const cleanLabel = label.trim();
  if (!cleanLabel) {
    return null;
  }

  const safeAccent = normalizeHex(accentColor, DEFAULT_SECONDARY);
  const metrics = BADGE_SIZES[size];
  const autoFg = textColor || getAutoTextColor(safeAccent);

  const variantStyle: React.CSSProperties =
    variant === "outline"
      ? {
          backgroundColor: hexToRgba(safeAccent, 0.12),
          border: `1.5px solid ${safeAccent}`,
          color: TEXT_LIGHT,
          borderRadius: RADII.pill,
        }
      : variant === "glass"
        ? {
            backgroundColor: "rgba(15, 23, 42, 0.56)",
            border: `1.5px solid ${hexToRgba(safeAccent, 0.55)}`,
            color: TEXT_LIGHT,
            borderRadius: RADII.pill,
            backdropFilter: "blur(12px)",
            WebkitBackdropFilter: "blur(12px)",
            boxShadow: SHADOWS.soft,
          }
        : variant === "sharp"
          ? {
              backgroundColor: safeAccent,
              border: "none",
              color: autoFg,
              borderRadius: metrics.radiusSharp,
              boxShadow: `0 6px 18px ${hexToRgba(safeAccent, 0.28)}`,
            }
          : {
              backgroundColor: safeAccent,
              border: "none",
              color: autoFg,
              borderRadius: RADII.pill,
              boxShadow: `0 6px 18px ${hexToRgba(safeAccent, 0.28)}`,
            };

  const dotColor =
    variant === "outline" || variant === "glass" ? safeAccent : autoFg;

  return (
    <div
      style={{
        display: "inline-flex",
        alignItems: "center",
        gap: 8,
        padding: metrics.padding,
        fontFamily: LOCAL_FONT_STACK,
        fontSize: metrics.fontSize,
        fontWeight: 800,
        letterSpacing: 0.9,
        lineHeight: 1.1,
        maxWidth,
        boxSizing: "border-box",
        overflow: "hidden",
        ...variantStyle,
        ...style,
      }}
    >
      {showDot ? (
        <span
          style={{
            width: metrics.dotSize,
            height: metrics.dotSize,
            borderRadius: "50%",
            backgroundColor: dotColor,
            flexShrink: 0,
          }}
        />
      ) : null}
      {icon ? (
        <span
          style={{
            display: "inline-flex",
            alignItems: "center",
            flexShrink: 0,
          }}
        >
          {icon}
        </span>
      ) : null}
      <span
        style={{
          overflow: "hidden",
          textOverflow: "ellipsis",
          whiteSpace: "nowrap",
        }}
      >
        {cleanLabel}
      </span>
    </div>
  );
};

/* -------------------------------------------------------------------------- */
/* 4. AccentRule                                                              */
/* -------------------------------------------------------------------------- */

export interface AccentRuleProps {
  color?: string;
  secondaryColor?: string;
  orientation?: "horizontal" | "vertical";
  length?: number | string;
  thickness?: number;
  withDot?: boolean;
  style?: React.CSSProperties;
}

/**
 * Clean decorative accent bar (with optional terminal dot) for editorial typography hierarchy.
 */
export const AccentRule: React.FC<AccentRuleProps> = ({
  color = DEFAULT_SECONDARY,
  secondaryColor,
  orientation = "horizontal",
  length = 88,
  thickness = 5,
  withDot = false,
  style,
}) => {
  const primaryHex = normalizeHex(color, DEFAULT_SECONDARY);
  const endHex = secondaryColor
    ? normalizeHex(secondaryColor, DEFAULT_PRIMARY)
    : hexToRgba(primaryHex, 0.35);
  const isHorizontal = orientation === "horizontal";

  const gradient = isHorizontal
    ? `linear-gradient(90deg, ${primaryHex} 0%, ${endHex} 100%)`
    : `linear-gradient(180deg, ${primaryHex} 0%, ${endHex} 100%)`;

  return (
    <div
      style={{
        display: "inline-flex",
        flexDirection: isHorizontal ? "row" : "column",
        alignItems: "center",
        gap: withDot ? 8 : 0,
        flexShrink: 0,
        ...style,
      }}
    >
      <div
        style={{
          width: isHorizontal ? length : thickness,
          height: isHorizontal ? thickness : length,
          borderRadius: RADII.pill,
          background: gradient,
        }}
      />
      {withDot ? (
        <div
          style={{
            width: thickness + 2,
            height: thickness + 2,
            borderRadius: "50%",
            backgroundColor: primaryHex,
          }}
        />
      ) : null}
    </div>
  );
};

/* -------------------------------------------------------------------------- */
/* 5. CornerFrame                                                             */
/* -------------------------------------------------------------------------- */

export type CornerKey = "tl" | "tr" | "bl" | "br";

export interface CornerFrameProps {
  color?: string;
  accentColor?: string;
  size?: number;
  thickness?: number;
  inset?: number;
  corners?: CornerKey[];
  radius?: number;
  style?: React.CSSProperties;
}

/**
 * Architectural corner bracket framing for hero visuals and editorial layouts.
 */
export const CornerFrame: React.FC<CornerFrameProps> = ({
  color = "rgba(255, 255, 255, 0.28)",
  accentColor,
  size = 34,
  thickness = 3,
  inset = 28,
  corners = ["tl", "tr", "bl", "br"],
  radius = 6,
  style,
}) => {
  const activeSet = new Set<CornerKey>(corners);
  const primaryBorder = accentColor
    ? normalizeHex(accentColor, DEFAULT_SECONDARY)
    : color;

  const baseBracket: React.CSSProperties = {
    position: "absolute",
    width: size,
    height: size,
    pointerEvents: "none",
    boxSizing: "border-box",
  };

  return (
    <AbsoluteFill style={{ pointerEvents: "none", ...style }}>
      {activeSet.has("tl") ? (
        <div
          style={{
            ...baseBracket,
            top: inset,
            left: inset,
            borderTop: `${thickness}px solid ${primaryBorder}`,
            borderLeft: `${thickness}px solid ${primaryBorder}`,
            borderTopLeftRadius: radius,
          }}
        />
      ) : null}

      {activeSet.has("tr") ? (
        <div
          style={{
            ...baseBracket,
            top: inset,
            right: inset,
            borderTop: `${thickness}px solid ${color}`,
            borderRight: `${thickness}px solid ${color}`,
            borderTopRightRadius: radius,
          }}
        />
      ) : null}

      {activeSet.has("bl") ? (
        <div
          style={{
            ...baseBracket,
            bottom: inset,
            left: inset,
            borderBottom: `${thickness}px solid ${color}`,
            borderLeft: `${thickness}px solid ${color}`,
            borderBottomLeftRadius: radius,
          }}
        />
      ) : null}

      {activeSet.has("br") ? (
        <div
          style={{
            ...baseBracket,
            bottom: inset,
            right: inset,
            borderBottom: `${thickness}px solid ${primaryBorder}`,
            borderRight: `${thickness}px solid ${primaryBorder}`,
            borderBottomRightRadius: radius,
          }}
        />
      ) : null}
    </AbsoluteFill>
  );
};
