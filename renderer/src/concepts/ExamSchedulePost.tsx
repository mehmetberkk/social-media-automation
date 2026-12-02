import React from "react";
import { AbsoluteFill, Img } from "remotion";
import { BranchFooter } from "../shared/BranchFooter";
import { SafeZone } from "../shared/SafeZone";
import {
  ConceptRenderProps,
  FONT_STACK,
  getStringParam,
  resolveMediaSrc,
} from "../types";

interface ScheduleRow {
  label: string;
  date: string;
}

interface ScheduleSection {
  title: string;
  rows: ScheduleRow[];
}

function parseSections(raw: unknown): ScheduleSection[] {
  let parsed: unknown = raw;
  if (typeof raw === "string") {
    try {
      parsed = JSON.parse(raw);
    } catch {
      parsed = [];
    }
  }
  if (!Array.isArray(parsed)) {
    return [];
  }
  return parsed
    .filter((item): item is Record<string, unknown> => Boolean(item && typeof item === "object"))
    .map((sec) => ({
      title: typeof sec.title === "string" ? sec.title : "Takvim",
      rows: Array.isArray(sec.rows)
        ? sec.rows
            .filter((r): r is Record<string, unknown> => Boolean(r && typeof r === "object"))
            .map((r) => ({
              label: typeof r.label === "string" ? r.label : "",
              date: typeof r.date === "string" ? r.date : "",
            }))
        : [],
    }));
}

export const ExamSchedulePost: React.FC<ConceptRenderProps> = ({
  shared_params,
  text_fields,
  brand_props,
}) => {
  const bgAssetSrc = resolveMediaSrc(
    getStringParam(shared_params, "background_asset_path")
  );
  const sections = parseSections(shared_params.sections_json);
  const headline = (text_fields.headline || "Sınav Takvimi").trim();
  const footerTagline = (text_fields.footer_tagline || "").trim();

  const primaryColor = brand_props.primary_color || "#1E3A8A";
  const secondaryColor = brand_props.secondary_color || "#F59E0B";

  const totalRows = sections.reduce((sum, sec) => sum + sec.rows.length, 0);
  const compactRows = totalRows > 6;

  return (
    <AbsoluteFill
      style={{
        background: `linear-gradient(160deg, #090F24 0%, ${primaryColor} 62%, #0F172A 100%)`,
        fontFamily: brand_props.font_family || FONT_STACK,
      }}
    >
      {bgAssetSrc ? (
        <Img
          src={bgAssetSrc}
          style={{
            position: "absolute",
            inset: 0,
            width: "100%",
            height: "100%",
            objectFit: "cover",
          }}
        />
      ) : null}

      <AbsoluteFill
        style={{
          background: bgAssetSrc ? "rgba(9, 15, 36, 0.78)" : "transparent",
        }}
      />

      <SafeZone
        format="post"
        style={{
          justifyContent: "space-between",
          gap: 20,
        }}
      >
        <div
          style={{
            backgroundColor: secondaryColor,
            color: "#0F172A",
            borderRadius: 20,
            padding: "20px 28px",
            textAlign: "center",
            fontSize: headline.length > 34 ? 38 : 46,
            fontWeight: 900,
            lineHeight: 1.14,
            overflowWrap: "anywhere",
            wordBreak: "break-word",
          }}
        >
          {headline}
        </div>

        <div
          style={{
            flex: 1,
            display: "flex",
            flexDirection: "column",
            justifyContent: "center",
            gap: compactRows ? 14 : 20,
            minHeight: 0,
            overflow: "hidden",
          }}
        >
          {sections.map((section, secIdx) => (
            <div
              key={`${section.title}-${secIdx}`}
              style={{
                backgroundColor: "rgba(15, 23, 42, 0.72)",
                border: "1px solid rgba(255, 255, 255, 0.16)",
                borderRadius: 20,
                padding: compactRows ? "14px 20px" : "18px 24px",
                display: "flex",
                flexDirection: "column",
                gap: compactRows ? 8 : 12,
              }}
            >
              <div
                style={{
                  color: secondaryColor,
                  fontSize: compactRows ? 22 : 26,
                  fontWeight: 800,
                  borderBottom: "1px solid rgba(255, 255, 255, 0.14)",
                  paddingBottom: 6,
                }}
              >
                {section.title}
              </div>

              {section.rows.map((row, rowIdx) => (
                <div
                  key={`${row.label}-${rowIdx}`}
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    gap: 16,
                    backgroundColor: "rgba(255, 255, 255, 0.08)",
                    borderRadius: 12,
                    padding: compactRows ? "10px 16px" : "13px 18px",
                  }}
                >
                  <span
                    style={{
                      color: "#FFFFFF",
                      fontSize: compactRows ? 22 : 25,
                      fontWeight: 700,
                      overflowWrap: "anywhere",
                      wordBreak: "break-word",
                    }}
                  >
                    {row.label}
                  </span>
                  <span
                    style={{
                      color: "#0F172A",
                      backgroundColor: "#F8FAFC",
                      borderRadius: 8,
                      padding: "6px 14px",
                      fontSize: compactRows ? 20 : 22,
                      fontWeight: 800,
                      whiteSpace: "nowrap",
                      flexShrink: 0,
                    }}
                  >
                    {row.date}
                  </span>
                </div>
              ))}
            </div>
          ))}
        </div>

        <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          {footerTagline ? (
            <div
              style={{
                textAlign: "center",
                color: "rgba(255, 255, 255, 0.9)",
                fontSize: 22,
                fontWeight: 600,
                overflowWrap: "anywhere",
                wordBreak: "break-word",
              }}
            >
              {footerTagline}
            </div>
          ) : null}

          <BranchFooter brand={brand_props} backgroundTone="dark" compact />
        </div>
      </SafeZone>
    </AbsoluteFill>
  );
};
