import React from "react";
import { Composition } from "remotion";
import { AgencyPosterPost } from "./concepts/AgencyPosterPost";
import { BrandOverlayPost } from "./concepts/BrandOverlayPost";
import { BrandedReelVideo } from "./concepts/BrandedReelVideo";
import { EditorialCardPost } from "./concepts/EditorialCardPost";
import { ExamSchedulePost } from "./concepts/ExamSchedulePost";
import { ScholarshipExamPost } from "./concepts/ScholarshipExamPost";
import { BrandProps, ConceptRenderProps } from "./types";

const DEFAULT_BRAND_PROPS: BrandProps = {
  display_name: "Kadıköy Eğitim Şubesi",
  city: "İstanbul",
  district: "Kadıköy",
  handle: "kadikoy_egitim",
  phone_primary: "0216 000 00 00",
  phone_secondary: "0216 000 00 01",
  application_url: "https://basvuru.ornek.edu.tr/kadikoy",
  brand_tagline: "47 yıllık tecrübesiyle Türkiye'nin eğitim markası",
  primary_color: "#1E3A8A",
  secondary_color: "#F59E0B",
};

const overlayDefaultProps: ConceptRenderProps = {
  shared_params: {
    base_image_path: "",
    background_tone: "dark",
    show_phones: true,
    show_url: true,
    logo_position: "bottom_center",
  },
  text_fields: {
    caption_hook: "Yeni dönem kayıt fırsatları için şubemize bekliyoruz.",
  },
  brand_props: DEFAULT_BRAND_PROPS,
};

const editorialDefaultProps: ConceptRenderProps = {
  shared_params: {
    card_mode: "motivation",
    background_tone: "dark",
    date_badge: "YKS 2026",
  },
  text_fields: {
    headline: "Başarıya Giden Güçlü Adım",
    subheadline: "Öğrencilerimizle hedefe odaklanıyoruz",
    body_or_quote:
      "Düzenli tekrar, birebir rehberlik ve doğru kaynaklarla hayallerine ulaş.",
    quote_author: "Eğitim Rehberlik Ekibi",
    pill_tags: "#YKS, #Motivasyon, #Başarı",
  },
  brand_props: DEFAULT_BRAND_PROPS,
};

const scheduleDefaultProps: ConceptRenderProps = {
  shared_params: {
    sections_json: [
      {
        title: "2026 YKS Sınav Takvimi",
        rows: [
          { label: "TYT Oturumu", date: "20 Haziran 2026" },
          { label: "AYT Oturumu", date: "21 Haziran 2026" },
        ],
      },
    ],
  },
  text_fields: {
    headline: "ÖSYM Sınav Takvimi",
    footer_tagline: "Detaylı bilgi için şubemizi ziyaret edebilirsiniz.",
  },
  brand_props: DEFAULT_BRAND_PROPS,
};

const scholarshipDefaultProps: ConceptRenderProps = {
  shared_params: {
    base_image_path: "",
  },
  text_fields: {
    caption_hook: "Bursluluk sınavımızda yerinizi şimdiden ayırtın!",
    headline: "BURSLULUK SINAVI",
    exam_date: "16 - 17 OCAK",
    exam_days: "Cumartesi - Pazar",
    target_grades: "4, 5, 6, 7, 9, 10 ve 11. Sınıflar",
    badge_text: "1.YE SÜRPRİZ TABLET HEDİYE!",
    cta_text: "Başvuru için Hemen Bizi Arayın!",
  },
  brand_props: DEFAULT_BRAND_PROPS,
};

const reelDefaultProps: ConceptRenderProps = {
  shared_params: {
    source_video_path: "",
    overlay_style: "minimal_bottom",
    include_outro: true,
    keep_original_audio: true,
    auto_hide_top_title: true,
    audio_path: "",
    main_duration_frames: 90,
    outro_duration_frames: 60,
    duration_frames: 150,
  },
  text_fields: {
    overlay_title: "2026 Yeni Dönem Duyurusu",
    caption_hook: "Hedeflerine giden yolda yanındayız!",
  },
  brand_props: DEFAULT_BRAND_PROPS,
};

