import React from "react";
import { Img } from "remotion";
import { BrandProps, resolveMediaSrc } from "../types";
import {
  TEXT_DARK,
  TEXT_LIGHT,
  createBrandPalette,
  getAutoTextColor,
  getGlassCardStyle,
  hexToRgba,
} from "./designSystem";
import { resolveFontFamily } from "./fonts";

export type BrandFooterBrand = BrandProps & {
  phone_primary?: string | null;
  address?: string | null;
  logo_dark_path?: string | null;
  logo_path?: string | null;
  brand_tagline?: string | null;
  handle?: string | null;
  ig_handle?: string | null;
};

export interface BrandFooterProps {
  brand: BrandFooterBrand;
  backgroundTone?: "dark" | "light";
  /** Optional hex background used to auto-detect dark/light tone when `backgroundTone` is omitted. */
  backgroundColor?: string;
  taglineOverride?: string;
  compact?: boolean;
  showPhone?: boolean;
  showAddress?: boolean;
  showHandle?: boolean;
  maxAddressLength?: number;
  style?: React.CSSProperties;
}

function getBranchNameFontSize(name: string, compact: boolean): string {
  const len = name.trim().length;
  if (len > 48) {
    return compact ? "clamp(15px, 1.7vw, 18px)" : "clamp(17px, 1.9vw, 20px)";
  }
  if (len > 30) {
    return compact ? "clamp(17px, 1.95vw, 20px)" : "clamp(19px, 2.2vw, 23px)";
  }
  return compact ? "clamp(19px, 2.2vw, 23px)" : "clamp(22px, 2.5vw, 27px)";
}

/** Word-boundary shortening for branch street addresses so the contact column never overflows. */
function shortenAddress(address: string, maxLen: number): string {
  const clean = address.replace(/\s+/g, " ").trim();
  if (clean.length <= maxLen) {
    return clean;
  }
  const sliced = clean.slice(0, Math.max(12, maxLen - 1));
  const lastBreak = Math.max(sliced.lastIndexOf(" "), sliced.lastIndexOf(","));
  const cut = lastBreak > maxLen * 0.55 ? sliced.slice(0, lastBreak) : sliced;
  return `${cut.replace(/[,\s]+$/, "")}…`;
}

function normalizeHandle(raw: string): string {
  const cleaned = raw.trim().replace(/^@+/, "");
  return cleaned ? `@${cleaned}` : "";
}

const PhoneIcon: React.FC<{ color: string; size?: number }> = ({
  color,
  size = 15,
}) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke={color}
    strokeWidth={2.2}
    strokeLinecap="round"
    strokeLinejoin="round"
    style={{ flexShrink: 0 }}
    aria-hidden="true"
  >
    <path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72c.127.96.362 1.903.7 2.81a2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45c.907.338 1.85.573 2.81.7A2 2 0 0 1 22 16.92z" />
  </svg>
);

const MapPinIcon: React.FC<{ color: string; size?: number }> = ({
  color,
  size = 15,
}) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke={color}
    strokeWidth={2.2}
    strokeLinecap="round"
    strokeLinejoin="round"
    style={{ flexShrink: 0 }}
    aria-hidden="true"
  >
    <path d="M20 10c0 6-8 12-8 12s-8-6-8-12a8 8 0 0 1 16 0Z" />
    <circle cx="12" cy="10" r="3" />
  </svg>
);

const InstagramIcon: React.FC<{ color: string; size?: number }> = ({
  color,
  size = 14,
}) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke={color}
    strokeWidth={2.2}
    strokeLinecap="round"
    strokeLinejoin="round"
    style={{ flexShrink: 0 }}
    aria-hidden="true"
  >
    <rect x="2" y="2" width="20" height="20" rx="5" ry="5" />
    <path d="M16 11.37A4 4 0 1 1 12.63 8 4 4 0 0 1 16 11.37z" />
    <line x1="17.5" y1="6.5" x2="17.51" y2="6.5" />
  </svg>
);

