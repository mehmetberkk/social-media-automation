import "./fonts";
import type React from "react";

export const DEFAULT_PRIMARY = "#1E3A8A";
export const DEFAULT_SECONDARY = "#F59E0B";
export const TEXT_LIGHT = "#FFFFFF" as const;
export const TEXT_DARK = "#0F172A" as const;

export const RADII = {
  sm: 10,
  md: 16,
  lg: 22,
  xl: 28,
  pill: 999,
} as const;

export const SHADOWS = {
  soft: "0 10px 30px rgba(2, 6, 23, 0.22)",
  elevated: "0 20px 50px rgba(2, 6, 23, 0.36)",
  cardLight: "0 12px 32px rgba(15, 23, 42, 0.10)",
  glow: (hex: string, alpha = 0.35): string =>
    `0 12px 34px ${hexToRgba(hex, alpha)}`,
} as const;

export const GLASS_SURFACES = {
  dark: {
    background: "rgba(15, 23, 42, 0.62)",
    backgroundSubtle: "rgba(15, 23, 42, 0.44)",
    border: "rgba(255, 255, 255, 0.16)",
    highlight: "rgba(255, 255, 255, 0.08)",
  },
  light: {
    background: "rgba(255, 255, 255, 0.84)",
    backgroundSubtle: "rgba(255, 255, 255, 0.68)",
    border: "rgba(15, 23, 42, 0.12)",
    highlight: "rgba(255, 255, 255, 0.95)",
  },
} as const;

export interface RgbColor {
  r: number;
  g: number;
  b: number;
}

