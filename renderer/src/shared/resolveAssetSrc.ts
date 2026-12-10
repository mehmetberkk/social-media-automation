import { createContext, useContext } from "react";
import { staticFile } from "remotion";

export interface AssetSrcContext {
  jobId?: number | null;
}

export const AssetSrcContext = createContext<AssetSrcContext>({
  jobId: null,
});

export function useAssetSrcContext(): AssetSrcContext {
  return useContext(AssetSrcContext);
}

export function resolveAssetSrc(
  rawPath?: string | null,
  ctx?: AssetSrcContext,
): string | null {
  if (!rawPath) {
    return null;
  }
  const trimmed = rawPath.trim();
  if (!trimmed) {
    return null;
  }

  const lower = trimmed.toLowerCase();
  if (
    lower.startsWith("http://") ||
    lower.startsWith("https://") ||
    lower.startsWith("data:") ||
    lower.startsWith("blob:")
  ) {
    return trimmed;
  }

  if (trimmed.startsWith("/") && !trimmed.startsWith("//")) {
    return trimmed;
  }

  const normalized = trimmed.replace(/\\/g, "/").replace(/^\/+/, "");
  if (normalized.startsWith("_job_assets/")) {
    return staticFile(normalized);
  }

  if (ctx?.jobId !== undefined && ctx?.jobId !== null) {
    return `/api/jobs/${ctx.jobId}/asset?src=${encodeURIComponent(trimmed)}`;
  }

  return staticFile(normalized);
}

export function useResolvedAssetSrc(rawPath?: string | null): string | null {
  const ctx = useAssetSrcContext();
  return resolveAssetSrc(rawPath, ctx);
}
