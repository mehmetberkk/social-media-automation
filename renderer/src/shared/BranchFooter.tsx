import React from "react";
import { Img } from "remotion";
import { BrandProps, FONT_STACK, resolveMediaSrc } from "../types";

export interface BranchFooterProps {
  brand: BrandProps;
  backgroundTone?: "dark" | "light";
  taglineOverride?: string;
  align?: "left" | "center" | "right";
  compact?: boolean;
}

function getAdaptiveBranchNameSize(name: string, compact: boolean): number {
  const len = name.trim().length;
  if (len > 48) {
    return compact ? 18 : 20;
  }
  if (len > 32) {
    return compact ? 20 : 23;
  }
  return compact ? 24 : 28;
}

export const BranchFooter: React.FC<BranchFooterProps> = ({
  brand,
  backgroundTone = "dark",
  taglineOverride,
  align = "left",
  compact = false,
}) => {
  const isLight = backgroundTone === "light";
  const chosenLogoPath =
    isLight && brand.logo_dark_path ? brand.logo_dark_path : brand.logo_path;
  const logoSrc = resolveMediaSrc(chosenLogoPath);
  const displayName = (brand.display_name || "").trim();
  const tagline = (taglineOverride ?? brand.brand_tagline ?? "").trim();
  const primaryColor = brand.primary_color || "#1E3A8A";
  const secondaryColor = brand.secondary_color || "#F59E0B";

  const textColor = isLight ? "#0F172A" : "#FFFFFF";
  const subTextColor = isLight ? "rgba(15, 23, 42, 0.78)" : "rgba(255, 255, 255, 0.84)";
  const nameFontSize = getAdaptiveBranchNameSize(displayName, compact);

  const justifyContent =
    align === "center"
      ? "center"
      : align === "right"
        ? "flex-end"
        : "space-between";

  return (
    <div
      style={{
        width: "100%",
        display: "flex",
        alignItems: "center",
        justifyContent,
        gap: 20,
        padding: compact ? "14px 20px" : "18px 24px",
        borderRadius: 18,
        backgroundColor: isLight
          ? "rgba(255, 255, 255, 0.88)"
          : "rgba(15, 23, 42, 0.65)",
        border: isLight
          ? "1px solid rgba(15, 23, 42, 0.12)"
          : "1px solid rgba(255, 255, 255, 0.18)",
        boxSizing: "border-box",
        fontFamily: brand.font_family || FONT_STACK,
        overflow: "hidden",
      }}
    >
      <div
        style={{
          display: "flex",
          alignItems: "center",
          gap: 16,
          minWidth: 0,
          flex: 1,
        }}
      >
        {logoSrc ? (
          <div
            style={{
              width: compact ? 64 : 78,
              height: compact ? 64 : 78,
              borderRadius: 14,
              backgroundColor: isLight
                ? "rgba(15, 23, 42, 0.05)"
                : "rgba(255, 255, 255, 0.1)",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              padding: 8,
              flexShrink: 0,
              boxSizing: "border-box",
            }}
          >
            <Img
              src={logoSrc}
              style={{
                maxWidth: "100%",
                maxHeight: "100%",
                objectFit: "contain",
              }}
            />
          </div>
        ) : (
          <div
            style={{
              width: compact ? 58 : 68,
              height: compact ? 58 : 68,
              borderRadius: 14,
              background: `linear-gradient(135deg, ${primaryColor}, ${secondaryColor})`,
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              color: "#FFFFFF",
              fontWeight: 800,
              fontSize: compact ? 22 : 26,
              flexShrink: 0,
            }}
          >
            {(displayName.slice(0, 2) || "ŞB").toUpperCase()}
          </div>
        )}

        <div
          style={{
            display: "flex",
            flexDirection: "column",
            gap: 4,
            minWidth: 0,
            flex: 1,
          }}
        >
          <div
            style={{
              color: textColor,
              fontSize: nameFontSize,
              fontWeight: 800,
              lineHeight: 1.18,
              overflowWrap: "anywhere",
              wordBreak: "break-word",
              display: "-webkit-box",
              WebkitLineClamp: 2,
              WebkitBoxOrient: "vertical",
              overflow: "hidden",
            }}
          >
            {displayName}
          </div>
          {tagline ? (
            <div
              style={{
                color: subTextColor,
                fontSize: compact ? 16 : 18,
                fontWeight: 500,
                lineHeight: 1.25,
                overflowWrap: "anywhere",
                wordBreak: "break-word",
                display: "-webkit-box",
                WebkitLineClamp: 2,
                WebkitBoxOrient: "vertical",
                overflow: "hidden",
              }}
            >
              {tagline}
            </div>
          ) : null}
        </div>
      </div>

      {brand.handle || brand.ig_handle ? (
        <div
          style={{
            flexShrink: 0,
            padding: "8px 14px",
            borderRadius: 999,
            backgroundColor: primaryColor,
            color: "#FFFFFF",
            fontSize: 17,
            fontWeight: 700,
            letterSpacing: 0.2,
            maxWidth: 260,
            overflow: "hidden",
            textOverflow: "ellipsis",
            whiteSpace: "nowrap",
          }}
        >
          @{String(brand.ig_handle || brand.handle).replace(/^@/, "")}
        </div>
      ) : null}
    </div>
  );
};
