import React from "react";
import { Img } from "remotion";
import { BrandProps } from "../types";
import { resolveFontFamily } from "./fonts";
import { useResolvedAssetSrc } from "./resolveAssetSrc";

export type BranchLockupBrand = Partial<BrandProps> & {
  name?: string | null;
  corporate_title?: string | null;
  institution_label?: string | null;
};

export interface BranchLogoLockupProps {
  branch: BranchLockupBrand;
  tone?: "dark" | "light";
  corporateTitle?: string;
  logoMaxHeight?: number;
  compact?: boolean;
  direction?: "column" | "row";
  textCase?: "lower" | "preserve";
  style?: React.CSSProperties;
}

const DARK_BG_LOGO_FILTER =
  "brightness(1.05) contrast(1.1) saturate(1.2) " +
  "drop-shadow(1.2px 0 0 #FFFFFF) " +
  "drop-shadow(-1.2px 0 0 #FFFFFF) " +
  "drop-shadow(0 1.2px 0 #FFFFFF) " +
  "drop-shadow(0 -1.2px 0 #FFFFFF) " +
  "drop-shadow(0.85px 0.85px 0 #FFFFFF) " +
  "drop-shadow(-0.85px 0.85px 0 #FFFFFF) " +
  "drop-shadow(0.85px -0.85px 0 #FFFFFF) " +
  "drop-shadow(-0.85px -0.85px 0 #FFFFFF)";
const LIGHT_BG_LOGO_FILTER = "contrast(1.06) saturate(1.15)";

const DARK_NAVY = "#071A52";
const DARK_RED = "#E30613";

function getBranchNameFontSize(len: number, compact: boolean): number {
  if (len > 50) return compact ? 16.5 : 18.5;
  if (len > 38) return compact ? 18.5 : 20.5;
  if (len > 28) return compact ? 21 : 23.5;
  return compact ? 24 : 27;
}

function foldTurkish(raw: string): string {
  return raw
    .replace(/İ/g, "i")
    .replace(/I/g, "i")
    .replace(/ı/g, "i")
    .toLowerCase();
}

function containsFinalWord(raw: string): boolean {
  return /\bfinal\b/.test(foldTurkish(raw));
}

function containsInstitutionWord(raw: string): boolean {
  return /\b(kurs\w*|kolej\w*|okul\w*|lise\w*|akademi\w*)\b/.test(foldTurkish(raw));
}

function appendInstitutionLabel(rawName: string, institutionLabel?: string | null): string {
  const trimmedName = rawName.trim();
  if (!trimmedName) return "";
  const explicitLabel = (institutionLabel || "").trim();
  if (explicitLabel) {
    const foldedName = foldTurkish(trimmedName);
    const foldedLabel = foldTurkish(explicitLabel);
    if (!foldedName.includes(foldedLabel)) {
      return `${trimmedName} ${explicitLabel}`;
    }
    return trimmedName;
  }
  if (containsFinalWord(trimmedName) && !containsInstitutionWord(trimmedName)) {
    return `${trimmedName} Kurs`;
  }
  return trimmedName;
}

function formatText(text: string, textCase: "lower" | "preserve"): string {
  return textCase === "lower" ? text.toLocaleLowerCase("tr-TR") : text;
}

interface BranchNameToken {
  text: string;
  isVip: boolean;
  prefixPunct?: string;
  suffixPunct?: string;
}

