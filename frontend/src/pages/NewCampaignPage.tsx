import { useEffect, useMemo, useState, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import {
  AlertCircle,
  Check,
  Image as ImageIcon,
  Layers,
  Loader2,
  Trash2,
  Upload,
} from 'lucide-react'
import {
  api,
  ApiError,
  type ArtDirectionPreset,
  type BranchItem,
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
import { Button, buttonVariants } from '@/components/ui/button'
import { EmptyState } from '@/components/ui/empty-state'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { Separator } from '@/components/ui/separator'
import { Skeleton } from '@/components/ui/skeleton'
import { Textarea } from '@/components/ui/textarea'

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
    } else if (field.default !== undefined && field.default !== null) {
      values[field.name] = String(field.default)
    } else {
      values[field.name] = ''
    }
  }
  return values
}

export function NewCampaignPage() {
  const navigate = useNavigate()

  const [templates, setTemplates] = useState<StudioTemplate[]>([])
  const [branches, setBranches] = useState<BranchItem[]>([])
  const [agencyPresets, setAgencyPresets] = useState<ArtDirectionPreset[]>([])
  const [styleRefs, setStyleRefs] = useState<StyleReferenceItem[]>([])
  const [selectedStyleRefIds, setSelectedStyleRefIds] = useState<string[]>([])
  const [styleRefCategory, setStyleRefCategory] = useState<string>('all')
  const [styleRefBusy, setStyleRefBusy] = useState(false)
  const [styleRefError, setStyleRefError] = useState<string | null>(null)
  const [confirmDeleteStyleRefId, setConfirmDeleteStyleRefId] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)

  const [selectedCode, setSelectedCode] = useState<string>('')
  const [targetDate, setTargetDate] = useState<string>(() => todayIsoDate())
  const [sharedValues, setSharedValues] = useState<Record<string, string | boolean>>({})
  const [singleFiles, setSingleFiles] = useState<Record<string, File | null>>({})
  const [multiFiles, setMultiFiles] = useState<Record<string, File[]>>({})
  const [selectedBranchIds, setSelectedBranchIds] = useState<number[]>([])

  const [submitting, setSubmitting] = useState(false)
  const [submitError, setSubmitError] = useState<string | null>(null)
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

        setTemplates(activeTemplates)
        setBranches(activeBranches)
        setAgencyPresets(presetRes.presets ?? [])
        setStyleRefs(refRes.references ?? [])

        if (activeTemplates.length > 0) {
          const first = activeTemplates[0]
          setSelectedCode(first.code)
          setSharedValues(buildDefaultSharedValues(first))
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

  const handleSelectTemplate = (tpl: StudioTemplate) => {
    setSelectedCode(tpl.code)
    setSharedValues(buildDefaultSharedValues(tpl))
    setSingleFiles({})
    setMultiFiles({})
    setFieldErrors({})
    setSubmitError(null)
  }

  const toggleBranch = (id: number) => {
    setSelectedBranchIds((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id],
    )
  }

  const toggleStyleRef = (refId: string) => {
    setStyleRefError(null)
    setSelectedStyleRefIds((prev) => {
      if (prev.includes(refId)) {
        return prev.filter((id) => id !== refId)
      }
      if (prev.length >= 3) {
        setStyleRefError('En fazla 3 stil referansı seçebilirsiniz.')
        return prev
      }
      return [...prev, refId]
    })
  }

  const handleUploadStyleRef = async (file: File | null) => {
    if (!file) return
    setStyleRefBusy(true)
    setStyleRefError(null)
    try {
      const res = await api.uploadStyleReference(file)
      setStyleRefs(res.references)
      setSelectedStyleRefIds((prev) => {
        if (prev.includes(res.reference.id) || prev.length >= 3) return prev
        return [...prev, res.reference.id]
      })
    } catch (err) {
      setStyleRefError(err instanceof ApiError ? err.message : 'Referans görseli yüklenemedi.')
    } finally {
      setStyleRefBusy(false)
    }
  }

  const handleSyncArchive = async () => {
    setStyleRefBusy(true)
    setStyleRefError(null)
    try {
      const res = await api.syncStyleReferencesArchive()
      setStyleRefs(res.references)
      setSelectedStyleRefIds((prev) =>
        prev.filter((id) => res.references.some((r) => r.id === id)),
      )
    } catch (err) {
      setStyleRefError(err instanceof ApiError ? err.message : 'Ajans arşivi senkronlanamadı.')
    } finally {
      setStyleRefBusy(false)
    }
  }

  const handleDeleteStyleRef = async (refId: string) => {
    setStyleRefBusy(true)
    setStyleRefError(null)
    try {
      const res = await api.deleteStyleReference(refId)
      setStyleRefs(res.references)
      setSelectedStyleRefIds((prev) => prev.filter((id) => id !== refId))
      setConfirmDeleteStyleRefId((curr) => (curr === refId ? null : curr))
    } catch (err) {
      setStyleRefError(err instanceof ApiError ? err.message : 'Referans görseli silinemedi.')
    } finally {
      setStyleRefBusy(false)
    }
  }

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault()
    if (!selectedTemplate) return

    setSubmitError(null)
    setFieldErrors({})

    if (selectedBranchIds.length === 0) {
      setSubmitError('En az bir hedef şube seçmelisiniz.')
      return
    }

    const formData = new FormData()
    formData.append('concept_code', selectedTemplate.code)
    formData.append('target_date', targetDate)
    for (const id of selectedBranchIds) {
      formData.append('branch_ids', String(id))
    }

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
        formData.append(textKey, selectedStyleRefIds.join(','))
      } else {
        formData.append(textKey, String(sharedValues[field.name] ?? ''))
      }
    }

    setSubmitting(true)
    try {
      const res = await api.createBatch(formData)
      navigate(`/studio/batches/${res.batch_id}`)
    } catch (err) {
      if (err instanceof ApiError) {
        setSubmitError(humanizeWarning(err.message))
        if (err.fieldErrors) {
          setFieldErrors(err.fieldErrors)
        }
      } else {
        setSubmitError('Varyasyonlar üretilirken beklenmeyen bir hata oluştu.')
      }
    } finally {
      setSubmitting(false)
    }
  }

  const renderSharedField = (field: SharedFieldSpec) => {
    const fieldErrorKey = `shared__${field.name}`
    const fieldErr = fieldErrors[fieldErrorKey]
    const value = sharedValues[field.name]

    return (
      <div key={field.name} className="space-y-1.5">
        <div className="flex items-center justify-between gap-2">
          <label
            htmlFor={`field-${field.name}`}
            className="text-xs font-medium text-foreground"
          >
            {field.label}
            {field.required && <span className="ml-1 text-status-rose">*</span>}
          </label>
          {field.max_chars && (
            <span className="font-mono text-[11px] tabular-nums text-muted-foreground">
              {String(value ?? '').length}/{field.max_chars}
            </span>
          )}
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
        ) : field.type === 'textarea' || field.type === 'json' ? (
          <Textarea
            id={`field-${field.name}`}
            value={String(value ?? '')}
            placeholder={field.placeholder ?? ''}
            maxLength={field.max_chars ?? undefined}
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
        className="grid grid-cols-1 items-start gap-8 lg:grid-cols-[1fr_360px]"
      >
        {/* Left Column: Form */}
        <div className="space-y-8">
          {/* 1. Template Selection */}
          <section className="space-y-3">
            <div className="flex items-center gap-2">
              <h2 className="text-sm font-medium tracking-tight text-foreground">
                1. Şablon Seçimi
              </h2>
              <span className="inline-flex h-5 min-w-5 items-center justify-center rounded-full bg-elevated px-1.5 font-mono text-[11px] tabular-nums text-muted-foreground">
                {templates.length}
              </span>
            </div>

            <div
              className={cn(
                'grid gap-3',
                templates.length <= 2
                  ? 'max-w-[480px] grid-cols-2'
                  : 'grid-cols-2 sm:grid-cols-3',
              )}
            >
              {templates.map((tpl) => {
                const isSelected = tpl.code === selectedCode
                const displayTitle = formatTemplateCardTitle(tpl.name)
                return (
                  <button
                    key={tpl.code}
                    type="button"
                    title={tpl.name}
                    onClick={() => handleSelectTemplate(tpl)}
                    className={cn(
                      'group flex cursor-pointer flex-col overflow-hidden rounded-lg border text-left transition-colors duration-150',
                      isSelected
                        ? 'border-foreground bg-elevated'
                        : 'border-border bg-surface hover:border-border-strong',
                    )}
                  >
                    <div className="relative aspect-[4/5] w-full overflow-hidden border-b border-border bg-elevated">
                      {tpl.preview_url ? (
                        <img
                          src={tpl.preview_url}
                          alt={tpl.name}
                          className="h-full w-full object-cover"
                        />
                      ) : (
                        <div className="flex h-full w-full flex-col items-center justify-center gap-1.5 text-muted-foreground">
                          <ImageIcon className="h-4 w-4" />
                          <span className="font-mono text-[10px]">
                            {formatAspectRatio(tpl.width, tpl.height)}
                          </span>
                        </div>
                      )}
                      {isSelected && (
                        <span className="absolute right-2 top-2 flex h-5 w-5 items-center justify-center rounded-full bg-zinc-950/90 text-zinc-50 ring-1 ring-white/20 shadow-sm">
                          <Check className="h-3 w-3" strokeWidth={2.5} />
                        </span>
                      )}
                    </div>
                    <div className="p-2.5">
                      <p className="line-clamp-2 text-xs font-medium leading-snug text-foreground">
                        {displayTitle}
                      </p>
                      <p className="mt-1 text-[11px] tabular-nums text-muted-foreground">
                        {formatMediaTypeLabel(tpl.media_type)} · {tpl.pool_count} görsel
                      </p>
                    </div>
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

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div className="space-y-1.5">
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
            </div>

            {selectedTemplate?.code === 'agency_poster_post' && (
              <div className="space-y-4 rounded-lg border border-border bg-elevated/40 p-4">
                <div className="space-y-2">
                  <p className="text-xs font-medium text-foreground">Üretim Modu</p>
                  <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                    {(
                      [
                        {
                          value: 'vision_layout',
                          title: 'Akıllı Serbest Tuval',
                          desc: 'Çok şubeli & düzenlenebilir: sıfır yazılı görsel + Vision boş alan yerleşimi + Remotion tipografi.',
                        },
                        {
                          value: 'ai_full_art',
                          title: 'Komple AI Ajans Afişi',
                          desc: 'Tam sanat & alt logo: tipografi görsele gömülü, alt %16 kurumsal şube bandı temiz.',
                        },
                      ] as const
                    ).map((mode) => {
                      const active = String(sharedValues.agency_mode ?? 'vision_layout') === mode.value
                      return (
                        <button
                          key={mode.value}
                          type="button"
                          onClick={() =>
                            setSharedValues((prev) => ({
                              ...prev,
                              agency_mode: mode.value,
                            }))
                          }
                          className={cn(
                            'cursor-pointer rounded-md border p-3 text-left transition-colors',
                            active
                              ? 'border-foreground bg-surface'
                              : 'border-border bg-surface/50 hover:border-border-strong',
                          )}
                        >
                          <p className="text-xs font-semibold text-foreground">{mode.title}</p>
                          <p className="mt-1 text-[11px] leading-relaxed text-muted-foreground">
                            {mode.desc}
                          </p>
                        </button>
                      )
                    })}
                  </div>
                </div>

                {agencyPresets.length > 0 && (
                  <div className="space-y-2">
                    <p className="text-xs font-medium text-foreground">Sanat Stili</p>
                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                      {agencyPresets
                        .filter((preset) => preset.is_primary !== false)
                        .map((preset) => {
                          const active =
                            String(sharedValues.art_preset ?? 'royal_blue_doodle') === preset.id
                          return (
                            <button
                              key={preset.id}
                              type="button"
                              onClick={() =>
                                setSharedValues((prev) => ({
                                  ...prev,
                                  art_preset: preset.id,
                                  footer_style:
                                    preset.recommended_footer_style ?? 'centered_emblem',
                                }))
                              }
                              className={cn(
                                'cursor-pointer rounded-md border px-3 py-2 text-left transition-colors',
                                active
                                  ? 'border-foreground bg-surface'
                                  : 'border-border bg-surface/40 hover:border-border-strong',
                              )}
                            >
                              <p className="text-xs font-medium text-foreground">{preset.label_tr}</p>
                              <p className="mt-0.5 line-clamp-2 text-[11px] text-muted-foreground">
                                {preset.description_tr}
                              </p>
                            </button>
                          )
                        })}
                    </div>
                  </div>
                )}

                <div className="space-y-3 border-t border-border pt-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <p className="text-xs font-medium text-foreground">Marka Renk Kilidi</p>
                      <p className="text-[11px] text-muted-foreground">
                        Elektrik kraliyet mavisi, bayrak kırmızısı, canlı sarı ve beyaz paletini zorunlu kilitler.
                      </p>
                    </div>
                    <div className="flex items-center gap-3">
                      <div className="flex items-center gap-1" aria-label="Kurumsal renk paleti">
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
                          checked={sharedValues.lock_brand_palette !== false}
                          onChange={(e) =>
                            setSharedValues((prev) => ({
                              ...prev,
                              lock_brand_palette: e.target.checked,
                            }))
                          }
                          className="h-3.5 w-3.5 accent-foreground"
                        />
                        <span>{sharedValues.lock_brand_palette !== false ? 'Açık' : 'Kapalı'}</span>
                      </label>
                    </div>
                  </div>

                  <div className="space-y-2 border-t border-border pt-3">
                    <p className="text-xs font-medium text-foreground">Alt İmza Stili</p>
                    <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-4">
                      {(
                        [
                          { value: 'centered_emblem', label: 'Ortalı Amblem (Önerilen)' },
                          { value: 'minimal_transparent', label: 'Şeffaf Perde' },
                          { value: 'floating_pill', label: 'Cam Şerit' },
                          { value: 'solid_bar', label: 'Düz Bant' },
                        ] as const
                      ).map((opt) => {
                        const active =
                          String(sharedValues.footer_style ?? 'centered_emblem') === opt.value
                        return (
                          <button
                            key={opt.value}
                            type="button"
                            onClick={() =>
                              setSharedValues((prev) => ({
                                ...prev,
                                footer_style: opt.value,
                              }))
                            }
                            className={cn(
                              'cursor-pointer rounded-md border px-2 py-1.5 text-[11px] font-medium transition-colors',
                              active
                                ? 'border-foreground bg-surface text-foreground'
                                : 'border-border bg-surface/40 text-muted-foreground hover:border-border-strong hover:text-foreground',
                            )}
                          >
                            {opt.label}
                          </button>
                        )
                      })}
                    </div>
                  </div>

                  <div className="space-y-2 border-t border-border pt-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <p className="text-xs font-medium text-foreground">
                          Stil Referansları{' '}
                          <span className="font-mono text-[11px] text-muted-foreground">
                            (
                            {selectedStyleRefIds.length > 0
                              ? `${selectedStyleRefIds.length}/3 seçili`
                              : 'Seçili preset için oto 2'}
                            )
                          </span>
                        </p>
                        <p className="text-[11px] text-muted-foreground">
                          Gerçek ajans arşivinden dilimlenmiş tekil referanslar. Eski yazı/telefon/yüz/logo kopyalanmaz.
                        </p>
                      </div>
                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          disabled={styleRefBusy}
                          onClick={() => void handleSyncArchive()}
                          className="inline-flex cursor-pointer items-center rounded-md border border-border bg-surface px-2.5 py-1 text-[11px] font-medium text-foreground hover:border-border-strong disabled:opacity-50"
                        >
                          {styleRefBusy ? 'Senkronlanıyor…' : 'Arşivi Senkronla'}
                        </button>
                        <label className="inline-flex cursor-pointer items-center rounded-md border border-border bg-surface px-2.5 py-1 text-[11px] font-medium text-foreground hover:border-border-strong">
                          <input
                            type="file"
                            accept=".png,.jpg,.jpeg,.webp"
                            className="hidden"
                            disabled={styleRefBusy}
                            onChange={(e) => {
                              const f = e.target.files?.[0] ?? null
                              e.target.value = ''
                              void handleUploadStyleRef(f)
                            }}
                          />
                          + Referans Yükle
                        </label>
                      </div>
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

                    {styleRefError && (
                      <p className="text-[11px] text-status-rose">{styleRefError}</p>
                    )}

                    {styleRefs.length === 0 ? (
                      <p className="rounded-md border border-dashed border-border bg-surface/40 px-3 py-2 text-[11px] text-muted-foreground">
                        Henüz stil referansı yok.{' '}
                        <code className="font-mono">data/assets/agency_archive/</code> içindeki afişler için{' '}
                        <strong>Arşivi Senkronla</strong> düğmesini kullanın veya tekil görsel yükleyin.
                      </p>
                    ) : (
                      <div className="flex max-h-56 flex-wrap gap-2 overflow-y-auto pr-1">
                        {styleRefs
                          .filter(
                            (ref) =>
                              styleRefCategory === 'all' || ref.category === styleRefCategory,
                          )
                          .slice(0, 24)
                          .map((ref) => {
                            const selected = selectedStyleRefIds.includes(ref.id)
                            const isConfirming = confirmDeleteStyleRefId === ref.id
                            return (
                              <div
                                key={ref.id}
                                className={cn(
                                  'group relative w-20 overflow-hidden rounded-md border bg-surface transition-colors',
                                  selected
                                    ? 'border-foreground ring-1 ring-foreground'
                                    : 'border-border hover:border-border-strong',
                                )}
                              >
                                <button
                                  type="button"
                                  onClick={() => toggleStyleRef(ref.id)}
                                  title={ref.label}
                                  className="block w-full cursor-pointer text-left"
                                >
                                  <img
                                    src={ref.url}
                                    alt={ref.label}
                                    className="h-24 w-full object-cover"
                                  />
                                  <span className="block truncate px-1.5 py-1 text-[10px] text-foreground">
                                    {ref.label}
                                  </span>
                                </button>
                                {isConfirming ? (
                                  <div className="absolute inset-0 flex flex-col items-center justify-center gap-1.5 bg-zinc-950/85 p-1 text-center">
                                    <span className="text-[10px] font-medium text-white">
                                      Silinsin mi?
                                    </span>
                                    <div className="flex items-center gap-1">
                                      <button
                                        type="button"
                                        disabled={styleRefBusy}
                                        onClick={() => void handleDeleteStyleRef(ref.id)}
                                        className="cursor-pointer rounded bg-rose-600 px-1.5 py-0.5 text-[10px] font-medium text-white hover:bg-rose-500 disabled:opacity-50"
                                      >
                                        Sil
                                      </button>
                                      <button
                                        type="button"
                                        disabled={styleRefBusy}
                                        onClick={() => setConfirmDeleteStyleRefId(null)}
                                        className="cursor-pointer rounded border border-white/25 bg-zinc-900 px-1.5 py-0.5 text-[10px] text-white hover:bg-zinc-800 disabled:opacity-50"
                                      >
                                        İptal
                                      </button>
                                    </div>
                                  </div>
                                ) : (
                                  <button
                                    type="button"
                                    aria-label={`${ref.label} sil`}
                                    title={`${ref.label} sil`}
                                    onClick={() => setConfirmDeleteStyleRefId(ref.id)}
                                    disabled={styleRefBusy}
                                    className="absolute right-1 top-1 flex h-5 w-5 cursor-pointer items-center justify-center rounded-md border border-white/15 bg-black/70 text-white opacity-75 transition-opacity hover:bg-rose-600 hover:opacity-100 disabled:opacity-40"
                                  >
                                    <Trash2 className="h-3 w-3" />
                                  </button>
                                )}
                              </div>
                            )
                          })}
                      </div>
                    )}
                  </div>
                </div>
              </div>
            )}

            {selectedTemplate && selectedTemplate.shared_field_specs.length > 0 && (
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                {selectedTemplate.shared_field_specs
                  .filter(
                    (field) =>
                      !(
                        selectedTemplate.code === 'agency_poster_post' &&
                        (field.name === 'agency_mode' ||
                          field.name === 'art_preset' ||
                          field.name === 'footer_style' ||
                          field.name === 'lock_brand_palette' ||
                          field.name === 'style_reference_ids')
                      ),
                  )
                  .map((field) => renderSharedField(field))}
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
              <p className="rounded-md border border-border bg-surface p-4 text-xs text-muted-foreground">
                Aktif şube bulunamadı. Şubeler ekranından en az bir şubeyi aktifleştirin.
              </p>
            ) : (
              <div className="divide-y divide-border overflow-hidden rounded-lg border border-border bg-surface">
                {branches.map((branch) => {
                  const checked = selectedBranchIds.includes(branch.id)
                  const cleanedWarnings = branch.warnings.map(humanizeWarning)
                  return (
                    <label
                      key={branch.id}
                      className={cn(
                        'flex cursor-pointer items-start gap-3 px-3.5 py-3 transition-colors duration-150',
                        checked ? 'bg-elevated/60' : 'hover:bg-elevated/35',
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

          {submitError && (
            <div className="rounded-md border border-status-rose/30 bg-status-rose-bg px-3.5 py-2.5 text-xs text-status-rose">
              {submitError}
            </div>
          )}

          {/* Single Primary Filled Button */}
          <div className="flex items-center justify-end gap-3 pt-1">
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
              {submitting ? 'Varyasyonlar Üretiliyor...' : 'Varyasyonları Üret'}
            </Button>
          </div>
        </div>

        {/* Right Column: Sticky Preview Panel */}
        <aside className="space-y-4 rounded-lg border border-border bg-surface p-4 lg:sticky lg:top-7">
          <div className="overflow-hidden rounded-md border border-border bg-elevated">
            <div
              className={cn(
                'w-full',
                selectedTemplate?.media_type === 'REELS' ? 'aspect-[9/16] max-h-[500px]' : 'aspect-[4/5]',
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
                  <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
                    {selectedTemplate.description}
                  </p>
                )}
              </div>

              <Separator />

              <dl className="space-y-2 text-xs">
                <div className="flex items-center justify-between">
                  <dt className="text-muted-foreground">Format</dt>
                  <dd className="font-mono tabular-nums text-foreground">
                    {selectedTemplate.width}×{selectedTemplate.height} ·{' '}
                    {formatAspectRatio(selectedTemplate.width, selectedTemplate.height)}
                  </dd>
                </div>
                <div className="flex items-center justify-between">
                  <dt className="text-muted-foreground">Yerel Havuz</dt>
                  <dd className="tabular-nums text-foreground">
                    {selectedTemplate.pool_count} adet hazır tasarım
                  </dd>
                </div>
                <div className="flex items-center justify-between">
                  <dt className="text-muted-foreground">Seçili Şubeler</dt>
                  <dd className="font-mono tabular-nums text-foreground">
                    {selectedBranches.length} / {branches.length}
                  </dd>
                </div>
              </dl>

              {selectedBranches.length > 0 && (
                <div className="flex flex-wrap gap-1.5 pt-1">
                  {selectedBranches.map((branch) => (
                    <span
                      key={branch.id}
                      className="rounded border border-border bg-elevated px-2 py-0.5 text-[11px] text-muted-foreground"
                    >
                      {branch.display_name}
                    </span>
                  ))}
                </div>
              )}
            </div>
          )}
        </aside>
      </form>
    </div>
  )
}
