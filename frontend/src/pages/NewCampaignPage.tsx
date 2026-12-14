import { useEffect, useMemo, useState, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import {
  AlertCircle,
  Check,
  Image as ImageIcon,
  Layers,
  Loader2,
  Upload,
} from 'lucide-react'
import {
  api,
  ApiError,
  type BranchItem,
  type SharedFieldSpec,
  type StudioTemplate,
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
        const [tplRes, brRes] = await Promise.all([
          api.listTemplates(),
          api.listBranches(),
        ])
        if (!active) return

        // Only active & selectable templates — Template Approval Gate is never shown here
        const activeTemplates = tplRes.templates.filter(
          (t) => t.is_active && t.is_selectable,
        )
        const activeBranches = brRes.branches.filter((b) => b.is_active)

        setTemplates(activeTemplates)
        setBranches(activeBranches)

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
            {field.options.map((opt) => (
              <option key={opt} value={opt}>
                {opt}
              </option>
            ))}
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
                  : 'Görsel dosyası yükle (opsiyonel)'}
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
                accept="image/*,video/*"
                className="sr-only"
                onChange={(e) =>
                  setSingleFiles((prev) => ({
                    ...prev,
                    [field.name]: e.target.files?.[0] ?? null,
                  }))
                }
              />
            </label>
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

            {selectedTemplate && selectedTemplate.shared_field_specs.length > 0 && (
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                {selectedTemplate.shared_field_specs.map((field) =>
                  renderSharedField(field),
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
            <div className="aspect-[4/5] w-full">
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