function tokenizeBranchName(rawName: string): BranchNameToken[] {
  const parts = rawName.trim().split(/\s+/).filter(Boolean);
  return parts.map((token) => {
    const match = token.match(/^([([{"'“”]*)([vV][iİıI][pP])([)\]}"'“”]*)$/);
    if (match) {
      return {
        text: "VIP",
        isVip: true,
        prefixPunct: match[1] || "",
        suffixPunct: match[3] || "",
      };
    }
    return {
      text: token,
      isVip: false,
    };
  });
}

export const BranchLogoLockup: React.FC<BranchLogoLockupProps> = ({
  branch,
  tone = "light",
  corporateTitle,
  logoMaxHeight = 100,
  compact = false,
  direction = "column",
  textCase = "lower",
  style,
}) => {
  const isDarkText = tone === "dark";

  const chosenLogoPath = isDarkText
    ? branch.logo_path || branch.logo_dark_path || branch.effective_logo_path
    : branch.logo_path || branch.effective_logo_path;
  const logoSrc = useResolvedAssetSrc(chosenLogoPath);

  const rawBranchName = (branch.name || branch.display_name || "").trim();
  const effectiveBranchName = appendInstitutionLabel(
    rawBranchName,
    branch.institution_label,
  );
  const isFinalBranch = containsFinalWord(effectiveBranchName);

  const resolvedCorporateRaw = (
    corporateTitle?.trim() ||
    branch.corporate_title?.trim() ||
    branch.brand_tagline?.trim() ||
    (isFinalBranch ? "final eğitim kurumları" : "")
  ).trim();
  const corporateLine = resolvedCorporateRaw
    ? formatText(resolvedCorporateRaw, textCase)
    : "";

  const resolvedLogoHeight = compact
    ? Math.min(logoMaxHeight, 92)
    : logoMaxHeight;

  const textColor = isDarkText ? DARK_NAVY : "#FFFFFF";
  const eyebrowColor = isDarkText ? DARK_NAVY : "rgba(255, 255, 255, 0.96)";
  const vipColor = isDarkText ? DARK_RED : "#FFFFFF";
  const textShadow = isDarkText ? "none" : "0 2px 8px rgba(0, 5, 32, 0.45)";

  const nameFontSize = getBranchNameFontSize(effectiveBranchName.length, compact);
  const subtitleFontSize = compact
    ? 15.5
    : corporateLine.length > 34
      ? 14.5
      : 16.5;

  const tokens = tokenizeBranchName(effectiveBranchName);
  const isRow = direction === "row";
  const isLeftAligned = isRow || style?.alignItems === "flex-start";
  const resolvedTextAlign: React.CSSProperties["textAlign"] = isLeftAligned
    ? "left"
    : "center";

  return (
    <div
      style={{
        display: "flex",
        flexDirection: isRow ? "row" : "column",
        alignItems: "center",
        justifyContent: isRow ? "flex-start" : "center",
        gap: isRow ? 14 : compact ? 5 : 7,
        width: "100%",
        fontFamily: resolveFontFamily(branch.font_family),
        ...style,
      }}
    >
      {logoSrc ? (
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            overflow: "visible",
            padding: isRow ? 2 : 4,
            flexShrink: 0,
          }}
        >
          <Img
            src={logoSrc}
            style={{
              height: resolvedLogoHeight,
              maxHeight: resolvedLogoHeight,
              width: "auto",
              maxWidth: isRow ? 140 : compact ? 240 : 320,
              objectFit: "contain",
              display: "block",
              opacity: 1,
              filter: isDarkText ? LIGHT_BG_LOGO_FILTER : DARK_BG_LOGO_FILTER,
            }}
          />
        </div>
      ) : null}

      <div
        style={{
          display: "flex",
          flexDirection: "column",
          alignItems: isLeftAligned ? "flex-start" : "center",
          gap: compact ? 1.5 : 3,
          width: isRow ? "auto" : "100%",
          minWidth: 0,
        }}
      >
        {corporateLine ? (
          <div
            style={{
              color: eyebrowColor,
              fontSize: subtitleFontSize,
              fontWeight: 800,
              fontStyle: "italic",
              lineHeight: 1.15,
              letterSpacing: -0.2,
              textAlign: resolvedTextAlign,
              textShadow,
              maxWidth: 680,
              paddingInline: isLeftAligned ? 0 : 8,
              overflowWrap: "anywhere",
              wordBreak: "break-word",
              display: "-webkit-box",
              WebkitLineClamp: 2,
              WebkitBoxOrient: "vertical",
              overflow: "hidden",
            }}
          >
            {corporateLine}
          </div>
        ) : null}

        {tokens.length > 0 ? (
          <div
            style={{
              color: textColor,
              fontSize: nameFontSize,
              fontWeight: 900,
              fontStyle: "italic",
              lineHeight: 1.2,
              letterSpacing: -0.45,
              textAlign: resolvedTextAlign,
              textShadow,
              maxWidth: 780,
              overflowWrap: "anywhere",
              wordBreak: "break-word",
            }}
          >
            {tokens.map((tok, idx) => {
              const prevIsVip = idx > 0 && tokens[idx - 1].isVip;
              const spacer = idx > 0 && !tok.isVip && !prevIsVip ? " " : "";
              if (tok.isVip) {
                return (
                  <React.Fragment key={`vip-${idx}`}>
                    {spacer}
                    {tok.prefixPunct || null}
                    <span
                      style={{
                        display: "inline-flex",
                        alignItems: "center",
                        justifyContent: "center",
                        verticalAlign: "middle",
                        margin: "0 2.5px",
                        padding: "1px 5px",
                        borderRadius: "50%",
                        border: `1.4px solid ${vipColor}`,
                        backgroundColor: "transparent",
                        color: vipColor,
                        fontSize: Math.round(nameFontSize * 0.57),
                        fontWeight: 900,
                        fontStyle: "italic",
                        letterSpacing: -0.5,
                        lineHeight: 1,
                        transform: "translateY(-1.5px) rotate(-5deg)",
                        boxSizing: "border-box",
                      }}
                    >
                      VIP
                    </span>
                    {tok.suffixPunct || null}
                  </React.Fragment>
                );
              }

              return (
                <React.Fragment key={`${tok.text}-${idx}`}>
                  {spacer}
                  {formatText(tok.text, textCase)}
                </React.Fragment>
              );
            })}
          </div>
        ) : null}
      </div>
    </div>
  );
};
