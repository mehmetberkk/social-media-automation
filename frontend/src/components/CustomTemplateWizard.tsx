import { useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import {
  ArrowLeft,
  ArrowRight,
  Check,
  ChevronDown,
  Crosshair,
  Eraser,
  Image as ImageIcon,
  Loader2,
  Lock,
  Maximize2,
  Minimize2,
  Move,
  Plus,
  RefreshCw,
  RotateCcw,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  Undo2,
  Wand2,
  X,
  ZoomIn,
} from 'lucide-react'
import {
  api,
  ApiError,
  type ArtDirectionPreset,
  type CustomEngineMode,
  type CustomEnginePreference,
  type CustomFieldType,
  type CustomFormat,
  type CustomTemplateFieldSpec,
  type CustomTemplateRecipe,
  type FooterStyle,
  type HeadlineHighlight,
  type PreviewRegionBox,
  type StudioTemplate,
  type StyleReferenceItem,
} from '@/lib/api'
import { cn, humanizeWarning } from '@/lib/utils'
import { useStudioDialog } from '@/components/StudioDialogProvider'
import { StyleReferencePicker } from '@/components/StyleReferencePicker'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { Sheet } from '@/components/ui/sheet'
import { Textarea } from '@/components/ui/textarea'
import { Tooltip } from '@/components/ui/tooltip'

export interface CustomTemplateWizardProps {
  open: boolean
  mode: 'create' | 'edit'
  initialTemplate?: StudioTemplate | null
  onClose: () => void
  onSaved: (template: StudioTemplate, mode: 'create' | 'edit') => void
}

type WizardStep = 1 | 2 | 3

const FORBIDDEN_FIELD_NAMES = new Set([
  'slug',
  'handle',
  'ig_handle',
  'display_name',
  'city',
  'district',
  'phone',
  'phone_primary',
  'phone_secondary',
  'logo_path',
  'logo_dark_path',
  'primary_color',
  'secondary_color',
  'font_family',
  'address',
  'application_url',
  'brand_tagline',
])

const POST_ENGINE_OPTIONS: Array<{
  value: CustomEngineMode
  label: string
  desc: string
}> = [
  {
    value: 'ai_full_art',
    label: 'Hazır Afiş (AI Tasarımı)',
    desc: 'Bilet, rozet, duyuru ve bol yazılı tüm afişler için önerilen',
  },
  {
    value: 'vision_layout',
    label: 'Fotoğraf Üstü Net Yazı',
    desc: 'Temiz fotoğraf üstüne yalnızca net başlık ve alt bilgi',
  },
  {
    value: 'structured_card',
    label: 'Liste / Program Kartı',
    desc: 'Ders programı, takvim veya madde madde kartlar',
  },
]

const LEGACY_PRESET_ALIASES: Record<string, string> = {
  paper_collage: 'white_notebook_collage',
  editorial_magazine: 'royal_blue_doodle',
  minimal_3d: 'conceptual_flatlay',
  cinematic_photo: 'conceptual_flatlay',
}

const PRESET_VISUAL_META: Record<string, { shortDesc: string; colors: string[] }> = {
  royal_blue_doodle: {
    shortDesc: 'Elektrik mavi zemin, sarı-kırmızı şeritler ve enerjik çizimler.',
    colors: ['#001CA8', '#FFDE00', '#E30613', '#FFFFFF'],
  },
  white_notebook_collage: {
    shortDesc: 'Beyaz defter zemini, kesik fotoğraf ve canlı renk blokları.',
    colors: ['#FFFFFF', '#001CA8', '#FFDE00', '#E30613'],
  },
  red_yellow_campaign: {
    shortDesc: 'Bursluluk, bilet ve kampanya duyuruları için güçlü kontrast.',
    colors: ['#E30613', '#FFDE00', '#001CA8', '#FFFFFF'],
  },
  conceptual_flatlay: {
    shortDesc: 'Masaüstü/obje odaklı sade stüdyo kompozisyonu ve şerit başlık.',
    colors: ['#0022B8', '#FFFFFF', '#FFDE00', '#E30613'],
  },
  special_day: {
    shortDesc: 'Anma ve bayram günleri için beyaz-kırmızı ağırlıklı sade afiş.',
    colors: ['#FFFFFF', '#E30613', '#001CA8', '#FFDE00'],
  },
  custom_free: {
    shortDesc: 'Hazır kalıp olmadan yalnızca yazdığınız tarife göre özgün stil.',
    colors: ['#001CA8', '#FFFFFF', '#E30613', '#FFDE00'],
  },
}

const FALLBACK_PRIMARY_PRESETS: Array<{ id: string; label_tr: string; description_tr: string }> = [
  {
    id: 'royal_blue_doodle',
    label_tr: 'Elektrik Mavi & Doodle',
    description_tr: PRESET_VISUAL_META.royal_blue_doodle.shortDesc,
  },
  {
    id: 'white_notebook_collage',
    label_tr: 'Beyaz Defter & Dekupe Kolaj',
    description_tr: PRESET_VISUAL_META.white_notebook_collage.shortDesc,
  },
  {
    id: 'red_yellow_campaign',
    label_tr: 'Kırmızı–Sarı Duyuru & Kampanya',
    description_tr: PRESET_VISUAL_META.red_yellow_campaign.shortDesc,
  },
  {
    id: 'conceptual_flatlay',
    label_tr: 'Konsept Masa & Flatlay',
    description_tr: PRESET_VISUAL_META.conceptual_flatlay.shortDesc,
  },
  {
    id: 'special_day',
    label_tr: 'Özel Gün & Anma',
    description_tr: PRESET_VISUAL_META.special_day.shortDesc,
  },
  {
    id: 'custom_free',
    label_tr: 'Tam Serbest Prompt',
    description_tr: PRESET_VISUAL_META.custom_free.shortDesc,
  },
]

function normalizeClientArtPreset(
  rawPreset: string | null | undefined,
  validIds: Set<string>,
  hintText = '',
): string {
  const pool = validIds.size > 0 ? validIds : new Set(FALLBACK_PRIMARY_PRESETS.map((p) => p.id))
  const cleaned = String(rawPreset ?? '').trim().toLowerCase()
  if (cleaned && pool.has(cleaned)) return cleaned
  const alias = LEGACY_PRESET_ALIASES[cleaned]
  if (alias && pool.has(alias)) return alias

  const combined = `${cleaned} ${hintText}`.toLowerCase()
  if (/(special|ozel|özel|anma|bayram|kasim|kasım|nisan|agustos|ağustos|mayis|mayıs)/.test(combined)) {
    if (pool.has('special_day')) return 'special_day'
  }
  if (/(notebook|collage|paper|defter|kolaj|kagit|kağıt)/.test(combined)) {
    if (pool.has('white_notebook_collage')) return 'white_notebook_collage'
  }
  if (/(scholarship|coupon|ticket|banner|promo|campaign|announcement|award|burs|kupon|bilet|kampanya|duyuru|odul|ödül|rozet)/.test(combined)) {
    if (pool.has('red_yellow_campaign')) return 'red_yellow_campaign'
  }
  if (/(flatlay|desk|minimal|3d|masa|pusula|obje)/.test(combined)) {
    if (pool.has('conceptual_flatlay')) return 'conceptual_flatlay'
  }
  if (/(royal_blue|doodle|mavi|blue|kraliyet)/.test(combined)) {
    if (pool.has('royal_blue_doodle')) return 'royal_blue_doodle'
  }
  if (pool.has('custom_free')) return 'custom_free'
  return Array.from(pool)[0] ?? 'royal_blue_doodle'
}

const FOOTER_STYLE_OPTIONS: Array<{ value: FooterStyle; label: string }> = [
  { value: 'centered_emblem', label: 'Ortalı Amblem (Varsayılan)' },
  { value: 'minimal_transparent', label: 'Şeffaf Perde' },
  { value: 'floating_pill', label: 'Cam Şerit' },
  { value: 'solid_bar', label: 'Düz Kurumsal Bant' },
]

const HEADLINE_HIGHLIGHT_OPTIONS: Array<{
  value: HeadlineHighlight
  label: string
  swatchClass: string
}> = [
  { value: 'none', label: 'Vurgusuz', swatchClass: 'bg-zinc-600' },
  { value: 'red_strip', label: 'Kırmızı Şerit', swatchClass: 'bg-[#E30613]' },
  { value: 'yellow_strip', label: 'Sarı Şerit', swatchClass: 'bg-[#FFDE00]' },
]

const FIELD_TYPE_OPTIONS: Array<{ value: CustomFieldType; label: string; defaultMax: number }> = [
  { value: 'text', label: 'Kısa Metin', defaultMax: 80 },
  { value: 'textarea', label: 'Çok Satırlı Metin', defaultMax: 240 },
  { value: 'list', label: 'Madde Listesi', defaultMax: 400 },
  { value: 'number', label: 'Sayı', defaultMax: 20 },
  { value: 'date', label: 'Tarih', defaultMax: 32 },
]

const ENGINE_LABELS: Record<string, string> = {
  auto: 'Otomatik Seç (Önerilen)',
  ai_full_art: 'Hazır Afiş (AI Tasarımı)',
  vision_layout: 'Fotoğraf Üstü Net Yazı',
  structured_card: 'Liste / Program Kartı',
  video_overlay: 'Reels Video Giydirme',
}

const PROOF_SOURCE_LABELS: Record<string, string> = {
  live_gemini: 'Canlı Önizleme',
  local_mock: 'Hızlı Önizleme',
  local_deterministic: 'Hızlı Önizleme',
  local_fallback: 'Hızlı Yedek',
  ai_edit: 'Bölgesel Düzenleme',
  mock_edit: 'Hızlı Düzenleme',
  local_reframe: 'Anlık Kadraj',
}

interface ProofHistoryEntry {
  previewFilename: string | null
  previewImagePath: string | null
  previewUrl: string
  rawPreviewUrl: string | null
  proofSource: string | null
  previewRenderer: 'remotion' | 'pillow_fallback' | null
  previewToken: number
}

const AI_EDIT_QUICK_CHIPS: Array<{ label: string; instruction: string }> = [
  {
    label: 'Alt logo alanını boşalt',
    instruction:
      'Alt %16 logo güvenli alanındaki nesne ve yazıları temizleyip zemini sadeleştir',
  },
  {
    label: 'Konuyu yukarı taşı',
    instruction:
      'Ana konuyu ve kişileri yukarı taşıyarak alt %16 logo alanını tamamen boş bırak',
  },
  {
    label: 'Başlığı belirginleştir',
    instruction:
      'Başlık tipografisini daha okunaklı, keskin ve yüksek kontrastlı hale getir',
  },
]

function clampNumber(value: number, min: number, max: number): number {
  if (!Number.isFinite(value)) return min
  return Math.max(min, Math.min(max, value))
}

function slugifyFieldKey(raw: string, existingKeys: Set<string>): string {
  const trMap: Record<string, string> = {
    ç: 'c',
    Ç: 'c',
    ğ: 'g',
    Ğ: 'g',
    ı: 'i',
    İ: 'i',
    I: 'i',
    ö: 'o',
    Ö: 'o',
    ş: 's',
    Ş: 's',
    ü: 'u',
    Ü: 'u',
  }
  const normalized = raw
    .split('')
    .map((ch) => trMap[ch] ?? ch)
    .join('')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '')
    .slice(0, 36)

  let base = normalized && /^[a-z]/.test(normalized) ? normalized : `alan_${normalized || '1'}`
  if (FORBIDDEN_FIELD_NAMES.has(base)) {
    base = `ozel_${base}`
  }
  let candidate = base
  let idx = 2
  while (existingKeys.has(candidate) || FORBIDDEN_FIELD_NAMES.has(candidate)) {
    candidate = `${base.slice(0, 40)}_${idx}`
    idx += 1
  }
  return candidate
}

function cloneRecipe(recipe: CustomTemplateRecipe): CustomTemplateRecipe {
  return {
    ...recipe,
    style_reference_ids: [...(recipe.style_reference_ids ?? [])],
    fields: (recipe.fields ?? []).map((f) => ({
      ...f,
      default: Array.isArray(f.default) ? [...f.default] : f.default ?? null,
    })),
    sample_values: { ...(recipe.sample_values ?? {}) },
    overlay_defaults: {
      overlay_style: recipe.overlay_defaults?.overlay_style ?? 'top_title_and_bottom',
      include_outro: recipe.overlay_defaults?.include_outro ?? true,
      keep_original_audio: recipe.overlay_defaults?.keep_original_audio ?? true,
      auto_hide_top_title: recipe.overlay_defaults?.auto_hide_top_title ?? true,
      theme_variant: recipe.overlay_defaults?.theme_variant ?? 'navy',
    },
  }
}

function withCacheToken(url: string | null, token: number): string | null {
  if (!url) return null
  if (!token) return url
  return `${url}${url.includes('?') ? '&' : '?'}v=${token}`
}

