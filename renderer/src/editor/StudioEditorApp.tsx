import React, {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { Player } from "@remotion/player";
import {
  AgencyMode,
  BLOCK_DX_MAX,
  BLOCK_DX_MIN,
  BLOCK_DY_MAX,
  BLOCK_DY_MIN,
  BlockTransformOverride,
  DesignVariant,
  EditableBlockId,
  EngineMode,
  FOCAL_DEFAULT,
  FOCAL_MAX,
  FOCAL_MIN,
  FooterStyle,
  FreeLayoutSpec,
  HeadlineHighlight,
  LayoutOverrides,
  PhotoCropOverride,
  SCALE_MAX,
  SCALE_MIN,
  ScrimDirection,
  ThemeVariant,
  ZOOM_MAX,
  ZOOM_MIN,
  clampNumber,
  parseBackgroundPreset,
  resolveEngineMode,
  resolveHeadlineHighlight,
} from "../shared/layoutOverrides";
import { AssetSrcContext } from "../shared/resolveAssetSrc";
import type { BrandProps, ConceptRenderProps } from "../types";

export interface EditorTextFieldSpec {
  name: string;
  label: string;
  type: "text" | "textarea";
  max_chars: number;
  required: boolean;
  max_lines?: number | null;
  placeholder?: string;
}

export interface EditorJobInfo {
  id: number;
  batch_id: number;
  branch_id: number;
  status: string;
  read_only: boolean;
  read_only_reason: string | null;
  revision: number;
  text_fields: Record<string, string>;
  caption: string;
  background_image_path: string | null;
  background_source: {
    provider: string;
    photo_id?: string | null;
    photographer_name?: string | null;
    source_page_url?: string | null;
    local_path?: string | null;
  } | null;
  stock_photo_query: string;
  initial_search_query: string;
  layout_overrides: LayoutOverrides;
  has_saved_overrides: boolean;
  layout_overrides_error: string | null;
  ignored_blocks: string[];
}

export interface EditorConceptInfo {
  code: string;
  name: string;
  version: string;
  composition_id: string;
  width: number;
  height: number;
  safe_zone: {
    top: number;
    bottom: number;
    left: number;
    right: number;
  };
  editor: {
    enabled: boolean;
    editable_blocks: EditableBlockId[];
    photo_orientation: "landscape" | "portrait";
    default_stock_queries: string[];
    target_frame_width: number;
    target_frame_height: number;
  };
  text_field_specs: EditorTextFieldSpec[];
}

export interface EditorContextResponse {
  job: EditorJobInfo;
  concept: EditorConceptInfo;
  render_props: {
    shared_params: Record<string, unknown>;
    text_fields: Record<string, string>;
    brand_props: BrandProps;
    background_image?: string | null;
  };
  stock_providers: {
    available: Array<"unsplash" | "pixabay">;
    default_provider_filter: "all" | "unsplash" | "pixabay";
    offline_fallback_only: boolean;
    status_message: string | null;
  };
  notices: {
    third_party_brand_reminder: string;
  };
}

export interface StockPhotoCandidate {
  provider: "unsplash" | "pixabay" | "local_pool";
  photo_id: string;
  preview_url: string;
  photographer_name: string;
  photographer_url: string;
  source_page_url: string;
  width: number;
  height: number;
  orientation: "landscape" | "portrait" | "square" | "unknown";
  local_filename: string | null;
  is_cached_locally: boolean;
  low_resolution_warning: boolean;
}

export interface StockSearchResponse {
  mode: "stock" | "local_pool" | "empty";
  query: string;
  orientation: "landscape" | "portrait";
  provider_filter: "all" | "unsplash" | "pixabay";
  available_providers: Array<"unsplash" | "pixabay">;
  candidates: StockPhotoCandidate[];
  cache_hit: boolean;
  warnings: string[];
  status_message: string | null;
}

interface EditorAIStatus {
  configured: boolean;
  mode: string;
  text_model: string;
  image_model: string;
}

interface EditorAICandidate {
  draft_id: string;
  source_draft_id?: string;
  preview_url: string;
  prompt_used: string;
  layout: DesignVariant;
  theme: ThemeVariant;
  concept_code: string;
  model: string;
  lock_brand_palette?: boolean;
  style_reference_ids?: string[];
  style_references_count?: number;
}

interface EditorStyleReference {
  id: string;
  filename: string;
  url: string;
  label: string;
  category?: string;
  is_hero?: boolean;
}

interface EditorAISaveResponse {
  ok: boolean;
  draft_id: string;
  concept_code: string;
  filename: string;
  path: string;
  url: string;
  size_bytes: number;
  preset: {
    designVariant?: DesignVariant | null;
    themeVariant?: ThemeVariant | null;
    logoTone?: "auto" | "light" | "dark" | null;
  } | null;
}

export interface StudioEditorAppProps {
  jobId: number;
  compositions: Record<string, React.FC<ConceptRenderProps>>;
}

const REFERENCE_WIDTH = 1080;
const REFERENCE_HEIGHT = 1350;
const DEFAULT_SAFE_ZONE = { top: 60, bottom: 60, left: 60, right: 60 };
const SAFE_ZONE_TOLERANCE_PX = 2.0;
const MULTI_VARIANT_COMPOSITIONS = new Set([
  "ScholarshipExamPost",
  "EditorialCardPost",
  "BrandOverlayPost",
  "ExamSchedulePost",
]);

const FONT_PRESET_OPTIONS = [
  { value: "modern", label: "Modern" },
  { value: "poster", label: "Afiş (Oswald)" },
  { value: "editorial", label: "El Yazısı (Caveat)" },
] as const;

const DESIGN_VARIANT_OPTIONS = [
  { value: "top_hero", label: "Üst Başlık" },
  { value: "split_left", label: "Sol-Sağ Bölünmüş" },
  { value: "center_stage", label: "Merkez Sahne" },
  { value: "bottom_band", label: "Alt Bant" },
] as const;

const BLOCK_LABELS: Record<EditableBlockId, string> = {
  headline: "Ana Başlık",
  subheadline: "Alt Başlık / Metin",
  exam_date: "Sınav Tarihi",
  target_grades: "Hedef Sınıflar",
  badge_text: "Ödül / Vurgu Rozeti",
  media_block: "Orta Medya Bloğu",
  pill_tags: "Etiketler",
  footer_logo: "Alt Logo / İmza",
};

const PROVIDER_LABELS: Record<string, string> = {
  unsplash: "Unsplash",
  pixabay: "Pixabay",
  local_pool: "Yerel Havuz",
};

type InspectorTab = "design" | "media" | "texts";

interface ToastState {
  id: number;
  kind: "success" | "error";
  message: string;
}

const BLOCK_TO_FIELD_ALIASES: Partial<Record<EditableBlockId, string[]>> = {
  subheadline: ["subtitle", "body", "description"],
  badge_text: ["badge"],
  pill_tags: ["tags"],
};

const STATUS_BADGE_CLASS: Record<string, string> = {
  TASLAK: "badge-taslak",
  METIN_HAZIR: "badge-metin-hazir",
  KUYRUKTA: "badge-kuyrukta",
  RENDER_KUYRUKTA: "badge-kuyrukta",
  RENDER_EDILIYOR: "badge-kuyrukta",
  RENDER_EDILDI: "badge-render-edildi",
  ONAYLANDI: "badge-onaylandi",
  PAYLASILDI: "badge-paylasildi",
  REVIZE: "badge-revize",
  HATA: "badge-hata",
};

const STATUS_LABELS: Record<string, string> = {
  TASLAK: "Taslak",
  METIN_HAZIR: "Metin Hazır",
  KUYRUKTA: "Kuyrukta",
  RENDER_KUYRUKTA: "Kuyrukta",
  RENDER_EDILIYOR: "Render Ediliyor",
  RENDER_EDILDI: "Render Edildi",
  ONAYLANDI: "Onaylandı",
  PAYLASILDI: "Paylaşıldı",
  REVIZE: "Revize",
  HATA: "Hata",
};

const THEME_VARIANT_OPTIONS = [
  { value: "navy", label: "Lacivert", dotColor: "#1e3a8a" },
  { value: "yellow", label: "Sarı", dotColor: "#eab308" },
  { value: "light", label: "Açık", dotColor: "#f8fafc" },
] as const;

function createDefaultOverrides(): LayoutOverrides {
  return {
    version: 1,
    photoCrop: { ...FOCAL_DEFAULT },
    blocks: {},
  };
}

function sanitizeOverrides(raw?: LayoutOverrides | null): LayoutOverrides {
  if (!raw) {
    return createDefaultOverrides();
  }
  const crop = raw.photoCrop;
  const normalizedCrop: PhotoCropOverride = {
    focalX: clampNumber(crop?.focalX, FOCAL_MIN, FOCAL_MAX, FOCAL_DEFAULT.focalX),
    focalY: clampNumber(crop?.focalY, FOCAL_MIN, FOCAL_MAX, FOCAL_DEFAULT.focalY),
    zoom: clampNumber(crop?.zoom, ZOOM_MIN, ZOOM_MAX, FOCAL_DEFAULT.zoom),
  };
  const blocks: Partial<Record<EditableBlockId, BlockTransformOverride>> = {};
  if (raw.blocks) {
    for (const [key, val] of Object.entries(raw.blocks)) {
      if (!val) continue;
      const blockId = key as EditableBlockId;
      blocks[blockId] = {
        dx: clampNumber(val.dx, BLOCK_DX_MIN, BLOCK_DX_MAX, 0),
        dy: clampNumber(val.dy, BLOCK_DY_MIN, BLOCK_DY_MAX, 0),
        scale: clampNumber(val.scale, SCALE_MIN, SCALE_MAX, 1),
      };
    }
  }
  return {
    version: 1,
    ...(raw.themeVariant ? { themeVariant: raw.themeVariant } : {}),
    ...(raw.overlayMode ? { overlayMode: raw.overlayMode } : {}),
    ...(typeof raw.showTextOverlay === "boolean"
      ? { showTextOverlay: raw.showTextOverlay }
      : {}),
    ...(typeof raw.showContactStrip === "boolean"
      ? { showContactStrip: raw.showContactStrip }
      : {}),
    ...(raw.logoTone ? { logoTone: raw.logoTone } : {}),
    ...(raw.fontPreset ? { fontPreset: raw.fontPreset } : {}),
    ...(raw.designVariant ? { designVariant: raw.designVariant } : {}),
    ...(raw.agencyMode ? { agencyMode: raw.agencyMode } : {}),
    ...(raw.engineMode ? { engineMode: raw.engineMode } : {}),
    ...(raw.headlineHighlight ? { headlineHighlight: raw.headlineHighlight } : {}),
    ...(raw.artPreset ? { artPreset: raw.artPreset } : {}),
    ...(raw.footerStyle ? { footerStyle: raw.footerStyle } : {}),
    ...(raw.freeLayout ? { freeLayout: raw.freeLayout } : {}),
    photoCrop: normalizedCrop,
    blocks,
  };
}

function isEditableTextTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) {
    return false;
  }
  const tag = target.tagName.toLowerCase();
  if (tag === "input" || tag === "textarea" || tag === "select") {
    return true;
  }
  if (target.isContentEditable) {
    return true;
  }
  return Boolean(target.closest("input, textarea, select, [contenteditable='true']"));
}

interface DragState {
  mode: "block" | "photo";
  blockId?: EditableBlockId;
  startClientX: number;
  startClientY: number;
  startDx: number;
  startDy: number;
  startFocalX: number;
  startFocalY: number;
  baseRect: {
    left: number;
    top: number;
    right: number;
    bottom: number;
  } | null;
}

interface BlockBoundsInfo {
  blockId: EditableBlockId;
  left: number;
  top: number;
  width: number;
  height: number;
  outOfSafeZone: boolean;
}

