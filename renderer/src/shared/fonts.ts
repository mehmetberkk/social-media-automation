// Offline local font registration (latin + latin-ext for full Turkish character support: ğşüöçıİ).
// Zero external font requests (no Google Fonts or remote CDNs).
import "@fontsource/inter/latin-300.css";
import "@fontsource/inter/latin-ext-300.css";
import "@fontsource/inter/latin-400.css";
import "@fontsource/inter/latin-ext-400.css";
import "@fontsource/inter/latin-500.css";
import "@fontsource/inter/latin-ext-500.css";
import "@fontsource/inter/latin-600.css";
import "@fontsource/inter/latin-ext-600.css";
import "@fontsource/inter/latin-700.css";
import "@fontsource/inter/latin-ext-700.css";
import "@fontsource/inter/latin-800.css";
import "@fontsource/inter/latin-ext-800.css";
import "@fontsource/inter/latin-900.css";
import "@fontsource/inter/latin-ext-900.css";
import "./fonts/fonts.css";

export const PRIMARY_FONT_FAMILY = "Inter";

export const LOCAL_FONT_STACK =
  '"Inter", "Segoe UI", "DejaVu Sans", system-ui, -apple-system, sans-serif';

export const OSWALD_FONT_STACK = `"Oswald", ${LOCAL_FONT_STACK}`;

export const CAVEAT_FONT_STACK = `"Caveat", "Segoe Script", cursive, ${LOCAL_FONT_STACK}`;

export const FONT_WEIGHTS = {
  light: 300,
  regular: 400,
  medium: 500,
  semibold: 600,
  bold: 700,
  extrabold: 800,
  black: 900,
} as const;

export type FontWeightKey = keyof typeof FONT_WEIGHTS;

/**
 * Resolves a preferred branch font family onto the local offline Inter stack.
 * Ensures Turkish diacritics and deterministic Remotion rendering never fall back to remote URLs.
 */
export function resolveFontFamily(preferred?: string | null): string {
  const cleaned = (preferred || "").trim();
  if (!cleaned) {
    return LOCAL_FONT_STACK;
  }

  const normalized = cleaned.replace(/['"]/g, "").toLowerCase();
  if (
    normalized === "inter" ||
    normalized.startsWith("inter,") ||
    normalized.startsWith("inter ")
  ) {
    return LOCAL_FONT_STACK;
  }

  return `${cleaned}, ${LOCAL_FONT_STACK}`;
}
