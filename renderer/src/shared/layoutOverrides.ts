import type { CSSProperties } from "react";

export const LAYOUT_OVERRIDES_VERSION = 1 as const;

export type EditableBlockId =
  | "headline"
  | "subheadline"
  | "media_block"
  | "pill_tags"
  | "footer_logo";

export const EDITABLE_BLOCK_IDS: readonly EditableBlockId[] = [
  "headline",
  "subheadline",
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

export interface LayoutOverrides {
  version: 1;
  themeVariant?: ThemeVariant;
  overlayMode?: OverlayMode;
  showTextOverlay?: boolean;
  showContactStrip?: boolean;
  logoTone?: LogoToneOverride;
  fontPreset?: FontPreset;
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

export function resolveFontPreset(
  overrides?: LayoutOverrides | null,
): FontPreset {
  const preset = overrides?.fontPreset;
  if (preset === "modern" || preset === "poster" || preset === "editorial") {
    return preset;
  }
  return "modern";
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