export const BrandFooter: React.FC<BrandFooterProps> = ({
  brand,
  backgroundTone,
  backgroundColor,
  taglineOverride,
  compact = false,
  showPhone = true,
  showAddress = true,
  showHandle = true,
  maxAddressLength = 42,
  style,
}) => {
  const resolvedTone: "dark" | "light" =
    backgroundTone ??
    (backgroundColor
      ? getAutoTextColor(backgroundColor) === TEXT_DARK
        ? "light"
        : "dark"
      : "dark");
  const isLight = resolvedTone === "light";

  const palette = createBrandPalette(brand.primary_color, brand.secondary_color);

  // Dark background prefers dark-mode logo variant when present, falling back to primary logo.
  const chosenLogoPath = isLight
    ? brand.logo_path || brand.logo_dark_path
    : brand.logo_dark_path || brand.logo_path;
  const logoSrc = resolveMediaSrc(chosenLogoPath);

  const displayName = (brand.display_name || "").trim();
  const tagline = (taglineOverride ?? brand.brand_tagline ?? "").trim();
  const phonePrimary = showPhone ? (brand.phone_primary || "").trim() : "";
  const rawAddress = showAddress ? (brand.address || "").trim() : "";
  const shortAddress = rawAddress
    ? shortenAddress(rawAddress, compact ? Math.min(34, maxAddressLength) : maxAddressLength)
    : "";
  const handleText = showHandle
    ? normalizeHandle(String(brand.ig_handle || brand.handle || ""))
    : "";

  const hasRightBlock = Boolean(phonePrimary || shortAddress || handleText);
  const textColor = isLight ? TEXT_DARK : TEXT_LIGHT;
  const mutedTextColor = isLight
    ? "rgba(15, 23, 42, 0.78)"
    : "rgba(255, 255, 255, 0.84)";
  const iconAccent = isLight ? palette.primary : palette.accentBright;
  const glassBase = getGlassCardStyle(resolvedTone, {
    accentBorderColor: isLight ? palette.primary : palette.accentBright,
    radius: compact ? 16 : 20,
  });

  const logoBoxSize = compact ? 58 : 70;
  const monogram = (displayName.slice(0, 2) || "ŞB").toUpperCase();

  return (
    <div
      style={{
        ...glassBase,
        width: "100%",
        position: "relative",
        display: "flex",
        alignItems: "center",
        justifyContent: "space-between",
        gap: compact ? 14 : 20,
        padding: compact ? "12px 16px" : "15px 22px",
        fontFamily: resolveFontFamily(brand.font_family),
        overflow: "hidden",
        borderLeft: `5px solid ${palette.accentBright}`,
        ...style,
      }}
    >
      {/* Left: Logo + Official Branch Name + Tagline */}
      <div
        style={{
          display: "flex",
          alignItems: "center",
          gap: compact ? 12 : 16,
          flex: hasRightBlock ? "1 1 56%" : "1 1 100%",
          minWidth: 0,
        }}
      >
        {logoSrc ? (
          <div
            style={{
              width: logoBoxSize,
              height: logoBoxSize,
              borderRadius: compact ? 12 : 14,
              backgroundColor: isLight
                ? "rgba(15, 23, 42, 0.05)"
                : "rgba(255, 255, 255, 0.10)",
              border: `1px solid ${
                isLight ? "rgba(15, 23, 42, 0.08)" : "rgba(255, 255, 255, 0.14)"
              }`,
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              padding: 7,
              flexShrink: 0,
              boxSizing: "border-box",
            }}
          >
            <Img
              src={logoSrc}
              style={{
                maxWidth: "100%",
                maxHeight: "100%",
                width: "auto",
                height: "auto",
                objectFit: "contain",
              }}
            />
          </div>
        ) : (
          <div
            style={{
              width: logoBoxSize,
              height: logoBoxSize,
              borderRadius: compact ? 12 : 14,
              background: `linear-gradient(135deg, ${palette.primary} 0%, ${palette.secondary} 100%)`,
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              color: palette.onPrimary,
              fontWeight: 900,
              fontSize: compact ? 20 : 24,
              letterSpacing: -0.5,
              flexShrink: 0,
              boxShadow: `0 6px 18px ${hexToRgba(palette.primary, 0.32)}`,
            }}
          >
            {monogram}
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
              fontSize: getBranchNameFontSize(displayName, compact),
              fontWeight: 800,
              lineHeight: 1.15,
              letterSpacing: -0.2,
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
                color: mutedTextColor,
                fontSize: compact ? 14 : 16,
                fontWeight: 600,
                lineHeight: 1.25,
                overflowWrap: "anywhere",
                wordBreak: "break-word",
                display: "-webkit-box",
                WebkitLineClamp: compact ? 1 : 2,
                WebkitBoxOrient: "vertical",
                overflow: "hidden",
              }}
            >
              {tagline}
            </div>
          ) : null}
        </div>
      </div>

      {/* Right: Phone, Shortened Address & @handle */}
      {hasRightBlock ? (
        <div
          style={{
            display: "flex",
            flexDirection: "column",
            alignItems: "flex-end",
            justifyContent: "center",
            gap: compact ? 5 : 6,
            flex: "0 1 42%",
            maxWidth: compact ? "44%" : "46%",
            minWidth: 0,
            paddingLeft: compact ? 10 : 14,
            borderLeft: `1px solid ${
              isLight ? "rgba(15, 23, 42, 0.10)" : "rgba(255, 255, 255, 0.14)"
            }`,
          }}
        >
          {phonePrimary ? (
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: 6,
                maxWidth: "100%",
                minWidth: 0,
                color: textColor,
                fontSize: compact ? 14 : 16,
                fontWeight: 700,
                fontVariantNumeric: "tabular-nums",
              }}
            >
              <PhoneIcon color={iconAccent} size={compact ? 14 : 15} />
              <span
                style={{
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  whiteSpace: "nowrap",
                }}
              >
                {phonePrimary}
              </span>
            </div>
          ) : null}

          {shortAddress ? (
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: 6,
                maxWidth: "100%",
                minWidth: 0,
                color: mutedTextColor,
                fontSize: compact ? 13 : 14,
                fontWeight: 600,
              }}
            >
              <MapPinIcon color={iconAccent} size={compact ? 13 : 14} />
              <span
                style={{
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  whiteSpace: "nowrap",
                }}
              >
                {shortAddress}
              </span>
            </div>
          ) : null}

          {handleText ? (
            <div
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: 6,
                maxWidth: "100%",
                padding: compact ? "5px 11px" : "6px 13px",
                borderRadius: 999,
                backgroundColor: palette.primary,
                color: palette.onPrimary,
                fontSize: compact ? 13 : 15,
                fontWeight: 800,
                letterSpacing: 0.15,
                boxShadow: `0 4px 14px ${hexToRgba(palette.primary, 0.28)}`,
              }}
            >
              <InstagramIcon color={palette.onPrimary} size={compact ? 13 : 14} />
              <span
                style={{
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  whiteSpace: "nowrap",
                }}
              >
                {handleText}
              </span>
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
};
