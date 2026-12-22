import { useEffect, useMemo, useState } from 'react'
import {
  ArrowLeft,
  ArrowRight,
  Check,
  Image as ImageIcon,
  Loader2,
  Lock,
  Plus,
  RefreshCw,
  Sparkles,
  Trash2,
  Wand2,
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
  type StudioTemplate,
  type StyleReferenceItem,
} from '@/lib/api'
import { cn, humanizeWarning } from '@/lib/utils'
import { useStudioDialog } from '@/components/StudioDialogProvider'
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
    value: 'vision_layout',
    label: 'Görsel Analiz Yerleşimi (vision_layout)',
    desc: 'Arka plandaki boş alanları analiz eder ve net Türkçe tipografi yerleştirir.',
  },
  {
    value: 'ai_full_art',
    label: 'Tam Sanat Afişi (ai_full_art)',
    desc: 'Komple sanatsal afiş kompozisyonu; alt %14 şube imza bandını temiz tutar.',
  },
  {
    value: 'structured_card',
    label: 'Yapılandırılmış Kart (structured_card)',
    desc: 'Program, takvim veya madde listelerini yüksek kontrastlı kart şeritleriyle sunar.',
  },
]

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
  { value: 'text', label: 'Kısa Metin (text)', defaultMax: 80 },
  { value: 'textarea', label: 'Çok Satırlı Metin (textarea)', defaultMax: 240 },
  { value: 'list', label: 'Madde Listesi (list)', defaultMax: 400 },
  { value: 'number', label: 'Sayı (number)', defaultMax: 20 },
  { value: 'date', label: 'Tarih (date)', defaultMax: 32 },
]

const ENGINE_LABELS: Record<string, string> = {
  auto: 'AI Önersin',
  ai_full_art: 'Tam Sanat Afişi',
  vision_layout: 'Görsel Analiz Yerleşimi',
  structured_card: 'Yapılandırılmış Kart',
  video_overlay: 'Reels Video Giydirme',
}

