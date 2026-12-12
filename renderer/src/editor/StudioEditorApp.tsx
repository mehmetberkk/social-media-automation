import React, {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { Player } from "@remotion/player";
import {
  BLOCK_DX_MAX,
  BLOCK_DX_MIN,
  BLOCK_DY_MAX,
  BLOCK_DY_MIN,
  BlockTransformOverride,
  EditableBlockId,
  FOCAL_DEFAULT,
  FOCAL_MAX,
  FOCAL_MIN,
  LayoutOverrides,
  PhotoCropOverride,
  SCALE_MAX,
  SCALE_MIN,
  ZOOM_MAX,
  ZOOM_MIN,
  clampNumber,
  parseBackgroundPreset,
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

export interface StudioEditorAppProps {
  jobId: number;
  compositions: Record<string, React.FC<ConceptRenderProps>>;
}

const REFERENCE_WIDTH = 1080;
const REFERENCE_HEIGHT = 1350;
const DEFAULT_SAFE_ZONE = { top: 60, bottom: 60, left: 60, right: 60 };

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
  const [actionNotice, setActionNotice] = useState<string | null>(null);
  const [overflowConfirm, setOverflowConfirm] = useState<EditableBlockId[] | null>(null);
  const [downloadFailure, setDownloadFailure] = useState<string | null>(null);

  const stageViewportRef = useRef<HTMLDivElement | null>(null);
  const canvasBoxRef = useRef<HTMLDivElement | null>(null);
  const dragStateRef = useRef<DragState | null>(null);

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
        setLayoutOverrides(sanitizeOverrides(data.job.layout_overrides));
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

  const runSearch = useCallback(
    async (opts: {
      conceptCode: string;
      query: string;
      provider: "all" | "unsplash" | "pixabay" | "local_pool";
      forceRefresh?: boolean;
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
        setActiveCandidateIdx(0);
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
          (context.concept.composition_id === "BrandOverlayPost" ||
            context.concept.composition_id === "ExamSchedulePost" ||
            context.concept.composition_id === "ScholarshipExamPost");

        const outOfSafeZone =
          !isFullCanvasMediaBlock &&
          (left < safeZone.left - 0.5 ||
            top < safeZone.top - 0.5 ||
            right > REFERENCE_WIDTH - safeZone.right + 0.5 ||
            bottom > REFERENCE_HEIGHT - safeZone.bottom + 0.5);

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

  const activeBackgroundUrl = useMemo(() => {
    if (selectedCandidate) {
      return selectedCandidate.preview_url;
    }
    return context?.render_props.background_image ?? null;
  }, [context?.render_props.background_image, selectedCandidate]);

  const activeCompositionId = context?.concept.composition_id ?? "";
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
    setActionNotice(null);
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
        setActionNotice(
          (typeof payload?.saved_notice === "string" && payload.saved_notice) ||
            (kind === "draft" ? "Taslak kaydedildi ✓" : "Onaylandı; render kuyruğuna alındı ✓")
        );
        return;
      }
      const msg = formatApiDetail(payload, `İşlem başarısız (HTTP ${res.status}).`);
      if (res.status === 409 && Array.isArray(payload?.out_of_safe_zone_blocks)) {
        setOverflowConfirm(payload!.out_of_safe_zone_blocks as EditableBlockId[]);
      } else if (res.status === 502) {
        setDownloadFailure(msg);
      } else {
        setActionError(
          res.status === 409
            ? `Benzersizlik/durum çakışması: ${msg}`
            : res.status === 422
              ? `Doğrulama hatası: ${msg}`
              : msg
        );
      }
    } catch {
      setActionError("Ağ veya sunucu hatası oluştu.");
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
    }));
    setLayoutErrorNotice(null);
    setSelectedBlock(null);
    setIsDirty(true);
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
        <a href="/" className="editor-btn editor-btn-outline">
          Panoya Dön
        </a>
      </div>
    );
  }

  return (
    <div className="editor-shell">
      {/* Top Toolbar */}
      <header className="editor-topbar">
        <div className="editor-topbar-left">
          <a href={`/batches/${context.job.batch_id}`} className="editor-btn editor-btn-outline">
            ← Partiye Dön
          </a>
          <div>
            <div className="editor-title">
              {context.render_props.brand_props.display_name} — {context.concept.name}
            </div>
            <div className="editor-subtitle">
              İş #{context.job.id} &middot; Durum: <strong>{context.job.status}</strong> &middot;
              Revizyon: {context.job.revision}
              {isDirty ? " • Kaydedilmemiş önizleme değişikliği var" : ""}
            </div>
          </div>
        </div>
        <div className="editor-topbar-right">
          <label className="editor-toggle">
            <input
              type="checkbox"
              checked={showSafeZone}
              onChange={(e) => setShowSafeZone(e.target.checked)}
            />
            <span>60 px Güvenli Alan Kılavuzu</span>
          </label>
          <button
            type="button"
            className={`editor-btn ${photoPanMode ? "editor-btn-primary" : "editor-btn-outline"}`}
            disabled={readOnly}
            onClick={() => {
              setPhotoPanMode((v) => !v);
              setSelectedBlock(null);
            }}
          >
            {photoPanMode ? "Kadraj Sürükleme: Açık" : "Kadraj Sürükle"}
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
                className="editor-btn editor-btn-outline"
                onClick={handleLocalResetOverrides}
              >
                Düzen Ayarlarını Sıfırla
              </button>
            )}
          </div>
        )}
        {actionNotice && <div className="alert alert-success">{actionNotice}</div>}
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
              className="editor-btn editor-btn-outline"
              disabled={Boolean(actionBusy)}
              onClick={() => void submitAction("approve", false)}
            >
              Tekrar Dene
            </button>
            <button
              type="button"
              className="editor-btn editor-btn-outline"
              onClick={() => {
                setDownloadFailure(null);
                setSelectedCandidate(null);
                setSearchQuery("");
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
            <button
              type="button"
              className="editor-btn editor-btn-primary"
              disabled={Boolean(actionBusy)}
              onClick={() => void submitAction("approve", true)}
            >
              Yine de Onayla
            </button>
            <button
              type="button"
              className="editor-btn editor-btn-outline"
              onClick={() => setOverflowConfirm(null)}
            >
              Vazgeç
            </button>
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
        {/* Left: Single Source of Truth Remotion Player Stage */}
        <section className="editor-stage-pane" ref={stageViewportRef}>
          <div className="editor-stage-meta">
            <span>
              Tuval: 1080×1350 referans piksel &middot; Ölçek:{" "}
              {Math.round(canvasScale * 100)}%
            </span>
            <span>
              {selectedBlock
                ? `Seçili Blok: ${BLOCK_LABELS[selectedBlock] || selectedBlock} (Ok tuşları: 1 px, Shift+Ok: 10 px, Esc: Bırak)`
                : photoPanMode
                  ? "Fotoğraf kadrajını tuval üzerinde sürükleyerek ayarlayın"
                  : "Blok seçmek için üzerine tıklayın; blok seçili değilken ←/→ karuselde gezer"}
            </span>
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

        {/* Right: Controls Sidebar */}
        <aside className="editor-sidebar">
          {/* 1. Stock Search & Carousel */}
          <div className="editor-panel">
            <h2 className="editor-panel-title">Stok Fotoğraf ve Havuz Seçici</h2>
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
              <select
                value={providerFilter}
                onChange={(e) => {
                  const next = e.target.value as "all" | "unsplash" | "pixabay" | "local_pool";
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
              <button type="submit" className="editor-btn editor-btn-primary" disabled={searchLoading}>
                {searchLoading ? "Aranıyor…" : "Ara"}
              </button>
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
                  className="editor-btn editor-btn-outline"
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
                    className="editor-btn editor-btn-outline"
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

            {/* Zero Results */}
            {!searchLoading && searchResponse && candidates.length === 0 && (
              <div className="editor-empty-state">
                <p>Aramanız için sonuç bulunamadı.</p>
                <div className="editor-empty-actions">
                  <button
                    type="button"
                    className="editor-btn editor-btn-outline"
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
                    className="editor-btn editor-btn-outline"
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

            {/* Carousel Controls + Active Candidate */}
            {candidates.length > 0 && activeCandidate && (
              <div className="editor-carousel">
                <div className="editor-carousel-bar">
                  <button
                    type="button"
                    className="editor-btn editor-btn-outline"
                    onClick={() =>
                      selectCandidate(
                        (activeCandidateIdx - 1 + candidates.length) % candidates.length
                      )
                    }
                  >
                    ← Önceki
                  </button>
                  <span className="editor-carousel-counter">
                    {activeCandidateIdx + 1} / {candidates.length}
                  </span>
                  <button
                    type="button"
                    className="editor-btn editor-btn-outline"
                    onClick={() =>
                      selectCandidate((activeCandidateIdx + 1) % candidates.length)
                    }
                  >
                    Sonraki →
                  </button>
                </div>

                <div className="editor-thumb-grid">
                  {candidates.map((cand, idx) => {
                    const key = candidateKey(cand);
                    const isBroken = Boolean(brokenImageKeys[key]);
                    const isActive = idx === activeCandidateIdx;
                    return (
                      <button
                        key={key}
                        type="button"
                        className={`editor-thumb-card ${isActive ? "is-active" : ""}`}
                        onClick={() => selectCandidate(idx)}
                        title={cand.photographer_name || cand.local_filename || cand.photo_id}
                      >
                        {isBroken ? (
                          <div className="editor-thumb-broken">Yüklenemedi</div>
                        ) : (
                          <img
                            src={cand.preview_url}
                            alt={cand.photographer_name || cand.photo_id}
                            loading="lazy"
                            onError={() =>
                              setBrokenImageKeys((prev) => ({ ...prev, [key]: true }))
                            }
                          />
                        )}
                        <span className="editor-thumb-badge">
                          {PROVIDER_LABELS[cand.provider] || cand.provider}
                        </span>
                      </button>
                    );
                  })}
                </div>

                <div className="editor-attribution">
                  <div>
                    <strong>Sağlayıcı:</strong>{" "}
                    {PROVIDER_LABELS[activeCandidate.provider] || activeCandidate.provider}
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

          {/* 2. Photo Crop Controls */}
          {context.concept.composition_id === "ScholarshipExamPost" ? (
            <div className="editor-panel">
              <div className="editor-panel-header">
                <h2 className="editor-panel-title">Tasarım İskeleti</h2>
              </div>
              <div className="editor-theme-selector" role="group" aria-label="Tasarım İskeleti">
                {DESIGN_VARIANT_OPTIONS.map((option) => {
                  const active = (layoutOverrides.designVariant ?? "top_hero") === option.value;
                  return (
                    <button
                      key={option.value}
                      type="button"
                      className={`editor-btn ${active ? "editor-btn-primary" : "editor-btn-outline"}`}
                      disabled={readOnly}
                      aria-pressed={active}
                      onClick={() => {
                        setLayoutOverrides((prev) => ({
                          ...prev,
                          designVariant: option.value,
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

          <div className="editor-panel">
            <div className="editor-panel-header">
              <h2 className="editor-panel-title">Tema Seçimi</h2>
            </div>
            <div className="editor-theme-selector" role="group" aria-label="Tema Seçimi">
              {(
                [
                  { value: "navy", label: "Lacivert" },
                  { value: "yellow", label: "Sarı" },
                  { value: "light", label: "Açık" },
                ] as const
              ).map((option) => {
                const active = (layoutOverrides.themeVariant ?? "navy") === option.value;
                return (
                  <button
                    key={option.value}
                    type="button"
                    className={`editor-btn ${active ? "editor-btn-primary" : "editor-btn-outline"}`}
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
              <div className="editor-theme-selector" role="group" aria-label="Font Stili">
                {FONT_PRESET_OPTIONS.map((option) => {
                  const active = (layoutOverrides.fontPreset ?? "modern") === option.value;
                  return (
                    <button
                      key={option.value}
                      type="button"
                      className={`editor-btn ${active ? "editor-btn-primary" : "editor-btn-outline"}`}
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

          {context.concept.composition_id === "BrandOverlayPost" ||
          context.concept.composition_id === "ScholarshipExamPost" ? (
            <div className="editor-panel">
              <div className="editor-panel-header">
                <h2 className="editor-panel-title">Giydirme Ayarları</h2>
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                <div className="editor-theme-selector" role="group" aria-label="Giydirme Modu">
                  {(
                    [
                      { value: "themed", label: "Temalı" },
                      { value: "clean", label: "Saf Giydirme (Perdesiz)" },
                    ] as const
                  ).map((option) => {
                    const defaultOverlayMode =
                      context.concept.composition_id === "ScholarshipExamPost"
                        ? "clean"
                        : "themed";
                    const active =
                      (layoutOverrides.overlayMode ?? defaultOverlayMode) === option.value;
                    return (
                      <button
                        key={option.value}
                        type="button"
                        className={`editor-btn ${active ? "editor-btn-primary" : "editor-btn-outline"}`}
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

                <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13 }}>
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
                  Başlık Katmanını Göster
                </label>

                <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13 }}>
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
                  İletişim Şeridini Göster
                </label>

                <div className="editor-theme-selector" role="group" aria-label="Logo Metin Rengi">
                  {(
                    [
                      { value: "auto", label: "Otomatik" },
                      { value: "light", label: "Beyaz" },
                      { value: "dark", label: "Koyu" },
                    ] as const
                  ).map((option) => {
                    const active = (layoutOverrides.logoTone ?? "auto") === option.value;
                    return (
                      <button
                        key={option.value}
                        type="button"
                        className={`editor-btn ${active ? "editor-btn-primary" : "editor-btn-outline"}`}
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

                <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                  <span style={{ fontSize: 12, fontWeight: 600, color: "#475569" }}>
                    Font Stili
                  </span>
                  <div className="editor-theme-selector" role="group" aria-label="Font Stili">
                    {FONT_PRESET_OPTIONS.map((option) => {
                      const active = (layoutOverrides.fontPreset ?? "modern") === option.value;
                      return (
                        <button
                          key={option.value}
                          type="button"
                          className={`editor-btn ${active ? "editor-btn-primary" : "editor-btn-outline"}`}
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
            </div>
          ) : null}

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
              <span>Yatay Odak (focalX): %{currentCrop.focalX.toFixed(0)}</span>
              <input
                type="range"
                min={FOCAL_MIN}
                max={FOCAL_MAX}
                step={1}
                disabled={readOnly}
                value={currentCrop.focalX}
                onChange={(e) => updatePhotoCrop({ focalX: Number(e.target.value) })}
              />
            </label>

            <label className="editor-range-field">
              <span>Dikey Odak (focalY): %{currentCrop.focalY.toFixed(0)}</span>
              <input
                type="range"
                min={FOCAL_MIN}
                max={FOCAL_MAX}
                step={1}
                disabled={readOnly}
                value={currentCrop.focalY}
                onChange={(e) => updatePhotoCrop({ focalY: Number(e.target.value) })}
              />
            </label>

            <label className="editor-range-field">
              <span>Yakınlaştırma (zoom): {currentCrop.zoom.toFixed(2)}×</span>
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

          {/* 3. Editable Blocks Positioning & Scale */}
          <div className="editor-panel">
            <div className="editor-panel-header">
              <h2 className="editor-panel-title">Blok Konumu ve Ölçeği</h2>
              {selectedBlock && (
                <button
                  type="button"
                  className="editor-btn editor-btn-outline editor-btn-sm"
                  disabled={readOnly}
                  onClick={() => updateSelectedBlock({ dx: 0, dy: 0, scale: 1 })}
                >
                  Bloğu Sıfırla
                </button>
              )}
            </div>

            <div className="editor-block-pills">
              {editableBlocks.map((blockId) => (
                <button
                  key={blockId}
                  type="button"
                  className={`editor-btn editor-btn-sm ${
                    selectedBlock === blockId ? "editor-btn-primary" : "editor-btn-outline"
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
                  <span>
                    Blok Ölçeği: %{Math.round(selectedBlockTransform.scale * 100)} (80%–120%)
                  </span>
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
              </div>
            ) : (
              <p className="editor-muted-hint">
                Tuvalde veya yukarıdaki listede bir blok seçerek sürükleyin ya da ok tuşlarıyla
                taşıyın.
              </p>
            )}
          </div>

          {/* 4. Text editing + actions */}
          <div className="editor-panel">
            <h2 className="editor-panel-title">Metin Alanları</h2>
            {context.concept.text_field_specs.map((spec) => {
              const value = textValues[spec.name] ?? "";
              const over = value.length > spec.max_chars;
              const common = {
                value,
                disabled: readOnly,
                placeholder: spec.placeholder,
                "aria-invalid": Boolean(textErrors[spec.name]),
                onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => {
                  const next = e.target.value;
                  setTextValues((prev) => ({ ...prev, [spec.name]: next }));
                  setIsDirty(true);
                },
              };
              return (
                <label key={spec.name} className="editor-range-field">
                  <span>
                    {spec.label}
                    {spec.required ? " *" : ""}{" "}
                    <span style={{ color: over ? "#c0392b" : undefined }}>
                      ({value.length}/{spec.max_chars})
                    </span>
                  </span>
                  {spec.type === "textarea" ? (
                    <textarea rows={spec.max_lines ?? 3} {...common} />
                  ) : (
                    <input type="text" {...common} />
                  )}
                  {textErrors[spec.name] && (
                    <small style={{ color: "#c0392b" }}>{textErrors[spec.name]}</small>
                  )}
                </label>
              );
            })}
            <label className="editor-range-field">
              <span>Açıklama (caption) ({captionValue.length})</span>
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
            <div className="editor-banner-row">
              <button
                type="button"
                className="editor-btn editor-btn-outline"
                disabled={readOnly}
                onClick={handleResetDefaults}
              >
                Varsayılana Sıfırla
              </button>
              <button
                type="button"
                className="editor-btn editor-btn-outline"
                disabled={readOnly || hasTextErrors || Boolean(actionBusy)}
                onClick={() => void submitAction("draft")}
              >
                {actionBusy === "draft" ? "Kaydediliyor…" : "Taslağı Kaydet"}
              </button>
              <button
                type="button"
                className="editor-btn editor-btn-primary"
                disabled={readOnly || hasTextErrors || Boolean(actionBusy)}
                onClick={() => void submitAction("approve")}
              >
                {actionBusy === "approve" ? "Onaylanıyor…" : "Onayla ve Render Al"}
              </button>
            </div>
          </div>
        </aside>
      </div>
    </div>
  );
};