export const StudioEditorApp: React.FC<StudioEditorAppProps> = ({
  jobId,
  compositions,
}) => {
  const [context, setContext] = useState<EditorContextResponse | null>(null);
  const [contextLoading, setContextLoading] = useState<boolean>(true);
  const [contextError, setContextError] = useState<string | null>(null);

  const [layoutOverrides, setLayoutOverrides] = useState<LayoutOverrides>(
    createDefaultOverrides
  );
  const [layoutErrorNotice, setLayoutErrorNotice] = useState<string | null>(null);
  const [selectedBlock, setSelectedBlock] = useState<EditableBlockId | null>(null);
  const [photoPanMode, setPhotoPanMode] = useState<boolean>(false);
  const [showSafeZone, setShowSafeZone] = useState<boolean>(true);
  const [isDirty, setIsDirty] = useState<boolean>(false);

  const [searchQuery, setSearchQuery] = useState<string>("");
  const [providerFilter, setProviderFilter] = useState<"all" | "unsplash" | "pixabay" | "local_pool">("all");
  const [searchLoading, setSearchLoading] = useState<boolean>(false);
  const [searchError, setSearchError] = useState<string | null>(null);
  const [searchResponse, setSearchResponse] = useState<StockSearchResponse | null>(null);
  const [activeCandidateIdx, setActiveCandidateIdx] = useState<number>(0);
  const [selectedCandidate, setSelectedCandidate] = useState<StockPhotoCandidate | null>(
    null
  );
  const [brokenImageKeys, setBrokenImageKeys] = useState<Record<string, boolean>>({});

  const [canvasScale, setCanvasScale] = useState<number>(0.48);
  const [blockBounds, setBlockBounds] = useState<BlockBoundsInfo[]>([]);
  const [overflowBlocks, setOverflowBlocks] = useState<EditableBlockId[]>([]);

  const [textValues, setTextValues] = useState<Record<string, string>>({});
  const [captionValue, setCaptionValue] = useState<string>("");
  const [actionBusy, setActionBusy] = useState<"draft" | "approve" | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionWarnings, setActionWarnings] = useState<string[]>([]);
  const [overflowConfirm, setOverflowConfirm] = useState<EditableBlockId[] | null>(null);
  const [downloadFailure, setDownloadFailure] = useState<string | null>(null);

  const [inspectorTab, setInspectorTab] = useState<InspectorTab>("design");
  const [pendingFocusField, setPendingFocusField] = useState<string | null>(null);
  const [toast, setToast] = useState<ToastState | null>(null);

  const [aiStatus, setAiStatus] = useState<EditorAIStatus | null>(null);
  const [aiStatusLoading, setAiStatusLoading] = useState<boolean>(true);
  const [aiPanelOpen, setAiPanelOpen] = useState<boolean>(false);
  const [aiLayout, setAiLayout] = useState<DesignVariant>("top_hero");
  const [aiTheme, setAiTheme] = useState<ThemeVariant>("navy");
  const [aiIdea, setAiIdea] = useState<string>("");
  const [aiRevisionText, setAiRevisionText] = useState<string>("");
  const [aiSaveLabel, setAiSaveLabel] = useState<string>("");
  const [aiDraftChain, setAiDraftChain] = useState<EditorAICandidate[]>([]);
  const [aiActiveVersionIdx, setAiActiveVersionIdx] = useState<number>(0);
  const [aiGenerating, setAiGenerating] = useState<boolean>(false);
  const [aiEditing, setAiEditing] = useState<boolean>(false);
  const [aiSaving, setAiSaving] = useState<boolean>(false);
  const [aiError, setAiError] = useState<string | null>(null);
  const [aiLockBrandPalette, setAiLockBrandPalette] = useState<boolean>(true);
  const [aiStyleRefs, setAiStyleRefs] = useState<EditorStyleReference[]>([]);
  const [aiSelectedStyleRefIds, setAiSelectedStyleRefIds] = useState<string[]>([]);
  const [aiStyleRefUploading, setAiStyleRefUploading] = useState<boolean>(false);
  const [confirmDeleteStyleRefId, setConfirmDeleteStyleRefId] = useState<string | null>(null);
  const [deletingStyleRefId, setDeletingStyleRefId] = useState<string | null>(null);
  const [confirmDeletePoolKey, setConfirmDeletePoolKey] = useState<string | null>(null);
  const [deletingPoolKey, setDeletingPoolKey] = useState<string | null>(null);
  const [analyzingLayout, setAnalyzingLayout] = useState<boolean>(false);
  const [isLightTheme, setIsLightTheme] = useState<boolean>(() =>
    typeof document !== "undefined" &&
    document.documentElement.getAttribute("data-theme") === "light"
  );

  const stageViewportRef = useRef<HTMLDivElement | null>(null);
  const canvasBoxRef = useRef<HTMLDivElement | null>(null);
  const dragStateRef = useRef<DragState | null>(null);
  const textInputRefs = useRef<
    Record<string, HTMLInputElement | HTMLTextAreaElement | null>
  >({});

  const navOrigin = useMemo(() => {
    if (typeof window === "undefined") {
      return { fromStudio: false, queryBatchId: null as string | null };
    }
    const params = new URLSearchParams(window.location.search);
    return {
      fromStudio: params.get("from") === "studio",
      queryBatchId: params.get("batch"),
    };
  }, []);

  const readOnly = Boolean(context?.job.read_only);
  const editableBlocks = context?.concept.editor.editable_blocks ?? [];
  const safeZone = context?.concept.safe_zone ?? DEFAULT_SAFE_ZONE;

  // Fetch initial editor context
  useEffect(() => {
    let cancelled = false;
    setContextLoading(true);
    setContextError(null);
    fetch(`/api/jobs/${jobId}/editor-context`, {
      headers: { Accept: "application/json" },
    })
      .then(async (res) => {
        if (!res.ok) {
          let detail = `Editör bağlamı yüklenemedi (HTTP ${res.status}).`;
          try {
            const payload = (await res.json()) as { detail?: string };
            if (payload?.detail) detail = payload.detail;
          } catch {
            // ignore non-json
          }
          throw new Error(detail);
        }
        return (await res.json()) as EditorContextResponse;
      })
      .then((data) => {
        if (cancelled) return;
        setContext(data);
        const sanitized = sanitizeOverrides(data.job.layout_overrides);
        if (data.concept.composition_id === "AgencyPosterPost") {
          const resolvedEngine = resolveEngineMode(
            sanitized,
            data.render_props.shared_params,
          );
          const resolvedHighlight = resolveHeadlineHighlight(
            sanitized,
            data.render_props.shared_params,
          );
          sanitized.engineMode = resolvedEngine;
          sanitized.agencyMode =
            resolvedEngine === "ai_full_art" ? "ai_full_art" : "vision_layout";
          sanitized.headlineHighlight = resolvedHighlight;
          if (
            !sanitized.artPreset &&
            typeof data.render_props.shared_params?.art_preset === "string" &&
            data.render_props.shared_params.art_preset.trim()
          ) {
            sanitized.artPreset = data.render_props.shared_params.art_preset.trim();
          }
          if (
            !sanitized.footerStyle &&
            typeof data.render_props.shared_params?.footer_style === "string" &&
            data.render_props.shared_params.footer_style.trim()
          ) {
            sanitized.footerStyle = data.render_props.shared_params.footer_style.trim() as FooterStyle;
          }
        }
        setLayoutOverrides(sanitized);
        setLayoutErrorNotice(data.job.layout_overrides_error ?? null);
        setTextValues({ ...(data.job.text_fields || {}) });
        setCaptionValue(data.job.caption || "");
        const initialQ = data.job.initial_search_query || "";
        setSearchQuery(initialQ);
        const defaultFilter = data.stock_providers?.default_provider_filter || "all";
        setProviderFilter(defaultFilter);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setContextError(
          err instanceof Error ? err.message : "Editör bağlamı yüklenemedi."
        );
      })
      .finally(() => {
        if (!cancelled) setContextLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [jobId]);

  // Fetch AI service status on mount
  useEffect(() => {
    let cancelled = false;
    setAiStatusLoading(true);
    fetch("/api/v1/ai/status", { headers: { Accept: "application/json" } })
      .then(async (res) => {
        if (!res.ok) throw new Error("AI status failed");
        return (await res.json()) as EditorAIStatus;
      })
      .then((data) => {
        if (!cancelled) setAiStatus(data);
      })
      .catch(() => {
        if (!cancelled) {
          setAiStatus({
            configured: false,
            mode: "unconfigured",
            text_model: "",
            image_model: "",
          });
        }
      })
      .finally(() => {
        if (!cancelled) setAiStatusLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // Fetch style references for Agency AI panel
  useEffect(() => {
    let cancelled = false;
    fetch("/api/v1/agency/style-references", { headers: { Accept: "application/json" } })
      .then(async (res) => {
        if (!res.ok) return { references: [] as EditorStyleReference[] };
        return (await res.json()) as { references?: EditorStyleReference[] };
      })
      .then((data) => {
        if (!cancelled) setAiStyleRefs(Array.isArray(data.references) ? data.references : []);
      })
      .catch(() => {
        if (!cancelled) setAiStyleRefs([]);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // Sync AI defaults with currently active designVariant & themeVariant
  useEffect(() => {
    if (layoutOverrides.designVariant) {
      setAiLayout(layoutOverrides.designVariant);
    }
  }, [layoutOverrides.designVariant]);

  useEffect(() => {
    if (layoutOverrides.themeVariant) {
      setAiTheme(layoutOverrides.themeVariant);
    }
  }, [layoutOverrides.themeVariant]);

  const runSearch = useCallback(
    async (opts: {
      conceptCode: string;
      query: string;
      provider: "all" | "unsplash" | "pixabay" | "local_pool";
      forceRefresh?: boolean;
      selectLocalFilename?: string;
    }) => {
      setSearchLoading(true);
      setSearchError(null);
      try {
        const params = new URLSearchParams({
          concept: opts.conceptCode,
          job_id: String(jobId),
          query: opts.query,
          provider: opts.provider,
          force_refresh: opts.forceRefresh ? "true" : "false",
        });
        const res = await fetch(`/api/stock-photos/search?${params.toString()}`, {
          headers: { Accept: "application/json" },
        });
        if (!res.ok) {
          let detail = `Görsel araması başarısız (HTTP ${res.status}).`;
          try {
            const payload = (await res.json()) as { detail?: string };
            if (payload?.detail) detail = payload.detail;
          } catch {
            // ignore
          }
          throw new Error(detail);
        }
        const data = (await res.json()) as StockSearchResponse;
        setSearchResponse(data);
        let nextIdx = 0;
        if (opts.selectLocalFilename) {
          const foundIdx = data.candidates.findIndex(
            (c) =>
              c.provider === "local_pool" &&
              (c.local_filename === opts.selectLocalFilename ||
                c.photo_id === opts.selectLocalFilename)
          );
          if (foundIdx >= 0) nextIdx = foundIdx;
        }
        setActiveCandidateIdx(nextIdx);
        setBrokenImageKeys({});
      } catch (err: unknown) {
        setSearchError(
          err instanceof Error
            ? err.message
            : "Arama sırasında ağ veya sunucu hatası oluştu."
        );
      } finally {
        setSearchLoading(false);
      }
    },
    [jobId]
  );

  // Trigger initial search once context arrives
  useEffect(() => {
    if (!context) return;
    void runSearch({
      conceptCode: context.concept.code,
      query: context.job.initial_search_query || "",
      provider: context.stock_providers?.default_provider_filter || "all",
      forceRefresh: false,
    });
  }, [context, runSearch]);

  // Warn on unsaved changes before navigating away
  useEffect(() => {
    if (!isDirty) return;
    const handler = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", handler);
    return () => window.removeEventListener("beforeunload", handler);
  }, [isDirty]);

  // Auto-dismiss floating toast after 2.5 seconds
  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => {
      setToast((curr) => (curr && curr.id === toast.id ? null : curr));
    }, 2500);
    return () => window.clearTimeout(timer);
  }, [toast]);

  // Focus requested text field when switching to Metinler tab
  useEffect(() => {
    if (inspectorTab !== "texts" || !pendingFocusField) return;
    const target = textInputRefs.current[pendingFocusField];
    if (target) {
      window.requestAnimationFrame(() => {
        target.focus();
        target.scrollIntoView({ block: "nearest", behavior: "smooth" });
      });
      setPendingFocusField(null);
    }
  }, [inspectorTab, pendingFocusField]);

  // Sync light/dark theme if changed from another tab or left rail
  useEffect(() => {
    const syncTheme = () => {
      try {
        const saved =
          window.localStorage.getItem("studio-theme") ||
          window.localStorage.getItem("studio_theme") ||
          window.localStorage.getItem("theme");
        const light = saved === "light";
        if (light) {
          document.documentElement.setAttribute("data-theme", "light");
        } else {
          document.documentElement.removeAttribute("data-theme");
        }
        setIsLightTheme(light);
      } catch {
        // ignore storage errors
      }
    };
    window.addEventListener("storage", syncTheme);
    return () => window.removeEventListener("storage", syncTheme);
  }, []);

  const toggleTheme = () => {
    const nextLight = !isLightTheme;
    setIsLightTheme(nextLight);
    if (nextLight) {
      document.documentElement.setAttribute("data-theme", "light");
    } else {
      document.documentElement.removeAttribute("data-theme");
    }
    try {
      const val = nextLight ? "light" : "dark";
      window.localStorage.setItem("studio-theme", val);
      window.localStorage.setItem("studio_theme", val);
    } catch {
      // ignore storage errors
    }
  };

  // Fit 1080x1350 reference canvas responsively via ResizeObserver
  useEffect(() => {
    const container = stageViewportRef.current;
    if (!container) return;

    const updateScale = () => {
      const rect = container.getBoundingClientRect();
      const availWidth = Math.max(260, rect.width - 32);
      const availHeight = Math.max(360, window.innerHeight - 190);
      const scaleW = availWidth / REFERENCE_WIDTH;
      const scaleH = availHeight / REFERENCE_HEIGHT;
      const nextScale = Math.max(0.24, Math.min(0.85, Math.min(scaleW, scaleH)));
      setCanvasScale(nextScale);
    };

    updateScale();
    const observer = new ResizeObserver(() => updateScale());
    observer.observe(container);
    window.addEventListener("resize", updateScale);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", updateScale);
    };
  }, [context]);

  // Preload adjacent carousel candidates (prev & next)
  const candidates = searchResponse?.candidates ?? [];
  useEffect(() => {
    if (candidates.length <= 1) return;
    const preloadIndices = [activeCandidateIdx - 1, activeCandidateIdx + 1];
    for (const idx of preloadIndices) {
      if (idx >= 0 && idx < candidates.length) {
        const url = candidates[idx]?.preview_url;
        if (url) {
          const img = new window.Image();
          img.src = url;
        }
      }
    }
  }, [activeCandidateIdx, candidates]);

  const activeCandidate =
    candidates.length > 0 && activeCandidateIdx < candidates.length
      ? candidates[activeCandidateIdx]
      : null;

  const candidateKey = (c: StockPhotoCandidate) => `${c.provider}:${c.photo_id}`;

  const selectCandidate = useCallback(
    (index: number) => {
      if (index < 0 || index >= candidates.length) return;
      setActiveCandidateIdx(index);
      if (!readOnly) {
        const chosen = candidates[index];
        setSelectedCandidate(chosen);
        if (chosen.provider === "local_pool") {
          const preset = parseBackgroundPreset(
            chosen.local_filename || chosen.photo_id
          );
          if (preset) {
            setLayoutOverrides((prev) => ({
              ...prev,
              designVariant: preset.designVariant,
              themeVariant: preset.themeVariant,
              logoTone: preset.logoTone,
              overlayMode: "clean",
            }));
          }
        }
        setIsDirty(true);
      }
    },
    [candidates, readOnly]
  );

  // Keyboard priority:
  // 1) Text inputs keep cursor movement
  // 2) Selected block nudges by 1px (Shift+10px) and Esc clears selection
  // 3) No block selected navigates carousel with Left/Right
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (isEditableTextTarget(event.target) || isEditableTextTarget(document.activeElement)) {
        return;
      }

      if (selectedBlock) {
        if (event.key === "Escape") {
          event.preventDefault();
          setSelectedBlock(null);
          return;
        }
        if (readOnly) {
          return;
        }
        const step = event.shiftKey ? 10 : 1;
        let deltaX = 0;
        let deltaY = 0;
        if (event.key === "ArrowLeft") deltaX = -step;
        else if (event.key === "ArrowRight") deltaX = step;
        else if (event.key === "ArrowUp") deltaY = -step;
        else if (event.key === "ArrowDown") deltaY = step;
        else return;

        event.preventDefault();
        setLayoutOverrides((prev) => {
          const current = prev.blocks?.[selectedBlock] ?? { dx: 0, dy: 0, scale: 1 };
          const nextDx = clampNumber((current.dx ?? 0) + deltaX, BLOCK_DX_MIN, BLOCK_DX_MAX, 0);
          const nextDy = clampNumber((current.dy ?? 0) + deltaY, BLOCK_DY_MIN, BLOCK_DY_MAX, 0);
          return {
            ...prev,
            version: 1,
            blocks: {
              ...prev.blocks,
              [selectedBlock]: {
                dx: nextDx,
                dy: nextDy,
                scale: clampNumber(current.scale, SCALE_MIN, SCALE_MAX, 1),
              },
            },
          };
        });
        setIsDirty(true);
        return;
      }

      if (candidates.length > 0) {
        if (event.key === "ArrowLeft") {
          event.preventDefault();
          const prevIdx = (activeCandidateIdx - 1 + candidates.length) % candidates.length;
          selectCandidate(prevIdx);
        } else if (event.key === "ArrowRight") {
          event.preventDefault();
          const nextIdx = (activeCandidateIdx + 1) % candidates.length;
          selectCandidate(nextIdx);
        }
      }
    };

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [activeCandidateIdx, candidates.length, readOnly, selectCandidate, selectedBlock]);

  // Measure block bounding boxes for 60px safe-zone check and text overflow at up to 120% scale
  useEffect(() => {
    if (!context) return;
    const measure = () => {
      const canvasEl = canvasBoxRef.current;
      if (!canvasEl) return;
      const canvasRect = canvasEl.getBoundingClientRect();
      if (canvasRect.width <= 0 || canvasRect.height <= 0) return;

      const effectiveScale = canvasRect.width / REFERENCE_WIDTH;
      const blockElements = canvasEl.querySelectorAll<HTMLElement>("[data-editor-block]");
      const nextBounds: BlockBoundsInfo[] = [];
      const nextOverflows: EditableBlockId[] = [];

      blockElements.forEach((el) => {
        const rawId = el.getAttribute("data-editor-block") as EditableBlockId | null;
        if (!rawId || !editableBlocks.includes(rawId)) return;
        const rect = el.getBoundingClientRect();
        const left = (rect.left - canvasRect.left) / effectiveScale;
        const top = (rect.top - canvasRect.top) / effectiveScale;
        const width = rect.width / effectiveScale;
        const height = rect.height / effectiveScale;
        const right = left + width;
        const bottom = top + height;

        const isFullCanvasMediaBlock =
          rawId === "media_block" &&
          (context.concept.composition_id === "AgencyPosterPost" ||
            context.concept.composition_id === "BrandOverlayPost" ||
            context.concept.composition_id === "EditorialCardPost" ||
            context.concept.composition_id === "ExamSchedulePost" ||
            context.concept.composition_id === "ScholarshipExamPost");

        const footerTransform = layoutOverrides.blocks?.footer_logo;
        const isAgencyFullWidthFooter =
          rawId === "footer_logo" &&
          context.concept.composition_id === "AgencyPosterPost" &&
          (!footerTransform ||
            (Math.abs(footerTransform.dx ?? 0) < 0.5 &&
              Math.abs(footerTransform.dy ?? 0) < 0.5 &&
              Math.abs((footerTransform.scale ?? 1) - 1) < 0.01));

        const outOfSafeZone =
          !isFullCanvasMediaBlock &&
          !isAgencyFullWidthFooter &&
          (left < safeZone.left - SAFE_ZONE_TOLERANCE_PX ||
            top < safeZone.top - SAFE_ZONE_TOLERANCE_PX ||
            right > REFERENCE_WIDTH - safeZone.right + SAFE_ZONE_TOLERANCE_PX ||
            bottom > REFERENCE_HEIGHT - safeZone.bottom + SAFE_ZONE_TOLERANCE_PX);

        nextBounds.push({
          blockId: rawId,
          left,
          top,
          width,
          height,
          outOfSafeZone,
        });

        let hasTextOverflow = false;
        const candidatesToCheck: HTMLElement[] = [el];
        el.querySelectorAll<HTMLElement>("div, span, p").forEach((child) => {
          candidatesToCheck.push(child);
        });
        for (const node of candidatesToCheck) {
          if (node.clientHeight > 0 && node.scrollHeight > node.clientHeight + 2) {
            hasTextOverflow = true;
            break;
          }
          if (node.clientWidth > 0 && node.scrollWidth > node.clientWidth + 2) {
            const style = window.getComputedStyle(node);
            if (style.overflow === "hidden" || style.overflowX === "hidden") {
              hasTextOverflow = true;
              break;
            }
          }
        }
        if (hasTextOverflow && !nextOverflows.includes(rawId)) {
          nextOverflows.push(rawId);
        }
      });

      setBlockBounds(nextBounds);
      setOverflowBlocks(nextOverflows);
    };

    const raf = window.requestAnimationFrame(measure);
    const timer = window.setTimeout(measure, 120);
    return () => {
      window.cancelAnimationFrame(raf);
      window.clearTimeout(timer);
    };
  }, [
    canvasScale,
    context,
    editableBlocks,
    layoutOverrides,
    safeZone.bottom,
    safeZone.left,
    safeZone.right,
    safeZone.top,
    selectedCandidate,
    textValues,
  ]);

  const currentCrop = useMemo<PhotoCropOverride>(() => {
    const c = layoutOverrides.photoCrop;
    return {
      focalX: clampNumber(c?.focalX, FOCAL_MIN, FOCAL_MAX, FOCAL_DEFAULT.focalX),
      focalY: clampNumber(c?.focalY, FOCAL_MIN, FOCAL_MAX, FOCAL_DEFAULT.focalY),
      zoom: clampNumber(c?.zoom, ZOOM_MIN, ZOOM_MAX, FOCAL_DEFAULT.zoom),
    };
  }, [layoutOverrides.photoCrop]);

  const selectedBlockTransform = useMemo<BlockTransformOverride>(() => {
    if (!selectedBlock) return { dx: 0, dy: 0, scale: 1 };
    const t = layoutOverrides.blocks?.[selectedBlock];
    return {
      dx: clampNumber(t?.dx, BLOCK_DX_MIN, BLOCK_DX_MAX, 0),
      dy: clampNumber(t?.dy, BLOCK_DY_MIN, BLOCK_DY_MAX, 0),
      scale: clampNumber(t?.scale, SCALE_MIN, SCALE_MAX, 1),
    };
  }, [layoutOverrides.blocks, selectedBlock]);

  const selectedBlockTextSpec = useMemo<EditorTextFieldSpec | null>(() => {
    if (!selectedBlock || !context) return null;
    const specs = context.concept.text_field_specs;
    const exact = specs.find((s) => s.name === selectedBlock);
    if (exact) return exact;
    const aliases = BLOCK_TO_FIELD_ALIASES[selectedBlock] ?? [];
    for (const alias of aliases) {
      const matched = specs.find((s) => s.name === alias);
      if (matched) return matched;
    }
    return null;
  }, [context, selectedBlock]);

  const activeBackgroundUrl = useMemo(() => {
    if (selectedCandidate) {
      return selectedCandidate.preview_url;
    }
    return context?.render_props.background_image ?? null;
  }, [context?.render_props.background_image, selectedCandidate]);

  const activeCompositionId = context?.concept.composition_id ?? "";
  const defaultDesignVariantForComp: DesignVariant =
    activeCompositionId === "ExamSchedulePost" ? "center_stage" : "top_hero";
  const activeDesignVariant: DesignVariant =
    layoutOverrides.designVariant ?? defaultDesignVariantForComp;

  const activeBackgroundFilename = useMemo(() => {
    if (selectedCandidate) {
      return selectedCandidate.local_filename || selectedCandidate.photo_id || null;
    }
    return context?.job.background_image_path ?? null;
  }, [context?.job.background_image_path, selectedCandidate]);

  const activeBgPreset = useMemo(
    () => parseBackgroundPreset(activeBackgroundFilename),
    [activeBackgroundFilename]
  );

  const bgVariantMismatch = Boolean(
    activeBgPreset && activeBgPreset.designVariant !== activeDesignVariant
  );
  const ActiveComposition = compositions[activeCompositionId];

  const PlayerComponent = useMemo(() => {
    if (!ActiveComposition) return null;
    const Wrapped: React.FC<Record<string, unknown>> = (renderProps) => (
      <AssetSrcContext.Provider value={{ jobId }}>
        <ActiveComposition {...(renderProps as unknown as ConceptRenderProps)} />
      </AssetSrcContext.Provider>
    );
    return Wrapped;
  }, [ActiveComposition, jobId]);

  const effectiveInputProps = useMemo<Record<string, unknown>>(() => {
    if (!context) return {};
    return {
      shared_params: context.render_props.shared_params,
      text_fields: { ...context.render_props.text_fields, ...textValues },
      brand_props: context.render_props.brand_props,
      background_image: activeBackgroundUrl,
      layout_overrides: layoutOverrides,
    };
  }, [activeBackgroundUrl, context, layoutOverrides, textValues]);

  const textErrors = useMemo<Record<string, string>>(() => {
    const errs: Record<string, string> = {};
    for (const spec of context?.concept.text_field_specs ?? []) {
      const v = textValues[spec.name] ?? "";
      if (v.length > spec.max_chars) {
        errs[spec.name] = `${spec.label} en fazla ${spec.max_chars} karakter olabilir (${v.length}).`;
      } else if (spec.required && v.trim().length === 0) {
        errs[spec.name] = `${spec.label} zorunludur.`;
      }
    }
    return errs;
  }, [context, textValues]);
  const hasTextErrors = Object.keys(textErrors).length > 0;

  // Low resolution warning check
  const lowResolutionWarning = useMemo(() => {
    if (!context || !selectedCandidate) return null;
    const targetW = context.concept.editor.target_frame_width;
    const targetH = context.concept.editor.target_frame_height;
    const requiredW = Math.round(targetW * currentCrop.zoom);
    const requiredH = Math.round(targetH * currentCrop.zoom);
    if (
      selectedCandidate.low_resolution_warning ||
      (selectedCandidate.width > 0 &&
        selectedCandidate.height > 0 &&
        (selectedCandidate.width < requiredW || selectedCandidate.height < requiredH))
    ) {
      return `Seçilen fotoğraf (${selectedCandidate.width}x${selectedCandidate.height}) bu zoom/çerçeve için düşük çözünürlüklü olabilir (önerilen en az ${requiredW}x${requiredH}).`;
    }
    return null;
  }, [context, currentCrop.zoom, selectedCandidate]);

  const outOfSafeZoneBlocks = useMemo(
    () => blockBounds.filter((b) => b.outOfSafeZone).map((b) => b.blockId),
    [blockBounds]
  );

  // Pointer interaction on canvas (select block, drag block, or pan photo)
  const handleCanvasPointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    if (!context || !canvasBoxRef.current) return;
    if (event.button !== 0) return;

    const target = event.target as HTMLElement | null;
    const blockEl = target?.closest("[data-editor-block]") as HTMLElement | null;
    const clickedBlockId = blockEl?.getAttribute("data-editor-block") as
      | EditableBlockId
      | null;

    if (!photoPanMode && clickedBlockId && editableBlocks.includes(clickedBlockId)) {
      setSelectedBlock(clickedBlockId);
      if (readOnly) return;

      const currentTransform = layoutOverrides.blocks?.[clickedBlockId] ?? {
        dx: 0,
        dy: 0,
        scale: 1,
      };
      const startDx = clampNumber(currentTransform.dx, BLOCK_DX_MIN, BLOCK_DX_MAX, 0);
      const startDy = clampNumber(currentTransform.dy, BLOCK_DY_MIN, BLOCK_DY_MAX, 0);
      const canvasRect = canvasBoxRef.current.getBoundingClientRect();
      const elRect = blockEl!.getBoundingClientRect();
      const effScale = canvasRect.width / REFERENCE_WIDTH || canvasScale;

      dragStateRef.current = {
        mode: "block",
        blockId: clickedBlockId,
        startClientX: event.clientX,
        startClientY: event.clientY,
        startDx,
        startDy,
        startFocalX: currentCrop.focalX,
        startFocalY: currentCrop.focalY,
        baseRect: {
          left: (elRect.left - canvasRect.left) / effScale - startDx,
          top: (elRect.top - canvasRect.top) / effScale - startDy,
          right: (elRect.right - canvasRect.left) / effScale - startDx,
          bottom: (elRect.bottom - canvasRect.top) / effScale - startDy,
        },
      };
      event.currentTarget.setPointerCapture(event.pointerId);
      event.preventDefault();
      return;
    }

    if (photoPanMode) {
      if (readOnly) return;
      dragStateRef.current = {
        mode: "photo",
        startClientX: event.clientX,
        startClientY: event.clientY,
        startDx: 0,
        startDy: 0,
        startFocalX: currentCrop.focalX,
        startFocalY: currentCrop.focalY,
        baseRect: null,
      };
      event.currentTarget.setPointerCapture(event.pointerId);
      event.preventDefault();
      return;
    }

    setSelectedBlock(null);
  };

  const handleCanvasPointerMove = (event: React.PointerEvent<HTMLDivElement>) => {
    const drag = dragStateRef.current;
    if (!drag || readOnly) return;

    const deltaRefX = (event.clientX - drag.startClientX) / canvasScale;
    const deltaRefY = (event.clientY - drag.startClientY) / canvasScale;

    if (drag.mode === "block" && drag.blockId) {
      let nextDx = Math.round(drag.startDx + deltaRefX);
      let nextDy = Math.round(drag.startDy + deltaRefY);

      if (drag.baseRect) {
        const minVisible = 40;
        const minDxForCanvas = minVisible - drag.baseRect.right;
        const maxDxForCanvas = REFERENCE_WIDTH - minVisible - drag.baseRect.left;
        const minDyForCanvas = minVisible - drag.baseRect.bottom;
        const maxDyForCanvas = REFERENCE_HEIGHT - minVisible - drag.baseRect.top;
        nextDx = clampNumber(
          nextDx,
          Math.max(BLOCK_DX_MIN, minDxForCanvas),
          Math.min(BLOCK_DX_MAX, maxDxForCanvas),
          0
        );
        nextDy = clampNumber(
          nextDy,
          Math.max(BLOCK_DY_MIN, minDyForCanvas),
          Math.min(BLOCK_DY_MAX, maxDyForCanvas),
          0
        );
      } else {
        nextDx = clampNumber(nextDx, BLOCK_DX_MIN, BLOCK_DX_MAX, 0);
        nextDy = clampNumber(nextDy, BLOCK_DY_MIN, BLOCK_DY_MAX, 0);
      }

      const targetBlockId = drag.blockId;
      setLayoutOverrides((prev) => {
        const prevBlock = prev.blocks?.[targetBlockId] ?? { dx: 0, dy: 0, scale: 1 };
        return {
          ...prev,
          version: 1,
          blocks: {
            ...prev.blocks,
            [targetBlockId]: {
              dx: nextDx,
              dy: nextDy,
              scale: clampNumber(prevBlock.scale, SCALE_MIN, SCALE_MAX, 1),
            },
          },
        };
      });
      setIsDirty(true);
    } else if (drag.mode === "photo") {
      const nextFocalX = Number(
        clampNumber(
          drag.startFocalX - (deltaRefX / REFERENCE_WIDTH) * 100,
          FOCAL_MIN,
          FOCAL_MAX,
          FOCAL_DEFAULT.focalX
        ).toFixed(1)
      );
      const nextFocalY = Number(
        clampNumber(
          drag.startFocalY - (deltaRefY / REFERENCE_HEIGHT) * 100,
          FOCAL_MIN,
          FOCAL_MAX,
          FOCAL_DEFAULT.focalY
        ).toFixed(1)
      );
      setLayoutOverrides((prev) => ({
        ...prev,
        version: 1,
        photoCrop: {
          ...currentCrop,
          focalX: nextFocalX,
          focalY: nextFocalY,
        },
      }));
      setIsDirty(true);
    }
  };

  const handleCanvasPointerUp = (event: React.PointerEvent<HTMLDivElement>) => {
    if (dragStateRef.current) {
      dragStateRef.current = null;
      if (event.currentTarget.hasPointerCapture(event.pointerId)) {
        event.currentTarget.releasePointerCapture(event.pointerId);
      }
    }
  };

  const updatePhotoCrop = (patch: Partial<PhotoCropOverride>) => {
    if (readOnly) return;
    setLayoutOverrides((prev) => ({
      ...prev,
      version: 1,
      photoCrop: {
        focalX: clampNumber(
          patch.focalX ?? prev.photoCrop?.focalX,
          FOCAL_MIN,
          FOCAL_MAX,
          FOCAL_DEFAULT.focalX
        ),
        focalY: clampNumber(
          patch.focalY ?? prev.photoCrop?.focalY,
          FOCAL_MIN,
          FOCAL_MAX,
          FOCAL_DEFAULT.focalY
        ),
        zoom: clampNumber(
          patch.zoom ?? prev.photoCrop?.zoom,
          ZOOM_MIN,
          ZOOM_MAX,
          FOCAL_DEFAULT.zoom
        ),
      },
    }));
    setIsDirty(true);
  };

  const updateSelectedBlock = (patch: Partial<BlockTransformOverride>) => {
    if (readOnly || !selectedBlock) return;
    setLayoutOverrides((prev) => {
      const curr = prev.blocks?.[selectedBlock] ?? { dx: 0, dy: 0, scale: 1 };
      return {
        ...prev,
        version: 1,
        blocks: {
          ...prev.blocks,
          [selectedBlock]: {
            dx: clampNumber(patch.dx ?? curr.dx, BLOCK_DX_MIN, BLOCK_DX_MAX, 0),
            dy: clampNumber(patch.dy ?? curr.dy, BLOCK_DY_MIN, BLOCK_DY_MAX, 0),
            scale: clampNumber(patch.scale ?? curr.scale, SCALE_MIN, SCALE_MAX, 1),
          },
        },
      };
    });
    setIsDirty(true);
  };

  const formatApiDetail = (payload: unknown, fallback: string): string => {
    const detail = (payload as { detail?: unknown } | null)?.detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) {
      return detail
        .map((d) => (typeof d === "string" ? d : (d as { msg?: string })?.msg || JSON.stringify(d)))
        .join("; ");
    }
    return fallback;
  };

  const submitAction = async (kind: "draft" | "approve", confirmOverflow = false) => {
    if (!context || readOnly || actionBusy) return;
    if (hasTextErrors) {
      setActionError(Object.values(textErrors).join(" "));
      return;
    }
    setActionBusy(kind);
    setActionError(null);
    setActionWarnings([]);
    setDownloadFailure(null);
    const base: Record<string, unknown> = {
      text_fields: textValues,
      caption: captionValue,
      stock_photo_query: searchQuery,
      layout_overrides: layoutOverrides,
    };
    let body: Record<string, unknown>;
    if (kind === "draft") {
      body = {
        ...base,
        selected_local_filename:
          selectedCandidate?.provider === "local_pool" ? selectedCandidate.photo_id : null,
      };
    } else {
      body = {
        ...base,
        selected_photo: selectedCandidate
          ? { provider: selectedCandidate.provider, photo_id: selectedCandidate.photo_id }
          : null,
        out_of_safe_zone_blocks: outOfSafeZoneBlocks,
        confirm_safe_zone_overflow: confirmOverflow,
      };
    }
    const url =
      kind === "draft"
        ? `/api/jobs/${jobId}/editor-draft`
        : `/api/jobs/${jobId}/approve-render`;
    try {
      const res = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify(body),
      });
      let payload: Record<string, unknown> | null = null;
      try {
        payload = (await res.json()) as Record<string, unknown>;
      } catch {
        payload = null;
      }
      if (res.ok) {
        setIsDirty(false);
        setOverflowConfirm(null);
        const warns = Array.isArray(payload?.warnings) ? (payload!.warnings as string[]) : [];
        setActionWarnings(warns);
        const msg =
          (typeof payload?.saved_notice === "string" && payload.saved_notice) ||
          (kind === "draft" ? "Taslak kaydedildi" : "Onaylandı; render kuyruğuna alındı");
        setToast({ id: Date.now(), kind: "success", message: msg });
        return;
      }
      const msg = formatApiDetail(payload, `İşlem başarısız (HTTP ${res.status}).`);
      if (res.status === 409 && Array.isArray(payload?.out_of_safe_zone_blocks)) {
        setOverflowConfirm(payload!.out_of_safe_zone_blocks as EditableBlockId[]);
      } else if (res.status === 502) {
        setDownloadFailure(msg);
      } else {
        const errText =
          res.status === 409
            ? `Benzersizlik/durum çakışması: ${msg}`
            : res.status === 422
              ? `Doğrulama hatası: ${msg}`
              : msg;
        setActionError(errText);
      }
    } catch {
      const netErr = "Ağ veya sunucu hatası oluştu.";
      setActionError(netErr);
    } finally {
      setActionBusy(null);
    }
  };

  const handleResetDefaults = () => {
    // Only layout overrides + crop (50, 20, 1.0); text and photo untouched.
    handleLocalResetOverrides();
  };

  const handleLocalResetOverrides = () => {
    setLayoutOverrides((prev) => ({
      ...createDefaultOverrides(),
      ...(prev.themeVariant ? { themeVariant: prev.themeVariant } : {}),
      ...(prev.engineMode ? { engineMode: prev.engineMode } : {}),
      ...(prev.agencyMode ? { agencyMode: prev.agencyMode } : {}),
      ...(prev.headlineHighlight ? { headlineHighlight: prev.headlineHighlight } : {}),
      ...(prev.artPreset ? { artPreset: prev.artPreset } : {}),
      ...(prev.footerStyle ? { footerStyle: prev.footerStyle } : {}),
    }));
    setLayoutErrorNotice(null);
    setSelectedBlock(null);
    setIsDirty(true);
  };

  const handleAnalyzeAgencyLayout = async () => {
    if (!context || readOnly || analyzingLayout) return;
    setAnalyzingLayout(true);
    try {
      const res = await fetch(`/api/v1/jobs/${jobId}/analyze-layout`, {
        method: "POST",
        headers: { Accept: "application/json" },
      });
      let payload: Record<string, unknown> | null = null;
      try {
        payload = (await res.json()) as Record<string, unknown>;
      } catch {
        payload = null;
      }
      if (!res.ok) {
        throw new Error(
          formatApiDetail(payload, `Yerleşim analizi başarısız (HTTP ${res.status}).`)
        );
      }
      const nextLayout = payload?.free_layout as FreeLayoutSpec | undefined;
      if (nextLayout) {
        setLayoutOverrides((prev) => ({
          ...prev,
          version: 1,
          freeLayout: nextLayout,
        }));
        setToast({
          id: Date.now(),
          kind: "success",
          message:
            nextLayout.reasoning_tr ||
            "Görsele göre en temiz metin alanı yeniden hesaplandı.",
        });
      }
    } catch (err: unknown) {
      setToast({
        id: Date.now(),
        kind: "error",
        message:
          err instanceof Error ? err.message : "Yerleşim analizi çalıştırılamadı.",
      });
    } finally {
      setAnalyzingLayout(false);
    }
  };

  const activeAIDraft = aiDraftChain[aiActiveVersionIdx] ?? null;
  const aiConfigured = Boolean(aiStatus?.configured);
  const aiBusy = aiGenerating || aiEditing || aiSaving;

  const handleToggleEditorStyleRef = (refId: string) => {
    setAiError(null);
    setAiSelectedStyleRefIds((prev) => {
      if (prev.includes(refId)) return prev.filter((id) => id !== refId);
      if (prev.length >= 3) {
        setAiError("En fazla 3 stil referansı seçebilirsiniz.");
        return prev;
      }
      return [...prev, refId];
    });
  };

  const handleUploadEditorStyleRef = async (file: File | null) => {
    if (!file || readOnly) return;
    setAiStyleRefUploading(true);
    setAiError(null);
    try {
      const formData = new FormData();
      formData.append("file", file);
      const res = await fetch("/api/v1/agency/style-references", {
        method: "POST",
        body: formData,
      });
      const payload = (await res.json().catch(() => null)) as
        | { reference?: EditorStyleReference; references?: EditorStyleReference[]; detail?: string }
        | null;
      if (!res.ok) {
        throw new Error(formatApiDetail(payload as Record<string, unknown> | null, "Referans yüklenemedi."));
      }
      if (Array.isArray(payload?.references)) {
        setAiStyleRefs(payload.references);
      }
      if (payload?.reference?.id) {
        setAiSelectedStyleRefIds((prev) =>
          prev.includes(payload.reference!.id) || prev.length >= 3
            ? prev
            : [...prev, payload.reference!.id]
        );
      }
    } catch (err: unknown) {
      setAiError(err instanceof Error ? err.message : "Referans görseli yüklenemedi.");
    } finally {
      setAiStyleRefUploading(false);
    }
  };

  const handleDeleteEditorStyleRef = async (refId: string) => {
    if (readOnly || deletingStyleRefId) return;
    setDeletingStyleRefId(refId);
    setAiError(null);
    try {
      const res = await fetch(
        `/api/v1/agency/style-references/${encodeURIComponent(refId)}`,
        { method: "DELETE", headers: { Accept: "application/json" } }
      );
      const payload = (await res.json().catch(() => null)) as
        | { references?: EditorStyleReference[]; detail?: string }
        | null;
      if (!res.ok) {
        throw new Error(
          formatApiDetail(
            payload as Record<string, unknown> | null,
            "Stil referansı silinemedi."
          )
        );
      }
      if (Array.isArray(payload?.references)) {
        setAiStyleRefs(payload.references);
      } else {
        setAiStyleRefs((prev) => prev.filter((item) => item.id !== refId));
      }
      setAiSelectedStyleRefIds((prev) => prev.filter((id) => id !== refId));
      setConfirmDeleteStyleRefId(null);
      setToast({ id: Date.now(), kind: "success", message: "Stil referansı silindi." });
    } catch (err: unknown) {
      setAiError(err instanceof Error ? err.message : "Stil referansı silinemedi.");
    } finally {
      setDeletingStyleRefId(null);
    }
  };

  const handleDeletePoolCandidate = async (cand: StockPhotoCandidate) => {
    if (!context || readOnly || cand.provider !== "local_pool" || deletingPoolKey) return;
    const filename = cand.local_filename || cand.photo_id;
    if (!filename) return;
    const key = candidateKey(cand);
    setDeletingPoolKey(key);
    setSearchError(null);
    try {
      const relPath = `${context.concept.code}/${filename}`;
      const res = await fetch(
        `/api/v1/backgrounds?path=${encodeURIComponent(relPath)}`,
        { method: "DELETE", headers: { Accept: "application/json" } }
      );
      const payload = (await res.json().catch(() => null)) as { detail?: string } | null;
      if (!res.ok) {
        throw new Error(
          formatApiDetail(
            payload as Record<string, unknown> | null,
            "Havuz görseli silinemedi."
          )
        );
      }
      setSearchResponse((prev) => {
        if (!prev) return prev;
        const nextCandidates = prev.candidates.filter((item) => candidateKey(item) !== key);
        return { ...prev, candidates: nextCandidates };
      });
      setActiveCandidateIdx((curr) => (curr > 0 ? curr - 1 : 0));
      setSelectedCandidate((curr) =>
        curr && candidateKey(curr) === key ? null : curr
      );
      setConfirmDeletePoolKey(null);
      setToast({ id: Date.now(), kind: "success", message: "Havuz görseli silindi." });
    } catch (err: unknown) {
      setSearchError(err instanceof Error ? err.message : "Havuz görseli silinemedi.");
    } finally {
      setDeletingPoolKey(null);
    }
  };

  const handleAIGenerate = async () => {
    if (!context || readOnly || !aiConfigured || aiBusy) return;
    setAiGenerating(true);
    setAiError(null);
    try {
      const isAgency = context.concept.composition_id === "AgencyPosterPost";
      const agencyModeForAI: AgencyMode =
        layoutOverrides.agencyMode ||
        (String(context.render_props.shared_params?.agency_mode || "") === "ai_full_art"
          ? "ai_full_art"
          : "vision_layout");
      const artPresetForAI =
        layoutOverrides.artPreset ||
        String(context.render_props.shared_params?.art_preset || "royal_blue_doodle");
      const brandColorsForAI = [
        "#001CA8",
        "#FFDE00",
        "#E30613",
      ];
      const res = await fetch("/api/v1/ai/backgrounds/generate", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({
          concept_code: context.concept.code,
          layout: aiLayout,
          theme: aiTheme,
          user_idea_tr: aiIdea.trim(),
          count: 1,
          ...(isAgency
            ? {
                agency_mode: agencyModeForAI,
                art_preset: artPresetForAI,
                headline_tr: (textValues.headline || "").trim() || undefined,
                subtext_tr: (textValues.subheadline || "").trim() || undefined,
                lock_brand_palette: aiLockBrandPalette,
                style_reference_ids: aiSelectedStyleRefIds,
                use_style_references: true,
                brand_colors: brandColorsForAI,
              }
            : {}),
        }),
      });
      let payload: Record<string, unknown> | null = null;
      try {
        payload = (await res.json()) as Record<string, unknown>;
      } catch {
        payload = null;
      }
      if (!res.ok) {
        throw new Error(
          formatApiDetail(payload, `AI taslak üretimi başarısız (HTTP ${res.status}).`)
        );
      }
      const cands = Array.isArray(payload?.candidates)
        ? (payload!.candidates as EditorAICandidate[])
        : [];
      if (cands.length === 0) {
        throw new Error("AI servisi boş aday listesi döndürdü.");
      }
      setAiDraftChain([cands[0]]);
      setAiActiveVersionIdx(0);
      setAiRevisionText("");
    } catch (err: unknown) {
      setAiError(
        err instanceof Error
          ? err.message
          : "AI taslak üretilirken ağ veya sunucu hatası oluştu."
      );
    } finally {
      setAiGenerating(false);
    }
  };

  const handleAIEdit = async () => {
    if (!context || !activeAIDraft || readOnly || !aiConfigured || aiBusy) return;
    const instruction = aiRevisionText.trim();
    if (!instruction) {
      setAiError("Lütfen bir revize talimatı yazın.");
      return;
    }
    setAiEditing(true);
    setAiError(null);
    try {
      const isAgency = context.concept.composition_id === "AgencyPosterPost";
      const agencyModeForAI: AgencyMode =
        layoutOverrides.agencyMode ||
        (String(context.render_props.shared_params?.agency_mode || "") === "ai_full_art"
          ? "ai_full_art"
          : "vision_layout");
      const artPresetForAI =
        layoutOverrides.artPreset ||
        String(context.render_props.shared_params?.art_preset || "royal_blue_doodle");
      const res = await fetch("/api/v1/ai/backgrounds/edit", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({
          draft_id: activeAIDraft.draft_id,
          instruction_tr: instruction,
          concept_code: context.concept.code,
          layout: activeAIDraft.layout,
          theme: activeAIDraft.theme,
          ...(isAgency
            ? {
                agency_mode: agencyModeForAI,
                art_preset: artPresetForAI,
                lock_brand_palette: aiLockBrandPalette,
              }
            : {}),
        }),
      });
      let payload: Record<string, unknown> | null = null;
      try {
        payload = (await res.json()) as Record<string, unknown>;
      } catch {
        payload = null;
      }
      if (!res.ok) {
        throw new Error(
          formatApiDetail(payload, `Taslak revize edilemedi (HTTP ${res.status}).`)
        );
      }
      const nextCandidate = payload?.candidate as EditorAICandidate | undefined;
      if (!nextCandidate) {
        throw new Error("Revize edilen taslak bilgisi alınamadı.");
      }
      const nextIdx = aiDraftChain.length;
      setAiDraftChain((prev) => [...prev, nextCandidate]);
      setAiActiveVersionIdx(nextIdx);
      setAiRevisionText("");
    } catch (err: unknown) {
      setAiError(
        err instanceof Error
          ? err.message
          : "Taslak revize edilirken ağ veya sunucu hatası oluştu."
      );
    } finally {
      setAiEditing(false);
    }
  };

  const handleAISaveAndApply = async () => {
    if (!context || !activeAIDraft || readOnly || aiBusy) return;
    setAiSaving(true);
    setAiError(null);
    try {
      const res = await fetch("/api/v1/ai/backgrounds/save-to-pool", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({
          draft_id: activeAIDraft.draft_id,
          concept_code: context.concept.code,
          layout: activeAIDraft.layout,
          theme: activeAIDraft.theme,
          label: aiSaveLabel.trim() || null,
        }),
      });
      let payload: Record<string, unknown> | null = null;
      try {
        payload = (await res.json()) as Record<string, unknown>;
      } catch {
        payload = null;
      }
      if (!res.ok) {
        throw new Error(
          formatApiDetail(payload, `Taslak havuza kaydedilemedi (HTTP ${res.status}).`)
        );
      }
      const saved = payload as unknown as EditorAISaveResponse;
      const appliedCandidate: StockPhotoCandidate = {
        provider: "local_pool",
        photo_id: saved.filename,
        local_filename: saved.filename,
        preview_url: saved.url,
        photographer_name: "AI Tasarım",
        photographer_url: "",
        source_page_url: "",
        width: REFERENCE_WIDTH,
        height: REFERENCE_HEIGHT,
        orientation: "portrait",
        is_cached_locally: true,
        low_resolution_warning: false,
      };
      setSelectedCandidate(appliedCandidate);
      const preset = parseBackgroundPreset(saved.filename);
      if (preset) {
        setLayoutOverrides((prev) => ({
          ...prev,
          designVariant: preset.designVariant,
          themeVariant: preset.themeVariant,
          logoTone: preset.logoTone,
          overlayMode: "clean",
        }));
      }
      setIsDirty(true);
      setAiSaveLabel("");
      setToast({
        id: Date.now(),
        kind: "success",
        message: `"${saved.filename}" havuza kaydedildi ve tuvale uygulandı.`,
      });
      void runSearch({
        conceptCode: context.concept.code,
        query: searchQuery,
        provider: providerFilter,
        forceRefresh: true,
        selectLocalFilename: saved.filename,
      });
    } catch (err: unknown) {
      setAiError(
        err instanceof Error
          ? err.message
          : "Taslak kaydedilirken ağ veya sunucu hatası oluştu."
      );
    } finally {
      setAiSaving(false);
    }
  };

  if (contextLoading) {
    return (
      <div className="editor-loading-screen">
        <p>Etkileşimli stüdyo editörü yükleniyor…</p>
      </div>
    );
  }

  if (contextError || !context) {
    return (
      <div className="editor-error-screen">
        <div className="alert alert-error">
          <strong>Editör Açılamadı:</strong>{" "}
          {contextError || "İş bağlamı alınamadı."}
        </div>
        <a
          href={navOrigin.fromStudio ? "/studio" : "/"}
          className="editor-btn editor-btn-outline"
        >
          Panoya Dön
        </a>
      </div>
    );
  }

  const returnBatchId = navOrigin.queryBatchId || String(context.job.batch_id || "");
  const backToBatchHref = navOrigin.fromStudio
    ? returnBatchId
      ? `/studio/batches/${returnBatchId}`
      : "/studio"
    : `/batches/${context.job.batch_id}`;

  const statusBadgeClass = STATUS_BADGE_CLASS[context.job.status] || "badge-taslak";
  const isRendering =
    actionBusy === "approve" || context.job.status === "KUYRUKTA";
  const downloadUrl = (
    context.job as unknown as { download_url?: string | null }
  ).download_url;
  const hasTextTabAlert =
    hasTextErrors || outOfSafeZoneBlocks.length > 0 || overflowBlocks.length > 0;

  return (
    <div className="editor-shell">
      {/* Sticky Glass Top Toolbar */}
      <header className="editor-topbar">
        <div className="editor-topbar-left">
          <a
            href={backToBatchHref}
            className="editor-btn editor-btn-outline editor-btn-sm"
          >
            <svg
              width="15"
              height="15"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <path d="M19 12H5" />
              <path d="M12 19l-7-7 7-7" />
            </svg>
            Partiye Dön
          </a>
          <div className="editor-title-group">
            <div className="editor-title">
              {context.render_props.brand_props.display_name}: {context.concept.name}
            </div>
            <div className="editor-subtitle">
              <span>İş #{context.job.id}</span>
              <span className={`badge ${statusBadgeClass}`}>
                {STATUS_LABELS[context.job.status] || context.job.status}
              </span>
              <span>Revizyon {context.job.revision}</span>
            </div>
          </div>
        </div>

        <div className="editor-topbar-right">
          {isDirty && (
            <span className="editor-dirty-pill" title="Kaydedilmemiş değişiklikler var">
              Kaydedilmemiş değişiklik
            </span>
          )}

          <button
            type="button"
            className="editor-btn editor-btn-outline editor-btn-icon"
            onClick={toggleTheme}
            title={isLightTheme ? "Koyu Temaya Geç" : "Açık Temaya Geç"}
            aria-label={isLightTheme ? "Koyu Temaya Geç" : "Açık Temaya Geç"}
          >
            {isLightTheme ? (
              <svg
                width="16"
                height="16"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z" />
              </svg>
            ) : (
              <svg
                width="16"
                height="16"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <circle cx="12" cy="12" r="5" />
                <line x1="12" y1="1" x2="12" y2="3" />
                <line x1="12" y1="21" x2="12" y2="23" />
                <line x1="4.22" y1="4.22" x2="5.64" y2="5.64" />
                <line x1="18.36" y1="18.36" x2="19.78" y2="19.78" />
                <line x1="1" y1="12" x2="3" y2="12" />
                <line x1="21" y1="12" x2="23" y2="12" />
                <line x1="4.22" y1="19.78" x2="5.64" y2="18.36" />
                <line x1="18.36" y1="5.64" x2="19.78" y2="4.22" />
              </svg>
            )}
          </button>

          {downloadUrl ? (
            <a
              href={downloadUrl}
              download
              className="editor-btn editor-btn-outline"
            >
              İndir
            </a>
          ) : null}

          <button
            type="button"
            className="editor-btn editor-btn-outline"
            disabled={readOnly || hasTextErrors || Boolean(actionBusy)}
            onClick={() => void submitAction("draft")}
          >
            {actionBusy === "draft" ? (
              <svg
                className="editor-spinner"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2.5"
                aria-hidden="true"
              >
                <path d="M21 12a9 9 0 1 1-6.219-8.56" />
              </svg>
            ) : null}
            {actionBusy === "draft" ? "Kaydediliyor…" : "Taslağı Kaydet"}
          </button>

          <button
            type="button"
            className="editor-btn editor-btn-primary"
            disabled={readOnly || hasTextErrors || Boolean(actionBusy) || isRendering}
            onClick={() => void submitAction("approve")}
          >
            {isRendering ? (
              <svg
                className="editor-spinner"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2.5"
                aria-hidden="true"
              >
                <path d="M21 12a9 9 0 1 1-6.219-8.56" />
              </svg>
            ) : null}
            {actionBusy === "approve"
              ? "Onaylanıyor…"
              : context.job.status === "KUYRUKTA"
                ? "Kuyrukta…"
                : "Render Al / Onayla"}
          </button>
        </div>
      </header>

      {/* Notice / Warning Banners */}
      <div className="editor-banners">
        {readOnly && (
          <div className="alert alert-warning">
            <strong>Salt Okunur Mod:</strong>{" "}
            {context.job.read_only_reason ||
              "Bu iş şu anda salt okunur durumdadır; yalnızca önizleme ve görsel incelemesi yapılabilir."}
          </div>
        )}
        {layoutErrorNotice && (
          <div className="alert alert-error editor-banner-row">
            <span>
              <strong>Kayıtlı Düzen Ayarı Hatası:</strong> {layoutErrorNotice}
            </span>
            {!readOnly && (
              <button
                type="button"
                className="editor-btn editor-btn-outline editor-btn-sm"
                onClick={handleLocalResetOverrides}
              >
                Düzen Ayarlarını Sıfırla
              </button>
            )}
          </div>
        )}
        {actionError && (
          <div className="alert alert-error">
            <strong>Hata:</strong> {actionError}
          </div>
        )}
        {actionWarnings.map((w, i) => (
          <div key={`aw-${i}`} className="alert alert-warning">
            {w}
          </div>
        ))}
        {downloadFailure && (
          <div className="alert alert-error editor-banner-row">
            <span>{downloadFailure}</span>
            <button
              type="button"
              className="editor-btn editor-btn-outline editor-btn-sm"
              disabled={Boolean(actionBusy)}
              onClick={() => void submitAction("approve", false)}
            >
              Tekrar Dene
            </button>
            <button
              type="button"
              className="editor-btn editor-btn-outline editor-btn-sm"
              onClick={() => {
                setDownloadFailure(null);
                setSelectedCandidate(null);
                setSearchQuery("");
                setInspectorTab("media");
                void runSearch({
                  conceptCode: context.concept.code,
                  query: "",
                  provider: providerFilter,
                  forceRefresh: false,
                });
              }}
            >
              Yerel Havuzdan Seç
            </button>
          </div>
        )}
        {overflowConfirm && (
          <div className="alert alert-warning editor-banner-row" role="alertdialog">
            <span>
              <strong>Güvenli alan dışında bloklar var; açık onay gerekiyor:</strong>{" "}
              {overflowConfirm.map((b) => BLOCK_LABELS[b] || b).join(", ")}
            </span>
            <div style={{ display: "flex", gap: "0.5rem" }}>
              <button
                type="button"
                className="editor-btn editor-btn-primary editor-btn-sm"
                disabled={Boolean(actionBusy)}
                onClick={() => void submitAction("approve", true)}
              >
                Yine de Onayla
              </button>
              <button
                type="button"
                className="editor-btn editor-btn-outline editor-btn-sm"
                onClick={() => setOverflowConfirm(null)}
              >
                Vazgeç
              </button>
            </div>
          </div>
        )}
        {context.job.ignored_blocks.length > 0 && (
          <div className="alert alert-warning">
            <strong>Yoksayılan Bloklar:</strong> Şablon artık şu blokları sunmuyor:{" "}
            <code>{context.job.ignored_blocks.join(", ")}</code>
          </div>
        )}
        {outOfSafeZoneBlocks.length > 0 && (
          <div className="alert alert-warning">
            <strong>Güvenli Alan Taşma Uyarısı:</strong> Şu bloklar{" "}
            {safeZone.left} px güvenli alan dışına taşıyor:{" "}
            <strong>
              {outOfSafeZoneBlocks.map((b) => BLOCK_LABELS[b] || b).join(", ")}
            </strong>
          </div>
        )}
        {overflowBlocks.length > 0 && (
          <div className="alert alert-error">
            <strong>Metin Taşma Uyarısı (%120 Ölçek / Kapsayıcı):</strong> Şu bloklarda metin
            sığmıyor olabilir:{" "}
            <strong>
              {overflowBlocks.map((b) => BLOCK_LABELS[b] || b).join(", ")}
            </strong>
          </div>
        )}
        {lowResolutionWarning && (
          <div className="alert alert-warning">
            <strong>Düşük Çözünürlük Uyarısı:</strong> {lowResolutionWarning}
          </div>
        )}
      </div>

      {/* Main Split Workspace */}
      <div className="editor-workspace">
        {/* Center: Neutral Studio Canvas Stage */}
        <section className="editor-stage-pane" ref={stageViewportRef}>
          <div className="editor-stage-toolbar">
            <div className="editor-stage-meta">
              <span className="editor-stage-dims">
                1080×1350 (%{Math.round(canvasScale * 100)})
              </span>
              <span>
                {selectedBlock
                  ? `Seçili Blok: ${BLOCK_LABELS[selectedBlock] || selectedBlock} (Ok: 1 px, Shift+Ok: 10 px, Esc: Bırak)`
                  : photoPanMode
                    ? "Fotoğraf kadrajını tuval üzerinde sürükleyerek ayarlayın"
                    : "Blok seçmek için tıklayın; blok seçili değilken sol/sağ ok tuşları karuselde gezer"}
              </span>
            </div>

            <div className="editor-stage-controls">
              <label className="editor-toggle">
                <input
                  type="checkbox"
                  checked={showSafeZone}
                  onChange={(e) => setShowSafeZone(e.target.checked)}
                />
                <span><span className="mono-reading">60 px</span> Güvenli Alan</span>
              </label>
              <button
                type="button"
                className={`editor-btn editor-btn-sm ${
                  photoPanMode ? "editor-btn-active" : "editor-btn-outline"
                }`}
                disabled={readOnly}
                onClick={() => {
                  setPhotoPanMode((v) => !v);
                  setSelectedBlock(null);
                }}
              >
                {photoPanMode ? "Kadraj Sürükle: Açık" : "Kadraj Sürükle"}
              </button>
            </div>
          </div>

          <div
            className="editor-canvas-outer"
            style={{
              width: Math.round(REFERENCE_WIDTH * canvasScale),
              height: Math.round(REFERENCE_HEIGHT * canvasScale),
            }}
          >
            <div
              ref={canvasBoxRef}
              className={`editor-canvas-scaled ${photoPanMode ? "is-pan-mode" : ""}`}
              style={{
                width: REFERENCE_WIDTH,
                height: REFERENCE_HEIGHT,
                transform: `scale(${canvasScale})`,
                transformOrigin: "top left",
              }}
              onPointerDown={handleCanvasPointerDown}
              onPointerMove={handleCanvasPointerMove}
              onPointerUp={handleCanvasPointerUp}
              onPointerCancel={handleCanvasPointerUp}
            >
              {PlayerComponent ? (
                <Player
                  component={PlayerComponent}
                  inputProps={effectiveInputProps}
                  durationInFrames={1}
                  compositionWidth={REFERENCE_WIDTH}
                  compositionHeight={REFERENCE_HEIGHT}
                  fps={30}
                  controls={false}
                  clickToPlay={false}
                  doubleClickToFullscreen={false}
                  spaceKeyToPlayOrPause={false}
                  acknowledgeRemotionLicense
                  style={{
                    width: REFERENCE_WIDTH,
                    height: REFERENCE_HEIGHT,
                    pointerEvents: "auto",
                  }}
                />
              ) : (
                <div className="alert alert-error">
                  Bileşen bulunamadı: {activeCompositionId}
                </div>
              )}

              {/* Interactive Overlay Guides (Safe Zone + Block Selection Boxes) */}
              <div className="editor-canvas-overlay" aria-hidden="true">
                {showSafeZone && (
                  <div
                    className="editor-safe-zone-guide"
                    style={{
                      top: safeZone.top,
                      left: safeZone.left,
                      right: safeZone.right,
                      bottom: safeZone.bottom,
                    }}
                  />
                )}
                {blockBounds.map((box) => {
                  const isSelected = selectedBlock === box.blockId;
                  if (!isSelected && !box.outOfSafeZone) return null;
                  return (
                    <div
                      key={box.blockId}
                      className={`editor-block-outline ${
                        isSelected ? "is-selected" : ""
                      } ${box.outOfSafeZone ? "is-overflow" : ""}`}
                      style={{
                        left: box.left,
                        top: box.top,
                        width: box.width,
                        height: box.height,
                      }}
                    >
                      <span className="editor-block-tag">
                        {BLOCK_LABELS[box.blockId] || box.blockId}
                      </span>
                    </div>
                  );
                })}
              </div>
            </div>
          </div>
        </section>

        {/* Right: Tabbed Glass Inspector Panel */}
        <aside className="editor-sidebar" aria-label="Stüdyo Denetçisi">
          <div className="editor-tabs-bar" role="tablist" aria-label="Denetçi Sekmeleri">
            <button
              type="button"
              role="tab"
              aria-selected={inspectorTab === "design"}
              className={`editor-tab-btn ${inspectorTab === "design" ? "is-active" : ""}`}
              onClick={() => setInspectorTab("design")}
            >
              Tasarım
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={inspectorTab === "media"}
              className={`editor-tab-btn ${inspectorTab === "media" ? "is-active" : ""}`}
              onClick={() => setInspectorTab("media")}
            >
              Havuz &amp; Fotoğraf
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={inspectorTab === "texts"}
              className={`editor-tab-btn ${inspectorTab === "texts" ? "is-active" : ""}`}
              onClick={() => setInspectorTab("texts")}
            >
              Metinler
              {hasTextTabAlert ? (
                <span className="editor-tab-alert-dot" aria-label="Uyarı var" />
              ) : null}
            </button>
          </div>

          <div className="editor-sidebar-scroll">
            {/* TAB 1: TASARIM */}
            {inspectorTab === "design" && (
              <>
                {context.concept.composition_id === "AgencyPosterPost" ? (() => {
                  const currentEngineMode: EngineMode = resolveEngineMode(
                    layoutOverrides,
                    context.render_props.shared_params,
                  );
                  const currentAgencyMode: AgencyMode =
                    currentEngineMode === "ai_full_art" ? "ai_full_art" : "vision_layout";
                  const currentHeadlineHighlight: HeadlineHighlight = resolveHeadlineHighlight(
                    layoutOverrides,
                    context.render_props.shared_params,
                  );
                  const currentFooterStyle: FooterStyle =
                    layoutOverrides.footerStyle ||
                    ((context.render_props.shared_params?.footer_style as FooterStyle | undefined) ?? "centered_emblem");
                  const currentFree: FreeLayoutSpec = layoutOverrides.freeLayout ?? {
                    text_box: {
                      x_pct: 7,
                      y_pct: 8,
                      width_pct: currentEngineMode === "structured_card" ? 86 : 52,
                      align: "left",
                    },
                    palette: {
                      text_color: "#FFFFFF",
                      accent_color: "#FFDE00",
                      badge_bg: "#E30613",
                      badge_text: "#FFFFFF",
                      footer_tone: "light",
                    },
                    scrim: { direction: "left", opacity: 0.42, color: "#001CA8" },
                  };
                  const updateFree = (patch: Partial<FreeLayoutSpec>) => {
                    setLayoutOverrides((prev) => ({
                      ...prev,
                      version: 1,
                      freeLayout: {
                        ...currentFree,
                        ...patch,
                      },
                    }));
                    setIsDirty(true);
                  };
                  return (
                    <>
                      <div className="editor-panel">
                        <div className="editor-panel-header">
                          <h2 className="editor-panel-title">Üretim Motoru Modu</h2>
                        </div>
                        <div className="editor-segmented" role="group" aria-label="Üretim Motoru Modu">
                          {(
                            [
                              { value: "vision_layout", label: "Akıllı Tuval" },
                              { value: "ai_full_art", label: "Komple AI" },
                              { value: "structured_card", label: "Kart / Liste" },
                            ] as const
                          ).map((opt) => {
                            const active = currentEngineMode === opt.value;
                            return (
                              <button
                                key={opt.value}
                                type="button"
                                className={`editor-seg-btn ${active ? "is-active" : ""}`}
                                disabled={readOnly}
                                aria-pressed={active}
                                onClick={() => {
                                  setLayoutOverrides((prev) => ({
                                    ...prev,
                                    version: 1,
                                    engineMode: opt.value,
                                    agencyMode:
                                      opt.value === "ai_full_art"
                                        ? "ai_full_art"
                                        : "vision_layout",
                                  }));
                                  setIsDirty(true);
                                }}
                              >
                                {opt.label}
                              </button>
                            );
                          })}
                        </div>
                        <div style={{ marginTop: 12 }}>
                          <span className="editor-field-label">Başlık Vurgu Şeridi</span>
                          <div
                            className="editor-segmented"
                            role="group"
                            aria-label="Başlık Vurgu Şeridi"
                            style={{ marginTop: 4 }}
                          >
                            {(
                              [
                                { value: "none", label: "Vurgusuz" },
                                { value: "red_strip", label: "Kırmızı Şerit" },
                                { value: "yellow_strip", label: "Sarı Şerit" },
                              ] as const
                            ).map((opt) => {
                              const active = currentHeadlineHighlight === opt.value;
                              return (
                                <button
                                  key={opt.value}
                                  type="button"
                                  className={`editor-seg-btn ${active ? "is-active" : ""}`}
                                  disabled={readOnly}
                                  aria-pressed={active}
                                  onClick={() => {
                                    setLayoutOverrides((prev) => ({
                                      ...prev,
                                      version: 1,
                                      engineMode: currentEngineMode,
                                      agencyMode: currentAgencyMode,
                                      headlineHighlight: opt.value,
                                    }));
                                    setIsDirty(true);
                                  }}
                                >
                                  {opt.label}
                                </button>
                              );
                            })}
                          </div>
                        </div>
                        {currentEngineMode !== "structured_card" ? (
                          <button
                            type="button"
                            className="btn btn-secondary"
                            disabled={readOnly || analyzingLayout}
                            onClick={handleAnalyzeAgencyLayout}
                            style={{ width: "100%", marginTop: 10 }}
                          >
                            {analyzingLayout
                              ? "Görsel Analiz Ediliyor..."
                              : "Görsele Göre Yeniden Konumlandır"}
                          </button>
                        ) : null}
                        {currentFree.reasoning_tr ? (
                          <p style={{ marginTop: 8, fontSize: 11, opacity: 0.8, lineHeight: 1.4 }}>
                            {currentFree.reasoning_tr}
                          </p>
                        ) : null}
                      </div>

                      {currentAgencyMode === "vision_layout" ? (
                        <div className="editor-panel">
                          <div className="editor-panel-header">
                            <h2 className="editor-panel-title">
                              {currentEngineMode === "structured_card"
                                ? "Kart Tipografi & Vurgu"
                                : "Serbest Metin Yerleşimi (Mod A)"}
                            </h2>
                          </div>
                          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                            <label className="editor-field-label">
                              Yatay Konum (X%): <strong>{Math.round(currentFree.text_box.x_pct)}%</strong>
                              <input
                                type="range"
                                min={6}
                                max={60}
                                step={1}
                                disabled={readOnly}
                                value={currentFree.text_box.x_pct}
                                onChange={(e) =>
                                  updateFree({
                                    text_box: {
                                      ...currentFree.text_box,
                                      x_pct: Number(e.target.value),
                                    },
                                  })
                                }
                                style={{ width: "100%" }}
                              />
                            </label>
                            <label className="editor-field-label">
                              Dikey Konum (Y%): <strong>{Math.round(currentFree.text_box.y_pct)}%</strong>
                              <input
                                type="range"
                                min={6}
                                max={62}
                                step={1}
                                disabled={readOnly}
                                value={currentFree.text_box.y_pct}
                                onChange={(e) =>
                                  updateFree({
                                    text_box: {
                                      ...currentFree.text_box,
                                      y_pct: Number(e.target.value),
                                    },
                                  })
                                }
                                style={{ width: "100%" }}
                              />
                            </label>
                            <label className="editor-field-label">
                              Genişlik (%): <strong>{Math.round(currentFree.text_box.width_pct)}%</strong>
                              <input
                                type="range"
                                min={24}
                                max={88}
                                step={1}
                                disabled={readOnly}
                                value={currentFree.text_box.width_pct}
                                onChange={(e) =>
                                  updateFree({
                                    text_box: {
                                      ...currentFree.text_box,
                                      width_pct: Number(e.target.value),
                                    },
                                  })
                                }
                                style={{ width: "100%" }}
                              />
                            </label>
                            <div>
                              <span className="editor-field-label">Hizalama</span>
                              <div className="editor-segmented" style={{ marginTop: 4 }}>
                                {(
                                  [
                                    { value: "left", label: "Sol" },
                                    { value: "center", label: "Orta" },
                                    { value: "right", label: "Sağ" },
                                  ] as const
                                ).map((opt) => (
                                  <button
                                    key={opt.value}
                                    type="button"
                                    className={`editor-seg-btn ${currentFree.text_box.align === opt.value ? "is-active" : ""}`}
                                    disabled={readOnly}
                                    onClick={() =>
                                      updateFree({
                                        text_box: {
                                          ...currentFree.text_box,
                                          align: opt.value,
                                        },
                                      })
                                    }
                                  >
                                    {opt.label}
                                  </button>
                                ))}
                              </div>
                            </div>
                            <div>
                              <span className="editor-field-label">Perde Yönü</span>
                              <select
                                className="editor-input"
                                disabled={readOnly}
                                value={currentFree.scrim.direction}
                                onChange={(e) =>
                                  updateFree({
                                    scrim: {
                                      ...currentFree.scrim,
                                      direction: e.target.value as ScrimDirection,
                                    },
                                  })
                                }
                                style={{ width: "100%", marginTop: 4 }}
                              >
                                <option value="none">Yok</option>
                                <option value="top">Üst</option>
                                <option value="bottom">Alt</option>
                                <option value="left">Sol</option>
                                <option value="right">Sağ</option>
                                <option value="radial">Radyal</option>
                              </select>
                            </div>
                            <label className="editor-field-label">
                              Perde Yoğunluğu: <strong>{Math.round(currentFree.scrim.opacity * 100)}%</strong>
                              <input
                                type="range"
                                min={0}
                                max={0.65}
                                step={0.01}
                                disabled={readOnly}
                                value={currentFree.scrim.opacity}
                                onChange={(e) =>
                                  updateFree({
                                    scrim: {
                                      ...currentFree.scrim,
                                      opacity: Number(e.target.value),
                                    },
                                  })
                                }
                                style={{ width: "100%" }}
                              />
                            </label>
                            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
                              <label className="editor-field-label" style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                                Metin Rengi
                                <input
                                  type="color"
                                  disabled={readOnly}
                                  value={currentFree.palette.text_color}
                                  onChange={(e) =>
                                    updateFree({
                                      palette: {
                                        ...currentFree.palette,
                                        text_color: e.target.value,
                                      },
                                    })
                                  }
                                />
                              </label>
                              <label className="editor-field-label" style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                                Vurgu Rengi
                                <input
                                  type="color"
                                  disabled={readOnly}
                                  value={currentFree.palette.accent_color}
                                  onChange={(e) =>
                                    updateFree({
                                      palette: {
                                        ...currentFree.palette,
                                        accent_color: e.target.value,
                                      },
                                    })
                                  }
                                />
                              </label>
                            </div>
                            <div>
                              <span className="editor-field-label">Font Stili</span>
                              <div className="editor-segmented" style={{ marginTop: 4 }}>
                                {FONT_PRESET_OPTIONS.map((option) => {
                                  const active = (layoutOverrides.fontPreset ?? "modern") === option.value;
                                  return (
                                    <button
                                      key={option.value}
                                      type="button"
                                      className={`editor-seg-btn ${active ? "is-active" : ""}`}
                                      disabled={readOnly}
                                      onClick={() => {
                                        setLayoutOverrides((prev) => ({
                                          ...prev,
                                          fontPreset: option.value,
                                        }));
                                        setIsDirty(true);
                                      }}
                                    >
                                      {option.label}
                                    </button>
                                  );
                                })}
                              </div>
                            </div>
                          </div>
                        </div>
                      ) : null}

                      <div className="editor-panel">
                        <div className="editor-panel-header">
                          <h2 className="editor-panel-title">Alt Logo Bandı</h2>
                        </div>
                        <div className="editor-segmented editor-segmented-grid-2" role="group" aria-label="Alt Logo Bandı Stili">
                          {(
                            [
                              { value: "centered_emblem", label: "Ortalı Amblem" },
                              { value: "minimal_transparent", label: "Şeffaf" },
                              { value: "floating_pill", label: "Cam Şerit" },
                              { value: "solid_bar", label: "Düz Bant" },
                            ] as const
                          ).map((opt) => (
                            <button
                              key={opt.value}
                              type="button"
                              className={`editor-seg-btn ${currentFooterStyle === opt.value ? "is-active" : ""}`}
                              disabled={readOnly}
                              onClick={() => {
                                setLayoutOverrides((prev) => ({
                                  ...prev,
                                  version: 1,
                                  footerStyle: opt.value,
                                }));
                                setIsDirty(true);
                              }}
                            >
                              {opt.label}
                            </button>
                          ))}
                        </div>
                        <div style={{ marginTop: 10 }}>
                          <span className="editor-field-label">Logo Rengi</span>
                          <div className="editor-segmented" style={{ marginTop: 4 }}>
                            {(
                              [
                                { value: "auto", label: "Oto" },
                                { value: "light", label: "Açık" },
                                { value: "dark", label: "Koyu" },
                              ] as const
                            ).map((option) => (
                              <button
                                key={option.value}
                                type="button"
                                className={`editor-seg-btn ${(layoutOverrides.logoTone ?? "auto") === option.value ? "is-active" : ""}`}
                                disabled={readOnly}
                                onClick={() => {
                                  setLayoutOverrides((prev) => ({
                                    ...prev,
                                    logoTone: option.value,
                                  }));
                                  setIsDirty(true);
                                }}
                              >
                                {option.label}
                              </button>
                            ))}
                          </div>
                        </div>
                        <label className="editor-toggle" style={{ marginTop: 10 }}>
                          <input
                            type="checkbox"
                            checked={layoutOverrides.showContactStrip !== false}
                            disabled={readOnly}
                            onChange={(e) => {
                              setLayoutOverrides((prev) => ({
                                ...prev,
                                showContactStrip: e.target.checked,
                              }));
                              setIsDirty(true);
                            }}
                          />
                          <span>İletişim Bilgilerini Göster</span>
                        </label>
                      </div>
                    </>
                  );
                })() : null}

                {MULTI_VARIANT_COMPOSITIONS.has(context.concept.composition_id) ? (
                  <div className="editor-panel">
                    <div className="editor-panel-header">
                      <h2 className="editor-panel-title">Tasarım İskeleti</h2>
                    </div>
                    <div
                      className="editor-segmented editor-segmented-grid-2"
                      role="group"
                      aria-label="Tasarım İskeleti"
                    >
                      {(context.concept.composition_id === "ExamSchedulePost"
                        ? DESIGN_VARIANT_OPTIONS.filter((o) => o.value !== "split_left")
                        : DESIGN_VARIANT_OPTIONS
                      ).map((option) => {
                        const defaultVariant =
                          context.concept.composition_id === "ExamSchedulePost"
                            ? "center_stage"
                            : "top_hero";
                        const active =
                          (layoutOverrides.designVariant ?? defaultVariant) === option.value;
                        return (
                          <button
                            key={option.value}
                            type="button"
                            className={`editor-seg-btn ${active ? "is-active" : ""}`}
                            disabled={readOnly}
                            aria-pressed={active}
                            onClick={() => {
                              const targetVariant = option.value;
                              const currentBgPreset = parseBackgroundPreset(activeBackgroundFilename);
                              if (currentBgPreset && currentBgPreset.designVariant !== targetVariant) {
                                const activeTheme = layoutOverrides.themeVariant ?? "navy";
                                const poolCandidates = candidates
                                  .map((c, idx) => ({
                                    candidate: c,
                                    idx,
                                    preset:
                                      c.provider === "local_pool"
                                        ? parseBackgroundPreset(c.local_filename || c.photo_id)
                                        : null,
                                  }))
                                  .filter(
                                    (entry) =>
                                      entry.preset &&
                                      entry.preset.designVariant === targetVariant
                                  );
                                const exactMatch =
                                  poolCandidates.find(
                                    (entry) => entry.preset?.themeVariant === activeTheme
                                  ) ?? poolCandidates[0];
                                if (exactMatch && exactMatch.preset) {
                                  setActiveCandidateIdx(exactMatch.idx);
                                  setSelectedCandidate(exactMatch.candidate);
                                  setLayoutOverrides((prev) => ({
                                    ...prev,
                                    designVariant: exactMatch.preset!.designVariant,
                                    themeVariant: exactMatch.preset!.themeVariant,
                                    logoTone: exactMatch.preset!.logoTone,
                                    overlayMode: "clean",
                                  }));
                                  setToast({
                                    id: Date.now(),
                                    kind: "success",
                                    message: `İskelete uyumlu havuz görseli uygulandı: ${
                                      exactMatch.candidate.local_filename ||
                                      exactMatch.candidate.photo_id
                                    }`,
                                  });
                                  setIsDirty(true);
                                  return;
                                }
                              }
                              setLayoutOverrides((prev) => ({
                                ...prev,
                                designVariant: targetVariant,
                              }));
                              setIsDirty(true);
                            }}
                          >
                            {option.label}
                          </button>
                        );
                      })}
                    </div>
                    {bgVariantMismatch && activeBgPreset ? (
                      <div
                        className="alert alert-warning editor-compact-alert"
                        role="alert"
                        style={{ marginTop: 10 }}
                      >
                        <strong>İskelet–Zemin Uyumsuzluğu:</strong> Seçili arka plan (
                        <code>{activeBackgroundFilename?.split(/[\\/]/).pop()}</code>){" "}
                        <strong>
                          {DESIGN_VARIANT_OPTIONS.find(
                            (o) => o.value === activeBgPreset.designVariant
                          )?.label ?? activeBgPreset.designVariant}
                        </strong>{" "}
                        kompozisyonu için tasarlanmış. Lütfen{" "}
                        <button
                          type="button"
                          className="editor-link-btn"
                          onClick={() => setInspectorTab("media")}
                          style={{
                            background: "none",
                            border: "none",
                            padding: 0,
                            color: "inherit",
                            textDecoration: "underline",
                            fontWeight: 700,
                            cursor: "pointer",
                          }}
                        >
                          Medya sekmesinden
                        </button>{" "}
                        uyumlu bir zemin seçin.
                      </div>
                    ) : null}
                  </div>
                ) : null}

                <div className="editor-panel">
                  <div className="editor-panel-header">
                    <h2 className="editor-panel-title">Tema Seçimi</h2>
                  </div>
                  <div className="editor-segmented" role="group" aria-label="Tema Seçimi">
                    {THEME_VARIANT_OPTIONS.map((option) => {
                      const active =
                        (layoutOverrides.themeVariant ?? "navy") === option.value;
                      return (
                        <button
                          key={option.value}
                          type="button"
                          className={`editor-seg-btn ${active ? "is-active" : ""}`}
                          disabled={readOnly}
                          aria-pressed={active}
                          onClick={() => {
                            setLayoutOverrides((prev) => ({
                              ...prev,
                              themeVariant: option.value,
                            }));
                            setIsDirty(true);
                          }}
                        >
                          <span
                            className="editor-theme-dot"
                            style={{ background: option.dotColor }}
                            aria-hidden="true"
                          />
                          {option.label}
                        </button>
                      );
                    })}
                  </div>
                </div>

                {context.concept.composition_id === "ExamSchedulePost" ? (
                  <div className="editor-panel">
                    <div className="editor-panel-header">
                      <h2 className="editor-panel-title">Font Stili</h2>
                    </div>
                    <div className="editor-segmented" role="group" aria-label="Font Stili">
                      {FONT_PRESET_OPTIONS.map((option) => {
                        const active =
                          (layoutOverrides.fontPreset ?? "modern") === option.value;
                        return (
                          <button
                            key={option.value}
                            type="button"
                            className={`editor-seg-btn ${active ? "is-active" : ""}`}
                            disabled={readOnly}
                            aria-pressed={active}
                            onClick={() => {
                              setLayoutOverrides((prev) => ({
                                ...prev,
                                fontPreset: option.value,
                              }));
                              setIsDirty(true);
                            }}
                          >
                            {option.label}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                ) : null}

                {MULTI_VARIANT_COMPOSITIONS.has(context.concept.composition_id) ? (
                  <div className="editor-panel">
                    <div className="editor-panel-header">
                      <h2 className="editor-panel-title">Giydirme Ayarları</h2>
                    </div>

                    <div className="editor-segmented" role="group" aria-label="Giydirme Modu">
                      {(
                        [
                          { value: "themed", label: "Temalı" },
                          { value: "clean", label: "Saf Giydirme" },
                        ] as const
                      ).map((option) => {
                        const defaultOverlayMode = MULTI_VARIANT_COMPOSITIONS.has(
                          context.concept.composition_id
                        )
                          ? "clean"
                          : "themed";
                        const active =
                          (layoutOverrides.overlayMode ?? defaultOverlayMode) ===
                          option.value;
                        return (
                          <button
                            key={option.value}
                            type="button"
                            className={`editor-seg-btn ${active ? "is-active" : ""}`}
                            disabled={readOnly}
                            aria-pressed={active}
                            onClick={() => {
                              setLayoutOverrides((prev) => ({
                                ...prev,
                                overlayMode: option.value,
                              }));
                              setIsDirty(true);
                            }}
                          >
                            {option.label}
                          </button>
                        );
                      })}
                    </div>

                    <label className="editor-toggle">
                      <input
                        type="checkbox"
                        checked={layoutOverrides.showTextOverlay !== false}
                        disabled={readOnly}
                        onChange={(e) => {
                          const checked = e.target.checked;
                          setLayoutOverrides((prev) => ({
                            ...prev,
                            showTextOverlay: checked,
                          }));
                          setIsDirty(true);
                        }}
                      />
                      <span>Başlık Katmanını Göster</span>
                    </label>

                    <label className="editor-toggle">
                      <input
                        type="checkbox"
                        checked={layoutOverrides.showContactStrip !== false}
                        disabled={readOnly}
                        onChange={(e) => {
                          const checked = e.target.checked;
                          setLayoutOverrides((prev) => ({
                            ...prev,
                            showContactStrip: checked,
                          }));
                          setIsDirty(true);
                        }}
                      />
                      <span>İletişim Şeridini Göster</span>
                    </label>

                    <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                      <span className="editor-field-label">Logo Rengi</span>
                      <div
                        className="editor-segmented"
                        role="group"
                        aria-label="Logo Metin Rengi"
                      >
                        {(
                          [
                            { value: "auto", label: "Otomatik" },
                            { value: "light", label: "Beyaz" },
                            { value: "dark", label: "Koyu" },
                          ] as const
                        ).map((option) => {
                          const active =
                            (layoutOverrides.logoTone ?? "auto") === option.value;
                          return (
                            <button
                              key={option.value}
                              type="button"
                              className={`editor-seg-btn ${active ? "is-active" : ""}`}
                              disabled={readOnly}
                              aria-pressed={active}
                              onClick={() => {
                                setLayoutOverrides((prev) => ({
                                  ...prev,
                                  logoTone: option.value,
                                }));
                                setIsDirty(true);
                              }}
                            >
                              {option.label}
                            </button>
                          );
                        })}
                      </div>
                    </div>

                    <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                      <span className="editor-field-label">Font Stili</span>
                      <div className="editor-segmented" role="group" aria-label="Font Stili">
                        {FONT_PRESET_OPTIONS.map((option) => {
                          const active =
                            (layoutOverrides.fontPreset ?? "modern") === option.value;
                          return (
                            <button
                              key={option.value}
                              type="button"
                              className={`editor-seg-btn ${active ? "is-active" : ""}`}
                              disabled={readOnly}
                              aria-pressed={active}
                              onClick={() => {
                                setLayoutOverrides((prev) => ({
                                  ...prev,
                                  fontPreset: option.value,
                                }));
                                setIsDirty(true);
                              }}
                            >
                              {option.label}
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  </div>
                ) : null}

                {/* Block Positioning & Scale */}
                <div className="editor-panel">
                  <div className="editor-panel-header">
                    <h2 className="editor-panel-title">Blok Konumu ve Ölçeği</h2>
                    {selectedBlock ? (
                      <button
                        type="button"
                        className="editor-btn editor-btn-outline editor-btn-sm"
                        disabled={readOnly}
                        onClick={() => updateSelectedBlock({ dx: 0, dy: 0, scale: 1 })}
                      >
                        Bloğu Sıfırla
                      </button>
                    ) : (
                      <button
                        type="button"
                        className="editor-btn editor-btn-outline editor-btn-sm"
                        disabled={readOnly}
                        onClick={handleResetDefaults}
                      >
                        Varsayılana Sıfırla
                      </button>
                    )}
                  </div>

                  <div className="editor-block-pills">
                    {editableBlocks.map((blockId) => (
                      <button
                        key={blockId}
                        type="button"
                        className={`editor-btn editor-btn-sm ${
                          selectedBlock === blockId
                            ? "editor-btn-active"
                            : "editor-btn-outline"
                        }`}
                        onClick={() => {
                          setPhotoPanMode(false);
                          setSelectedBlock((curr) => (curr === blockId ? null : blockId));
                        }}
                      >
                        {BLOCK_LABELS[blockId] || blockId}
                      </button>
                    ))}
                  </div>

                  {selectedBlock ? (
                    <div className="editor-block-controls">
                      <div className="editor-coords-row">
                        <span>dx: {Math.round(selectedBlockTransform.dx)} px</span>
                        <span>dy: {Math.round(selectedBlockTransform.dy)} px</span>
                        <span>Ölçek: %{Math.round(selectedBlockTransform.scale * 100)}</span>
                      </div>
                      <label className="editor-range-field">
                        <div className="editor-range-head">
                          <span>Blok Ölçeği (%80 - %120)</span>
                          <span className="editor-range-val">
                            %{Math.round(selectedBlockTransform.scale * 100)}
                          </span>
                        </div>
                        <input
                          type="range"
                          min={SCALE_MIN}
                          max={SCALE_MAX}
                          step={0.01}
                          disabled={readOnly}
                          value={selectedBlockTransform.scale}
                          onChange={(e) =>
                            updateSelectedBlock({ scale: Number(e.target.value) })
                          }
                        />
                      </label>
                      {selectedBlockTextSpec ? (
                        <div className="editor-range-field">
                          <div className="editor-range-head">
                            <span>
                              {selectedBlockTextSpec.label}
                              {selectedBlockTextSpec.required ? " *" : ""}
                            </span>
                            <span
                              className={`editor-char-count ${
                                selectedBlockTextSpec.max_chars -
                                  (textValues[selectedBlockTextSpec.name] ?? "").length <
                                0
                                  ? "is-over"
                                  : ""
                              }`}
                            >
                              {(textValues[selectedBlockTextSpec.name] ?? "").length}/
                              {selectedBlockTextSpec.max_chars}
                            </span>
                          </div>
                          {selectedBlockTextSpec.type === "textarea" ? (
                            <textarea
                              rows={selectedBlockTextSpec.max_lines ?? 3}
                              value={textValues[selectedBlockTextSpec.name] ?? ""}
                              disabled={readOnly}
                              placeholder={selectedBlockTextSpec.placeholder}
                              aria-invalid={Boolean(textErrors[selectedBlockTextSpec.name])}
                              onChange={(e) => {
                                const next = e.target.value;
                                setTextValues((prev) => ({
                                  ...prev,
                                  [selectedBlockTextSpec.name]: next,
                                }));
                                setIsDirty(true);
                              }}
                            />
                          ) : (
                            <input
                              type="text"
                              value={textValues[selectedBlockTextSpec.name] ?? ""}
                              disabled={readOnly}
                              placeholder={selectedBlockTextSpec.placeholder}
                              aria-invalid={Boolean(textErrors[selectedBlockTextSpec.name])}
                              onChange={(e) => {
                                const next = e.target.value;
                                setTextValues((prev) => ({
                                  ...prev,
                                  [selectedBlockTextSpec.name]: next,
                                }));
                                setIsDirty(true);
                              }}
                            />
                          )}
                          {textErrors[selectedBlockTextSpec.name] && (
                            <small className="editor-field-error">
                              {textErrors[selectedBlockTextSpec.name]}
                            </small>
                          )}
                          <div>
                            <button
                              type="button"
                              className="editor-btn editor-btn-outline editor-btn-sm"
                              onClick={() => {
                                setPendingFocusField(selectedBlockTextSpec.name);
                                setInspectorTab("texts");
                              }}
                            >
                              Metinler Sekmesinde Aç
                            </button>
                          </div>
                        </div>
                      ) : null}
                    </div>
                  ) : (
                    <p className="editor-muted-hint">
                      Tuvalde veya yukarıdaki listede bir blok seçerek sürükleyin ya da ok
                      tuşlarıyla taşıyın.
                    </p>
                  )}
                </div>
              </>
            )}

            {/* TAB 2: HAVUZ & FOTOĞRAF */}
            {inspectorTab === "media" && (
              <>
                <div className="editor-panel editor-ai-panel">
                  <button
                    type="button"
                    className="editor-ai-toggle"
                    aria-expanded={aiPanelOpen}
                    onClick={() => setAiPanelOpen((prev) => !prev)}
                  >
                    <span className="editor-ai-toggle-title">
                      <svg
                        width="14"
                        height="14"
                        viewBox="0 0 24 24"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="2"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        aria-hidden="true"
                      >
                        <path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z" />
                      </svg>
                      <span>AI ile Yeni Arka Plan Üret</span>
                    </span>
                    <span className="editor-ai-toggle-meta">
                      {aiConfigured && aiStatus?.image_model ? (
                        <code className="editor-ai-model-tag">
                          {aiStatus.image_model}
                        </code>
                      ) : !aiStatusLoading ? (
                        <span className="editor-ai-status-off">Yapılandırılmadı</span>
                      ) : null}
                      <svg
                        width="14"
                        height="14"
                        viewBox="0 0 24 24"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="2"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        aria-hidden="true"
                        className={`editor-ai-chevron ${aiPanelOpen ? "is-open" : ""}`}
                      >
                        <polyline points="6 9 12 15 18 9" />
                      </svg>
                    </span>
                  </button>

                  {aiPanelOpen && (
                    <div className="editor-ai-body">
                      {!aiStatusLoading && !aiConfigured && (
                        <div className="alert alert-warning editor-compact-alert">
                          Google AI yapılandırılmamış. <code>.env</code> içinde{" "}
                          <code>GEMINI_API_KEY</code> (veya Vertex AI) ayarını ekleyin.
                        </div>
                      )}

                      <div className="editor-ai-field">
                        <span className="editor-field-label">İskelet</span>
                        <div
                          className="editor-segmented editor-segmented-grid-2"
                          role="group"
                          aria-label="AI İskelet Seçimi"
                        >
                          {DESIGN_VARIANT_OPTIONS.map((opt) => {
                            const active = aiLayout === opt.value;
                            return (
                              <button
                                key={opt.value}
                                type="button"
                                className={`editor-seg-btn ${active ? "is-active" : ""}`}
                                disabled={readOnly || !aiConfigured || aiBusy}
                                aria-pressed={active}
                                onClick={() => setAiLayout(opt.value)}
                              >
                                {opt.label}
                              </button>
                            );
                          })}
                        </div>
                      </div>

                      <div className="editor-ai-field">
                        <span className="editor-field-label">Tema</span>
                        <div
                          className="editor-segmented"
                          role="group"
                          aria-label="AI Tema Seçimi"
                        >
                          {THEME_VARIANT_OPTIONS.map((opt) => {
                            const active = aiTheme === opt.value;
                            return (
                              <button
                                key={opt.value}
                                type="button"
                                className={`editor-seg-btn ${active ? "is-active" : ""}`}
                                disabled={readOnly || !aiConfigured || aiBusy}
                                aria-pressed={active}
                                onClick={() => setAiTheme(opt.value)}
                              >
                                <span
                                  className="editor-theme-dot"
                                  style={{ background: opt.dotColor }}
                                  aria-hidden="true"
                                />
                                {opt.label}
                              </button>
                            );
                          })}
                        </div>
                      </div>

                      {context.concept.composition_id === "AgencyPosterPost" && (
                        <>
                          <div className="editor-ai-field">
                            <label
                              style={{
                                display: "flex",
                                alignItems: "center",
                                justifyContent: "space-between",
                                gap: 8,
                                cursor: "pointer",
                              }}
                            >
                              <span className="editor-field-label" style={{ margin: 0 }}>
                                Marka Renk Kilidi
                              </span>
                              <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                                {["#001CA8", "#E30613", "#FFDE00", "#FFFFFF"].map((hex) => (
                                  <span
                                    key={hex}
                                    style={{
                                      width: 10,
                                      height: 10,
                                      borderRadius: 2,
                                      background: hex,
                                      border: "1px solid rgba(255,255,255,0.35)",
                                      display: "inline-block",
                                    }}
                                  />
                                ))}
                                <input
                                  type="checkbox"
                                  checked={aiLockBrandPalette}
                                  disabled={readOnly || aiBusy}
                                  onChange={(e) => setAiLockBrandPalette(e.target.checked)}
                                />
                              </span>
                            </label>
                          </div>

                          <div className="editor-ai-field">
                            <div
                              style={{
                                display: "flex",
                                alignItems: "center",
                                justifyContent: "space-between",
                                marginBottom: 4,
                              }}
                            >
                              <span className="editor-field-label" style={{ margin: 0 }}>
                                Stil Referansı ({aiSelectedStyleRefIds.length > 0 ? `${aiSelectedStyleRefIds.length}/3` : "Oto 2"})
                              </span>
                              <label
                                className="editor-btn editor-btn-sm editor-btn-outline"
                                style={{ padding: "2px 8px", fontSize: 11, cursor: "pointer" }}
                              >
                                <input
                                  type="file"
                                  accept=".png,.jpg,.jpeg,.webp"
                                  style={{ display: "none" }}
                                  disabled={readOnly || aiStyleRefUploading}
                                  onChange={(e) => {
                                    const file = e.target.files?.[0] ?? null;
                                    e.target.value = "";
                                    void handleUploadEditorStyleRef(file);
                                  }}
                                />
                                {aiStyleRefUploading ? "Yükleniyor…" : "+ Yükle"}
                              </label>
                            </div>
                            {aiStyleRefs.length > 0 ? (
                              <div style={{ display: "flex", flexWrap: "wrap", gap: 6, maxHeight: 156, overflowY: "auto" }}>
                                {aiStyleRefs.slice(0, 18).map((ref) => {
                                  const selected = aiSelectedStyleRefIds.includes(ref.id);
                                  const isConfirming = confirmDeleteStyleRefId === ref.id;
                                  const isDeleting = deletingStyleRefId === ref.id;
                                  return (
                                    <div
                                      key={ref.id}
                                      style={{
                                        position: "relative",
                                        width: 54,
                                        height: 68,
                                        borderRadius: 4,
                                        overflow: "hidden",
                                        border: selected
                                          ? "2px solid #FFDE00"
                                          : "1px solid rgba(255,255,255,0.2)",
                                        opacity: selected || isConfirming ? 1 : 0.85,
                                      }}
                                    >
                                      <button
                                        type="button"
                                        title={`${ref.label}${ref.category ? ` (${ref.category})` : ""}`}
                                        onClick={() => handleToggleEditorStyleRef(ref.id)}
                                        style={{
                                          width: "100%",
                                          height: "100%",
                                          padding: 0,
                                          cursor: "pointer",
                                          border: "none",
                                          background: "transparent",
                                          display: "block",
                                        }}
                                      >
                                        <img
                                          src={ref.url}
                                          alt={ref.label}
                                          style={{ width: "100%", height: "100%", objectFit: "cover" }}
                                        />
                                      </button>
                                      {isConfirming ? (
                                        <div
                                          style={{
                                            position: "absolute",
                                            inset: 0,
                                            background: "rgba(9,9,11,0.9)",
                                            display: "flex",
                                            flexDirection: "column",
                                            alignItems: "center",
                                            justifyContent: "center",
                                            gap: 3,
                                            padding: 2,
                                          }}
                                        >
                                          <button
                                            type="button"
                                            disabled={isDeleting || readOnly}
                                            onClick={() => void handleDeleteEditorStyleRef(ref.id)}
                                            style={{
                                              width: "100%",
                                              fontSize: 9,
                                              fontWeight: 600,
                                              padding: "2px 0",
                                              borderRadius: 3,
                                              border: "none",
                                              background: "#e11d48",
                                              color: "#fff",
                                              cursor: "pointer",
                                            }}
                                          >
                                            {isDeleting ? "..." : "Sil"}
                                          </button>
                                          <button
                                            type="button"
                                            disabled={isDeleting}
                                            onClick={() => setConfirmDeleteStyleRefId(null)}
                                            style={{
                                              width: "100%",
                                              fontSize: 9,
                                              padding: "2px 0",
                                              borderRadius: 3,
                                              border: "1px solid rgba(255,255,255,0.25)",
                                              background: "#27272a",
                                              color: "#fff",
                                              cursor: "pointer",
                                            }}
                                          >
                                            İptal
                                          </button>
                                        </div>
                                      ) : (
                                        !readOnly && (
                                          <button
                                            type="button"
                                            aria-label={`${ref.label} sil`}
                                            title={`${ref.label} sil`}
                                            onClick={() => setConfirmDeleteStyleRefId(ref.id)}
                                            style={{
                                              position: "absolute",
                                              top: 2,
                                              right: 2,
                                              width: 16,
                                              height: 16,
                                              borderRadius: 3,
                                              border: "1px solid rgba(255,255,255,0.2)",
                                              background: "rgba(9,9,11,0.78)",
                                              color: "#fff",
                                              fontSize: 11,
                                              lineHeight: 1,
                                              display: "flex",
                                              alignItems: "center",
                                              justifyContent: "center",
                                              cursor: "pointer",
                                              padding: 0,
                                            }}
                                          >
                                            ×
                                          </button>
                                        )
                                      )}
                                    </div>
                                  );
                                })}
                              </div>
                            ) : (
                              <p className="editor-field-hint" style={{ margin: 0 }}>
                                İsteğe bağlı geçmiş ajans afişi yükleyerek marka enerjisini aktarabilirsiniz.
                              </p>
                            )}
                          </div>
                        </>
                      )}

                      <div className="editor-ai-field">
                        <label
                          htmlFor="editor-ai-idea-input"
                          className="editor-field-label"
                        >
                          Sahne Fikri (Türkçe)
                        </label>
                        <textarea
                          id="editor-ai-idea-input"
                          rows={2}
                          value={aiIdea}
                          disabled={readOnly || !aiConfigured || aiBusy}
                          onChange={(e) => setAiIdea(e.target.value)}
                          placeholder="Lise öğrencisi elinde tablet tutuyor, enerjik stüdyo ışığı"
                        />
                      </div>

                      <div className="editor-ai-actions-row">
                        <button
                          type="button"
                          className={`editor-btn editor-btn-sm ${
                            activeAIDraft ? "editor-btn-outline" : "editor-btn-primary"
                          }`}
                          disabled={readOnly || !aiConfigured || aiBusy}
                          onClick={() => void handleAIGenerate()}
                        >
                          {aiGenerating && (
                            <svg
                              className="editor-spinner"
                              viewBox="0 0 24 24"
                              fill="none"
                              stroke="currentColor"
                              strokeWidth="2"
                              aria-hidden="true"
                            >
                              <circle cx="12" cy="12" r="9" opacity="0.25" />
                              <path d="M21 12a9 9 0 0 0-9-9" />
                            </svg>
                          )}
                          4:5 Taslak Üret
                        </button>
                      </div>

                      {aiError && (
                        <div
                          role="alert"
                          className="alert alert-error editor-compact-alert editor-ai-error"
                        >
                          {aiError}
                        </div>
                      )}

                      {aiGenerating && (
                        <div className="editor-ai-skeleton">
                          <svg
                            className="editor-spinner"
                            viewBox="0 0 24 24"
                            fill="none"
                            stroke="currentColor"
                            strokeWidth="2"
                            aria-hidden="true"
                          >
                            <circle cx="12" cy="12" r="9" opacity="0.25" />
                            <path d="M21 12a9 9 0 0 0-9-9" />
                          </svg>
                          <span>4:5 taslak üretiliyor…</span>
                        </div>
                      )}

                      {!aiGenerating && activeAIDraft && (
                        <div className="editor-ai-preview-wrap">
                          {aiDraftChain.length > 1 && (
                            <div className="editor-ai-versions">
                              {aiDraftChain.map((ver, idx) => (
                                <button
                                  key={ver.draft_id}
                                  type="button"
                                  disabled={aiBusy}
                                  className={`editor-seg-btn ${
                                    idx === aiActiveVersionIdx ? "is-active" : ""
                                  }`}
                                  onClick={() => setAiActiveVersionIdx(idx)}
                                >
                                  {idx === 0 ? "İlk Taslak" : `Revize ${idx}`}
                                </button>
                              ))}
                            </div>
                          )}

                          <div className="editor-ai-preview-box">
                            <img
                              src={activeAIDraft.preview_url}
                              alt="Üretilen AI taslak görseli"
                            />
                            {aiEditing && (
                              <div className="editor-ai-busy-overlay">
                                <svg
                                  className="editor-spinner"
                                  viewBox="0 0 24 24"
                                  fill="none"
                                  stroke="currentColor"
                                  strokeWidth="2"
                                  aria-hidden="true"
                                >
                                  <circle cx="12" cy="12" r="9" opacity="0.25" />
                                  <path d="M21 12a9 9 0 0 0-9-9" />
                                </svg>
                                <span>Revize ediliyor…</span>
                              </div>
                            )}
                          </div>

                          <details className="editor-ai-details">
                            <summary>Kullanılan Prompt</summary>
                            <div className="editor-ai-prompt-body">
                              {activeAIDraft.prompt_used}
                            </div>
                          </details>

                          <form
                            className="editor-ai-inline-row"
                            onSubmit={(e) => {
                              e.preventDefault();
                              void handleAIEdit();
                            }}
                          >
                            <input
                              type="text"
                              value={aiRevisionText}
                              disabled={readOnly || !aiConfigured || aiBusy}
                              onChange={(e) => setAiRevisionText(e.target.value)}
                              placeholder="Ceketi lacivert yap, sol boşluğu aç..."
                              aria-label="AI taslak revize talimatı"
                            />
                            <button
                              type="submit"
                              className="editor-btn editor-btn-outline editor-btn-sm"
                              disabled={
                                readOnly ||
                                !aiConfigured ||
                                aiBusy ||
                                !aiRevisionText.trim()
                              }
                            >
                              {aiEditing ? "Revize…" : "Revize Et"}
                            </button>
                          </form>

                          <div className="editor-ai-inline-row">
                            <input
                              type="text"
                              value={aiSaveLabel}
                              disabled={readOnly || aiBusy}
                              onChange={(e) => setAiSaveLabel(e.target.value)}
                              placeholder="Etiket (opsiyonel, ör. tablet)"
                              aria-label="Havuz görsel etiketi"
                            />
                            <button
                              type="button"
                              className="editor-btn editor-btn-primary editor-btn-sm"
                              disabled={readOnly || aiBusy}
                              onClick={() => void handleAISaveAndApply()}
                            >
                              {aiSaving
                                ? "Kaydediliyor…"
                                : "Havuza Kaydet ve Uygula"}
                            </button>
                          </div>
                        </div>
                      )}
                    </div>
                  )}
                </div>

                <div className="editor-panel">
                  <div className="editor-panel-header">
                    <h2 className="editor-panel-title">Stok Fotoğraf ve Havuz Seçici</h2>
                  </div>
                  <form
                    className="editor-search-form"
                    onSubmit={(e) => {
                      e.preventDefault();
                      void runSearch({
                        conceptCode: context.concept.code,
                        query: searchQuery,
                        provider: providerFilter,
                        forceRefresh: false,
                      });
                    }}
                  >
                    <input
                      type="text"
                      value={searchQuery}
                      onChange={(e) => setSearchQuery(e.target.value)}
                      placeholder="İngilizce arama terimi (ör. students studying)"
                      aria-label="Stok fotoğraf arama terimi"
                    />
                    <button
                      type="submit"
                      className="editor-btn editor-btn-outline editor-btn-sm"
                      disabled={searchLoading}
                    >
                      {searchLoading ? "Aranıyor…" : "Ara"}
                    </button>
                    <select
                      value={providerFilter}
                      onChange={(e) => {
                        const next = e.target.value as
                          | "all"
                          | "unsplash"
                          | "pixabay"
                          | "local_pool";
                        setProviderFilter(next);
                        void runSearch({
                          conceptCode: context.concept.code,
                          query: searchQuery,
                          provider: next,
                          forceRefresh: false,
                        });
                      }}
                      aria-label="Sağlayıcı filtresi"
                    >
                      <option value="all">Tümü</option>
                      <option value="unsplash">Unsplash</option>
                      <option value="pixabay">Pixabay</option>
                      <option value="local_pool">Yerel Havuz</option>
                    </select>
                  </form>

                  {context.stock_providers.status_message && !searchResponse && (
                    <div className="alert alert-warning editor-compact-alert">
                      {context.stock_providers.status_message}
                    </div>
                  )}

                  {searchError && (
                    <div className="alert alert-error editor-compact-alert editor-banner-row">
                      <span>{searchError}</span>
                      <button
                        type="button"
                        className="editor-btn editor-btn-outline editor-btn-sm"
                        onClick={() =>
                          void runSearch({
                            conceptCode: context.concept.code,
                            query: searchQuery,
                            provider: providerFilter,
                            forceRefresh: true,
                          })
                        }
                      >
                        Tekrar Dene
                      </button>
                    </div>
                  )}

                  {searchResponse?.status_message && (
                    <div className="alert alert-warning editor-compact-alert editor-banner-row">
                      <span>{searchResponse.status_message}</span>
                      {searchResponse.mode === "local_pool" && (
                        <button
                          type="button"
                          className="editor-btn editor-btn-outline editor-btn-sm"
                          onClick={() =>
                            void runSearch({
                              conceptCode: context.concept.code,
                              query: searchQuery,
                              provider: providerFilter,
                              forceRefresh: true,
                            })
                          }
                        >
                          Tekrar Dene
                        </button>
                      )}
                    </div>
                  )}

                  {searchResponse?.warnings.map((w, i) => (
                    <div key={`warn-${i}`} className="alert alert-warning editor-compact-alert">
                      {w}
                    </div>
                  ))}

                  {!searchLoading && searchResponse && candidates.length === 0 && (
                    <div className="editor-empty-state">
                      <p>Aramanız için sonuç bulunamadı.</p>
                      <div className="editor-empty-actions">
                        <button
                          type="button"
                          className="editor-btn editor-btn-outline editor-btn-sm"
                          onClick={() => {
                            setSearchQuery("");
                            void runSearch({
                              conceptCode: context.concept.code,
                              query: "",
                              provider: providerFilter,
                              forceRefresh: false,
                            });
                          }}
                        >
                          Yerel Havuza Geç
                        </button>
                        <button
                          type="button"
                          className="editor-btn editor-btn-outline editor-btn-sm"
                          onClick={() =>
                            void runSearch({
                              conceptCode: context.concept.code,
                              query: searchQuery,
                              provider: providerFilter,
                              forceRefresh: true,
                            })
                          }
                        >
                          Tekrar Dene
                        </button>
                      </div>
                    </div>
                  )}

                  {candidates.length > 0 && activeCandidate && (
                    <div className="editor-carousel">
                      <div className="editor-carousel-bar">
                        <button
                          type="button"
                          className="editor-btn editor-btn-outline editor-btn-sm"
                          onClick={() =>
                            selectCandidate(
                              (activeCandidateIdx - 1 + candidates.length) %
                                candidates.length
                            )
                          }
                        >
                          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                            <polyline points="15 18 9 12 15 6" />
                          </svg>
                          Önceki
                        </button>
                        <span className="editor-carousel-counter">
                          {activeCandidateIdx + 1} / {candidates.length}
                        </span>
                        <button
                          type="button"
                          className="editor-btn editor-btn-outline editor-btn-sm"
                          onClick={() =>
                            selectCandidate((activeCandidateIdx + 1) % candidates.length)
                          }
                        >
                          Sonraki
                          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                            <polyline points="9 18 15 12 9 6" />
                          </svg>
                        </button>
                      </div>

                      <div className="editor-thumb-grid">
                        {candidates.map((cand, idx) => {
                          const key = candidateKey(cand);
                          const isBroken = Boolean(brokenImageKeys[key]);
                          const isActive = idx === activeCandidateIdx;
                          const shortLabel = (
                            cand.local_filename ||
                            cand.photo_id ||
                            cand.photographer_name ||
                            ""
                          ).replace(/\.[a-z0-9]+$/i, "");
                          const isConfirmingDelete = confirmDeletePoolKey === key;
                          const isDeleting = deletingPoolKey === key;
                          return (
                            <div
                              key={key}
                              style={{ position: "relative" }}
                            >
                              <button
                                type="button"
                                className={`editor-thumb-card ${isActive ? "is-active" : ""}`}
                                onClick={() => selectCandidate(idx)}
                                title={
                                  cand.local_filename ||
                                  cand.photographer_name ||
                                  cand.photo_id
                                }
                                style={{ width: "100%" }}
                              >
                                <div className="editor-thumb-media">
                                  {isBroken ? (
                                    <div className="editor-thumb-broken">Yüklenemedi</div>
                                  ) : (
                                    <img
                                      src={cand.preview_url}
                                      alt={cand.photographer_name || cand.photo_id}
                                      decoding="async"
                                      onError={() =>
                                        setBrokenImageKeys((prev) => ({
                                          ...prev,
                                          [key]: true,
                                        }))
                                      }
                                    />
                                  )}
                                  {isActive && (
                                    <span className="editor-thumb-check" aria-hidden="true">
                                      <svg
                                        width="12"
                                        height="12"
                                        viewBox="0 0 24 24"
                                        fill="none"
                                        stroke="currentColor"
                                        strokeWidth="3"
                                        strokeLinecap="round"
                                        strokeLinejoin="round"
                                      >
                                        <polyline points="20 6 9 17 4 12" />
                                      </svg>
                                    </span>
                                  )}
                                </div>
                                <span className="editor-thumb-label">
                                  {shortLabel || PROVIDER_LABELS[cand.provider] || cand.provider}
                                </span>
                              </button>
                              {cand.provider === "local_pool" && !readOnly && (
                                isConfirmingDelete ? (
                                  <div
                                    style={{
                                      position: "absolute",
                                      inset: 0,
                                      borderRadius: 6,
                                      background: "rgba(9,9,11,0.9)",
                                      display: "flex",
                                      flexDirection: "column",
                                      alignItems: "center",
                                      justifyContent: "center",
                                      gap: 4,
                                      padding: 6,
                                      zIndex: 5,
                                    }}
                                  >
                                    <span style={{ color: "#fff", fontSize: 10, fontWeight: 600 }}>
                                      Silinsin mi?
                                    </span>
                                    <div style={{ display: "flex", gap: 4 }}>
                                      <button
                                        type="button"
                                        disabled={isDeleting}
                                        onClick={() => void handleDeletePoolCandidate(cand)}
                                        style={{
                                          fontSize: 10,
                                          fontWeight: 600,
                                          padding: "2px 6px",
                                          borderRadius: 4,
                                          border: "none",
                                          background: "#e11d48",
                                          color: "#fff",
                                          cursor: "pointer",
                                        }}
                                      >
                                        {isDeleting ? "..." : "Sil"}
                                      </button>
                                      <button
                                        type="button"
                                        disabled={isDeleting}
                                        onClick={() => setConfirmDeletePoolKey(null)}
                                        style={{
                                          fontSize: 10,
                                          padding: "2px 6px",
                                          borderRadius: 4,
                                          border: "1px solid rgba(255,255,255,0.25)",
                                          background: "#27272a",
                                          color: "#fff",
                                          cursor: "pointer",
                                        }}
                                      >
                                        İptal
                                      </button>
                                    </div>
                                  </div>
                                ) : (
                                  <button
                                    type="button"
                                    aria-label={`${shortLabel || "Görsel"} havuzdan sil`}
                                    title="Havuzdan sil"
                                    onClick={() => setConfirmDeletePoolKey(key)}
                                    style={{
                                      position: "absolute",
                                      top: 4,
                                      left: 4,
                                      width: 18,
                                      height: 18,
                                      borderRadius: 4,
                                      border: "1px solid rgba(255,255,255,0.2)",
                                      background: "rgba(9,9,11,0.78)",
                                      color: "#fff",
                                      fontSize: 12,
                                      lineHeight: 1,
                                      display: "flex",
                                      alignItems: "center",
                                      justifyContent: "center",
                                      cursor: "pointer",
                                      padding: 0,
                                      zIndex: 4,
                                    }}
                                  >
                                    ×
                                  </button>
                                )
                              )}
                            </div>
                          );
                        })}
                      </div>

                      <div className="editor-attribution">
                        <div>
                          <strong>Sağlayıcı:</strong>{" "}
                          {PROVIDER_LABELS[activeCandidate.provider] ||
                            activeCandidate.provider}
                          {activeCandidate.width > 0 && activeCandidate.height > 0
                            ? ` (${activeCandidate.width}×${activeCandidate.height})`
                            : ""}
                        </div>
                        {activeCandidate.photographer_name && (
                          <div>
                            <strong>Fotoğrafçı:</strong> {activeCandidate.photographer_name}
                            {activeCandidate.source_page_url ? (
                              <>
                                {" "}
                                (
                                <a
                                  href={activeCandidate.source_page_url}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                >
                                  Kaynak
                                </a>
                                )
                              </>
                            ) : null}
                          </div>
                        )}
                        <div className="editor-brand-reminder">
                          {context.notices.third_party_brand_reminder}
                        </div>
                      </div>
                    </div>
                  )}
                </div>

                {/* Photo Crop Sliders */}
                <div className="editor-panel">
                  <div className="editor-panel-header">
                    <h2 className="editor-panel-title">Fotoğraf Kadrajı</h2>
                    <button
                      type="button"
                      className="editor-btn editor-btn-outline editor-btn-sm"
                      disabled={readOnly}
                      onClick={() => updatePhotoCrop({ ...FOCAL_DEFAULT })}
                    >
                      Kadrajı Sıfırla
                    </button>
                  </div>

                  <label className="editor-range-field">
                    <div className="editor-range-head">
                      <span>Yatay Odak (focalX)</span>
                      <span className="editor-range-val">
                        %{currentCrop.focalX.toFixed(0)}
                      </span>
                    </div>
                    <input
                      type="range"
                      min={FOCAL_MIN}
                      max={FOCAL_MAX}
                      step={1}
                      disabled={readOnly}
                      value={currentCrop.focalX}
                      onChange={(e) =>
                        updatePhotoCrop({ focalX: Number(e.target.value) })
                      }
                    />
                  </label>

                  <label className="editor-range-field">
                    <div className="editor-range-head">
                      <span>Dikey Odak (focalY)</span>
                      <span className="editor-range-val">
                        %{currentCrop.focalY.toFixed(0)}
                      </span>
                    </div>
                    <input
                      type="range"
                      min={FOCAL_MIN}
                      max={FOCAL_MAX}
                      step={1}
                      disabled={readOnly}
                      value={currentCrop.focalY}
                      onChange={(e) =>
                        updatePhotoCrop({ focalY: Number(e.target.value) })
                      }
                    />
                  </label>

                  <label className="editor-range-field">
                    <div className="editor-range-head">
                      <span>Yakınlaştırma (zoom)</span>
                      <span className="editor-range-val">
                        {currentCrop.zoom.toFixed(2)}×
                      </span>
                    </div>
                    <input
                      type="range"
                      min={ZOOM_MIN}
                      max={ZOOM_MAX}
                      step={0.05}
                      disabled={readOnly}
                      value={currentCrop.zoom}
                      onChange={(e) => updatePhotoCrop({ zoom: Number(e.target.value) })}
                    />
                  </label>
                </div>
              </>
            )}

            {/* TAB 3: METİNLER */}
            {inspectorTab === "texts" && (
              <div className="editor-panel">
                <div className="editor-panel-header">
                  <h2 className="editor-panel-title">Metin Alanları</h2>
                </div>

                {outOfSafeZoneBlocks.length > 0 && (
                  <div className="alert alert-warning editor-compact-alert">
                    <strong>Güvenli Alan Uyarısı:</strong>{" "}
                    {outOfSafeZoneBlocks.map((b) => BLOCK_LABELS[b] || b).join(", ")}
                  </div>
                )}

                {overflowBlocks.length > 0 && (
                  <div className="alert alert-error editor-compact-alert">
                    <strong>Taşma Uyarısı:</strong>{" "}
                    {overflowBlocks.map((b) => BLOCK_LABELS[b] || b).join(", ")}
                  </div>
                )}

                {context.concept.text_field_specs.map((spec) => {
                  const value = textValues[spec.name] ?? "";
                  const remaining = spec.max_chars - value.length;
                  const over = remaining < 0;
                  const common = {
                    value,
                    disabled: readOnly,
                    placeholder: spec.placeholder,
                    "aria-invalid": Boolean(textErrors[spec.name]),
                    onChange: (
                      e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>
                    ) => {
                      const next = e.target.value;
                      setTextValues((prev) => ({ ...prev, [spec.name]: next }));
                      setIsDirty(true);
                    },
                  };
                  return (
                    <label key={spec.name} className="editor-range-field">
                      <div className="editor-range-head">
                        <span>
                          {spec.label}
                          {spec.required ? " *" : ""}
                        </span>
                        <span className={`editor-char-count ${over ? "is-over" : ""}`}>
                          {value.length}/{spec.max_chars} ({remaining >= 0 ? `kalan ${remaining}` : `${Math.abs(remaining)} fazla`})
                        </span>
                      </div>
                      {spec.type === "textarea" ? (
                        <textarea
                          ref={(el) => {
                            textInputRefs.current[spec.name] = el;
                          }}
                          rows={spec.max_lines ?? 3}
                          {...common}
                        />
                      ) : (
                        <input
                          ref={(el) => {
                            textInputRefs.current[spec.name] = el;
                          }}
                          type="text"
                          {...common}
                        />
                      )}
                      {textErrors[spec.name] && (
                        <small className="editor-field-error">
                          {textErrors[spec.name]}
                        </small>
                      )}
                    </label>
                  );
                })}

                <label className="editor-range-field">
                  <div className="editor-range-head">
                    <span>Açıklama (caption)</span>
                    <span className="editor-char-count">{captionValue.length}</span>
                  </div>
                  <textarea
                    rows={3}
                    value={captionValue}
                    disabled={readOnly}
                    onChange={(e) => {
                      setCaptionValue(e.target.value);
                      setIsDirty(true);
                    }}
                  />
                </label>

                <dl className="editor-summary-list">
                  <div className="editor-summary-item">
                    <dt>Şube / Marka (salt okunur)</dt>
                    <dd>{context.render_props.brand_props.display_name}</dd>
                  </div>
                </dl>
              </div>
            )}
          </div>
        </aside>
      </div>

      {/* Floating Glass Toast */}
      {toast && (
        <div
          className={`editor-toast ${
            toast.kind === "success" ? "is-success" : "is-error"
          }`}
          role="status"
          aria-live="polite"
        >
          {toast.kind === "success" ? (
            <svg
              width="16"
              height="16"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.5"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <polyline points="20 6 9 17 4 12" />
            </svg>
          ) : (
            <svg
              width="16"
              height="16"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.5"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <circle cx="12" cy="12" r="10" />
              <line x1="12" y1="8" x2="12" y2="12" />
              <line x1="12" y1="16" x2="12.01" y2="16" />
            </svg>
          )}
          <span>{toast.message}</span>
        </div>
      )}
    </div>
  );
};