const agencyDefaultProps: ConceptRenderProps = {
  shared_params: {
    agency_mode: "vision_layout",
    art_preset: "paper_collage",
    footer_style: "floating_pill",
    base_image_path: "",
  },
  text_fields: {
    headline: "Geleceğini Bugünden Tasarla",
    subheadline: "Birebir rehberlik ve yeni dönem avantajları için bize ulaşın.",
    badge_text: "YENİ DÖNEM 2026",
  },
  brand_props: DEFAULT_BRAND_PROPS,
};

export interface ConceptCompositionRegistration {
  id: string;
  conceptCode: string;
  component: React.FC<Record<string, unknown>>;
  durationInFrames: number;
  fps: number;
  width: number;
  height: number;
  defaultProps: ConceptRenderProps;
}

export const CONCEPT_COMPONENT_REGISTRY: Readonly<
  Record<string, ConceptCompositionRegistration>
> = {
  BrandOverlayPost: {
    id: "BrandOverlayPost",
    conceptCode: "brand_overlay_post",
    component: BrandOverlayPost as unknown as React.FC<Record<string, unknown>>,
    durationInFrames: 1,
    fps: 30,
    width: 1080,
    height: 1350,
    defaultProps: overlayDefaultProps,
  },
  EditorialCardPost: {
    id: "EditorialCardPost",
    conceptCode: "editorial_card_post",
    component: EditorialCardPost as unknown as React.FC<Record<string, unknown>>,
    durationInFrames: 1,
    fps: 30,
    width: 1080,
    height: 1350,
    defaultProps: editorialDefaultProps,
  },
  ExamSchedulePost: {
    id: "ExamSchedulePost",
    conceptCode: "exam_schedule_post",
    component: ExamSchedulePost as unknown as React.FC<Record<string, unknown>>,
    durationInFrames: 1,
    fps: 30,
    width: 1080,
    height: 1350,
    defaultProps: scheduleDefaultProps,
  },
  ScholarshipExamPost: {
    id: "ScholarshipExamPost",
    conceptCode: "scholarship_exam_post",
    component: ScholarshipExamPost as unknown as React.FC<Record<string, unknown>>,
    durationInFrames: 1,
    fps: 30,
    width: 1080,
    height: 1350,
    defaultProps: scholarshipDefaultProps,
  },
  AgencyPosterPost: {
    id: "AgencyPosterPost",
    conceptCode: "agency_poster_post",
    component: AgencyPosterPost as unknown as React.FC<Record<string, unknown>>,
    durationInFrames: 1,
    fps: 30,
    width: 1080,
    height: 1350,
    defaultProps: agencyDefaultProps,
  },
  BrandedReelVideo: {
    id: "BrandedReelVideo",
    conceptCode: "branded_reel_video",
    component: BrandedReelVideo as unknown as React.FC<Record<string, unknown>>,
    durationInFrames: 540,
    fps: 30,
    width: 1080,
    height: 1920,
    defaultProps: reelDefaultProps,
  },
};

export const REGISTERED_COMPOSITION_IDS = Object.keys(CONCEPT_COMPONENT_REGISTRY);

export const RemotionRoot: React.FC = () => {
  return (
    <>
      {Object.values(CONCEPT_COMPONENT_REGISTRY).map((entry) => (
        <Composition
          key={entry.id}
          id={entry.id}
          component={entry.component}
          durationInFrames={entry.durationInFrames}
          fps={entry.fps}
          width={entry.width}
          height={entry.height}
          defaultProps={entry.defaultProps as unknown as Record<string, unknown>}
          calculateMetadata={
            entry.id === "BrandedReelVideo"
              ? ({ props }) => {
                  const sp =
                    props &&
                    typeof props === "object" &&
                    "shared_params" in props &&
                    props.shared_params &&
                    typeof props.shared_params === "object"
                      ? (props.shared_params as Record<string, unknown>)
                      : {};
                  const rawFrames = Number(sp.duration_frames);
                  if (Number.isFinite(rawFrames) && rawFrames >= 30) {
                    const safeFrames = Math.min(2760, Math.max(90, Math.round(rawFrames)));
                    return { durationInFrames: safeFrames };
                  }
                  return { durationInFrames: entry.durationInFrames };
                }
              : undefined
          }
        />
      ))}
    </>
  );
};