const PROOF_SOURCE_LABELS: Record<string, string> = {
  live_gemini: 'Canlı AI Prova',
  local_mock: 'Yerel Mock Prova ($0)',
  local_deterministic: 'Yerel Deterministik Prova ($0)',
  local_fallback: 'Yerel Yedek Prova',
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
  const [previewUrl, setPreviewUrl] = useState<string | null>(null)
  const [proofSource, setProofSource] = useState<string | null>(null)
  const [previewToken, setPreviewToken] = useState<number>(0)
  const [revisionNote, setRevisionNote] = useState('')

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
      setStyleRefs(loadedRefs)
      setAgencyPresets(presetRes.presets ?? [])

      // Filter out any deleted/missing style_reference_ids from edit initial state
      const validIds = new Set(loadedRefs.map((r) => r.id))
      setSelectedStyleRefIds((prev) => prev.filter((id) => validIds.has(id)).slice(0, 3))
      setRecipe((prev) =>
        prev
          ? {
              ...prev,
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
    if (!open) return
    setStep(1)
    setRevisionNote('')
    setDesignProvider('mock')
    setFallbackUsed(false)
    setFallbackReason(null)
    setPreviewToken(Date.now())
    setStyleRefCategory('all')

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
      setPreviewUrl(initialTemplate.sample_preview_url ?? initialTemplate.preview_url ?? null)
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
      setPreviewUrl(null)
      setProofSource(null)
      setActivateImmediately(true)
    }
  }, [open, mode, initialTemplate])

  const busy = drafting || previewing || saving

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
      setRecipe(cloneRecipe(res.recipe))
      setDesignProvider(res.provider)
      setFallbackUsed(Boolean(res.fallback_used))
      setFallbackReason(res.fallback_reason ?? null)
      setPreviewFilename(null)
      setPreviewUrl(mode === 'edit' ? previewUrl : null)
      setProofSource(null)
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
      setRecipe(cloneRecipe(res.recipe))
      setPreviewFilename(res.preview_filename)
      setPreviewUrl(res.preview_url)
      setProofSource(res.proof_source)
      setPreviewToken(Date.now())
      setFallbackUsed(Boolean(res.fallback_used))
      setFallbackReason(res.fallback_reason ?? null)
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

  const primaryPresets = useMemo(
    () => agencyPresets.filter((p) => p.is_primary !== false),
    [agencyPresets],
  )

  return (
    <Sheet
      open={open}
      onClose={() => void handleCloseAttempt()}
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
                Üretim Motoru Tercihi
              </label>
              <Select
                id="wizard-engine-pref"
                value={enginePreference}
                disabled={busy}
                onChange={(e) =>
                  setEnginePreference(e.target.value as CustomEnginePreference)
                }
              >
                <option value="auto">AI Önersin (Otomatik)</option>
                {format === 'POST' ? (
                  <>
                    <option value="vision_layout">Görsel Analiz Yerleşimi (vision_layout)</option>
                    <option value="ai_full_art">Tam Sanat Afişi (ai_full_art)</option>
                    <option value="structured_card">Yapılandırılmış Kart (structured_card)</option>
                  </>
                ) : (
                  <option value="video_overlay">Reels Video Giydirme (video_overlay)</option>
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
          <div className="space-y-2.5 rounded-lg border border-border bg-elevated/35 p-3.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <p className="text-xs font-medium text-foreground">
                  Stil Referansları{' '}
                  <span className="font-mono text-[11px] text-muted-foreground">
                    ({selectedStyleRefIds.length}/3 seçili)
                  </span>
                </p>
                <p className="text-[11px] text-muted-foreground">
                  İsteğe bağlı olarak 0–3 arası görsel stili AI şablon mimarına rehber olarak seçin.
                </p>
              </div>
              {selectedStyleRefIds.length > 0 && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => setSelectedStyleRefIds([])}
                  className="cursor-pointer text-[11px] text-muted-foreground hover:text-foreground"
                >
                  Seçimi Temizle
                </button>
              )}
            </div>

            {styleRefs.length > 0 && (
              <div className="flex flex-wrap gap-1.5">
                {(
                  [
                    { id: 'all', label: 'Tümü' },
                    { id: 'royal_blue_doodle', label: 'Elektrik Mavi' },
                    { id: 'white_notebook_collage', label: 'Beyaz Defter' },
                    { id: 'red_yellow_announcement', label: 'Kırmızı–Sarı' },
                    { id: 'special_day', label: 'Özel Gün' },
                  ] as const
                ).map((cat) => (
                  <button
                    key={cat.id}
                    type="button"
                    onClick={() => setStyleRefCategory(cat.id)}
                    className={cn(
                      'cursor-pointer rounded-full border px-2 py-0.5 text-[10px] font-medium transition-colors',
                      styleRefCategory === cat.id
                        ? 'border-foreground bg-surface text-foreground'
                        : 'border-border bg-transparent text-muted-foreground hover:text-foreground',
                    )}
                  >
                    {cat.label}
                  </button>
                ))}
              </div>
            )}

            {styleRefs.length === 0 ? (
              <p className="rounded-md border border-dashed border-border bg-surface/40 px-3 py-2 text-[11px] text-muted-foreground">
                Stil referansı havuzu boş (referanssız devam edebilirsiniz).
              </p>
            ) : (
              <div className="flex max-h-44 flex-wrap gap-2 overflow-y-auto pr-1">
                {styleRefs
                  .filter(
                    (ref) =>
                      styleRefCategory === 'all' || ref.category === styleRefCategory,
                  )
                  .slice(0, 24)
                  .map((ref) => {
                    const selected = selectedStyleRefIds.includes(ref.id)
                    return (
                      <button
                        key={ref.id}
                        type="button"
                        disabled={busy}
                        onClick={() => toggleStyleRef(ref.id)}
                        title={ref.label}
                        className={cn(
                          'w-20 cursor-pointer overflow-hidden rounded-md border bg-surface text-left transition-colors',
                          selected
                            ? 'border-foreground ring-1 ring-foreground'
                            : 'border-border hover:border-border-strong',
                        )}
                      >
                        <img
                          src={ref.url}
                          alt={ref.label}
                          className="h-20 w-full object-cover"
                        />
                        <span className="block truncate px-1.5 py-1 text-[10px] text-foreground">
                          {ref.label}
                        </span>
                      </button>
                    )
                  })}
              </div>
            )}
          </div>
        </div>
      )}

      {/* STEP 2: REÇETE & PROVA */}
      {step === 2 && recipe && (
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-[minmax(0,1fr)_240px]">
          {/* Left: Editable Recipe */}
          <div className="space-y-5">
            {/* Engine Mode & Rationale */}
            <div className="space-y-2.5 rounded-lg border border-border bg-elevated/35 p-3.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-xs font-medium text-foreground">
                  Seçilen Üretim Motoru
                </span>
                <div className="flex items-center gap-1.5">
                  <Badge tone="neutral">{designProvider === 'gemini' ? 'Gemini AI' : 'Mock ($0)'}</Badge>
                  {fallbackUsed && (
                    <Badge tone="amber" title={fallbackReason ?? undefined}>
                      Yerel Yedek
                    </Badge>
                  )}
                </div>
              </div>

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
                          'cursor-pointer rounded-md border px-3 py-2 text-left transition-colors',
                          active
                            ? 'border-foreground bg-surface'
                            : 'border-border bg-surface/50 hover:border-border-strong',
                        )}
                      >
                        <p className="text-xs font-medium text-foreground">{opt.label}</p>
                        <p className="mt-0.5 text-[11px] text-muted-foreground">{opt.desc}</p>
                      </button>
                    )
                  })}
                </div>
              ) : (
                <div className="rounded-md border border-border bg-surface px-3 py-2 text-xs text-foreground">
                  Reels Video Giydirme (<code className="font-mono">video_overlay</code>)
                </div>
              )}

              <p className="rounded-md border border-border/70 bg-surface/60 px-3 py-2 text-[11px] leading-relaxed text-muted-foreground">
                <strong className="text-foreground">Mimar Gerekçesi:</strong>{' '}
                {recipe.engine_rationale_tr}
              </p>
            </div>

            {/* Headline Highlight & Art Preset (POST) OR Overlay Defaults (REELS) */}
            {recipe.format === 'POST' ? (
              <div className="space-y-3 rounded-lg border border-border bg-elevated/35 p-3.5">
                <div className="space-y-1.5">
                  <span className="block text-xs font-medium text-foreground">
                    Başlık Vurgu Şeridi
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

                {primaryPresets.length > 0 && (
                  <div className="space-y-1.5">
                    <label htmlFor="wizard-art-preset" className="text-xs font-medium text-foreground">
                      Sanat Stili Önayar
                    </label>
                    <Select
                      id="wizard-art-preset"
                      value={recipe.art_preset}
                      disabled={busy}
                      onChange={(e) =>
                        setRecipe({ ...recipe, art_preset: e.target.value })
                      }
                    >
                      {!primaryPresets.some((p) => p.id === recipe.art_preset) && (
                        <option value={recipe.art_preset}>{recipe.art_preset}</option>
                      )}
                      {primaryPresets.map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.label_tr}
                        </option>
                      ))}
                    </Select>
                  </div>
                )}
              </div>
            ) : (
              <div className="space-y-3 rounded-lg border border-border bg-elevated/35 p-3.5">
                <p className="text-xs font-medium text-foreground">
                  Reels Giydirme Varsayılanları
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

            {/* Art Direction TR */}
            <div className="space-y-1.5">
              <label htmlFor="wizard-art-dir-tr" className="text-xs font-medium text-foreground">
                Sanat Yönetmenliği Tarifi
              </label>
              <Textarea
                id="wizard-art-dir-tr"
                rows={2}
                value={recipe.art_direction_tr}
                disabled={busy}
                maxLength={1200}
                onChange={(e) =>
                  setRecipe({ ...recipe, art_direction_tr: e.target.value })
                }
              />
            </div>

            {/* Dynamic Form Fields Editor */}
            <div className="space-y-3 rounded-lg border border-border bg-elevated/35 p-3.5">
              <div className="flex items-center justify-between gap-2">
                <div>
                  <h3 className="text-xs font-medium text-foreground">
                    Değişken Kampanya Form Alanları ({recipe.fields.length}/12)
                  </h3>
                  <p className="text-[11px] text-muted-foreground">
                    Yeni Kampanya ekranında operatöre tek kez sorulacak alanları ekleyin veya düzenleyin.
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

              <div className="space-y-2.5">
                {recipe.fields.map((field, idx) => (
                  <div
                    key={`${idx}-${field.name}`}
                    className="space-y-2 rounded-md border border-border bg-surface p-3"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono text-[11px] text-muted-foreground">
                        #{idx + 1} · {field.name}
                      </span>
                      <div className="flex items-center gap-3">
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
                          className="inline-flex h-6 w-6 cursor-pointer items-center justify-center rounded border border-border text-muted-foreground hover:border-status-rose/40 hover:text-status-rose disabled:opacity-45"
                        >
                          <Trash2 className="h-3 w-3" />
                        </button>
                      </div>
                    </div>

                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                      <div className="space-y-1">
                        <label className="text-[10px] text-muted-foreground">
                          Alan Etiketi (TR)
                        </label>
                        <Input
                          value={field.label}
                          disabled={busy}
                          maxLength={80}
                          onChange={(e) =>
                            handleUpdateField(idx, { label: e.target.value })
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
                    </div>

                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-[1fr_100px]">
                      <div className="space-y-1">
                        <label className="text-[10px] text-muted-foreground">
                          Yardımcı Yer Tutucu (Placeholder)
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
          </div>

          {/* Right: Proof Preview & Single-Sentence Revision */}
          <aside className="space-y-3">
            <div className="rounded-lg border border-border bg-elevated/35 p-3 space-y-3">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-medium text-foreground">Örnek Prova</span>
                {proofSource && (
                  <Badge tone={proofSource === 'live_gemini' ? 'emerald' : 'neutral'}>
                    {PROOF_SOURCE_LABELS[proofSource] ?? proofSource}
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
                  <img
                    src={withCacheToken(previewUrl, previewToken) ?? previewUrl}
                    alt={`${name || 'Özel şablon'} örnek provası`}
                    className="h-full w-full object-cover"
                  />
                ) : (
                  <div className="flex h-full w-full flex-col items-center justify-center gap-1.5 p-3 text-center text-muted-foreground">
                    <ImageIcon className="h-5 w-5" />
                    <span className="text-[11px]">
                      Güncel reçeteyle prova görmek için aşağıdaki düğmeye tıklayın.
                    </span>
                  </div>
                )}
              </div>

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
  )
}
