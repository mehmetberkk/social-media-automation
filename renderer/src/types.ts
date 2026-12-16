import type { LayoutOverrides } from "./shared/layoutOverrides";
import { AssetSrcContext, resolveAssetSrc } from "./shared/resolveAssetSrc";

export type { LayoutOverrides };
export { AssetSrcContext, resolveAssetSrc };

export const FONT_STACK = '"Montserrat", "Segoe UI", Arial, sans-serif';

export interface BrandProps {
  display_name: string;
  city?: string;
  district?: string;
  handle?: string;
  ig_handle?: string;
  phone?: string;
  phone_primary?: string;
  phone_secondary?: string;
  address?: string;
  application_url?: string;
  brand_tagline?: string;
  institution_label?: string | null;
  logo_path?: string | null;
  logo_dark_path?: string | null;
  effective_logo_path?: string | null;
  primary_color: string;
  secondary_color: string;
  font_family?: string | null;
}

export interface ConceptRenderProps {
  shared_params: Record<string, unknown>;
  text_fields: Record<string, string>;
  brand_props: BrandProps;
  background_image?: string | null;
  layout_overrides?: LayoutOverrides | null;
}

export function resolveMediaSrc(
  path?: string | null,
  ctx?: AssetSrcContext,
): string | null {
  return resolveAssetSrc(path, ctx);
}

export function getStringParam(
  params: Record<string, unknown> | undefined,
  key: string,
  fallback = ""
): string {
  const value = params?.[key];
  if (typeof value === "string") {
    return value;
  }
  if (typeof value === "number") {
    return String(value);
  }
  return fallback;
}

export function getBoolParam(
  params: Record<string, unknown> | undefined,
  key: string,
  fallback = false
): boolean {
  const value = params?.[key];
  if (typeof value === "boolean") {
    return value;
  }
  if (typeof value === "string") {
    return value.toLowerCase() === "true";
  }
  return fallback;
}
