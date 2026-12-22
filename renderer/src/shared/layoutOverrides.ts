import type { CSSProperties } from "react";

export const LAYOUT_OVERRIDES_VERSION = 1 as const;

export type EditableBlockId =
  | "headline"
  | "subheadline"
  | "exam_date"
  | "target_grades"
  | "badge_text"
  | "media_block"
  | "pill_tags"
  | "footer_logo";

export const EDITABLE_BLOCK_IDS: readonly EditableBlockId[] = [
  "headline",
  "subheadline",
  "exam_date",
  "target_grades",
  "badge_text",
  "media_block",
  "pill_tags",
  "footer_logo",
] as const;

export const FOCAL_MIN = 0;
export const FOCAL_MAX = 100;
export const ZOOM_MIN = 1.0;
export const ZOOM_MAX = 2.0;

export const BLOCK_DX_MIN = -1080;
export const BLOCK_DX_MAX = 1080;
export const BLOCK_DY_MIN = -1350;
export const BLOCK_DY_MAX = 1350;
export const SCALE_MIN = 0.8;
export const SCALE_MAX = 1.2;

export interface PhotoCropOverride {
  focalX: number; // default 50 (0..100)
  focalY: number; // default 20 (0..100)
  zoom: number; // default 1.0 (1.0..2.0)
}

export interface BlockTransformOverride {
  dx: number; // default 0 (-1080..1080)
  dy: number; // default 0 (-1350..1350)
  scale: number; // default 1.0 (0.80..1.20)
}

export type ThemeVariant = "navy" | "yellow" | "light";
export type OverlayMode = "themed" | "clean";
export type LogoToneOverride = "auto" | "light" | "dark";
export type FontPreset = "modern" | "poster" | "editorial";
export type DesignVariant = "top_hero" | "split_left" | "center_stage" | "bottom_band";
export type AgencyMode = "vision_layout" | "ai_full_art";
export type EngineMode = "ai_full_art" | "vision_layout" | "structured_card";
export type HeadlineHighlight = "none" | "red_strip" | "yellow_strip";
export type FooterStyle =
  | "centered_emblem"
  | "solid_bar"
  | "floating_pill"
  | "minimal_transparent";
export type ScrimDirection = "top" | "bottom" | "left" | "right" | "radial" | "none";

export interface FreeLayoutTextBox {
  x_pct: number;
  y_pct: number;
  width_pct: number;
  align: "left" | "center" | "right";
}

export interface FreeLayoutPalette {
  text_color: string;
  accent_color: string;
  badge_bg: string;
  badge_text: string;
  footer_tone: "dark" | "light";
}

export interface FreeLayoutScrim {
  direction: ScrimDirection;
  opacity: number;
  color: string;
}

export interface SubjectAvoidBox {
  x_pct: number;
  y_pct: number;
  width_pct: number;
  height_pct: number;
  label?: string;
}

export interface FreeLayoutSpec {
  text_box: FreeLayoutTextBox;
  palette: FreeLayoutPalette;
  scrim: FreeLayoutScrim;
  subject_avoid_boxes?: SubjectAvoidBox[];
  confidence?: number;
  reasoning_tr?: string;
}

export interface LayoutOverrides {
  version: 1;
  themeVariant?: ThemeVariant;
  overlayMode?: OverlayMode;
  showTextOverlay?: boolean;
  showContactStrip?: boolean;
  logoTone?: LogoToneOverride;
  fontPreset?: FontPreset;
  designVariant?: DesignVariant;
  agencyMode?: AgencyMode;
  engineMode?: EngineMode;
  headlineHighlight?: HeadlineHighlight;
  artPreset?: string;
  footerStyle?: FooterStyle;
  freeLayout?: FreeLayoutSpec;
  photoCrop?: Partial<PhotoCropOverride>;
  blocks?: Partial<Record<EditableBlockId, Partial<BlockTransformOverride>>>;
}

export const FOCAL_DEFAULT: Readonly<PhotoCropOverride> = {
  focalX: 50,
  focalY: 20,
  zoom: 1.0,
};

export const BLOCK_TRANSFORM_DEFAULT: Readonly<BlockTransformOverride> = {
  dx: 0,
  dy: 0,
  scale: 1.0,
};

export function clampNumber(
  value: unknown,
  min: number,
  max: number,
  fallback: number,
): number {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    return fallback;
  }
  if (value < min) {
    return min;
  }
  if (value > max) {
    return max;
  }
  return value;
}

export function normalizePhotoCrop(
  crop?: Partial<PhotoCropOverride> | null,
): PhotoCropOverride {
  return {
    focalX: clampNumber(crop?.focalX, FOCAL_MIN, FOCAL_MAX, FOCAL_DEFAULT.focalX),
    focalY: clampNumber(crop?.focalY, FOCAL_MIN, FOCAL_MAX, FOCAL_DEFAULT.focalY),
    zoom: clampNumber(crop?.zoom, ZOOM_MIN, ZOOM_MAX, FOCAL_DEFAULT.zoom),
  };
}

export function normalizeBlockTransform(
  transform?: Partial<BlockTransformOverride> | null,
): BlockTransformOverride {
  return {
    dx: clampNumber(transform?.dx, BLOCK_DX_MIN, BLOCK_DX_MAX, BLOCK_TRANSFORM_DEFAULT.dx),
    dy: clampNumber(transform?.dy, BLOCK_DY_MIN, BLOCK_DY_MAX, BLOCK_TRANSFORM_DEFAULT.dy),
    scale: clampNumber(
      transform?.scale,
      SCALE_MIN,
      SCALE_MAX,
      BLOCK_TRANSFORM_DEFAULT.scale,
    ),
  };
}