export function CustomTemplateWizard({
  open,
  mode,
  initialTemplate,
  onClose,
  onSaved,
}: CustomTemplateWizardProps) {
  const { confirm, notify } = useStudioDialog()

  const [step, setStep] = useState<WizardStep>(1)
  const [name, setName] = useState('')
  const [format, setFormat] = useState<CustomFormat>('POST')
  const [enginePreference, setEnginePreference] = useState<CustomEnginePreference>('auto')
  const [briefTr, setBriefTr] = useState('')
  const [lockBrandPalette, setLockBrandPalette] = useState(true)
  const [footerStyle, setFooterStyle] = useState<FooterStyle>('centered_emblem')
  const [selectedStyleRefIds, setSelectedStyleRefIds] = useState<string[]>([])

  const [styleRefs, setStyleRefs] = useState<StyleReferenceItem[]>([])
  const [styleRefCategory, setStyleRefCategory] = useState<string>('all')
  const [agencyPresets, setAgencyPresets] = useState<ArtDirectionPreset[]>([])

  const [recipe, setRecipe] = useState<CustomTemplateRecipe | null>(null)
  const [designProvider, setDesignProvider] = useState<string>('mock')
  const [fallbackUsed, setFallbackUsed] = useState(false)
  const [fallbackReason, setFallbackReason] = useState<string | null>(null)

  const [previewFilename, setPreviewFilename] = useState<string | null>(null)
  const [previewImagePath, setPreviewImagePath] = useState<string | null>(null)
  const [previewUrl, setPreviewUrl] = useState<string | null>(null)
  const [rawPreviewUrl, setRawPreviewUrl] = useState<string | null>(null)
  const [proofSource, setProofSource] = useState<string | null>(null)
  const [previewRenderer, setPreviewRenderer] = useState<'remotion' | 'pillow_fallback' | null>(null)
  const [previewToken, setPreviewToken] = useState<number>(0)
  const [proofHistory, setProofHistory] = useState<ProofHistoryEntry[]>([])
  const [revisionNote, setRevisionNote] = useState('')
  const [advancedOpen, setAdvancedOpen] = useState(false)

  const [lightboxOpen, setLightboxOpen] = useState(false)
  const [stylePickerOverlayOpen, setStylePickerOverlayOpen] = useState(false)
  const [lightboxTab, setLightboxTab] = useState<'edit' | 'reframe'>('edit')
  const [lightboxZoomMode, setLightboxZoomMode] = useState<'fit' | 'actual'>('fit')
  const [showSafeZoneGuide, setShowSafeZoneGuide] = useState(true)
  const [drawRegionMode, setDrawRegionMode] = useState(true)
  const [regionBox, setRegionBox] = useState<PreviewRegionBox | null>(null)
  const [draftRegionBox, setDraftRegionBox] = useState<PreviewRegionBox | null>(null)
  const [editInstruction, setEditInstruction] = useState('')
  const [editingPreview, setEditingPreview] = useState(false)
  const [reframingPreview, setReframingPreview] = useState(false)
  const [reframeScale, setReframeScale] = useState(1.0)
  const [reframeOffsetX, setReframeOffsetX] = useState(0)
  const [reframeOffsetY, setReframeOffsetY] = useState(0)
  const [isPanning, setIsPanning] = useState(false)

  const canvasRef = useRef<HTMLDivElement | null>(null)
  const pointerInteractionRef = useRef<{
    mode: 'draw' | 'pan'
    startX: number
    startY: number
    startPctX: number
    startPctY: number
    initOffsetX: number
    initOffsetY: number
    rect: DOMRect
  } | null>(null)

  const [activateImmediately, setActivateImmediately] = useState(true)

  const [drafting, setDrafting] = useState(false)
  const [previewing, setPreviewing] = useState(false)
  const [saving, setSaving] = useState(false)

  const linkedBatchesCount = initialTemplate?.linked_batches_count ?? 0
  const linkedJobsCount = initialTemplate?.linked_jobs_count ?? 0
  const isFormatLocked =
    mode === 'edit' && (linkedBatchesCount > 0 || linkedJobsCount > 0)

  // Load style references and presets whenever wizard opens
  useEffect(() => {
    if (!open) return
    let active = true
    Promise.all([
      api.listStyleReferences().catch(() => ({ references: [] as StyleReferenceItem[], count: 0 })),
      api.listAgencyPresets().catch(() => ({ presets: [] as ArtDirectionPreset[] })),
    ]).then(([refRes, presetRes]) => {
      if (!active) return
      const loadedRefs = refRes.references ?? []
      const loadedPresets = presetRes.presets ?? []
      setStyleRefs(loadedRefs)
      setAgencyPresets(loadedPresets)

      const primaryPresetIds = new Set(
        (loadedPresets.length > 0
          ? loadedPresets.filter((p) => p.is_primary !== false).map((p) => p.id)
          : FALLBACK_PRIMARY_PRESETS.map((p) => p.id)),
      )

      // Filter out any deleted/missing style_reference_ids and normalize unknown art_preset
      const validIds = new Set(loadedRefs.map((r) => r.id))
      setSelectedStyleRefIds((prev) => prev.filter((id) => validIds.has(id)).slice(0, 3))
      setRecipe((prev) =>
        prev
          ? {
              ...prev,
              art_preset: normalizeClientArtPreset(
                prev.art_preset,
                primaryPresetIds,
                prev.art_direction_tr,
              ),
              style_reference_ids: prev.style_reference_ids
                .filter((id) => validIds.has(id))
                .slice(0, 3),
            }
          : prev,
      )
    })
    return () => {
      active = false
    }
  }, [open])

  // Initialize form state when opened
  useEffect(() => {
    if (!open) {
      setLightboxOpen(false)
      setStylePickerOverlayOpen(false)
      return
    }
    setStep(1)
    setRevisionNote('')
    setAdvancedOpen(false)
    setDesignProvider('mock')
    setFallbackUsed(false)
    setFallbackReason(null)
    setPreviewRenderer(null)
    setPreviewToken(Date.now())
    setStyleRefCategory('all')
    setProofHistory([])
    setLightboxOpen(false)
    setLightboxZoomMode('fit')
    setShowSafeZoneGuide(true)
    setDrawRegionMode(true)
    setRegionBox(null)
    setDraftRegionBox(null)
    setEditInstruction('')
    setReframeScale(1.0)
    setReframeOffsetX(0)
    setReframeOffsetY(0)

    if (mode === 'edit' && initialTemplate) {
      const initRecipe = initialTemplate.recipe ? cloneRecipe(initialTemplate.recipe) : null
      const initFormat: CustomFormat =
        initRecipe?.format ??
        (initialTemplate.media_type === 'REELS' ||
        initialTemplate.media_type === 'VIDEO_STORY'
          ? 'REELS'
          : 'POST')
      setName(initialTemplate.name)
      setFormat(initFormat)
      setEnginePreference(
        initRecipe?.engine_mode ?? (initFormat === 'REELS' ? 'video_overlay' : 'auto'),
      )
      setBriefTr(
        initialTemplate.brief_tr ??
          initRecipe?.art_direction_tr ??
          initialTemplate.description ??
          '',
      )
      setLockBrandPalette(initRecipe?.lock_brand_palette ?? true)
      setFooterStyle(initRecipe?.footer_style ?? 'centered_emblem')
      setSelectedStyleRefIds([...(initRecipe?.style_reference_ids ?? [])].slice(0, 3))
      setRecipe(initRecipe)
      setPreviewFilename(null)
      setPreviewImagePath(null)
      setPreviewUrl(initialTemplate.sample_preview_url ?? initialTemplate.preview_url ?? null)
      setRawPreviewUrl(null)
      setProofSource(null)
      setActivateImmediately(
        Boolean(initialTemplate.is_active && initialTemplate.visual_approved),
      )
    } else {
      setName('')
      setFormat('POST')
      setEnginePreference('auto')
      setBriefTr('')
      setLockBrandPalette(true)
      setFooterStyle('centered_emblem')
      setSelectedStyleRefIds([])
      setRecipe(null)
      setPreviewFilename(null)
      setPreviewImagePath(null)
      setPreviewUrl(null)
      setRawPreviewUrl(null)
      setProofSource(null)
      setActivateImmediately(true)
    }
  }, [open, mode, initialTemplate])

  const busy = drafting || previewing || saving || editingPreview || reframingPreview

  const isEditableVisualMode =
    recipe?.engine_mode === 'ai_full_art' || recipe?.engine_mode === 'vision_layout'

  // Esc closes ONLY the Lightbox, never the underlying wizard Sheet
  useEffect(() => {
    if (!lightboxOpen) return
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      event.preventDefault()
      event.stopPropagation()
      event.stopImmediatePropagation()
      if (!editingPreview && !reframingPreview && !previewing) {
        setLightboxOpen(false)
      }
    }
    window.addEventListener('keydown', handleKeyDown, true)
    return () => {
      window.removeEventListener('keydown', handleKeyDown, true)
    }
  }, [lightboxOpen, editingPreview, reframingPreview, previewing])

  const validStyleRefSet = useMemo(
    () => new Set(styleRefs.map((r) => r.id)),
    [styleRefs],
  )

  const handleFormatChange = (nextFormat: CustomFormat) => {
    if (isFormatLocked || busy) return
    setFormat(nextFormat)
    if (nextFormat === 'REELS') {
      if (enginePreference !== 'auto' && enginePreference !== 'video_overlay') {
        setEnginePreference('auto')
      }
      setRecipe((prev) =>
        prev
          ? {
              ...prev,
              format: 'REELS',
              engine_mode: 'video_overlay',
            }
          : prev,
      )
    } else {
      if (enginePreference === 'video_overlay') {
        setEnginePreference('auto')
      }
      setRecipe((prev) =>
        prev
          ? {
              ...prev,
              format: 'POST',
              engine_mode:
                prev.engine_mode === 'video_overlay' ? 'vision_layout' : prev.engine_mode,
            }
          : prev,
      )
    }
  }

  const toggleStyleRef = (refId: string) => {
    if (busy) return
    if (!selectedStyleRefIds.includes(refId) && selectedStyleRefIds.length >= 3) {
      void notify({
        title: 'Stil referansı sınırı',
        description: 'En fazla 3 stil referansı seçebilirsiniz.',
        rows: [
          { label: 'Seçili', value: `${selectedStyleRefIds.length} / 3` },
          { label: 'Sınır', value: 'Maksimum 3 görsel' },
        ],
        tone: 'warning',
      })
      return
    }
    const nextIds = selectedStyleRefIds.includes(refId)
      ? selectedStyleRefIds.filter((id) => id !== refId)
      : [...selectedStyleRefIds, refId]
    setSelectedStyleRefIds(nextIds)
    setRecipe((prev) => (prev ? { ...prev, style_reference_ids: nextIds } : prev))
  }

  const validateStep1 = async (): Promise<boolean> => {
    const cleanName = name.trim()
    const cleanBrief = briefTr.trim()
    if (!cleanName) {
      await notify({
        title: 'Şablon adı gerekli',
        description: 'Lütfen özel şablonunuz için anlaşılır bir ad girin.',
        rows: [{ label: 'Alan', value: 'Şablon Adı' }],
        tone: 'warning',
      })
      return false
    }
    if (cleanBrief.length < 5) {
      await notify({
        title: 'Türkçe tarif çok kısa',
        description: 'Tasarım tarifi (brief) en az 5 karakter olmalıdır.',
        rows: [
          { label: 'Girilen', value: `${cleanBrief.length} karakter` },
          { label: 'Minimum', value: '5 karakter' },
        ],
        tone: 'warning',
      })
      return false
    }
    return true
  }

  const primaryPresets = useMemo(() => {
    const fromApi = agencyPresets.filter((p) => p.is_primary !== false)
    if (fromApi.length > 0) return fromApi
    return FALLBACK_PRIMARY_PRESETS.map((p) => ({
      ...p,
      prompt_directive_en: '',
      default_footer_style: 'centered_emblem' as FooterStyle,
      recommended_modes: ['vision_layout', 'ai_full_art'] as Array<'vision_layout' | 'ai_full_art'>,
      is_primary: true,
    }))
  }, [agencyPresets])

  const primaryPresetIdSet = useMemo(
    () => new Set(primaryPresets.map((p) => p.id)),
    [primaryPresets],
  )

  const handleDesignFromBrief = async () => {
    if (busy) return
    if (!(await validateStep1())) return

    const safeRefs = selectedStyleRefIds
      .filter((id) => validStyleRefSet.size === 0 || validStyleRefSet.has(id))
      .slice(0, 3)

    setDrafting(true)
    try {
      const res = await api.designTemplateDraft({
        name: name.trim(),
        format,
        engine_preference: enginePreference,
        brief_tr: briefTr.trim(),
        lock_brand_palette: lockBrandPalette,
        footer_style: footerStyle,
        style_reference_ids: safeRefs,
      })
      const nextRecipe = cloneRecipe(res.recipe)
      nextRecipe.art_preset = normalizeClientArtPreset(
        nextRecipe.art_preset,
        primaryPresetIdSet,
        `${name} ${briefTr}`,
      )
      setRecipe(nextRecipe)
      setDesignProvider(res.provider)
      setFallbackUsed(Boolean(res.fallback_used))
      setFallbackReason(res.fallback_reason ?? null)
      setPreviewFilename(null)
      setPreviewImagePath(null)
      setPreviewUrl(mode === 'edit' ? previewUrl : null)
      setRawPreviewUrl(null)
      setProofSource(null)
      setPreviewRenderer(null)
      setProofHistory([])
      setStep(2)
    } catch (err) {
      await notify({
        title: 'Reçete önerisi üretilemedi',
        description:
          err instanceof ApiError
            ? humanizeWarning(err.message)
            : 'Şablon reçetesi oluşturulurken beklenmeyen bir hata oluştu.',
        tone: 'error',
      })
    } finally {
      setDrafting(false)
    }
  }

  const handleContinueExistingRecipe = async () => {
    if (busy || !recipe) return
    if (!(await validateStep1())) return

    const safeRefs = selectedStyleRefIds
      .filter((id) => validStyleRefSet.size === 0 || validStyleRefSet.has(id))
      .slice(0, 3)
    const nextEngine: CustomEngineMode =
      format === 'REELS'
        ? 'video_overlay'
        : enginePreference !== 'auto' && enginePreference !== 'video_overlay'
          ? enginePreference
          : recipe.engine_mode === 'video_overlay'
            ? 'vision_layout'
            : recipe.engine_mode

    setRecipe({
      ...recipe,
      format,
      engine_mode: nextEngine,
      lock_brand_palette: lockBrandPalette,
      footer_style: footerStyle,
      style_reference_ids: safeRefs,
    })
    setStep(2)
  }

  const pushCurrentProofToHistory = () => {
    if (!previewUrl) return
    const snapshot: ProofHistoryEntry = {
      previewFilename,
      previewImagePath,
      previewUrl,
      rawPreviewUrl,
      proofSource,
      previewRenderer,
      previewToken,
    }
    setProofHistory((prev) => [...prev, snapshot].slice(-5))
  }

  const handleUndoProof = () => {
    if (busy || proofHistory.length === 0) return
    const previous = proofHistory[proofHistory.length - 1]
    setProofHistory((prev) => prev.slice(0, -1))
    setPreviewFilename(previous.previewFilename)
    setPreviewImagePath(previous.previewImagePath)
    setPreviewUrl(previous.previewUrl)
    setRawPreviewUrl(previous.rawPreviewUrl)
    setProofSource(previous.proofSource)
    setPreviewRenderer(previous.previewRenderer)
    setPreviewToken(previous.previewToken || Date.now())
    setRegionBox(null)
    setDraftRegionBox(null)
    setReframeScale(1.0)
    setReframeOffsetX(0)
    setReframeOffsetY(0)
  }

  const handleGenerateProof = async (withRevision?: string) => {
    if (busy || !recipe) return
    const trimmedRev = withRevision?.trim() ?? ''
    if (withRevision !== undefined && !trimmedRev) {
      await notify({
        title: 'Revize notu gerekli',
        description: 'Lütfen reçeteyi güncellemek için tek cümlelik bir revize notu yazın.',
        tone: 'warning',
      })
      return
    }

    setPreviewing(true)
    try {
      const res = await api.previewTemplateDraft({
        name: name.trim() || 'Özel Şablon',
        brief_tr: briefTr.trim(),
        recipe,
        sample_values: recipe.sample_values,
        revision_note: trimmedRev || null,
      })
      if (previewUrl) {
        pushCurrentProofToHistory()
      }
      const nextRecipe = cloneRecipe(res.recipe)
      nextRecipe.art_preset = normalizeClientArtPreset(
        nextRecipe.art_preset,
        primaryPresetIdSet,
        `${name} ${briefTr}`,
      )
      setRecipe(nextRecipe)
      setPreviewFilename(res.preview_filename)
      setPreviewImagePath(res.preview_image_path ?? res.preview_filename)
      setPreviewUrl(res.preview_url)
      setRawPreviewUrl(res.raw_preview_url ?? null)
      setProofSource(res.proof_source)
      setPreviewRenderer(
        res.preview_renderer === 'remotion'
          ? 'remotion'
          : res.preview_renderer === 'pillow_fallback' || res.proof_renderer === 'pillow'
            ? 'pillow_fallback'
            : null,
      )
      setPreviewToken(Date.now())
      setFallbackUsed(Boolean(res.fallback_used))
      setFallbackReason(res.fallback_reason ?? null)
      setRegionBox(null)
      setDraftRegionBox(null)
      setReframeScale(1.0)
      setReframeOffsetX(0)
      setReframeOffsetY(0)
      if (trimmedRev) {
        setRevisionNote('')
      }
    } catch (err) {
      await notify({
        title: trimmedRev ? 'Revize uygulanamadı' : 'Örnek prova üretilemedi',
        description:
          err instanceof ApiError
            ? humanizeWarning(err.message)
            : 'Örnek prova görseli oluşturulurken hata oluştu.',
        tone: 'error',
      })
    } finally {
      setPreviewing(false)
    }
  }

  const openLightbox = () => {
    if (!previewUrl || previewing) return
    setLightboxTab(recipe?.engine_mode === 'vision_layout' ? 'reframe' : 'edit')
    setLightboxZoomMode('fit')
    setShowSafeZoneGuide(true)
    setDrawRegionMode(true)
    setDraftRegionBox(null)
    setLightboxOpen(true)
  }

  const handleApplyRegionalEdit = async () => {
    if (busy || !recipe) return
    if (!previewImagePath) {
      await notify({
        title: 'Çalışma provası gerekli',
        description:
          'Düzenleme yapabilmek için önce "Örnek Prova Üret" ile güncel bir çalışma provası oluşturun.',
        tone: 'warning',
      })
      return
    }
    const cleanInstruction = editInstruction.trim()
    if (cleanInstruction.length < 3) {
      await notify({
        title: 'Talimat çok kısa',
        description: 'Düzenleme talimatı en az 3 karakter olmalıdır.',
        rows: [
          { label: 'Girilen', value: `${cleanInstruction.length} karakter` },
          { label: 'Minimum', value: '3 karakter' },
        ],
        tone: 'warning',
      })
      return
    }

    setEditingPreview(true)
    try {
      const res = await api.editTemplatePreview({
        preview_image_path: previewImagePath,
        recipe,
        edit_instruction_tr: cleanInstruction,
        region_box: regionBox,
        name: name.trim() || 'Özel Şablon',
        sample_values: recipe.sample_values,
      })
      pushCurrentProofToHistory()
      const nextFilename =
        res.preview_filename ??
        res.preview_image_path.split(/[\\/]/).pop() ??
        null
      setPreviewFilename(nextFilename)
      setPreviewImagePath(res.preview_image_path)
      setPreviewUrl(res.preview_url)
      setRawPreviewUrl(res.raw_preview_url ?? null)
      setProofSource(res.preview_source)
      setPreviewRenderer(
        res.preview_renderer === 'remotion'
          ? 'remotion'
          : res.preview_renderer === 'pillow_fallback' || res.proof_renderer === 'pillow'
            ? 'pillow_fallback'
            : null,
      )
      setPreviewToken(Date.now())
      setRegionBox(null)
      setDraftRegionBox(null)
      setReframeScale(1.0)
      setReframeOffsetX(0)
      setReframeOffsetY(0)
    } catch (err) {
      await notify({
        title: 'Görsel düzenlenemedi',
        description:
          err instanceof ApiError
            ? humanizeWarning(err.message)
            : 'Bölgesel AI düzenleme sırasında beklenmeyen bir hata oluştu.',
        tone: 'error',
      })
    } finally {
      setEditingPreview(false)
    }
  }

  const handleApplyReframe = async () => {
    if (busy || !recipe) return
    if (!previewImagePath) {
      await notify({
        title: 'Çalışma provası gerekli',
        description:
          'Kadraj uygulayabilmek için önce "Örnek Prova Üret" ile güncel bir çalışma provası oluşturun.',
        tone: 'warning',
      })
      return
    }

    setReframingPreview(true)
    try {
      const res = await api.reframeTemplatePreview({
        preview_image_path: previewImagePath,
        recipe,
        scale: Number(reframeScale.toFixed(2)),
        offset_x: Number(reframeOffsetX.toFixed(1)),
        offset_y: Number(reframeOffsetY.toFixed(1)),
        name: name.trim() || 'Özel Şablon',
        sample_values: recipe.sample_values,
      })
      pushCurrentProofToHistory()
      const nextFilename =
        res.preview_filename ??
        res.preview_image_path.split(/[\\/]/).pop() ??
        null
      setPreviewFilename(nextFilename)
      setPreviewImagePath(res.preview_image_path)
      setPreviewUrl(res.preview_url)
      setRawPreviewUrl(res.raw_preview_url ?? null)
      setProofSource(res.preview_source)
      setPreviewRenderer(
        res.preview_renderer === 'remotion'
          ? 'remotion'
          : res.preview_renderer === 'pillow_fallback' || res.proof_renderer === 'pillow'
            ? 'pillow_fallback'
            : null,
      )
      setPreviewToken(Date.now())
      setReframeScale(1.0)
      setReframeOffsetX(0)
      setReframeOffsetY(0)
    } catch (err) {
      await notify({
        title: 'Kadraj uygulanamadı',
        description:
          err instanceof ApiError
            ? humanizeWarning(err.message)
            : 'Anlık kadraj uygulanırken hata oluştu.',
        tone: 'error',
      })
    } finally {
      setReframingPreview(false)
    }
  }

  const handleCanvasPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!isEditableVisualMode || busy || !previewUrl) return
    const rect = canvasRef.current?.getBoundingClientRect()
    if (!rect || rect.width <= 0 || rect.height <= 0) return

    if (lightboxTab === 'edit') {
      if (!drawRegionMode) return
      const pctX = clampNumber(((e.clientX - rect.left) / rect.width) * 100, 0, 100)
      const pctY = clampNumber(((e.clientY - rect.top) / rect.height) * 100, 0, 100)
      pointerInteractionRef.current = {
        mode: 'draw',
        startX: e.clientX,
        startY: e.clientY,
        startPctX: pctX,
        startPctY: pctY,
        initOffsetX: reframeOffsetX,
        initOffsetY: reframeOffsetY,
        rect,
      }
      setDraftRegionBox({ x: pctX, y: pctY, width: 0, height: 0 })
      e.currentTarget.setPointerCapture(e.pointerId)
    } else {
      pointerInteractionRef.current = {
        mode: 'pan',
        startX: e.clientX,
        startY: e.clientY,
        startPctX: 0,
        startPctY: 0,
        initOffsetX: reframeOffsetX,
        initOffsetY: reframeOffsetY,
        rect,
      }
      setIsPanning(true)
      e.currentTarget.setPointerCapture(e.pointerId)
    }
  }

  const handleCanvasPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const state = pointerInteractionRef.current
    if (!state) return
    const { mode: interMode, startX, startY, startPctX, startPctY, initOffsetX, initOffsetY, rect } =
      state

    if (interMode === 'draw') {
      const currX = clampNumber(((e.clientX - rect.left) / rect.width) * 100, 0, 100)
      const currY = clampNumber(((e.clientY - rect.top) / rect.height) * 100, 0, 100)
      const x = Math.min(startPctX, currX)
      const y = Math.min(startPctY, currY)
      const width = Math.abs(currX - startPctX)
      const height = Math.abs(currY - startPctY)
      setDraftRegionBox({ x, y, width, height })
    } else {
      const dxPct = ((e.clientX - startX) / Math.max(1, rect.width)) * 100
      const dyPct = ((e.clientY - startY) / Math.max(1, rect.height)) * 100
      setReframeOffsetX(
        clampNumber(Math.round((initOffsetX + dxPct) * 10) / 10, -40, 40),
      )
      setReframeOffsetY(
        clampNumber(Math.round((initOffsetY + dyPct) * 10) / 10, -40, 40),
      )
    }
  }

  const handleCanvasPointerUp = (e: React.PointerEvent<HTMLDivElement>) => {
    const state = pointerInteractionRef.current
    if (!state) return
    try {
      if (e.currentTarget.hasPointerCapture(e.pointerId)) {
        e.currentTarget.releasePointerCapture(e.pointerId)
      }
    } catch {
      // ignore release failure
    }

    if (state.mode === 'draw' && draftRegionBox) {
      if (draftRegionBox.width >= 2 && draftRegionBox.height >= 2) {
        setRegionBox({
          x: Math.round(draftRegionBox.x * 10) / 10,
          y: Math.round(draftRegionBox.y * 10) / 10,
          width: Math.round(Math.min(100 - draftRegionBox.x, draftRegionBox.width) * 10) / 10,
          height: Math.round(Math.min(100 - draftRegionBox.y, draftRegionBox.height) * 10) / 10,
        })
      }
      setDraftRegionBox(null)
    } else if (state.mode === 'pan') {
      setIsPanning(false)
    }
    pointerInteractionRef.current = null
  }

  const handleAddField = () => {
    if (!recipe || busy) return
    if (recipe.fields.length >= 12) {
      void notify({
        title: 'Alan sınırı',
        description: 'Bir özel şablonda en fazla 12 form alanı tanımlanabilir.',
        tone: 'warning',
      })
      return
    }
    const existingKeys = new Set(recipe.fields.map((f) => f.name))
    const nextIdx = recipe.fields.length + 1
    const key = slugifyFieldKey(`ozel_alan_${nextIdx}`, existingKeys)
    const newField: CustomTemplateFieldSpec = {
      name: key,
      label: `Yeni Alan ${nextIdx}`,
      type: 'text',
      required: false,
      max_chars: 80,
      placeholder: '',
    }
    setRecipe({
      ...recipe,
      fields: [...recipe.fields, newField],
    })
  }

  const handleUpdateField = (
    idx: number,
    patch: Partial<CustomTemplateFieldSpec>,
  ) => {
    if (!recipe) return
    const nextFields = recipe.fields.map((field, fIdx) => {
      if (fIdx !== idx) return field
      const merged = { ...field, ...patch }
      if (patch.type && patch.type !== field.type) {
        const typeSpec = FIELD_TYPE_OPTIONS.find((t) => t.value === patch.type)
        if (typeSpec) {
          merged.max_chars = typeSpec.defaultMax
        }
      }
      return merged
    })
    setRecipe({ ...recipe, fields: nextFields })
  }

  const handleRemoveField = (idx: number) => {
    if (!recipe || busy) return
    if (recipe.fields.length <= 1) {
      void notify({
        title: 'En az 1 alan zorunlu',
        description: 'Şablon reçetesinde en az bir değişken form alanı bulunmalıdır.',
        tone: 'warning',
      })
      return
    }
    setRecipe({
      ...recipe,
      fields: recipe.fields.filter((_, fIdx) => fIdx !== idx),
    })
  }

  const validateStep2Recipe = async (): Promise<CustomTemplateRecipe | null> => {
    if (!recipe) return null
    if (recipe.fields.length === 0) {
      await notify({
        title: 'Form alanı gerekli',
        description: 'En az 1 form alanı tanımlanmalıdır.',
        tone: 'warning',
      })
      return null
    }
    const seen = new Set<string>()
    const cleanedFields: CustomTemplateFieldSpec[] = []
    for (const field of recipe.fields) {
      const cleanLabel = field.label.trim()
      const cleanKey = field.name.trim()
      if (!cleanLabel) {
        await notify({
          title: 'Alan etiketi boş',
          description: 'Tüm değişken form alanlarının Türkçe etiketi dolu olmalıdır.',
          tone: 'warning',
        })
        return null
      }
      if (!/^[a-z][a-z0-9_]{0,47}$/.test(cleanKey)) {
        await notify({
          title: 'Geçersiz alan anahtarı',
          description: `"${cleanKey}" anahtarı küçük harfle başlamalı ve yalnızca a-z, 0-9, '_' içermelidir.`,
          rows: [{ label: 'Alan', value: cleanLabel }],
          tone: 'warning',
        })
        return null
      }
      if (FORBIDDEN_FIELD_NAMES.has(cleanKey)) {
        await notify({
          title: 'Yasaklı marka alanı',
          description: `"${cleanKey}" sabit marka alanıdır; marka verileri otomatik veritabanından gelir.`,
          rows: [{ label: 'Alan Anahtarı', value: cleanKey }],
          tone: 'warning',
        })
        return null
      }
      if (seen.has(cleanKey)) {
        await notify({
          title: 'Yinelenen alan anahtarı',
          description: `"${cleanKey}" anahtarı birden fazla kez tanımlanmış.`,
          tone: 'warning',
        })
        return null
      }
      seen.add(cleanKey)
      cleanedFields.push({
        ...field,
        name: cleanKey,
        label: cleanLabel,
      })
    }

    const sanitizedRecipe: CustomTemplateRecipe = {
      ...recipe,
      style_reference_ids: (recipe.style_reference_ids ?? []).slice(0, 3),
      fields: cleanedFields,
    }
    setRecipe(sanitizedRecipe)
    return sanitizedRecipe
  }

  const handleSave = async () => {
    if (busy) return
    if (!(await validateStep1())) return
    const validRecipe = await validateStep2Recipe()
    if (!validRecipe) return

    setSaving(true)
    try {
      if (mode === 'edit' && initialTemplate) {
        const res = await api.updateCustomTemplate(initialTemplate.code, {
          name: name.trim(),
          brief_tr: briefTr.trim(),
          recipe: validRecipe,
          preview_filename: previewFilename,
          activate_immediately: activateImmediately,
        })
        onClose()
        onSaved(res.template, 'edit')
        await notify({
          title: 'Özel şablon güncellendi',
          description: `"${res.template.name}" güncellendi (v${res.template.version}).`,
          rows: [
            { label: 'Şablon', value: res.template.name },
            { label: 'Kod', value: res.template.code },
            { label: 'Format', value: validRecipe.format === 'REELS' ? '9:16 Reels' : '4:5 Post' },
            { label: 'Motor', value: ENGINE_LABELS[validRecipe.engine_mode] ?? validRecipe.engine_mode },
            {
              label: 'Durum',
              value: res.template.is_active ? 'Aktif' : 'Onay Bekliyor',
            },
          ],
          tone: 'success',
        })
      } else {
        const res = await api.createCustomTemplate({
          name: name.trim(),
          brief_tr: briefTr.trim(),
          recipe: validRecipe,
          preview_filename: previewFilename,
          activate_immediately: activateImmediately,
        })
        onClose()
        onSaved(res.template, 'create')
        await notify({
          title: 'Özel şablon oluşturuldu',
          description: `"${res.template.name}" kalıcı olarak kaydedildi.`,
          rows: [
            { label: 'Şablon', value: res.template.name },
            { label: 'Kod', value: res.template.code },
            { label: 'Format', value: validRecipe.format === 'REELS' ? '9:16 Reels' : '4:5 Post' },
            { label: 'Motor', value: ENGINE_LABELS[validRecipe.engine_mode] ?? validRecipe.engine_mode },
            {
              label: 'Durum',
              value: res.template.is_active ? 'Hemen Aktif' : 'Onay Bekliyor',
            },
          ],
          tone: 'success',
        })
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 409 && err.data?.format_locked) {
        await notify({
          title: 'Format değişikliği kilitli',
          description: err.message,
          rows: [
            { label: 'Şablon', value: name.trim() },
            { label: 'Bağlı Kampanya', value: `${err.data?.linked_batches_count ?? linkedBatchesCount}` },
            { label: 'Bağlı İş', value: `${err.data?.linked_jobs_count ?? linkedJobsCount}` },
          ],
          tone: 'warning',
        })
      } else {
        await notify({
          title: 'Şablon kaydedilemedi',
          description:
            err instanceof ApiError
              ? humanizeWarning(err.message)
              : 'Şablon kaydedilirken hata oluştu.',
          tone: 'error',
        })
      }
    } finally {
      setSaving(false)
    }
  }

  const handleCloseAttempt = async () => {
    if (busy) return
    if (step > 1 && mode === 'create') {
      const ok = await confirm({
        title: 'Sihirbaz kapatılsın mı?',
        description: 'Kaydedilmemiş reçete taslağınız ve geçici provanız kaybolacak.',
        rows: [
          { label: 'Şablon', value: name.trim() || 'Taslak' },
          { label: 'Adım', value: `${step} / 3` },
        ],
        confirmLabel: 'Kapat',
        cancelLabel: 'Devam Et',
        tone: 'warning',
      })
      if (!ok) return
    }
    onClose()
  }

  const activePresetId = useMemo(
    () =>
      normalizeClientArtPreset(
        recipe?.art_preset,
        primaryPresetIdSet,
        `${name} ${briefTr}`,
      ),
    [recipe?.art_preset, primaryPresetIdSet, name, briefTr],
  )

  const activePresetVisual = useMemo(() => {
    const meta = PRESET_VISUAL_META[activePresetId]
    const presetObj = primaryPresets.find((p) => p.id === activePresetId)
    return {
      shortDesc: meta?.shortDesc ?? presetObj?.description_tr ?? '',
      colors: meta?.colors ?? ['#001CA8', '#E30613', '#FFDE00', '#FFFFFF'],
    }
  }, [activePresetId, primaryPresets])

  const handleUpdateSampleValue = (fieldName: string, rawVal: string, fieldType: CustomFieldType) => {
    if (!recipe) return
    let nextVal: string | number | string[] = rawVal
    if (fieldType === 'list') {
      nextVal = rawVal.split('\n').map((s) => s.trim()).filter(Boolean)
    } else if (fieldType === 'number') {
      const parsed = Number(rawVal)
      nextVal = rawVal.trim() !== '' && Number.isFinite(parsed) ? parsed : rawVal
    }
    setRecipe({
      ...recipe,
      sample_values: {
        ...recipe.sample_values,
        [fieldName]: nextVal,
      },
    })
  }

  const formatSampleValue = (val: unknown): string => {
    if (val === null || val === undefined) return ''
    if (Array.isArray(val)) return val.map((item) => String(item)).join('\n')
    return String(val)
  }

  const activeLightboxUrl = useMemo(() => {
    if (!previewUrl) return null
    const hasPendingReframe =
      reframeScale !== 1 || reframeOffsetX !== 0 || reframeOffsetY !== 0
    if (
      isEditableVisualMode &&
      lightboxTab === 'reframe' &&
      rawPreviewUrl &&
      hasPendingReframe
    ) {
      return withCacheToken(rawPreviewUrl, previewToken) ?? rawPreviewUrl
    }
    return withCacheToken(previewUrl, previewToken) ?? previewUrl
  }, [
    previewUrl,
    rawPreviewUrl,
    previewToken,
    isEditableVisualMode,
    lightboxTab,
    reframeScale,
    reframeOffsetX,
    reframeOffsetY,
  ])

  const activeBoxOverlay = draftRegionBox ?? regionBox

  return (
    <>
      <Sheet
        open={open}
        onClose={() => {
          if (!lightboxOpen && !stylePickerOverlayOpen) {
            void handleCloseAttempt()
          }
        }}
      title={mode === 'edit' ? `Özel Şablonu Düzenle: ${initialTemplate?.name ?? ''}` : 'Yeni Özel Şablon Oluştur'}
      description="Türkçe konseptinizi tarif edin; yapay zeka şablon reçetesini hazırlasın, örnek provasından geçirip kalıcı kaydedin."
      size="xl"
      headerExtra={
        <Badge tone="ready">
          <Sparkles className="h-3 w-3" />
          Adım {step}/3
        </Badge>
      }
      footer={
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            {step > 1 && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={busy}
                onClick={() => setStep((s) => (s === 3 ? 2 : 1))}
              >
                <ArrowLeft className="h-3.5 w-3.5" />
                {step === 2 ? 'Tarife Dön' : 'Reçeteye Dön'}
              </Button>
            )}
          </div>
          <div className="flex items-center gap-2">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              disabled={busy}
              onClick={() => void handleCloseAttempt()}
            >
              Vazgeç
            </Button>

            {step === 1 && (
              <>
                {mode === 'edit' && recipe && (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={busy}
                    onClick={() => void handleContinueExistingRecipe()}
                  >
                    Mevcut Reçeteyle Devam Et
                    <ArrowRight className="h-3.5 w-3.5" />
                  </Button>
                )}
                <Button
                  type="button"
                  variant="primary"
                  size="sm"
                  disabled={busy}
                  onClick={() => void handleDesignFromBrief()}
                >
                  {drafting ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Wand2 className="h-3.5 w-3.5" />
                  )}
                  {mode === 'edit' ? 'Tariften Yeniden Öner' : 'AI ile Reçete Tasarla'}
                </Button>
              </>
            )}

            {step === 2 && (
              <Button
                type="button"
                variant="primary"
                size="sm"
                disabled={busy || !recipe}
                onClick={async () => {
                  const valid = await validateStep2Recipe()
                  if (valid) setStep(3)
                }}
              >
                Kaydetmeye Geç
                <ArrowRight className="h-3.5 w-3.5" />
              </Button>
            )}

            {step === 3 && (
              <Button
                type="button"
                variant="primary"
                size="sm"
                disabled={busy || !recipe}
                onClick={() => void handleSave()}
              >
                {saving ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Check className="h-3.5 w-3.5" />
                )}
                {mode === 'edit' ? 'Değişiklikleri Kaydet' : 'Şablonu Kaydet'}
              </Button>
            )}
          </div>
        </div>
      }
    >
      {/* 3-Step Navigation Pills */}
      <div className="mb-5 grid grid-cols-3 gap-2 rounded-lg border border-border bg-elevated/40 p-1.5">
        {(
          [
            { id: 1 as WizardStep, label: '1. Tarif' },
            { id: 2 as WizardStep, label: '2. Reçete & Prova' },
            { id: 3 as WizardStep, label: '3. Kaydet' },
          ] as const
        ).map((item) => {
          const isCurrent = step === item.id
          const canJump =
            item.id === 1 || (Boolean(recipe) && (item.id === 2 || step === 3 || mode === 'edit'))
          return (
            <button
              key={item.id}
              type="button"
              disabled={!canJump || busy}
              onClick={() => {
                if (canJump) setStep(item.id)
              }}
              className={cn(
                'flex cursor-pointer items-center justify-center rounded-md px-3 py-1.5 text-xs font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-45',
                isCurrent
                  ? 'bg-surface text-foreground ring-1 ring-border-strong'
                  : 'text-muted-foreground hover:text-foreground',
              )}
            >
              {item.label}
            </button>
          )
        })}
      </div>

      {/* STEP 1: TARİF */}
      {step === 1 && (
        <div className="space-y-5">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div className="space-y-1.5 sm:col-span-2">
              <label htmlFor="wizard-tpl-name" className="text-xs font-medium text-foreground">
                Şablon Adı <span className="text-status-rose">*</span>
              </label>
              <Input
                id="wizard-tpl-name"
                value={name}
                disabled={busy}
                maxLength={120}
                onChange={(e) => setName(e.target.value)}
                placeholder="Örn: Haftalık Deneme Programı Kartı"
              />
            </div>

            {/* Format selector + Q3->B Lock */}
            <div className="space-y-1.5 sm:col-span-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-xs font-medium text-foreground">
                  Çıktı Formatı
                </span>
                {isFormatLocked && (
                  <Tooltip
                    label={`Bağlı ${linkedBatchesCount} kampanya ve ${linkedJobsCount} iş bulunduğu için format kilitli.`}
                  >
                    <Badge tone="amber">
                      <Lock className="h-3 w-3" />
                      Format Kilitli ({linkedBatchesCount} kampanya · {linkedJobsCount} iş)
                    </Badge>
                  </Tooltip>
                )}
              </div>
              <div className="grid grid-cols-2 gap-2.5">
                {(
                  [
                    {
                      value: 'POST' as CustomFormat,
                      title: '4:5 Post (1080×1350)',
                      desc: 'Statik afiş, duyuru veya program kartı · Editörde düzenlenebilir',
                    },
                    {
                      value: 'REELS' as CustomFormat,
                      title: '9:16 Reels (1080×1920)',
                      desc: 'Dikey video giydirme · Reçete outro/ses varsayılanları',
                    },
                  ] as const
                ).map((opt) => {
                  const active = format === opt.value
                  return (
                    <button
                      key={opt.value}
                      type="button"
                      disabled={isFormatLocked || busy}
                      onClick={() => handleFormatChange(opt.value)}
                      className={cn(
                        'cursor-pointer rounded-lg border p-3 text-left transition-colors disabled:cursor-not-allowed disabled:opacity-55',
                        active
                          ? 'border-foreground bg-elevated'
                          : 'border-border bg-surface hover:border-border-strong',
                      )}
                    >
                      <p className="text-xs font-semibold text-foreground">{opt.title}</p>
                      <p className="mt-1 text-[11px] text-muted-foreground">{opt.desc}</p>
                    </button>
                  )
                })}
              </div>
              {isFormatLocked && (
                <p className="text-[11px] text-status-amber">
                  Bu şablona bağlı {linkedBatchesCount} kampanya ve {linkedJobsCount} iş olduğu için format değiştirilemez. Farklı format için şablonu çoğaltabilirsiniz.
                </p>
              )}
            </div>

            {/* Engine preference */}
            <div className="space-y-1.5">
              <label htmlFor="wizard-engine-pref" className="text-xs font-medium text-foreground">
                Tasarım Tipi
              </label>
              <Select
                id="wizard-engine-pref"
                value={enginePreference}
                disabled={busy}
                onChange={(e) =>
                  setEnginePreference(e.target.value as CustomEnginePreference)
                }
              >
                <option value="auto">Otomatik Seç (Önerilen)</option>
                {format === 'POST' ? (
                  <>
                    <option value="ai_full_art">Hazır Afiş (AI Tasarımı)</option>
                    <option value="vision_layout">Fotoğraf Üstü Net Yazı</option>
                    <option value="structured_card">Liste / Program Kartı</option>
                  </>
                ) : (
                  <option value="video_overlay">Reels Video Giydirme</option>
                )}
              </Select>
            </div>

            {/* Footer style */}
            <div className="space-y-1.5">
              <label htmlFor="wizard-footer-style" className="text-xs font-medium text-foreground">
                Alt İmza Stili
              </label>
              <Select
                id="wizard-footer-style"
                value={footerStyle}
                disabled={busy}
                onChange={(e) => setFooterStyle(e.target.value as FooterStyle)}
              >
                {FOOTER_STYLE_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </Select>
            </div>

            {/* Turkish Brief */}
            <div className="space-y-1.5 sm:col-span-2">
              <div className="flex items-center justify-between gap-2">
                <label htmlFor="wizard-brief-tr" className="text-xs font-medium text-foreground">
                  Türkçe Tasarım Tarifi (Brief) <span className="text-status-rose">*</span>
                </label>
                <span className="font-mono text-[11px] tabular-nums text-muted-foreground">
                  {briefTr.length}/2000
                </span>
              </div>
              <Textarea
                id="wizard-brief-tr"
                rows={4}
                value={briefTr}
                disabled={busy}
                maxLength={2000}
                onChange={(e) => setBriefTr(e.target.value)}
                placeholder="Örn: Elektrik mavi zemin üzerinde kırmızı başlık şeritli, 3 maddelik haftalık deneme programı kartı olsun. Tarih ve saat satırları net okunsun."
              />
            </div>
          </div>

          {/* Brand Color Lock */}
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border bg-elevated/35 p-3.5">
            <div>
              <p className="text-xs font-medium text-foreground">Marka Renk Kilidi</p>
              <p className="mt-0.5 text-[11px] text-muted-foreground">
                Kurumsal Final VIP paleti (#001CA8, #E30613, #FFDE00, #FFFFFF) ve alt imza güvenli alanını korur.
              </p>
            </div>
            <div className="flex items-center gap-3">
              <div className="flex items-center gap-1" aria-label="Kurumsal palet">
                {['#001CA8', '#E30613', '#FFDE00', '#FFFFFF'].map((hex) => (
                  <span
                    key={hex}
                    title={hex}
                    className="h-4 w-4 rounded-sm border border-border-strong"
                    style={{ backgroundColor: hex }}
                  />
                ))}
              </div>
              <label className="inline-flex cursor-pointer items-center gap-2 rounded-md border border-border bg-surface px-2.5 py-1 text-xs font-medium text-foreground">
                <input
                  type="checkbox"
                  checked={lockBrandPalette}
                  disabled={busy}
                  onChange={(e) => setLockBrandPalette(e.target.checked)}
                  className="h-3.5 w-3.5 accent-foreground"
                />
                <span>{lockBrandPalette ? 'Açık' : 'Kapalı'}</span>
              </label>
            </div>
          </div>

          {/* Style References (0-3) */}
          <StyleReferencePicker
            references={styleRefs}
            selectedIds={selectedStyleRefIds}
            maxSelected={3}
            disabled={busy}
            category={styleRefCategory}
            onCategoryChange={setStyleRefCategory}
            onToggle={toggleStyleRef}
            onClear={() => {
              setSelectedStyleRefIds([])
              setRecipe((prev) =>
                prev ? { ...prev, style_reference_ids: [] } : prev,
              )
            }}
            onOverlayOpenChange={setStylePickerOverlayOpen}
            title="Stil Referansları"
            subtitle="İsteğe bağlı olarak 0–3 arası görsel stili AI şablon mimarına rehber olarak seçin."
            emptyMessage="Stil referansı havuzu boş (referanssız devam edebilirsiniz)."
          />
        </div>
      )}

      {/* STEP 2: REÇETE & PROVA */}
      {step === 2 && recipe && (
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1fr)_320px]">
          {/* Left: Clean, Calm Controls */}
          <div className="space-y-5">
            {/* Design Type */}
            <div className="space-y-2.5 rounded-lg border border-border bg-elevated/35 p-4">
              <span className="block text-xs font-medium text-foreground">
                Tasarım Tipi
              </span>

              {recipe.format === 'POST' ? (
                <div className="grid grid-cols-1 gap-2">
                  {POST_ENGINE_OPTIONS.map((opt) => {
                    const active = recipe.engine_mode === opt.value
                    return (
                      <button
                        key={opt.value}
                        type="button"
                        disabled={busy}
                        onClick={() =>
                          setRecipe({ ...recipe, engine_mode: opt.value })
                        }
                        className={cn(
                          'cursor-pointer rounded-md border px-3.5 py-2.5 text-left transition-colors',
                          active
                            ? 'border-foreground bg-surface'
                            : 'border-border bg-surface/50 hover:border-border-strong',
                        )}
                      >
                        <p className="text-xs font-semibold text-foreground">{opt.label}</p>
                        <p className="mt-0.5 text-[11px] text-muted-foreground">{opt.desc}</p>
                      </button>
                    )
                  })}
                </div>
              ) : (
                <div className="rounded-md border border-border bg-surface px-3 py-2 text-xs text-foreground">
                  Reels Video Giydirme
                </div>
              )}
            </div>

            {/* Headline Color & Style Preset (POST) OR Overlay Defaults (REELS) */}
            {recipe.format === 'POST' ? (
              <div className="space-y-4 rounded-lg border border-border bg-elevated/35 p-4">
                <div className="space-y-1.5">
                  <span className="block text-xs font-medium text-foreground">
                    Başlık Rengi
                  </span>
                  <div className="grid grid-cols-3 gap-2">
                    {HEADLINE_HIGHLIGHT_OPTIONS.map((opt) => {
                      const active = recipe.headline_highlight === opt.value
                      return (
                        <button
                          key={opt.value}
                          type="button"
                          disabled={busy}
                          onClick={() =>
                            setRecipe({ ...recipe, headline_highlight: opt.value })
                          }
                          className={cn(
                            'flex cursor-pointer items-center justify-center gap-2 rounded-md border px-2.5 py-2 text-xs font-medium transition-colors',
                            active
                              ? 'border-foreground bg-surface text-foreground'
                              : 'border-border bg-surface/50 text-muted-foreground hover:text-foreground',
                          )}
                        >
                          <span
                            className={cn('h-2.5 w-2.5 shrink-0 rounded-sm', opt.swatchClass)}
                            aria-hidden="true"
                          />
                          <span>{opt.label}</span>
                        </button>
                      )
                    })}
                  </div>
                </div>

                <div className="space-y-2">
                  <label htmlFor="wizard-art-preset" className="text-xs font-medium text-foreground">
                    Stil Önayar
                  </label>
                  <Select
                    id="wizard-art-preset"
                    value={activePresetId}
                    disabled={busy}
                    onChange={(e) =>
                      setRecipe({
                        ...recipe,
                        art_preset: normalizeClientArtPreset(
                          e.target.value,
                          primaryPresetIdSet,
                          `${name} ${briefTr}`,
                        ),
                      })
                    }
                  >
                    {primaryPresets.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.label_tr}
                      </option>
                    ))}
                  </Select>
                  <div className="flex items-start gap-2.5 px-0.5">
                    <div className="mt-1 flex shrink-0 items-center gap-1" aria-hidden="true">
                      {activePresetVisual.colors.slice(0, 4).map((hex, cIdx) => (
                        <span
                          key={`${activePresetId}-${hex}-${cIdx}`}
                          className="h-2.5 w-2.5 rounded-full border border-border-strong"
                          style={{ backgroundColor: hex }}
                        />
                      ))}
                    </div>
                    <p className="text-[11px] leading-snug text-muted-foreground">
                      {activePresetVisual.shortDesc}
                    </p>
                  </div>
                </div>
              </div>
            ) : (
              <div className="space-y-3 rounded-lg border border-border bg-elevated/35 p-4">
                <p className="text-xs font-medium text-foreground">
                  Reels Giydirme Ayarları
                </p>
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div className="space-y-1">
                    <label htmlFor="wizard-reel-overlay" className="text-[11px] text-muted-foreground">
                      Giydirme Stili
                    </label>
                    <Select
                      id="wizard-reel-overlay"
                      value={recipe.overlay_defaults.overlay_style}
                      disabled={busy}
                      onChange={(e) =>
                        setRecipe({
                          ...recipe,
                          overlay_defaults: {
                            ...recipe.overlay_defaults,
                            overlay_style: e.target.value as
                              | 'minimal_bottom'
                              | 'top_title_and_bottom'
                              | 'frame_band',
                          },
                        })
                      }
                    >
                      <option value="top_title_and_bottom">Üst Başlık + Alt Giydirme</option>
                      <option value="minimal_bottom">Sade Alt Giydirme</option>
                      <option value="frame_band">İnce Çerçeve Bandı</option>
                    </Select>
                  </div>

                  <div className="space-y-1">
                    <label htmlFor="wizard-reel-theme" className="text-[11px] text-muted-foreground">
                      Kapanış Kartı Teması
                    </label>
                    <Select
                      id="wizard-reel-theme"
                      value={recipe.overlay_defaults.theme_variant}
                      disabled={busy}
                      onChange={(e) =>
                        setRecipe({
                          ...recipe,
                          overlay_defaults: {
                            ...recipe.overlay_defaults,
                            theme_variant: e.target.value as 'navy' | 'yellow' | 'light',
                          },
                        })
                      }
                    >
                      <option value="navy">Lacivert</option>
                      <option value="yellow">Sarı</option>
                      <option value="light">Açık</option>
                    </Select>
                  </div>
                </div>

                <div className="flex flex-wrap gap-3 pt-1">
                  {(
                    [
                      { key: 'include_outro', label: '2 sn Kapanış Kartı' },
                      { key: 'keep_original_audio', label: 'Orijinal Sesi Koru' },
                      { key: 'auto_hide_top_title', label: 'Üst Başlığı 4 sn Sonra Gizle' },
                    ] as const
                  ).map((flag) => (
                    <label
                      key={flag.key}
                      className="inline-flex cursor-pointer items-center gap-2 rounded border border-border bg-surface px-2.5 py-1 text-[11px] text-foreground"
                    >
                      <input
                        type="checkbox"
                        checked={recipe.overlay_defaults[flag.key]}
                        disabled={busy}
                        onChange={(e) =>
                          setRecipe({
                            ...recipe,
                            overlay_defaults: {
                              ...recipe.overlay_defaults,
                              [flag.key]: e.target.checked,
                            },
                          })
                        }
                        className="h-3.5 w-3.5 accent-foreground"
                      />
                      <span>{flag.label}</span>
                    </label>
                  ))}
                </div>
              </div>
            )}

            {/* Simple Form Fields (Turkish Label + Sample Text only) */}
            <div className="space-y-3 rounded-lg border border-border bg-elevated/35 p-4">
              <div className="flex items-center justify-between gap-2">
                <div>
                  <h3 className="text-xs font-medium text-foreground">
                    Form Alanları ({recipe.fields.length}/12)
                  </h3>
                  <p className="text-[11px] text-muted-foreground">
                    Kampanya oluştururken sorulacak alan adları ve örnek yazılar.
                  </p>
                </div>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={busy || recipe.fields.length >= 12}
                  onClick={handleAddField}
                >
                  <Plus className="h-3.5 w-3.5" />
                  Alan Ekle
                </Button>
              </div>

              <div className="space-y-2">
                {recipe.fields.map((field, idx) => (
                  <div
                    key={`${idx}-${field.name}`}
                    className="grid grid-cols-1 gap-2 rounded-md border border-border bg-surface p-3 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] sm:items-end"
                  >
                    <div className="space-y-1">
                      <label className="text-[10px] font-medium text-muted-foreground">
                        Etiket
                      </label>
                      <Input
                        value={field.label}
                        disabled={busy}
                        maxLength={80}
                        onChange={(e) =>
                          handleUpdateField(idx, { label: e.target.value })
                        }
                        placeholder="Örn: Sınav Tarihi"
                      />
                    </div>

                    <div className="space-y-1">
                      <label className="text-[10px] font-medium text-muted-foreground">
                        Örnek Yazı
                      </label>
                      <Input
                        value={
                          Object.prototype.hasOwnProperty.call(recipe.sample_values, field.name)
                            ? formatSampleValue(recipe.sample_values[field.name])
                            : ''
                        }
                        disabled={busy}
                        maxLength={240}
                        onChange={(e) =>
                          handleUpdateSampleValue(field.name, e.target.value, field.type)
                        }
                        placeholder={field.placeholder || 'Örnek metin'}
                      />
                    </div>

                    <div className="flex items-center justify-end gap-2 pb-1">
                      <label className="inline-flex cursor-pointer items-center gap-1.5 text-[11px] text-foreground">
                        <input
                          type="checkbox"
                          checked={Boolean(field.required)}
                          disabled={busy}
                          onChange={(e) =>
                            handleUpdateField(idx, { required: e.target.checked })
                          }
                          className="h-3.5 w-3.5 accent-foreground"
                        />
                        Zorunlu
                      </label>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => handleRemoveField(idx)}
                        aria-label={`${field.label} alanını sil`}
                        className="inline-flex h-7 w-7 cursor-pointer items-center justify-center rounded border border-border text-muted-foreground hover:border-status-rose/40 hover:text-status-rose disabled:opacity-45"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>

            {/* Collapsed-by-default Advanced Settings */}
            <div className="rounded-lg border border-border bg-elevated/25">
              <button
                type="button"
                aria-expanded={advancedOpen}
                onClick={() => setAdvancedOpen((prev) => !prev)}
                className="flex w-full cursor-pointer items-center justify-between gap-2 px-4 py-3 text-left text-xs font-medium text-foreground transition-colors hover:bg-elevated/40"
              >
                <span>Gelişmiş Ayarlar</span>
                <ChevronDown
                  className={cn(
                    'h-4 w-4 text-muted-foreground transition-transform duration-150',
                    advancedOpen && 'rotate-180',
                  )}
                />
              </button>

              {advancedOpen && (
                <div className="space-y-4 border-t border-border p-4">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge tone="neutral">
                      {designProvider === 'gemini' ? 'Gemini AI' : 'Yerel Mod'}
                    </Badge>
                    {fallbackUsed && (
                      <Badge tone="amber" title={fallbackReason ?? undefined}>
                        Yerel Yedek
                      </Badge>
                    )}
                  </div>

                  <p className="rounded-md border border-border/70 bg-surface/60 px-3 py-2 text-[11px] leading-relaxed text-muted-foreground">
                    <strong className="text-foreground">Mimar Gerekçesi:</strong>{' '}
                    {recipe.engine_rationale_tr}
                  </p>

                  <div className="space-y-1.5">
                    <label htmlFor="wizard-art-dir-tr" className="text-xs font-medium text-foreground">
                      Sanat Yönetmenliği Tarifi
                    </label>
                    <Textarea
                      id="wizard-art-dir-tr"
                      rows={3}
                      value={recipe.art_direction_tr}
                      disabled={busy}
                      maxLength={1200}
                      onChange={(e) =>
                        setRecipe({ ...recipe, art_direction_tr: e.target.value })
                      }
                    />
                  </div>

                  <div className="space-y-2.5">
                    <span className="block text-xs font-medium text-foreground">
                      Teknik Alan Detayları
                    </span>
                    {recipe.fields.map((field, idx) => (
                      <div
                        key={`adv-${idx}-${field.name}`}
                        className="space-y-2 rounded-md border border-border bg-surface p-3"
                      >
                        <div className="text-[11px] font-medium text-foreground">
                          #{idx + 1} · {field.label}
                        </div>
                        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                          <div className="space-y-1">
                            <label className="text-[10px] text-muted-foreground">
                              Alan Anahtarı
                            </label>
                            <Input
                              value={field.name}
                              disabled={busy}
                              maxLength={48}
                              className="font-mono text-xs"
                              onChange={(e) =>
                                handleUpdateField(idx, {
                                  name: e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, ''),
                                })
                              }
                            />
                          </div>

                          <div className="space-y-1">
                            <label className="text-[10px] text-muted-foreground">
                              Alan Tipi
                            </label>
                            <Select
                              value={field.type}
                              disabled={busy}
                              onChange={(e) =>
                                handleUpdateField(idx, {
                                  type: e.target.value as CustomFieldType,
                                })
                              }
                            >
                              {FIELD_TYPE_OPTIONS.map((t) => (
                                <option key={t.value} value={t.value}>
                                  {t.label}
                                </option>
                              ))}
                            </Select>
                          </div>

                          <div className="space-y-1">
                            <label className="text-[10px] text-muted-foreground">
                              Yer Tutucu (Placeholder)
                            </label>
                            <Input
                              value={field.placeholder ?? ''}
                              disabled={busy}
                              maxLength={160}
                              onChange={(e) =>
                                handleUpdateField(idx, { placeholder: e.target.value })
                              }
                            />
                          </div>

                          <div className="space-y-1">
                            <label className="text-[10px] text-muted-foreground">
                              Maks. Karakter
                            </label>
                            <Input
                              type="number"
                              min={1}
                              max={600}
                              value={field.max_chars ?? 80}
                              disabled={busy}
                              onChange={(e) => {
                                const val = Number(e.target.value)
                                handleUpdateField(idx, {
                                  max_chars: Number.isFinite(val)
                                    ? Math.max(1, Math.min(600, Math.round(val)))
                                    : 80,
                                })
                              }}
                            />
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </div>

          {/* Right: Large Proof Preview & Single-Sentence Revision */}
          <aside className="space-y-3">
            <div className="space-y-3 rounded-lg border border-border bg-elevated/35 p-3.5">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-medium text-foreground">Örnek Prova</span>
                {proofSource && (
                  <Badge tone={previewRenderer === 'remotion' ? 'emerald' : 'neutral'}>
                    {previewRenderer === 'remotion'
                      ? 'Gerçek Çıktı'
                      : PROOF_SOURCE_LABELS[proofSource] ?? proofSource}
                  </Badge>
                )}
              </div>

              <div
                className={cn(
                  'mx-auto w-full overflow-hidden rounded-md border border-border bg-surface',
                  recipe.format === 'REELS' ? 'aspect-[9/16]' : 'aspect-[4/5]',
                )}
              >
                {previewing ? (
                  <div className="flex h-full w-full flex-col items-center justify-center gap-2 p-3 text-center text-muted-foreground">
                    <Loader2 className="h-5 w-5 animate-spin" />
                    <span className="text-[11px]">Prova üretiliyor...</span>
                  </div>
                ) : previewUrl ? (
                  <button
                    type="button"
                    onClick={openLightbox}
                    aria-label="Örnek provayı büyüt ve düzenle"
                    className="group relative block h-full w-full cursor-zoom-in focus:outline-none focus-visible:ring-2 focus-visible:ring-foreground"
                  >
                    <img
                      src={withCacheToken(previewUrl, previewToken) ?? previewUrl}
                      alt={`${name || 'Özel şablon'} örnek provası`}
                      className="h-full w-full object-cover"
                    />
                    <span className="pointer-events-none absolute inset-0 flex items-center justify-center bg-zinc-950/45 opacity-0 transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100">
                      <span className="inline-flex items-center gap-1.5 rounded-full border border-zinc-700 bg-zinc-950/90 px-3 py-1.5 text-[11px] font-medium text-zinc-100 shadow-lg">
                        <span>Büyüt &amp; Düzenle</span>
                        <ZoomIn className="h-3.5 w-3.5 text-zinc-200" />
                      </span>
                    </span>
                  </button>
                ) : (
                  <div className="flex h-full w-full flex-col items-center justify-center gap-1.5 p-3 text-center text-muted-foreground">
                    <ImageIcon className="h-5 w-5" />
                    <span className="text-[11px]">
                      Güncel reçeteyle prova görmek için aşağıdaki düğmeye tıklayın.
                    </span>
                  </div>
                )}
              </div>

              {previewUrl && !previewing && previewRenderer === 'pillow_fallback' && (
                <p className="text-center text-[11px] leading-snug text-muted-foreground">
                  Hızlı önizleme modu — gerçek VIP logo kampanya çıktısında basılır.
                </p>
              )}

              {previewUrl && !previewing && previewRenderer !== 'pillow_fallback' && (
                <p className="text-center text-[10px] text-muted-foreground">
                  Tam ekran inceleme ve düzenleme stüdyosu için görsele tıklayın.
                </p>
              )}

              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={busy}
                onClick={() => void handleGenerateProof()}
                className="w-full"
              >
                {previewing ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <RefreshCw className="h-3.5 w-3.5" />
                )}
                Örnek Prova Üret
              </Button>

              <form
                onSubmit={(e) => {
                  e.preventDefault()
                  void handleGenerateProof(revisionNote)
                }}
                className="space-y-2 border-t border-border pt-3"
              >
                <label
                  htmlFor="wizard-revision-note"
                  className="block text-[11px] font-medium text-foreground"
                >
                  Tek Cümlelik Revize Notu
                </label>
                <Input
                  id="wizard-revision-note"
                  value={revisionNote}
                  disabled={busy}
                  onChange={(e) => setRevisionNote(e.target.value)}
                  placeholder="Örn: Başlık vurgusunu sarı şerit yap"
                />
                <Button
                  type="submit"
                  variant="outline"
                  size="sm"
                  disabled={busy || !revisionNote.trim()}
                  className="w-full"
                >
                  Revize Et
                </Button>
              </form>
            </div>
          </aside>
        </div>
      )}

      {/* STEP 3: KAYDET */}
      {step === 3 && recipe && (
        <div className="space-y-5">
          <div className="grid grid-cols-1 gap-4 rounded-lg border border-border bg-elevated/35 p-4 sm:grid-cols-[160px_minmax(0,1fr)]">
            <div
              className={cn(
                'mx-auto w-full overflow-hidden rounded-md border border-border bg-surface',
                recipe.format === 'REELS' ? 'aspect-[9/16] max-w-[140px]' : 'aspect-[4/5] max-w-[160px]',
              )}
            >
              {previewUrl ? (
                <img
                  src={withCacheToken(previewUrl, previewToken) ?? previewUrl}
                  alt={name}
                  className="h-full w-full object-cover"
                />
              ) : (
                <div className="flex h-full w-full flex-col items-center justify-center gap-1 p-2 text-center text-muted-foreground">
                  <ImageIcon className="h-5 w-5" />
                  <span className="text-[10px]">Prova alınmadı</span>
                </div>
              )}
            </div>

            <dl className="space-y-2 text-xs">
              <div className="flex items-center justify-between gap-2 border-b border-border pb-1.5">
                <dt className="text-muted-foreground">Şablon Adı</dt>
                <dd className="font-medium text-foreground">{name.trim()}</dd>
              </div>
              <div className="flex items-center justify-between gap-2 border-b border-border pb-1.5">
                <dt className="text-muted-foreground">Çıktı Formatı</dt>
                <dd className="font-mono text-foreground">
                  {recipe.format === 'REELS' ? '9:16 Reels (1080×1920)' : '4:5 Post (1080×1350)'}
                </dd>
              </div>
              <div className="flex items-center justify-between gap-2 border-b border-border pb-1.5">
                <dt className="text-muted-foreground">Üretim Motoru</dt>
                <dd className="text-foreground">
                  {ENGINE_LABELS[recipe.engine_mode] ?? recipe.engine_mode}
                </dd>
              </div>
              <div className="flex items-center justify-between gap-2 border-b border-border pb-1.5">
                <dt className="text-muted-foreground">Başlık Vurgusu</dt>
                <dd className="text-foreground">
                  {HEADLINE_HIGHLIGHT_OPTIONS.find((h) => h.value === recipe.headline_highlight)?.label ??
                    recipe.headline_highlight}
                </dd>
              </div>
              <div className="flex items-center justify-between gap-2 border-b border-border pb-1.5">
                <dt className="text-muted-foreground">Marka Renk Kilidi</dt>
                <dd className="text-foreground">
                  {recipe.lock_brand_palette ? 'Açık' : 'Kapalı'}
                </dd>
              </div>
              <div className="flex items-center justify-between gap-2">
                <dt className="text-muted-foreground">Değişken Alanlar</dt>
                <dd className="font-mono text-foreground">{recipe.fields.length} alan</dd>
              </div>
            </dl>
          </div>

          <div className="space-y-2">
            <p className="text-xs font-medium text-foreground">Yayın Durumu</p>
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
              {(
                [
                  {
                    value: true,
                    title: 'Hemen Aktif Et',
                    desc: 'Şablon onaylanmış ve aktif kaydedilir; Yeni Kampanya ekranında hemen seçilebilir.',
                  },
                  {
                    value: false,
                    title: 'Onay Bekliyor Olarak Kaydet',
                    desc: 'Şablon kaydedilir ancak Şablonlar ekranında onay verilene kadar kampanya seçiminde gizlenir.',
                  },
                ] as const
              ).map((opt) => {
                const active = activateImmediately === opt.value
                return (
                  <button
                    key={String(opt.value)}
                    type="button"
                    disabled={busy}
                    onClick={() => setActivateImmediately(opt.value)}
                    className={cn(
                      'cursor-pointer rounded-lg border p-3 text-left transition-colors',
                      active
                        ? 'border-foreground bg-elevated'
                        : 'border-border bg-surface hover:border-border-strong',
                    )}
                  >
                    <p className="text-xs font-semibold text-foreground">{opt.title}</p>
                    <p className="mt-1 text-[11px] leading-relaxed text-muted-foreground">
                      {opt.desc}
                    </p>
                  </button>
                )
              })}
            </div>
          </div>
        </div>
      )}
      </Sheet>

      {lightboxOpen &&
        previewUrl &&
        recipe &&
        typeof document !== 'undefined' &&
        createPortal(
          <div
            role="dialog"
            aria-modal="true"
            aria-label="Prova İnceleme ve Düzenleme Stüdyosu"
            onMouseDown={(e) => e.stopPropagation()}
            onClick={(e) => e.stopPropagation()}
            className="fixed inset-0 z-[120] flex flex-col bg-zinc-950/95 font-sans text-zinc-100 backdrop-blur-sm"
          >
            {/* Top Toolbar */}
            <header className="flex flex-wrap items-center justify-between gap-3 border-b border-zinc-800 bg-zinc-950 px-4 py-3 sm:px-6">
              <div className="flex items-center gap-3">
                <span className="text-sm font-semibold tracking-tight text-zinc-100">
                  Prova İnceleme &amp; Düzenleme Stüdyosu
                </span>
                <span className="hidden rounded border border-zinc-800 bg-zinc-900 px-2 py-0.5 font-mono text-[11px] text-zinc-400 sm:inline-block">
                  {recipe.format === 'REELS' ? '9:16 Reels (1080×1920)' : '4:5 Post (1080×1350)'}
                </span>
                {proofSource && (
                  <span className="rounded border border-zinc-800 bg-zinc-900 px-2 py-0.5 text-[11px] text-zinc-300">
                    {PROOF_SOURCE_LABELS[proofSource] ?? proofSource}
                  </span>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() =>
                    setLightboxZoomMode((m) => (m === 'fit' ? 'actual' : 'fit'))
                  }
                  className={cn(
                    'inline-flex cursor-pointer items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-xs font-medium transition-colors',
                    lightboxZoomMode === 'actual'
                      ? 'border-zinc-200 bg-zinc-100 text-zinc-950'
                      : 'border-zinc-800 bg-zinc-900 text-zinc-200 hover:border-zinc-700',
                  )}
                >
                  {lightboxZoomMode === 'fit' ? (
                    <>
                      <Maximize2 className="h-3.5 w-3.5" />
                      <span>%100 Yakınlaştır</span>
                    </>
                  ) : (
                    <>
                      <Minimize2 className="h-3.5 w-3.5" />
                      <span>Sığdır</span>
                    </>
                  )}
                </button>

                <button
                  type="button"
                  onClick={() => setShowSafeZoneGuide((v) => !v)}
                  className={cn(
                    'inline-flex cursor-pointer items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-xs font-medium transition-colors',
                    showSafeZoneGuide
                      ? 'border-[#FFDE00]/60 bg-zinc-900 text-zinc-100'
                      : 'border-zinc-800 bg-zinc-900 text-zinc-400 hover:text-zinc-200',
                  )}
                >
                  <span className="h-2 w-2 rounded-full bg-[#FFDE00]" aria-hidden="true" />
                  <span>Alt %14 Logo Güvenli Alan</span>
                </button>

                <button
                  type="button"
                  disabled={busy || proofHistory.length === 0}
                  onClick={handleUndoProof}
                  className="inline-flex cursor-pointer items-center gap-1.5 rounded-md border border-zinc-800 bg-zinc-900 px-2.5 py-1.5 text-xs font-medium text-zinc-200 transition-colors hover:border-zinc-700 disabled:cursor-not-allowed disabled:opacity-45"
                >
                  <Undo2 className="h-3.5 w-3.5" />
                  <span>Geri Al ({proofHistory.length})</span>
                </button>

                <button
                  type="button"
                  disabled={editingPreview || reframingPreview || previewing}
                  onClick={() => setLightboxOpen(false)}
                  className="inline-flex cursor-pointer items-center gap-1.5 rounded-md border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-xs font-medium text-zinc-100 transition-colors hover:bg-zinc-800 disabled:opacity-45"
                >
                  <X className="h-3.5 w-3.5" />
                  <span>Kapat (Esc)</span>
                </button>
              </div>
            </header>

            {/* Body: Left/Center Large Canvas + Right Control Column */}
            <div className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-[minmax(0,1fr)_380px]">
              {/* Left / Center Canvas Stage */}
              <div className="relative flex min-h-0 items-center justify-center overflow-auto bg-zinc-950 p-4 sm:p-6">
                <div
                  ref={canvasRef}
                  onPointerDown={handleCanvasPointerDown}
                  onPointerMove={handleCanvasPointerMove}
                  onPointerUp={handleCanvasPointerUp}
                  onPointerCancel={handleCanvasPointerUp}
                  className={cn(
                    'relative shrink-0 overflow-hidden rounded-lg border border-zinc-800 shadow-2xl select-none touch-none',
                    recipe.art_preset === 'white_notebook_collage'
                      ? 'bg-[#F7F8FA]'
                      : 'bg-[#001CA8]',
                    recipe.format === 'REELS' ? 'aspect-[9/16]' : 'aspect-[4/5]',
                    lightboxZoomMode === 'actual'
                      ? 'w-[1080px]'
                      : recipe.format === 'REELS'
                        ? 'h-[min(78vh,740px)] max-w-full'
                        : 'h-[min(78vh,680px)] max-w-full',
                    isEditableVisualMode &&
                      lightboxTab === 'edit' &&
                      drawRegionMode &&
                      'cursor-crosshair',
                    isEditableVisualMode &&
                      lightboxTab === 'reframe' &&
                      (isPanning ? 'cursor-grabbing' : 'cursor-grab'),
                  )}
                >
                  {activeLightboxUrl && (
                    <img
                      src={activeLightboxUrl}
                      alt={`${name || 'Özel şablon'} büyütülmüş provası`}
                      draggable={false}
                      style={
                        isEditableVisualMode && lightboxTab === 'reframe'
                          ? {
                              transform: `translate(${reframeOffsetX}%, ${reframeOffsetY}%) scale(${reframeScale})`,
                              transformOrigin: 'center center',
                            }
                          : undefined
                      }
                      className="pointer-events-none h-full w-full object-cover will-change-transform"
                    />
                  )}

                  {/* Regional Selection Overlay (Tab 1) */}
                  {isEditableVisualMode &&
                    lightboxTab === 'edit' &&
                    activeBoxOverlay &&
                    activeBoxOverlay.width > 0 &&
                    activeBoxOverlay.height > 0 && (
                      <div
                        style={{
                          left: `${activeBoxOverlay.x}%`,
                          top: `${activeBoxOverlay.y}%`,
                          width: `${activeBoxOverlay.width}%`,
                          height: `${activeBoxOverlay.height}%`,
                        }}
                        className="pointer-events-none absolute border-2 border-dashed border-[#FFDE00] bg-[#FFDE00]/15 ring-1 ring-[#E30613]"
                      >
                        <span className="absolute -top-5 left-0 rounded bg-zinc-950/90 px-1.5 py-0.5 font-mono text-[10px] text-[#FFDE00]">
                          %{Math.round(activeBoxOverlay.x)}, %{Math.round(activeBoxOverlay.y)} ·{' '}
                          {Math.round(activeBoxOverlay.width)}×{Math.round(activeBoxOverlay.height)}
                        </span>
                      </div>
                    )}

                  {/* Fixed Bottom 14% Logo Safe-Zone Guide */}
                  {showSafeZoneGuide && (
                    <div
                      aria-hidden="true"
                      className="pointer-events-none absolute inset-x-0 bottom-0 h-[14%] border-t-2 border-dashed border-[#FFDE00] bg-zinc-950/20"
                    >
                      <span className="absolute -top-5 right-2 rounded border border-[#FFDE00]/50 bg-zinc-950/90 px-2 py-0.5 text-[10px] font-medium text-[#FFDE00]">
                        Alt %14 Logo Güvenli Alan
                      </span>
                    </div>
                  )}

                  {/* Active Busy Overlay */}
                  {(editingPreview || reframingPreview || previewing) && (
                    <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-zinc-950/65 backdrop-blur-[1px]">
                      <Loader2 className="h-6 w-6 animate-spin text-zinc-100" />
                      <span className="text-xs font-medium text-zinc-100">
                        {editingPreview
                          ? 'Bölgesel düzenleme uygulanıyor...'
                          : reframingPreview
                            ? 'Kadraj uygulanıyor ($0)...'
                            : 'Örnek prova hazırlanıyor...'}
                      </span>
                    </div>
                  )}
                </div>
              </div>

              {/* Right Control Column */}
              <aside className="flex min-h-0 flex-col border-t border-zinc-800 bg-zinc-900/80 lg:border-t-0 lg:border-l">
                {isEditableVisualMode ? (
                  <>
                    {/* 2-Tab Selector */}
                    <div className="grid grid-cols-2 gap-1.5 border-b border-zinc-800 p-3">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => setLightboxTab('edit')}
                        className={cn(
                          'flex cursor-pointer items-center justify-center gap-1.5 rounded-md px-3 py-2 text-xs font-medium transition-colors',
                          lightboxTab === 'edit'
                            ? 'bg-zinc-100 text-zinc-950'
                            : 'bg-zinc-950/60 text-zinc-400 hover:text-zinc-100',
                        )}
                      >
                        <Wand2 className="h-3.5 w-3.5" />
                        <span>Bölgesel AI Düzenle</span>
                      </button>

                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => setLightboxTab('reframe')}
                        className={cn(
                          'flex cursor-pointer items-center justify-center gap-1.5 rounded-md px-3 py-2 text-xs font-medium transition-colors',
                          lightboxTab === 'reframe'
                            ? 'bg-zinc-100 text-zinc-950'
                            : 'bg-zinc-950/60 text-zinc-400 hover:text-zinc-100',
                        )}
                      >
                        <Move className="h-3.5 w-3.5" />
                        <span>Anlık Kadraj ($0)</span>
                      </button>
                    </div>

                    <div className="flex-1 space-y-4 overflow-y-auto p-4">
                      {!previewImagePath && (
                        <div className="space-y-2 rounded-lg border border-amber-500/40 bg-amber-500/10 p-3">
                          <p className="text-[11px] leading-relaxed text-amber-200">
                            Kayıtlı eski önizleme görüntüleniyor. Düzenleme veya kadraj uygulamak için önce güncel çalışma provası üretin.
                          </p>
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => void handleGenerateProof()}
                            className="inline-flex w-full cursor-pointer items-center justify-center gap-1.5 rounded-md bg-zinc-100 px-3 py-1.5 text-xs font-medium text-zinc-950 hover:bg-white disabled:opacity-50"
                          >
                            <RefreshCw className="h-3.5 w-3.5" />
                            <span>Çalışma Provası Oluştur</span>
                          </button>
                        </div>
                      )}

                      {lightboxTab === 'edit' ? (
                        <div className="space-y-4">
                          {/* Region status + draw controls */}
                          <div className="space-y-2.5 rounded-lg border border-zinc-800 bg-zinc-950/60 p-3">
                            <div className="flex items-center justify-between gap-2">
                              <span className="text-[11px] font-medium text-zinc-300">
                                Hedef Alan
                              </span>
                              <span className="rounded border border-zinc-700 bg-zinc-900 px-2 py-0.5 font-mono text-[10px] text-zinc-200">
                                {regionBox
                                  ? `Seçili alan: %${Math.round(regionBox.x)}, %${Math.round(regionBox.y)}`
                                  : 'Tüm görsel'}
                              </span>
                            </div>

                            <div className="flex flex-wrap items-center gap-2">
                              <button
                                type="button"
                                disabled={busy}
                                onClick={() => setDrawRegionMode((v) => !v)}
                                className={cn(
                                  'inline-flex flex-1 cursor-pointer items-center justify-center gap-1.5 rounded-md border px-2.5 py-1.5 text-xs font-medium transition-colors',
                                  drawRegionMode
                                    ? 'border-[#FFDE00]/60 bg-zinc-900 text-zinc-100'
                                    : 'border-zinc-800 bg-zinc-950 text-zinc-400 hover:text-zinc-200',
                                )}
                              >
                                <Crosshair className="h-3.5 w-3.5" />
                                <span>Bölge Seç (Kutu Çiz)</span>
                              </button>

                              {regionBox && (
                                <button
                                  type="button"
                                  disabled={busy}
                                  onClick={() => setRegionBox(null)}
                                  className="inline-flex cursor-pointer items-center gap-1 rounded-md border border-zinc-800 bg-zinc-950 px-2.5 py-1.5 text-xs text-zinc-300 hover:border-zinc-700 hover:text-zinc-100"
                                >
                                  <Eraser className="h-3.5 w-3.5" />
                                  <span>Seçimi Temizle</span>
                                </button>
                              )}
                            </div>

                            <p className="text-[11px] text-zinc-400">
                              Görsel üzerinde fareyle sürükleyerek yalnızca değiştirmek istediğiniz bölgeyi işaretleyebilirsiniz.
                            </p>
                          </div>

                          {/* Quick preset chips */}
                          <div className="space-y-2">
                            <span className="block text-[11px] font-medium text-zinc-300">
                              Hızlı Kısayollar
                            </span>
                            <div className="flex flex-wrap gap-1.5">
                              {AI_EDIT_QUICK_CHIPS.map((chip) => (
                                <button
                                  key={chip.label}
                                  type="button"
                                  disabled={busy}
                                  onClick={() => setEditInstruction(chip.instruction)}
                                  className="cursor-pointer rounded-full border border-zinc-700 bg-zinc-950 px-2.5 py-1 text-[11px] text-zinc-200 transition-colors hover:border-zinc-500 hover:bg-zinc-800"
                                >
                                  {chip.label}
                                </button>
                              ))}
                            </div>
                          </div>

                          {/* Turkish instruction input */}
                          <div className="space-y-1.5">
                            <label
                              htmlFor="lightbox-edit-instruction"
                              className="block text-xs font-medium text-zinc-200"
                            >
                              Düzenleme Talimatı (Türkçe)
                            </label>
                            <textarea
                              id="lightbox-edit-instruction"
                              rows={4}
                              disabled={busy}
                              value={editInstruction}
                              maxLength={1000}
                              onChange={(e) => setEditInstruction(e.target.value)}
                              placeholder="Örn: Sağdaki öğrenciyi hafif yukarı taşı, alt logo şeridindeki kitapları kaldır."
                              className="w-full rounded-md border border-zinc-800 bg-zinc-950 px-3 py-2 text-xs text-zinc-100 placeholder:text-zinc-500 focus:border-zinc-600 focus:outline-none"
                            />
                          </div>

                          <button
                            type="button"
                            disabled={busy || !previewImagePath}
                            onClick={() => void handleApplyRegionalEdit()}
                            className="inline-flex w-full cursor-pointer items-center justify-center gap-2 rounded-md bg-zinc-100 px-4 py-2 text-xs font-semibold text-zinc-950 transition-colors hover:bg-white disabled:cursor-not-allowed disabled:opacity-45"
                          >
                            {editingPreview ? (
                              <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            ) : (
                              <Wand2 className="h-3.5 w-3.5" />
                            )}
                            <span>AI ile Görseli Düzenle</span>
                          </button>
                        </div>
                      ) : (
                        <div className="space-y-4">
                          {recipe.engine_mode === 'ai_full_art' && (
                            <p className="rounded-md border border-zinc-800 bg-zinc-950/80 px-3 py-2 text-[11px] leading-relaxed text-zinc-300">
                              Hazır Afiş (AI Tasarımı) tipinde başlık görsele gömülü olduğu için kaydırma başlığı da taşır; yalnızca nesneyi taşımak için Bölgesel AI Düzenle sekmesini kullanın.
                            </p>
                          )}

                          {recipe.engine_mode === 'vision_layout' && rawPreviewUrl && (
                            <p className="rounded-md border border-zinc-800 bg-zinc-950/80 px-3 py-2 text-[11px] leading-relaxed text-zinc-400">
                              Görseli doğrudan tuval üstünde sürükleyip Alt %14 Logo Güvenli Alan çizgisine göre hizalayabilirsiniz. Uygulandığında başlık ve alt imza sabit kalır.
                            </p>
                          )}

                          <div className="space-y-3 rounded-lg border border-zinc-800 bg-zinc-950/60 p-3.5">
                            {/* Zoom slider (100% - 150%) */}
                            <div className="space-y-1">
                              <div className="flex items-center justify-between text-xs">
                                <label
                                  htmlFor="reframe-scale-range"
                                  className="flex items-center gap-1.5 font-medium text-zinc-200"
                                >
                                  <SlidersHorizontal className="h-3.5 w-3.5 text-zinc-400" />
                                  <span>Yakınlaştır</span>
                                </label>
                                <span className="font-mono text-[11px] text-zinc-300">
                                  {Math.round(reframeScale * 100)}%
                                </span>
                              </div>
                              <input
                                id="reframe-scale-range"
                                type="range"
                                min={100}
                                max={150}
                                step={1}
                                disabled={busy}
                                value={Math.round(reframeScale * 100)}
                                onChange={(e) =>
                                  setReframeScale(Number(e.target.value) / 100)
                                }
                                className="w-full accent-zinc-100"
                              />
                            </div>

                            {/* Horizontal offset X (-40..+40) */}
                            <div className="space-y-1">
                              <div className="flex items-center justify-between text-xs">
                                <label
                                  htmlFor="reframe-x-range"
                                  className="font-medium text-zinc-200"
                                >
                                  Yatay Konum (X)
                                </label>
                                <span className="font-mono text-[11px] text-zinc-300">
                                  {reframeOffsetX > 0 ? `+${reframeOffsetX}%` : `${reframeOffsetX}%`}
                                </span>
                              </div>
                              <input
                                id="reframe-x-range"
                                type="range"
                                min={-40}
                                max={40}
                                step={1}
                                disabled={busy}
                                value={reframeOffsetX}
                                onChange={(e) => setReframeOffsetX(Number(e.target.value))}
                                className="w-full accent-zinc-100"
                              />
                            </div>

                            {/* Vertical offset Y (-40..+40) */}
                            <div className="space-y-1">
                              <div className="flex items-center justify-between text-xs">
                                <label
                                  htmlFor="reframe-y-range"
                                  className="font-medium text-zinc-200"
                                >
                                  Dikey Konum (Y)
                                </label>
                                <span className="font-mono text-[11px] text-zinc-300">
                                  {reframeOffsetY > 0 ? `+${reframeOffsetY}%` : `${reframeOffsetY}%`}
                                </span>
                              </div>
                              <input
                                id="reframe-y-range"
                                type="range"
                                min={-40}
                                max={40}
                                step={1}
                                disabled={busy}
                                value={reframeOffsetY}
                                onChange={(e) => setReframeOffsetY(Number(e.target.value))}
                                className="w-full accent-zinc-100"
                              />
                            </div>

                            <button
                              type="button"
                              disabled={
                                busy ||
                                (reframeScale === 1 &&
                                  reframeOffsetX === 0 &&
                                  reframeOffsetY === 0)
                              }
                              onClick={() => {
                                setReframeScale(1.0)
                                setReframeOffsetX(0)
                                setReframeOffsetY(0)
                              }}
                              className="inline-flex w-full cursor-pointer items-center justify-center gap-1.5 rounded-md border border-zinc-800 bg-zinc-900 px-3 py-1.5 text-xs text-zinc-200 hover:border-zinc-700 disabled:cursor-not-allowed disabled:opacity-45"
                            >
                              <RotateCcw className="h-3.5 w-3.5" />
                              <span>Sıfırla</span>
                            </button>
                          </div>

                          <button
                            type="button"
                            disabled={busy || !previewImagePath}
                            onClick={() => void handleApplyReframe()}
                            className="inline-flex w-full cursor-pointer items-center justify-center gap-2 rounded-md bg-zinc-100 px-4 py-2 text-xs font-semibold text-zinc-950 transition-colors hover:bg-white disabled:cursor-not-allowed disabled:opacity-45"
                          >
                            {reframingPreview ? (
                              <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            ) : (
                              <Check className="h-3.5 w-3.5" />
                            )}
                            <span>Kadrajı Uygula ($0)</span>
                          </button>
                        </div>
                      )}
                    </div>
                  </>
                ) : (
                  <div className="space-y-3 p-5">
                    <p className="text-xs font-semibold text-zinc-100">
                      Prova İnceleme Modu
                    </p>
                    <p className="text-xs leading-relaxed text-zinc-400">
                      Bu şablon{' '}
                      <span className="font-medium text-zinc-200">
                        {ENGINE_LABELS[recipe.engine_mode] ?? recipe.engine_mode}
                      </span>{' '}
                      tipini kullandığı için tam ekran yakınlaştırma ve{' '}
                      <span className="text-zinc-200">Alt %14 Logo Güvenli Alan</span>{' '}
                      kontrolü etkindir.
                    </p>
                    <p className="text-[11px] leading-relaxed text-zinc-500">
                      Bölgesel AI görsel düzenleme ve anlık kadraj araçları Hazır Afiş (AI Tasarımı) ve Fotoğraf Üstü Net Yazı tiplerinde kullanılır.
                    </p>
                  </div>
                )}
              </aside>
            </div>
          </div>,
          document.body,
        )}
    </>
  )
}
