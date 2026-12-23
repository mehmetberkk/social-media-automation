import { useEffect, useMemo, useState, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import {
  AlertCircle,
  Check,
  ChevronDown,
  ChevronUp,
  Image as ImageIcon,
  Layers,
  Loader2,
  Upload,
} from 'lucide-react'
import {
  api,
  ApiError,
  type ArtDirectionPreset,
  type BranchItem,
  type BranchMode,
  type CustomTemplateFieldSpec,
  type SharedFieldSpec,
  type StudioTemplate,
  type StyleReferenceItem,
} from '@/lib/api'
import {
  cn,
  formatAspectRatio,
  formatMediaTypeLabel,
  formatTemplateCardTitle,
  humanizeWarning,
} from '@/lib/utils'
import { useStudioDialog } from '@/components/StudioDialogProvider'
import { StyleReferencePicker } from '@/components/StyleReferencePicker'
import { Badge } from '@/components/ui/badge'
import { Button, buttonVariants } from '@/components/ui/button'
import { EmptyState } from '@/components/ui/empty-state'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { Separator } from '@/components/ui/separator'
import { Skeleton } from '@/components/ui/skeleton'
import { Textarea } from '@/components/ui/textarea'

const ENGINE_MODE_LABELS: Record<string, string> = {
  vision_layout: 'Akıllı Tuval',
  ai_full_art: 'Komple AI Afişi',
  structured_card: 'Yapılandırılmış Kart',
}

const HIGHLIGHT_LABELS: Record<string, string> = {
  none: 'Vurgusuz',
  red_strip: 'Kırmızı Şerit',
  yellow_strip: 'Sarı Şerit',
}

const FOOTER_STYLE_OPTIONS = [
  { value: 'centered_emblem', label: 'Ortalı Amblem (Önerilen)' },
  { value: 'minimal_transparent', label: 'Şeffaf Perde' },
  { value: 'floating_pill', label: 'Cam Şerit' },
  { value: 'solid_bar', label: 'Düz Bant' },
] as const

const BRAND_PALETTE_HEX = ['#001CA8', '#E30613', '#FFDE00', '#FFFFFF'] as const

function todayIsoDate(): string {
  const now = new Date()
  const y = now.getFullYear()
  const m = String(now.getMonth() + 1).padStart(2, '0')
  const d = String(now.getDate()).padStart(2, '0')
  return `${y}-${m}-${d}`
}

function buildDefaultSharedValues(template: StudioTemplate): Record<string, string | boolean> {
  const values: Record<string, string | boolean> = {}
  for (const field of template.shared_field_specs) {
    if (field.type === 'bool') {
      values[field.name] = Boolean(field.default)
    } else if (field.type === 'json') {
      if (field.default !== undefined && field.default !== null) {
        values[field.name] =
          typeof field.default === 'string'
            ? field.default
            : JSON.stringify(field.default, null, 2)
      } else {
        values[field.name] = ''
      }
    } else if (Array.isArray(field.default)) {
      values[field.name] = field.default.map((item) => String(item).trim()).filter(Boolean).join('\n')
    } else if (field.default !== undefined && field.default !== null) {
      values[field.name] = String(field.default)
    } else {
      values[field.name] = ''
    }
  }

  if (template.recipe) {
    const r = template.recipe
    if (r.format === 'POST') {
      values.engine_mode = String(values.engine_mode || r.engine_mode || 'vision_layout')
      values.agency_mode = String(
        values.agency_mode ||
          (r.engine_mode === 'ai_full_art' ? 'ai_full_art' : 'vision_layout'),
      )
      values.headline_highlight = String(
        values.headline_highlight || r.headline_highlight || 'none',
      )
      values.footer_style = String(values.footer_style || r.footer_style || 'centered_emblem')
      if (values.lock_brand_palette === undefined) {
        values.lock_brand_palette = r.lock_brand_palette !== false
      }
      values.art_preset = String(values.art_preset || r.art_preset || 'royal_blue_doodle')
    } else if (r.format === 'REELS' && r.overlay_defaults) {
      values.overlay_style = String(
        values.overlay_style || r.overlay_defaults.overlay_style || 'top_title_and_bottom',
      )
      if (values.include_outro === undefined) {
        values.include_outro = r.overlay_defaults.include_outro !== false
      }
      if (values.keep_original_audio === undefined) {
        values.keep_original_audio = r.overlay_defaults.keep_original_audio !== false
      }
      if (values.auto_hide_top_title === undefined) {
        values.auto_hide_top_title = r.overlay_defaults.auto_hide_top_title !== false
      }
    }
  }

  return values
}

function extractValidStyleRefIds(
  template: StudioTemplate,
  validRefIds: Set<string>,
): string[] {
  let rawIds: string[] = []
  if (Array.isArray(template.recipe?.style_reference_ids)) {
    rawIds = template.recipe.style_reference_ids
      .map((id) => String(id ?? '').trim())
      .filter(Boolean)
  } else {
    const refSpec = template.shared_field_specs.find(
      (f) => f.name === 'style_reference_ids',
    )
    if (typeof refSpec?.default === 'string' && refSpec.default.trim()) {
      rawIds = refSpec.default
        .split(',')
        .map((id) => id.trim())
        .filter(Boolean)
    }
  }

  const filtered: string[] = []
  for (const id of rawIds) {
    if (validRefIds.has(id) && !filtered.includes(id)) {
      filtered.push(id)
    }
    if (filtered.length >= 3) break
  }
  return filtered
}

export function NewCampaignPage() {
  const { notify } = useStudioDialog()
  const navigate = useNavigate()

  const [templates, setTemplates] = useState<StudioTemplate[]>([])
  const [branches, setBranches] = useState<BranchItem[]>([])
  const [agencyPresets, setAgencyPresets] = useState<ArtDirectionPreset[]>([])
  const [styleRefs, setStyleRefs] = useState<StyleReferenceItem[]>([])
  const [selectedStyleRefIds, setSelectedStyleRefIds] = useState<string[]>([])
  const [designSettingsOpen, setDesignSettingsOpen] = useState(false)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)

  const [selectedCode, setSelectedCode] = useState<string>('')
  const [targetDate, setTargetDate] = useState<string>(() => todayIsoDate())
  const [branchMode, setBranchMode] = useState<BranchMode>('logo_only')
  const [sharedValues, setSharedValues] = useState<Record<string, string | boolean>>({})
  const [singleFiles, setSingleFiles] = useState<Record<string, File | null>>({})
  const [multiFiles, setMultiFiles] = useState<Record<string, File[]>>({})
  const [selectedBranchIds, setSelectedBranchIds] = useState<number[]>([])
  const [autoRender, setAutoRender] = useState(false)

  const [submitting, setSubmitting] = useState(false)
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({})

  useEffect(() => {
    let active = true
    const loadInitial = async () => {
      setLoading(true)
      setLoadError(null)
      try {
        const [tplRes, brRes, presetRes, refRes] = await Promise.all([
          api.listTemplates(),
          api.listBranches(),
          api.listAgencyPresets().catch(() => ({ presets: [] as ArtDirectionPreset[] })),
          api.listStyleReferences().catch(() => ({ references: [] as StyleReferenceItem[], count: 0 })),
        ])
        if (!active) return

        // Only active & selectable non-deleted templates — Template Approval Gate is never shown here
        const activeTemplates = tplRes.templates.filter(
          (t) => t.is_active && t.is_selectable && !t.is_deleted,
        )
        const activeBranches = brRes.branches.filter((b) => b.is_active)
        const loadedRefs = refRes.references ?? []
        const validRefIds = new Set(loadedRefs.map((r) => r.id))

        setTemplates(activeTemplates)
        setBranches(activeBranches)
        setAgencyPresets(presetRes.presets ?? [])
        setStyleRefs(loadedRefs)

        if (activeTemplates.length > 0) {
          const first = activeTemplates[0]
          setSelectedCode(first.code)
          setSharedValues(buildDefaultSharedValues(first))
          setSelectedStyleRefIds(extractValidStyleRefIds(first, validRefIds))
        }
        setSelectedBranchIds(activeBranches.map((b) => b.id))
      } catch (err) {
        if (!active) return
        setLoadError(
          err instanceof ApiError ? err.message : 'Kampanya verileri yüklenemedi.',
        )
      } finally {
        if (active) setLoading(false)
      }
    }

    void loadInitial()
    return () => {
      active = false
    }
  }, [])

  const selectedTemplate = useMemo(
    () => templates.find((t) => t.code === selectedCode) ?? null,
    [templates, selectedCode],
  )

  const selectedBranches = useMemo(
    () => branches.filter((b) => selectedBranchIds.includes(b.id)),
    [branches, selectedBranchIds],
  )

  const recipeFieldByName = useMemo(() => {
    const map = new Map<string, CustomTemplateFieldSpec>()
    for (const rf of selectedTemplate?.recipe?.fields ?? []) {
      map.set(rf.name, rf)
      map.set(`shared_${rf.name}`, rf)
    }
    return map
  }, [selectedTemplate])

  const isAgencyPosterPanel =
    selectedTemplate?.code === 'agency_poster_post' ||
    selectedTemplate?.render_engine === 'AgencyPosterPost'

  const isCustomAgencyPosterPanel =
    isAgencyPosterPanel &&
    (selectedTemplate?.origin === 'custom' ||
      Boolean(
        selectedTemplate?.shared_field_specs.some(
          (f) => f.name === 'engine_mode' || f.name === 'headline_highlight',
        ),
      ))

  const validRefIdSet = useMemo(
    () => new Set(styleRefs.map((r) => r.id)),
    [styleRefs],
  )

  const currentEngineMode = isCustomAgencyPosterPanel
    ? String(
        sharedValues.engine_mode ?? sharedValues.agency_mode ?? 'vision_layout',
      )
    : String(sharedValues.agency_mode ?? 'vision_layout')
  const currentHeadlineHighlight = String(
    sharedValues.headline_highlight ?? 'none',
  )
  const currentArtPreset = String(
    sharedValues.art_preset ?? 'royal_blue_doodle',
  )
  const currentLockBrandPalette = sharedValues.lock_brand_palette !== false
  const currentFooterStyle = String(
    sharedValues.footer_style ?? 'centered_emblem',
  )

  const currentValidStyleRefIds = useMemo(
    () => selectedStyleRefIds.filter((id) => validRefIdSet.has(id)),
    [selectedStyleRefIds, validRefIdSet],
  )

  const primaryAgencyPresets = useMemo(
    () => agencyPresets.filter((preset) => preset.is_primary !== false),
    [agencyPresets],
  )

  const selectableArtPresets = useMemo(() => {
    if (primaryAgencyPresets.some((p) => p.id === currentArtPreset)) {
      return primaryAgencyPresets
    }
    const matched = agencyPresets.find((p) => p.id === currentArtPreset)
    return matched ? [...primaryAgencyPresets, matched] : primaryAgencyPresets
  }, [primaryAgencyPresets, agencyPresets, currentArtPreset])

  const defaultDesignValues = useMemo(() => {
    if (!selectedTemplate) return null
    const defaults = buildDefaultSharedValues(selectedTemplate)
    return {
      engineMode: isCustomAgencyPosterPanel
        ? String(defaults.engine_mode ?? defaults.agency_mode ?? 'vision_layout')
        : String(defaults.agency_mode ?? 'vision_layout'),
      headlineHighlight: String(defaults.headline_highlight ?? 'none'),
      artPreset: String(defaults.art_preset ?? 'royal_blue_doodle'),
      lockBrandPalette: defaults.lock_brand_palette !== false,
      footerStyle: String(defaults.footer_style ?? 'centered_emblem'),
      styleRefIds: extractValidStyleRefIds(selectedTemplate, validRefIdSet),
    }
  }, [selectedTemplate, validRefIdSet, isCustomAgencyPosterPanel])

  const isDesignCustomized = useMemo(() => {
    if (!defaultDesignValues) return false
    if (currentEngineMode !== defaultDesignValues.engineMode) return true
    if (
      isCustomAgencyPosterPanel &&
      currentHeadlineHighlight !== defaultDesignValues.headlineHighlight
    ) {
      return true
    }
    if (currentArtPreset !== defaultDesignValues.artPreset) return true
    if (currentLockBrandPalette !== defaultDesignValues.lockBrandPalette) {
      return true
    }
    if (currentFooterStyle !== defaultDesignValues.footerStyle) return true
    if (
      currentValidStyleRefIds.length !== defaultDesignValues.styleRefIds.length
    ) {
      return true
    }
    return currentValidStyleRefIds.some(
      (id, idx) => id !== defaultDesignValues.styleRefIds[idx],
    )
  }, [
    defaultDesignValues,
    currentEngineMode,
    isCustomAgencyPosterPanel,
    currentHeadlineHighlight,
    currentArtPreset,
    currentLockBrandPalette,
    currentFooterStyle,
    currentValidStyleRefIds,
  ])

  const designSummaryText = useMemo(() => {
    const parts: string[] = [
      ENGINE_MODE_LABELS[currentEngineMode] ?? currentEngineMode,
    ]
    if (isCustomAgencyPosterPanel) {
      parts.push(
        HIGHLIGHT_LABELS[currentHeadlineHighlight] ?? currentHeadlineHighlight,
      )
    }
    const presetLabel = agencyPresets.find(
      (p) => p.id === currentArtPreset,
    )?.label_tr
    if (presetLabel) {
      parts.push(presetLabel)
    }
    parts.push(`Renk Kilidi: ${currentLockBrandPalette ? 'Açık' : 'Kapalı'}`)
    parts.push(
      currentValidStyleRefIds.length > 0
        ? `${currentValidStyleRefIds.length} Referans`
        : 'Oto Referans',
    )
    return parts.join(' · ')
  }, [
    currentEngineMode,
    isCustomAgencyPosterPanel,
    currentHeadlineHighlight,
    agencyPresets,
    currentArtPreset,
    currentLockBrandPalette,
    currentValidStyleRefIds.length,
  ])

  const visibleSharedFields = useMemo(() => {
    if (!selectedTemplate) return []
    return selectedTemplate.shared_field_specs.filter(
      (field) =>
        !(
          isAgencyPosterPanel &&
          (field.name === 'engine_mode' ||
            field.name === 'agency_mode' ||
            field.name === 'headline_highlight' ||
            field.name === 'art_preset' ||
            field.name === 'footer_style' ||
            field.name === 'lock_brand_palette' ||
            field.name === 'style_reference_ids')
        ),
    )
  }, [selectedTemplate, isAgencyPosterPanel])

  const handleSelectTemplate = (tpl: StudioTemplate) => {
    setSelectedCode(tpl.code)
    setSharedValues(buildDefaultSharedValues(tpl))
    setSelectedStyleRefIds(extractValidStyleRefIds(tpl, validRefIdSet))
    setSingleFiles({})
    setMultiFiles({})
    setFieldErrors({})
  }

  const toggleBranch = (id: number) => {
    setSelectedBranchIds((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id],
    )
  }

  const toggleStyleRef = (refId: string) => {
    if (!selectedStyleRefIds.includes(refId) && selectedStyleRefIds.length >= 3) {
      void notify({
        title: 'Seçim limiti',
        description: 'En fazla 3 stil referansı seçebilirsiniz.',
        tone: 'warning',
      })
      return
    }
    setSelectedStyleRefIds((prev) =>
      prev.includes(refId) ? prev.filter((id) => id !== refId) : [...prev, refId],
    )
  }

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault()
    if (!selectedTemplate) return

    setFieldErrors({})

    if (selectedBranchIds.length === 0) {
      await notify({
        title: 'Hedef şube seçilmedi',
        description: 'En az bir hedef şube seçmelisiniz.',
        tone: 'warning',
      })
      return
    }

    const validRefIds = new Set(styleRefs.map((r) => r.id))
    const cleanedSelectedStyleRefs = selectedStyleRefIds.filter((id) =>
      validRefIds.has(id),
    )

    const formData = new FormData()
    formData.append('concept_code', selectedTemplate.code)
    formData.append('target_date', targetDate)
    formData.append('branch_mode', branchMode)
    formData.append('auto_render', autoRender ? 'true' : 'false')
    for (const id of selectedBranchIds) {
      formData.append('branch_ids', String(id))
    }

    let firstListValueForBulletFallback = ''
    for (const field of selectedTemplate.shared_field_specs) {
      const textKey = `shared__${field.name}`
      if (field.type === 'bool') {
        formData.append(textKey, sharedValues[field.name] ? 'true' : 'false')
      } else if (field.type === 'asset_path') {
        const file = singleFiles[field.name]
        if (file) {
          formData.append(`shared_file__${field.name}`, file)
        } else {
          const val = String(sharedValues[field.name] ?? '').trim()
          if (val) formData.append(textKey, val)
        }
      } else if (field.type === 'asset_list') {
        const files = multiFiles[field.name] ?? []
        for (const f of files) {
          formData.append(`shared_files__${field.name}`, f)
        }
        const rawText = String(sharedValues[field.name] ?? '').trim()
        if (rawText) formData.append(textKey, rawText)
      } else if (field.name === 'style_reference_ids') {
        formData.append(textKey, cleanedSelectedStyleRefs.join(','))
      } else {
        const strVal = String(sharedValues[field.name] ?? '')
        formData.append(textKey, strVal)
        if (
          !firstListValueForBulletFallback &&
          recipeFieldByName.get(field.name)?.type === 'list' &&
          strVal.trim()
        ) {
          firstListValueForBulletFallback = strVal
        }
      }
    }

    if (
      firstListValueForBulletFallback &&
      !selectedTemplate.shared_field_specs.some((f) => f.name === 'bullet_list')
    ) {
      formData.append('shared__bullet_list', firstListValueForBulletFallback)
    }

    setSubmitting(true)
    try {
      const res = await api.createBatch(formData)
      navigate(`/studio/batches/${res.batch_id}`)
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.fieldErrors) {
          setFieldErrors(err.fieldErrors)
        }
        await notify({
          title: 'Kampanya oluşturulamadı',
          description: humanizeWarning(err.message),
          tone: 'error',
        })
      } else {
        await notify({
          title: 'Kampanya oluşturulamadı',
          description: 'Varyasyonlar üretilirken beklenmeyen bir hata oluştu.',
          tone: 'error',
        })
      }
    } finally {
      setSubmitting(false)
    }
  }

  const renderSharedField = (field: SharedFieldSpec) => {
    const fieldErrorKey = `shared__${field.name}`
    const fieldErr = fieldErrors[fieldErrorKey]
    const value = sharedValues[field.name]
    const recipeField = recipeFieldByName.get(field.name)
    const isListField = recipeField?.type === 'list'
    const isWideField =
      field.type === 'textarea' ||
      field.type === 'json' ||
      field.type === 'asset_path' ||
      field.type === 'asset_list' ||
      isListField
    const listLineCount = isListField
      ? String(value ?? '')
          .split(/\r?\n/)
          .map((l) => l.trim())
          .filter(Boolean).length
      : 0

    return (
      <div
        key={field.name}
        className={cn('space-y-1.5', isWideField && 'sm:col-span-2')}
      >
        <div className="flex items-center justify-between gap-2">
          <label
            htmlFor={`field-${field.name}`}
            className="text-xs font-medium text-foreground"
          >
            {field.label}
            {field.required && <span className="ml-1 text-status-rose">*</span>}
          </label>
          <div className="flex items-center gap-2">
            {isListField && (
              <span className="rounded bg-elevated px-1.5 py-0.5 font-mono text-[10px] tabular-nums text-muted-foreground">
                {listLineCount} madde
              </span>
            )}
            {field.max_chars && (
              <span className="font-mono text-[11px] tabular-nums text-muted-foreground">
                {String(value ?? '').length}/{field.max_chars}
              </span>
            )}
          </div>
        </div>

        {field.type === 'bool' ? (
          <label className="inline-flex cursor-pointer items-center gap-2.5 rounded-md border border-border bg-elevated px-3 py-2 text-xs text-foreground">
            <input
              id={`field-${field.name}`}
              type="checkbox"
              checked={Boolean(value)}
              onChange={(e) =>
                setSharedValues((prev) => ({ ...prev, [field.name]: e.target.checked }))
              }
              className="h-3.5 w-3.5 accent-foreground"
            />
            <span>Etkinleştir</span>
          </label>
        ) : field.type === 'select' && field.options?.length ? (
          <Select
            id={`field-${field.name}`}
            value={String(value ?? '')}
            onChange={(e) =>
              setSharedValues((prev) => ({ ...prev, [field.name]: e.target.value }))
            }
          >
            {!field.required && <option value="">Seçiniz</option>}
            {field.options.map((opt) => {
              const labelMap: Record<string, string> = {
                minimal_bottom: 'Sade Alt Giydirme (minimal_bottom)',
                top_title_and_bottom: 'Üst Başlık + Alt Giydirme (top_title_and_bottom)',
                frame_band: 'İnce Çerçeve Bandı (frame_band)',
                vision_layout: 'Akıllı Serbest Tuval (Mod A)',
                ai_full_art: 'Komple AI Ajans Afişi (Mod B)',
                structured_card: 'Yapılandırılmış Kart',
                none: 'Vurgusuz',
                red_strip: 'Kırmızı Şerit',
                yellow_strip: 'Sarı Şerit',
                centered_emblem: 'Ortalı Amblem (Önerilen)',
                minimal_transparent: 'Şeffaf Alt Perde',
                floating_pill: 'Yarı Saydam Cam Şerit',
                solid_bar: 'Düz Kurumsal Bant',
              }
              const presetLabel =
                field.name === 'art_preset'
                  ? agencyPresets.find((p) => p.id === opt)?.label_tr
                  : undefined
              return (
                <option key={opt} value={opt}>
                  {presetLabel ?? labelMap[opt] ?? opt}
                </option>
              )
            })}
          </Select>
        ) : field.type === 'textarea' || field.type === 'json' || isListField ? (
          <Textarea
            id={`field-${field.name}`}
            value={String(value ?? '')}
            placeholder={
              field.placeholder ||
              (isListField ? 'Her satıra bir madde yazın' : '')
            }
            maxLength={field.max_chars ?? undefined}
            required={Boolean(field.required)}
            rows={isListField ? 4 : undefined}
            className={field.type === 'json' ? 'font-mono text-xs' : undefined}
            onChange={(e) =>
              setSharedValues((prev) => ({ ...prev, [field.name]: e.target.value }))
            }
          />
        ) : field.type === 'asset_path' ? (
          <div className="space-y-2">
            <label
              htmlFor={`file-${field.name}`}
              className="flex cursor-pointer items-center justify-between rounded-md border border-dashed border-border-strong bg-elevated px-3 py-2.5 text-xs text-muted-foreground hover:text-foreground"
            >
              <span className="flex items-center gap-2 truncate">
                <Upload className="h-3.5 w-3.5 shrink-0" />
                {singleFiles[field.name]
                  ? singleFiles[field.name]?.name
                  : field.name === 'source_video_path'
                    ? 'Ham video yükle (.mp4, .mov, .webm)'
                    : 'Dosya yükle (opsiyonel)'}
              </span>
              {singleFiles[field.name] && (
                <button
                  type="button"
                  onClick={(ev) => {
                    ev.preventDefault()
                    setSingleFiles((prev) => ({ ...prev, [field.name]: null }))
                  }}
                  className="ml-2 text-[11px] text-muted-foreground hover:text-foreground"
                >
                  Kaldır
                </button>
              )}
              <input
                id={`file-${field.name}`}
                type="file"
                accept={
                  field.name === 'source_video_path'
                    ? '.mp4,.mov,.webm,video/mp4,video/quicktime,video/webm'
                    : field.name === 'audio_path'
                      ? '.mp3,.wav,.aac,audio/*'
                      : 'image/*,video/*'
                }
                className="sr-only"
                onChange={(e) =>
                  setSingleFiles((prev) => ({
                    ...prev,
                    [field.name]: e.target.files?.[0] ?? null,
                  }))
                }
              />
            </label>
            {field.name === 'source_video_path' && (
              <p className="text-[11px] text-muted-foreground">
                Yüklenen video tüm seçili şubelere kendi logoları, telefon ve ilçeleriyle otomatik giydirilir (gerçek süre 3–90 sn arası algılanır).
              </p>
            )}
          </div>
        ) : field.type === 'asset_list' ? (
          <label
            htmlFor={`files-${field.name}`}
            className="flex cursor-pointer items-center justify-between rounded-md border border-dashed border-border-strong bg-elevated px-3 py-2.5 text-xs text-muted-foreground hover:text-foreground"
          >
            <span className="flex items-center gap-2 truncate">
              <Upload className="h-3.5 w-3.5 shrink-0" />
              {(multiFiles[field.name]?.length ?? 0) > 0
                ? `${multiFiles[field.name].length} dosya seçildi`
                : 'Birden fazla dosya seçin'}
            </span>
            <input
              id={`files-${field.name}`}
              type="file"
              multiple
              accept="image/*,video/*"
              className="sr-only"
              onChange={(e) =>
                setMultiFiles((prev) => ({
                  ...prev,
                  [field.name]: e.target.files ? Array.from(e.target.files) : [],
                }))
              }
            />
          </label>
        ) : (
          <Input
            id={`field-${field.name}`}
            type={
              field.type === 'date'
                ? 'date'
                : field.type === 'integer'
                  ? 'number'
                  : 'text'
            }
            value={String(value ?? '')}
            placeholder={field.placeholder ?? ''}
            maxLength={field.max_chars ?? undefined}
            required={Boolean(field.required)}
            onChange={(e) =>
              setSharedValues((prev) => ({ ...prev, [field.name]: e.target.value }))
            }
          />
        )}

        {isListField && (
          <p className="text-[11px] text-muted-foreground">
            Her satıra bir madde yazın; tüm şubeler için ortak kampanya bağlamı olarak kullanılır.
          </p>
        )}
        {field.help_text && (
          <p className="text-[11px] text-muted-foreground">{field.help_text}</p>
        )}
        {fieldErr && (
          <p className="text-[11px] text-status-rose">{humanizeWarning(fieldErr)}</p>
        )}
      </div>
    )
  }

  if (loading) {
    return (
      <div className="space-y-6">
        <Skeleton className="h-7 w-48" />
        <div className="grid grid-cols-1 gap-8 lg:grid-cols-[1fr_360px]">
          <div className="space-y-4">
            <Skeleton className="h-44 w-full" />
            <Skeleton className="h-56 w-full" />
          </div>
          <Skeleton className="aspect-[4/5] w-full" />
        </div>
      </div>
    )
  }

  if (loadError) {
    return (
      <EmptyState
        icon={<AlertCircle className="h-4 w-4" />}
        title="Kampanya ekranı yüklenemedi"
        description={loadError}
      />
    )
  }

  if (templates.length === 0) {
    return (
      <EmptyState
        icon={<Layers className="h-4 w-4" />}
        title="Kullanıma hazır aktif şablon bulunmuyor"
        description="Kampanya başlatmak için önce Şablonlar & Havuz ekranından en az bir şablonu onaylayıp aktifleştirin."
        action={
          <Link
            to="/studio/templates"
            className={buttonVariants({ variant: 'primary', size: 'md' })}
          >
            Şablonlara Git
          </Link>
        }
      />
    )
  }

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight text-foreground">
          Yeni Kampanya
        </h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Şablonu seçin, ortak kampanya bilgilerini girin ve seçili şubeler için varyasyonları üretin.
        </p>
      </div>

      <form
        onSubmit={handleSubmit}
        className="grid grid-cols-1 items-start gap-8 lg:grid-cols-[1fr_340px]"
      >
        {/* Left Column: Form */}
        <div className="space-y-7">
          {/* 1. Template Selection (Compact horizontal cards) */}
          <section className="space-y-3">
            <div className="flex items-center gap-2">
              <h2 className="text-sm font-medium tracking-tight text-foreground">
                1. Şablon Seçimi
              </h2>
              <span className="inline-flex h-5 min-w-5 items-center justify-center rounded-full bg-elevated px-1.5 font-mono text-[11px] tabular-nums text-muted-foreground">
                {templates.length}
              </span>
            </div>

            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
              {templates.map((tpl) => {
                const isSelected = tpl.code === selectedCode
                const displayTitle = formatTemplateCardTitle(tpl.name)
                const mediaTag =
                  tpl.media_type === 'REELS'
                    ? 'Reels'
                    : tpl.media_type === 'POST'
                      ? 'Post'
                      : formatMediaTypeLabel(tpl.media_type)
                const formatLabel = `${formatAspectRatio(tpl.width, tpl.height)} ${mediaTag}`

                return (
                  <button
                    key={tpl.code}
                    type="button"
                    title={tpl.name}
                    aria-pressed={isSelected}
                    onClick={() => handleSelectTemplate(tpl)}
                    className={cn(
                      'group flex cursor-pointer items-center gap-3 rounded-xl border p-2.5 text-left transition-colors duration-150',
                      isSelected
                        ? 'border-foreground bg-elevated'
                        : 'border-border bg-surface hover:border-border-strong hover:bg-elevated/40',
                    )}
                  >
                    {tpl.preview_url ? (
                      <img
                        src={tpl.preview_url}
                        alt={tpl.name}
                        className="h-14 w-11 shrink-0 rounded-lg bg-elevated object-cover"
                      />
                    ) : (
                      <div className="flex h-14 w-11 shrink-0 items-center justify-center rounded-lg bg-elevated text-muted-foreground">
                        <ImageIcon className="h-3.5 w-3.5" />
                      </div>
                    )}

                    <div className="min-w-0 flex-1 space-y-1">
                      <p className="line-clamp-2 text-xs font-medium leading-snug text-foreground">
                        {displayTitle}
                      </p>
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="text-[11px] tabular-nums text-zinc-400">
                          {formatLabel}
                        </span>
                        {tpl.origin === 'custom' && (
                          <Badge tone="ready" className="shrink-0 px-1.5 py-0 text-[10px]">
                            Özel
                          </Badge>
                        )}
                      </div>
                    </div>

                    {isSelected && (
                      <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-zinc-950/90 text-zinc-50 ring-1 ring-white/20">
                        <Check className="h-3 w-3" strokeWidth={2.5} />
                      </span>
                    )}
                  </button>
                )
              })}
            </div>
          </section>

          <Separator />

          {/* 2. Campaign Information */}
          <section className="space-y-4">
            <h2 className="text-sm font-medium tracking-tight text-foreground">
              2. Kampanya Bilgileri
            </h2>

            {/* Primary user-filled fields first: Target date + branch mode + dynamic fields */}
            <div className="space-y-4">
              <div className="flex flex-col gap-4 sm:flex-row sm:items-start">
                <div className="space-y-1.5 sm:w-[220px] sm:shrink-0">
                  <label
                    htmlFor="target-date"
                    className="text-xs font-medium text-foreground"
                  >
                    Hedef Yayın Tarihi <span className="text-status-rose">*</span>
                  </label>
                  <Input
                    id="target-date"
                    type="date"
                    required
                    value={targetDate}
                    onChange={(e) => setTargetDate(e.target.value)}
                    className="font-mono text-xs tabular-nums"
                  />
                  {fieldErrors.target_date && (
                    <p className="text-[11px] text-status-rose">{fieldErrors.target_date}</p>
                  )}
                </div>

                <div className="min-w-0 flex-1 space-y-1.5">
                  <p className="text-xs font-medium text-foreground">Şube Modu</p>
                  <div
                    role="group"
                    aria-label="Şube Modu"
                    className="inline-flex flex-wrap gap-1 rounded-lg bg-elevated/80 p-1"
                  >
                    {(
                      [
                        { value: 'logo_only', label: 'Sadece logo değişsin (Önerilen)' },
                        { value: 'branch_varied', label: 'Şubeye göre metin çeşitlendir' },
                      ] as const
                    ).map((opt) => {
                      const active = branchMode === opt.value
                      return (
                        <button
                          key={opt.value}
                          type="button"
                          aria-pressed={active}
                          onClick={() => setBranchMode(opt.value)}
                          className={cn(
                            'cursor-pointer rounded-md px-2.5 py-1 text-xs font-medium transition-colors',
                            active
                              ? 'bg-zinc-100 text-zinc-950 shadow-sm'
                              : 'text-zinc-400 hover:text-zinc-100',
                          )}
                        >
                          {opt.label}
                        </button>
                      )
                    })}
                  </div>
                  {branchMode === 'logo_only' && (
                    <p className="text-[11px] text-muted-foreground">
                      1 ana metin ve 1 ana görsel üretilir; her şubeye yalnızca kendi logosu basılır.
                    </p>
                  )}
                  {fieldErrors.branch_mode && (
                    <p className="text-[11px] text-status-rose">{fieldErrors.branch_mode}</p>
                  )}
                </div>
              </div>

              {visibleSharedFields.length > 0 && (
                <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                  {visibleSharedFields.map((field) => renderSharedField(field))}
                </div>
              )}
            </div>

            {/* Collapsed-by-default Design & Style Settings accordion */}
            {isAgencyPosterPanel && (
              <div className="overflow-hidden rounded-xl border border-border bg-surface">
                <button
                  type="button"
                  aria-expanded={designSettingsOpen}
                  aria-controls="design-settings-panel"
                  onClick={() => setDesignSettingsOpen((prev) => !prev)}
                  className="flex w-full cursor-pointer items-center justify-between gap-4 px-4 py-3 text-left transition-colors hover:bg-elevated/40"
                >
                  <div className="min-w-0 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-xs font-medium text-foreground">
                        Tasarım &amp; Stil Ayarları
                      </span>
                      <span
                        className={cn(
                          'rounded-full px-2 py-0.5 text-[10px] font-medium',
                          isDesignCustomized
                            ? 'bg-emerald-500/15 text-emerald-300'
                            : 'bg-elevated text-zinc-400',
                        )}
                      >
                        {isDesignCustomized ? 'Özelleştirildi' : 'Şablon varsayılanı'}
                      </span>
                    </div>
                    {!designSettingsOpen && (
                      <p className="truncate text-xs text-zinc-400">
                        {designSummaryText}
                      </p>
                    )}
                  </div>

                  <span className="inline-flex shrink-0 items-center gap-1 rounded-md px-2 py-1 text-xs font-medium text-foreground">
                    <span>{designSettingsOpen ? 'Gizle' : 'Özelleştir'}</span>
                    {designSettingsOpen ? (
                      <ChevronUp className="h-3.5 w-3.5 text-zinc-400" />
                    ) : (
                      <ChevronDown className="h-3.5 w-3.5 text-zinc-400" />
                    )}
                  </span>
                </button>

                {designSettingsOpen && (
                  <div
                    id="design-settings-panel"
                    className="space-y-4 border-t border-border/80 px-4 py-4"
                  >
                    {/* Compact segmented controls: Engine Mode + Headline Highlight */}
                    <div className="flex flex-wrap items-start justify-between gap-4">
                      <div className="space-y-1.5">
                        <p className="text-xs font-medium text-foreground">Üretim Modu</p>
                        <div className="inline-flex flex-wrap gap-1 rounded-lg bg-elevated/80 p-1">
                          {(
                            [
                              { value: 'vision_layout', label: 'Akıllı Tuval' },
                              { value: 'ai_full_art', label: 'Komple AI Afişi' },
                              ...(isCustomAgencyPosterPanel
                                ? [{ value: 'structured_card', label: 'Yapılandırılmış Kart' }]
                                : []),
                            ] as const
                          ).map((mode) => {
                            const active = currentEngineMode === mode.value
                            return (
                              <button
                                key={mode.value}
                                type="button"
                                aria-pressed={active}
                                onClick={() =>
                                  setSharedValues((prev) => ({
                                    ...prev,
                                    engine_mode: mode.value,
                                    agency_mode:
                                      mode.value === 'ai_full_art'
                                        ? 'ai_full_art'
                                        : 'vision_layout',
                                  }))
                                }
                                className={cn(
                                  'cursor-pointer rounded-md px-2.5 py-1 text-xs font-medium transition-colors',
                                  active
                                    ? 'bg-zinc-100 text-zinc-950 shadow-sm'
                                    : 'text-zinc-400 hover:text-zinc-100',
                                )}
                              >
                                {mode.label}
                              </button>
                            )
                          })}
                        </div>
                      </div>

                      {isCustomAgencyPosterPanel && (
                        <div className="space-y-1.5">
                          <p className="text-xs font-medium text-foreground">Başlık Vurgusu</p>
                          <div className="inline-flex flex-wrap gap-1 rounded-lg bg-elevated/80 p-1">
                            {(
                              [
                                { value: 'none', label: 'Vurgusuz', swatchClass: 'bg-zinc-600' },
                                {
                                  value: 'red_strip',
                                  label: 'Kırmızı Şerit',
                                  swatchClass: 'bg-[#E30613]',
                                },
                                {
                                  value: 'yellow_strip',
                                  label: 'Sarı Şerit',
                                  swatchClass: 'bg-[#FFDE00]',
                                },
                              ] as const
                            ).map((opt) => {
                              const active = currentHeadlineHighlight === opt.value
                              return (
                                <button
                                  key={opt.value}
                                  type="button"
                                  aria-pressed={active}
                                  onClick={() =>
                                    setSharedValues((prev) => ({
                                      ...prev,
                                      headline_highlight: opt.value,
                                    }))
                                  }
                                  className={cn(
                                    'inline-flex cursor-pointer items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium transition-colors',
                                    active
                                      ? 'bg-zinc-100 text-zinc-950 shadow-sm'
                                      : 'text-zinc-400 hover:text-zinc-100',
                                  )}
                                >
                                  <span
                                    className={cn(
                                      'h-2 w-2 shrink-0 rounded-full',
                                      opt.swatchClass,
                                    )}
                                    aria-hidden="true"
                                  />
                                  <span>{opt.label}</span>
                                </button>
                              )
                            })}
                          </div>
                        </div>
                      )}
                    </div>

                    {/* 2-column compact selects: Art Preset + Footer Style */}
                    <div
                      className={cn(
                        'grid grid-cols-1 gap-3',
                        selectableArtPresets.length > 0 && 'sm:grid-cols-2',
                      )}
                    >
                      {selectableArtPresets.length > 0 && (
                        <div className="space-y-1.5">
                          <label
                            htmlFor="design-art-preset"
                            className="text-xs font-medium text-foreground"
                          >
                            Sanat Stili
                          </label>
                          <Select
                            id="design-art-preset"
                            value={currentArtPreset}
                            onChange={(e) => {
                              const nextPresetId = e.target.value
                              const matched = agencyPresets.find((p) => p.id === nextPresetId)
                              setSharedValues((prev) => ({
                                ...prev,
                                art_preset: nextPresetId,
                                footer_style:
                                  matched?.recommended_footer_style ?? 'centered_emblem',
                              }))
                            }}
                          >
                            {selectableArtPresets.map((preset) => (
                              <option key={preset.id} value={preset.id}>
                                {preset.label_tr}
                              </option>
                            ))}
                          </Select>
                        </div>
                      )}

                      <div className="space-y-1.5">
                        <label
                          htmlFor="design-footer-style"
                          className="text-xs font-medium text-foreground"
                        >
                          Alt İmza Stili
                        </label>
                        <Select
                          id="design-footer-style"
                          value={currentFooterStyle}
                          onChange={(e) =>
                            setSharedValues((prev) => ({
                              ...prev,
                              footer_style: e.target.value,
                            }))
                          }
                        >
                          {FOOTER_STYLE_OPTIONS.map((opt) => (
                            <option key={opt.value} value={opt.value}>
                              {opt.label}
                            </option>
                          ))}
                        </Select>
                      </div>
                    </div>

                    {/* Single-line Brand Palette Lock switch + 4 color dots */}
                    <div className="flex items-center justify-between gap-3 border-t border-border/70 pt-3.5">
                      <div className="flex items-center gap-2.5">
                        <span className="text-xs font-medium text-foreground">
                          Marka Renk Kilidi
                        </span>
                        <div
                          className="flex items-center gap-1"
                          aria-label="Kurumsal renk paleti"
                        >
                          {BRAND_PALETTE_HEX.map((hex) => (
                            <span
                              key={hex}
                              title={hex}
                              className="h-3 w-3 rounded-full ring-1 ring-white/15"
                              style={{ backgroundColor: hex }}
                            />
                          ))}
                        </div>
                      </div>

                      <button
                        type="button"
                        role="switch"
                        aria-checked={currentLockBrandPalette}
                        aria-label="Marka Renk Kilidi"
                        onClick={() =>
                          setSharedValues((prev) => ({
                            ...prev,
                            lock_brand_palette: !currentLockBrandPalette,
                          }))
                        }
                        className="inline-flex cursor-pointer items-center gap-2 text-xs font-medium"
                      >
                        <span className="text-zinc-400">
                          {currentLockBrandPalette ? 'Açık' : 'Kapalı'}
                        </span>
                        <span
                          className={cn(
                            'relative inline-flex h-5 w-9 shrink-0 items-center rounded-full transition-colors',
                            currentLockBrandPalette ? 'bg-zinc-100' : 'bg-zinc-700',
                          )}
                        >
                          <span
                            className={cn(
                              'inline-block h-3.5 w-3.5 rounded-full transition-transform',
                              currentLockBrandPalette
                                ? 'translate-x-[18px] bg-zinc-950'
                                : 'translate-x-[3px] bg-zinc-300',
                            )}
                          />
                        </span>
                      </button>
                    </div>

                    {/* Compact modal-only Style References picker */}
                    <StyleReferencePicker
                      mode="compact"
                      references={styleRefs}
                      selectedIds={selectedStyleRefIds}
                      maxSelected={3}
                      onToggle={toggleStyleRef}
                      onClear={() => setSelectedStyleRefIds([])}
                      title="Stil Referansları"
                      countLabel="Seçili preset için oto 2"
                      className="border-t border-border/70 pt-3.5"
                    />
                  </div>
                )}
              </div>
            )}
          </section>

          <Separator />

          {/* 3. Target Branches */}
          <section className="space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-medium tracking-tight text-foreground">
                3. Hedef Şubeler
              </h2>
              <div className="flex items-center gap-1.5">
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => setSelectedBranchIds(branches.map((b) => b.id))}
                >
                  Tümünü Seç
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => setSelectedBranchIds([])}
                >
                  Temizle
                </Button>
              </div>
            </div>

            {branches.length === 0 ? (
              <p className="rounded-xl border border-border bg-surface p-4 text-xs text-muted-foreground">
                Aktif şube bulunamadı. Şubeler ekranından en az bir şubeyi aktifleştirin.
              </p>
            ) : (
              <div className="divide-y divide-border/70 overflow-hidden rounded-xl border border-border bg-surface">
                {branches.map((branch) => {
                  const checked = selectedBranchIds.includes(branch.id)
                  const cleanedWarnings = branch.warnings.map(humanizeWarning)
                  return (
                    <label
                      key={branch.id}
                      className={cn(
                        'flex cursor-pointer items-start gap-3 px-3.5 py-2.5 transition-colors duration-150',
                        checked ? 'bg-elevated/55' : 'hover:bg-elevated/30',
                      )}
                    >
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => toggleBranch(branch.id)}
                        className="mt-0.5 h-4 w-4 shrink-0 accent-foreground"
                      />
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                          <span className="text-sm font-medium text-foreground">
                            {branch.display_name}
                          </span>
                          <span className="font-mono text-xs text-muted-foreground">
                            {branch.handle}
                          </span>
                          <span className="text-xs text-muted-foreground">
                            · {branch.city}
                            {branch.district ? ` / ${branch.district}` : ''}
                          </span>
                        </div>
                        {cleanedWarnings.length > 0 && (
                          <p className="mt-1 text-[11px] leading-relaxed text-status-amber">
                            Eksik marka bilgisi: {cleanedWarnings.join(' · ')}
                          </p>
                        )}
                      </div>
                    </label>
                  )
                })}
              </div>
            )}

            {fieldErrors.branch_ids && (
              <p className="text-xs text-status-rose">
                {humanizeWarning(fieldErrors.branch_ids)}
              </p>
            )}
          </section>

          {/* Optional Auto-Render Toggle + Single Primary Filled Button */}
          <div className="space-y-3 pt-1">
            <label className="flex cursor-pointer select-none items-center gap-2.5 rounded-lg border border-border bg-surface px-3.5 py-2.5 text-xs text-foreground transition-colors hover:bg-elevated/40">
              <input
                type="checkbox"
                checked={autoRender}
                onChange={(e) => setAutoRender(e.target.checked)}
                className="h-4 w-4 shrink-0 accent-foreground"
              />
              <span className="font-medium">Metinler hazır olunca otomatik render başlat</span>
            </label>

            <div className="flex items-center justify-end gap-3">
              <Link
                to="/studio"
                className={buttonVariants({ variant: 'ghost', size: 'md' })}
              >
                Vazgeç
              </Link>
              <Button
                type="submit"
                variant="primary"
                size="lg"
                disabled={submitting || !selectedTemplate || selectedBranchIds.length === 0}
              >
                {submitting && <Loader2 className="h-4 w-4 animate-spin" />}
                {submitting
                  ? autoRender
                    ? 'Üretiliyor ve Render Başlatılıyor...'
                    : 'Varyasyonlar Üretiliyor...'
                  : 'Varyasyonları Üret'}
              </Button>
            </div>
          </div>
        </div>

        {/* Right Column: Sticky Preview Panel (only large preview on screen) */}
        <aside className="space-y-4 rounded-xl border border-border bg-surface p-4 lg:sticky lg:top-7">
          <div
            className={cn(
              'w-full overflow-hidden rounded-lg bg-elevated',
              selectedTemplate?.media_type === 'REELS'
                ? 'aspect-[9/16] max-h-[480px]'
                : 'aspect-[4/5]',
            )}
          >
            {selectedTemplate?.preview_url ? (
              <img
                src={selectedTemplate.preview_url}
                alt={selectedTemplate.name}
                className="h-full w-full object-cover"
              />
            ) : (
              <div className="flex h-full w-full flex-col items-center justify-center gap-2 text-subtle-foreground">
                <ImageIcon className="h-6 w-6" />
                <span className="text-xs">Şablon Önizlemesi</span>
              </div>
            )}
          </div>

          {selectedTemplate && (
            <div className="space-y-3">
              <div>
                <h3
                  className="text-sm font-medium tracking-tight text-foreground"
                  title={selectedTemplate.name}
                >
                  {formatTemplateCardTitle(selectedTemplate.name)}
                </h3>
                {selectedTemplate.description && (
                  <p className="mt-1 line-clamp-3 text-xs leading-relaxed text-muted-foreground">
                    {selectedTemplate.description}
                  </p>
                )}
              </div>

              <Separator />

              <dl className="space-y-2 text-xs">
                <div className="flex items-center justify-between gap-2">
                  <dt className="text-muted-foreground">Format</dt>
                  <dd className="font-mono tabular-nums text-foreground">
                    {selectedTemplate.width}×{selectedTemplate.height} ·{' '}
                    {formatAspectRatio(selectedTemplate.width, selectedTemplate.height)}
                  </dd>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <dt className="text-muted-foreground">Yerel Havuz</dt>
                  <dd className="tabular-nums text-foreground">
                    {selectedTemplate.pool_count} adet hazır tasarım
                  </dd>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <dt className="text-muted-foreground">Şube Modu</dt>
                  <dd className="tabular-nums text-foreground">
                    {branchMode === 'logo_only' ? 'Sadece logo' : 'Şubeye göre çeşitlendir'}
                  </dd>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <dt className="text-muted-foreground">Seçili Şubeler</dt>
                  <dd className="font-mono tabular-nums text-foreground">
                    {selectedBranches.length} / {branches.length}
                  </dd>
                </div>
              </dl>

              {selectedBranches.length > 0 && (
                <div
                  className="flex flex-wrap gap-1.5 pt-0.5"
                  title={selectedBranches.map((b) => b.display_name).join(', ')}
                >
                  {selectedBranches.slice(0, 4).map((branch) => (
                    <span
                      key={branch.id}
                      className="max-w-[140px] truncate rounded-md bg-elevated px-2 py-0.5 text-[11px] text-zinc-400"
                    >
                      {branch.display_name}
                    </span>
                  ))}
                  {selectedBranches.length > 4 && (
                    <span className="rounded-md bg-elevated px-2 py-0.5 font-mono text-[11px] tabular-nums text-zinc-400">
                      +{selectedBranches.length - 4} diğer
                    </span>
                  )}
                </div>
              )}
            </div>
          )}
        </aside>
      </form>
    </div>
  )
}