export function computePhotoCropStyle(
  overrides?: LayoutOverrides | null,
): CSSProperties {
  if (!overrides?.photoCrop) {
    return {};
  }
  const { focalX, focalY, zoom } = normalizePhotoCrop(overrides.photoCrop);
  const style: CSSProperties = {
    objectFit: "cover",
    objectPosition: `${focalX}% ${focalY}%`,
    transformOrigin: `${focalX}% ${focalY}%`,
  };
  if (zoom > 1) {
    style.transform = `scale(${zoom})`;
  }
  return style;
}

export function resolveThemeVariant(
  overrides?: LayoutOverrides | null,
): ThemeVariant {
  const variant = overrides?.themeVariant;
  if (variant === "navy" || variant === "yellow" || variant === "light") {
    return variant;
  }
  return "navy";
}

export function resolveHeadlineHighlight(
  overrides?: LayoutOverrides | null,
  sharedParams?: Record<string, unknown> | null,
): HeadlineHighlight {
  const raw =
    overrides?.headlineHighlight ??
    (typeof sharedParams?.headline_highlight === "string"
      ? sharedParams.headline_highlight
      : undefined);
  if (raw === "red_strip" || raw === "yellow_strip") {
    return raw;
  }
  return "none";
}

export function resolveEngineMode(
  overrides?: LayoutOverrides | null,
  sharedParams?: Record<string, unknown> | null,
): EngineMode {
  if (
    overrides?.engineMode === "ai_full_art" ||
    overrides?.engineMode === "vision_layout" ||
    overrides?.engineMode === "structured_card"
  ) {
    return overrides.engineMode;
  }
  if (overrides?.agencyMode === "ai_full_art") {
    return "ai_full_art";
  }
  const rawEngine = sharedParams?.engine_mode;
  if (
    rawEngine === "ai_full_art" ||
    rawEngine === "vision_layout" ||
    rawEngine === "structured_card"
  ) {
    return rawEngine;
  }
  const rawAgency = sharedParams?.agency_mode;
  if (rawAgency === "ai_full_art") {
    return "ai_full_art";
  }
  return "vision_layout";
}

export function resolveFontPreset(
  overrides?: LayoutOverrides | null,
): FontPreset {
  const preset = overrides?.fontPreset;
  if (preset === "modern" || preset === "poster" || preset === "editorial") {
    return preset;
  }
  return "modern";
}

export function resolveDesignVariant(
  overrides?: LayoutOverrides | null,
): DesignVariant {
  const variant = overrides?.designVariant;
  if (
    variant === "top_hero" ||
    variant === "split_left" ||
    variant === "center_stage" ||
    variant === "bottom_band"
  ) {
    return variant;
  }
  return "top_hero";
}

export function computeBlockStyle(
  overrides: LayoutOverrides | null | undefined,
  blockId: EditableBlockId,
): CSSProperties {
  const rawTransform = overrides?.blocks?.[blockId];
  if (!rawTransform) {
    return {};
  }
  const { dx, dy, scale } = normalizeBlockTransform(rawTransform);
  if (dx === 0 && dy === 0 && scale === 1) {
    return {};
  }
  return {
    transform: `translate(${dx}px, ${dy}px) scale(${scale})`,
    transformOrigin: "center center",
  };
}

export interface BackgroundPreset {
  designVariant: DesignVariant;
  themeVariant: ThemeVariant;
  logoTone: Exclude<LogoToneOverride, "auto">;
}

const PRESET_FILENAME_RE =
  /^(top|split|center|bottom)_(navy|light|yellow)_[^.\\/]+\.[^.\\/]+$/i;

const PREFIX_TO_DESIGN: Record<string, DesignVariant> = {
  top: "top_hero",
  split: "split_left",
  center: "center_stage",
  bottom: "bottom_band",
};

const THEME_TO_PRESET: Record<
  string,
  { themeVariant: ThemeVariant; logoTone: Exclude<LogoToneOverride, "auto"> }
> = {
  navy: { themeVariant: "navy", logoTone: "light" },
  light: { themeVariant: "light", logoTone: "dark" },
  yellow: { themeVariant: "yellow", logoTone: "dark" },
};

/**
 * `{prefix}_{theme}_{index}.ext` kalıbındaki havuz dosya adından tasarım önayarı çıkarır.
 * Kalıba uymayan dosya adları için `null` döndürür.
 */
export function parseBackgroundPreset(
  filename: string | null | undefined,
): BackgroundPreset | null {
  if (!filename) {
    return null;
  }
  const trimmed = filename.trim();
  if (!trimmed) {
    return null;
  }
  const baseName = trimmed.split(/[\\/]/).pop() ?? "";
  const match = PRESET_FILENAME_RE.exec(baseName);
  if (!match) {
    return null;
  }
  const prefixKey = match[1].toLowerCase();
  const themeKey = match[2].toLowerCase();
  const designVariant = PREFIX_TO_DESIGN[prefixKey];
  const themePreset = THEME_TO_PRESET[themeKey];
  if (!designVariant || !themePreset) {
    return null;
  }
  return {
    designVariant,
    themeVariant: themePreset.themeVariant,
    logoTone: themePreset.logoTone,
  };
}
