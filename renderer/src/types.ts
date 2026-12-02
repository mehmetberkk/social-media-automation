import { staticFile } from "remotion";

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
}

export function resolveMediaSrc(path?: string | null): string | null {
  if (!path) {
    return null;
  }
  const trimmed = path.trim();
  if (!trimmed) {
    return null;
  }
  if (
    trimmed.startsWith("http://") ||
    trimmed.startsWith("https://") ||
    trimmed.startsWith("data:")
  ) {
    return trimmed;
  }
  const normalized = trimmed.replace(/\\/g, "/").replace(/^\/+/, "");
  return staticFile(normalized);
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