export interface BrandPalette {
  primary: string;
  secondary: string;
  primaryDark: string;
  primaryDeep: string;
  primarySoft: string;
  accentBright: string;
  accentSoft: string;
  darkBgGradient: string;
  lightBgGradient: string;
  onPrimary: "#FFFFFF" | "#0F172A";
  onSecondary: "#FFFFFF" | "#0F172A";
  onAccentBright: "#FFFFFF" | "#0F172A";
  surfaceDark: string;
  surfaceLight: string;
  borderDark: string;
  borderLight: string;
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

/**
 * Normalizes any `#RGB`, `RGB`, `#RRGGBB`, or `RRGGBB` input into an uppercase `#RRGGBB` hex string.
 * Falls back safely when given empty or invalid color values.
 */
export function normalizeHex(
  hex: string | null | undefined,
  fallback: string = DEFAULT_PRIMARY
): string {
  const raw = (hex || "").trim().replace(/^#/, "");
  if (/^[0-9a-fA-F]{6}$/.test(raw)) {
    return `#${raw.toUpperCase()}`;
  }
  if (/^[0-9a-fA-F]{3}$/.test(raw)) {
    const expanded = raw
      .split("")
      .map((ch) => `${ch}${ch}`)
      .join("");
    return `#${expanded.toUpperCase()}`;
  }

  const fb = fallback.trim().replace(/^#/, "");
  if (/^[0-9a-fA-F]{6}$/.test(fb)) {
    return `#${fb.toUpperCase()}`;
  }
  return DEFAULT_PRIMARY;
}

/** Parses a hex color into 0-255 RGB channels. */
export function hexToRgb(
  hex: string | null | undefined,
  fallback: string = DEFAULT_PRIMARY
): RgbColor {
  const normalized = normalizeHex(hex, fallback).slice(1);
  return {
    r: parseInt(normalized.slice(0, 2), 16),
    g: parseInt(normalized.slice(2, 4), 16),
    b: parseInt(normalized.slice(4, 6), 16),
  };
}

/** Formats 0-255 RGB channels back into `#RRGGBB`. */
export function rgbToHex(r: number, g: number, b: number): string {
  const toHex = (n: number) =>
    clamp(Math.round(n), 0, 255).toString(16).padStart(2, "0").toUpperCase();
  return `#${toHex(r)}${toHex(g)}${toHex(b)}`;
}

/** Converts a hex color into an `rgba(r, g, b, alpha)` CSS string. */
export function hexToRgba(
  hex: string | null | undefined,
  alpha: number,
  fallback: string = DEFAULT_PRIMARY
): string {
  const { r, g, b } = hexToRgb(hex, fallback);
  const a = clamp(alpha, 0, 1);
  return `rgba(${r}, ${g}, ${b}, ${Number(a.toFixed(3))})`;
}

/**
 * Linearly mixes two hex colors in sRGB space.
 * `weightB = 0` returns `hexA`, `weightB = 1` returns `hexB`.
 */
export function mixColors(
  hexA: string | null | undefined,
  hexB: string | null | undefined,
  weightB: number
): string {
  const w = clamp(weightB, 0, 1);
  const a = hexToRgb(hexA, DEFAULT_PRIMARY);
  const b = hexToRgb(hexB, DEFAULT_SECONDARY);
  return rgbToHex(
    a.r * (1 - w) + b.r * w,
    a.g * (1 - w) + b.g * w,
    a.b * (1 - w) + b.b * w
  );
}

/** Darkens a hex color by mixing it toward `#000000`. */
export function darkenHex(hex: string | null | undefined, amount: number): string {
  return mixColors(hex, "#000000", amount);
}

/** Lightens a hex color by mixing it toward `#FFFFFF`. */
export function lightenHex(hex: string | null | undefined, amount: number): string {
  return mixColors(hex, "#FFFFFF", amount);
}

function rgbToHsl(r: number, g: number, b: number): { h: number; s: number; l: number } {
  const rn = r / 255;
  const gn = g / 255;
  const bn = b / 255;
  const max = Math.max(rn, gn, bn);
  const min = Math.min(rn, gn, bn);
  const l = (max + min) / 2;

  if (max === min) {
    return { h: 0, s: 0, l };
  }

  const d = max - min;
  const s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
  let h = 0;
  if (max === rn) {
    h = (gn - bn) / d + (gn < bn ? 6 : 0);
  } else if (max === gn) {
    h = (bn - rn) / d + 2;
  } else {
    h = (rn - gn) / d + 4;
  }
  return { h: h / 6, s, l };
}

function hslToRgb(h: number, s: number, l: number): RgbColor {
  if (s === 0) {
    const val = Math.round(l * 255);
    return { r: val, g: val, b: val };
  }
  const hue2rgb = (p: number, q: number, t: number): number => {
    let tt = t;
    if (tt < 0) tt += 1;
    if (tt > 1) tt -= 1;
    if (tt < 1 / 6) return p + (q - p) * 6 * tt;
    if (tt < 1 / 2) return q;
    if (tt < 2 / 3) return p + (q - p) * (2 / 3 - tt) * 6;
    return p;
  };
  const q = l < 0.5 ? l * (1 + s) : l + s - l * s;
  const p = 2 * l - q;
  return {
    r: Math.round(hue2rgb(p, q, h + 1 / 3) * 255),
    g: Math.round(hue2rgb(p, q, h) * 255),
    b: Math.round(hue2rgb(p, q, h - 1 / 3) * 255),
  };
}

/**
 * Derives a crisp, vibrant highlight accent from the branch's secondary color
 * by boosting saturation and bringing lightness into a punchy agency range.
 */
export function deriveBrightAccent(
  secondaryHex: string | null | undefined
): string {
  const base = normalizeHex(secondaryHex, DEFAULT_SECONDARY);
  const { r, g, b } = hexToRgb(base, DEFAULT_SECONDARY);
  const hsl = rgbToHsl(r, g, b);

  // Preserve hue while ensuring sufficient vibrancy and brightness on dark backdrops.
  const boostedS = hsl.s < 0.08 ? hsl.s : clamp(Math.max(hsl.s * 1.15, 0.72), 0, 0.96);
  const targetL = clamp(hsl.l < 0.45 ? 0.6 : Math.max(hsl.l, 0.56), 0.52, 0.72);
  const rgb = hslToRgb(hsl.h, boostedS, targetL);
  return rgbToHex(rgb.r, rgb.g, rgb.b);
}

/** Computes WCAG 2.1 relative luminance in `[0, 1]` for a hex color. */
export function getRelativeLuminance(hex: string | null | undefined): number {
  const { r, g, b } = hexToRgb(hex, DEFAULT_PRIMARY);
  const toLinear = (c: number) => {
    const srgb = c / 255;
    return srgb <= 0.03928
      ? srgb / 12.92
      : Math.pow((srgb + 0.055) / 1.055, 2.4);
  };
  return 0.2126 * toLinear(r) + 0.7152 * toLinear(g) + 0.0722 * toLinear(b);
}

/** Computes WCAG contrast ratio in `[1, 21]` between two hex colors. */
export function getContrastRatio(
  hexA: string | null | undefined,
  hexB: string | null | undefined
): number {
  const l1 = getRelativeLuminance(hexA);
  const l2 = getRelativeLuminance(hexB);
  const lighter = Math.max(l1, l2);
  const darker = Math.min(l1, l2);
  return (lighter + 0.05) / (darker + 0.05);
}

/** Returns `true` when dark slate text (`#0F172A`) has stronger WCAG contrast than pure white. */
export function isLightColor(hex: string | null | undefined): boolean {
  return (
    getContrastRatio(hex, TEXT_DARK) > getContrastRatio(hex, TEXT_LIGHT)
  );
}

/**
 * Automatically selects `#FFFFFF` or `#0F172A` based on whichever yields higher WCAG contrast
 * against the supplied background hex color.
 */
export function getAutoTextColor(
  backgroundHex: string | null | undefined
): typeof TEXT_LIGHT | typeof TEXT_DARK {
  return isLightColor(backgroundHex) ? TEXT_DARK : TEXT_LIGHT;
}

/** Returns a readable secondary/muted text color matched to the background's contrast polarity. */
export function getMutedTextColor(
  backgroundHex: string | null | undefined
): string {
  return isLightColor(backgroundHex)
    ? "rgba(15, 23, 42, 0.76)"
    : "rgba(255, 255, 255, 0.82)";
}

/**
 * Builds a rich, dark studio backdrop gradient derived from `primaryHex` (mixed/darkened into
 * deep slate `#060B18`) with subtle tonal depth from `secondaryHex`.
 */
export function createDarkBackgroundGradient(
  primaryHex: string | null | undefined,
  secondaryHex: string | null | undefined = DEFAULT_SECONDARY,
  angleDeg = 148
): string {
  const primary = normalizeHex(primaryHex, DEFAULT_PRIMARY);
  const secondary = normalizeHex(secondaryHex, DEFAULT_SECONDARY);
  const deepBase = mixColors(primary, "#060B18", 0.78);
  const midTone = mixColors(primary, "#0B132B", 0.36);
  const tailTone = mixColors(darkenHex(primary, 0.62), secondary, 0.14);
  return `linear-gradient(${angleDeg}deg, ${deepBase} 0%, ${midTone} 54%, ${tailTone} 100%)`;
}

/** Builds a clean editorial light backdrop gradient tinted softly by brand colors. */
export function createLightBackgroundGradient(
  primaryHex: string | null | undefined,
  secondaryHex: string | null | undefined = DEFAULT_SECONDARY,
  angleDeg = 152
): string {
  const primary = normalizeHex(primaryHex, DEFAULT_PRIMARY);
  const secondary = normalizeHex(secondaryHex, DEFAULT_SECONDARY);
  const topTint = mixColors("#F8FAFC", primary, 0.05);
  const midTint = mixColors("#EEF2F7", primary, 0.08);
  const bottomTint = mixColors("#F1F5F9", secondary, 0.14);
  return `linear-gradient(${angleDeg}deg, ${topTint} 0%, ${midTint} 58%, ${bottomTint} 100%)`;
}

/** Generates a complete deterministic brand token palette from `primary_color` and `secondary_color`. */
export function createBrandPalette(
  primaryHex?: string | null,
  secondaryHex?: string | null
): BrandPalette {
  const primary = normalizeHex(primaryHex, DEFAULT_PRIMARY);
  const secondary = normalizeHex(secondaryHex, DEFAULT_SECONDARY);
  const primaryDark = darkenHex(primary, 0.45);
  const primaryDeep = mixColors(primary, "#060B18", 0.74);
  const primarySoft = lightenHex(primary, 0.84);
  const accentBright = deriveBrightAccent(secondary);
  const accentSoft = hexToRgba(accentBright, 0.18, secondary);

  return {
    primary,
    secondary,
    primaryDark,
    primaryDeep,
    primarySoft,
    accentBright,
    accentSoft,
    darkBgGradient: createDarkBackgroundGradient(primary, secondary),
    lightBgGradient: createLightBackgroundGradient(primary, secondary),
    onPrimary: getAutoTextColor(primary),
    onSecondary: getAutoTextColor(secondary),
    onAccentBright: getAutoTextColor(accentBright),
    surfaceDark: GLASS_SURFACES.dark.background,
    surfaceLight: GLASS_SURFACES.light.background,
    borderDark: GLASS_SURFACES.dark.border,
    borderLight: GLASS_SURFACES.light.border,
  };
}

export interface GlassCardOptions {
  subtle?: boolean;
  accentBorderColor?: string;
  radius?: number;
}

/** Returns consistent glassmorphism card surface styles and soft shadows for dark or light layouts. */
export function getGlassCardStyle(
  tone: "dark" | "light" = "dark",
  options: GlassCardOptions = {}
): React.CSSProperties {
  const isLight = tone === "light";
  const surface = isLight ? GLASS_SURFACES.light : GLASS_SURFACES.dark;
  const borderColor = options.accentBorderColor
    ? hexToRgba(options.accentBorderColor, isLight ? 0.28 : 0.36)
    : surface.border;

  return {
    backgroundColor: options.subtle ? surface.backgroundSubtle : surface.background,
    border: `1.5px solid ${borderColor}`,
    borderRadius: options.radius ?? RADII.lg,
    boxShadow: isLight ? SHADOWS.cardLight : SHADOWS.soft,
    backdropFilter: "blur(14px)",
    WebkitBackdropFilter: "blur(14px)",
    boxSizing: "border-box",
  };
}
