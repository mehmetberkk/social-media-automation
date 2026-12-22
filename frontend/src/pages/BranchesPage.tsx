import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { Building2, Loader2, Pencil, Plus, Trash2, Upload } from 'lucide-react'
import { api, ApiError, type BranchItem } from '@/lib/api'
import { cn, humanizeWarning } from '@/lib/utils'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { EmptyState } from '@/components/ui/empty-state'
import { Input } from '@/components/ui/input'
import { Sheet } from '@/components/ui/sheet'
import { Skeleton } from '@/components/ui/skeleton'
import { Textarea } from '@/components/ui/textarea'

interface BranchFormState {
  display_name: string
  ig_handle: string
  slug: string
  city: string
  district: string
  phone_primary: string
  phone_secondary: string
  address: string
  application_url: string
  brand_tagline: string
  primary_color: string
  secondary_color: string
  local_hashtags: string
  tone_notes: string
  is_active: boolean
}

const EMPTY_FORM: BranchFormState = {
  display_name: '',
  ig_handle: '',
  slug: '',
  city: '',
  district: '',
  phone_primary: '',
  phone_secondary: '',
  address: '',
  application_url: '',
  brand_tagline: '',
  primary_color: '#1E3A8A',
  secondary_color: '#F59E0B',
  local_hashtags: '',
  tone_notes: '',
  is_active: true,
}

const LABEL_TO_FIELD: Array<[string, keyof BranchFormState | 'logo_file' | 'logo_dark_file']> = [
  ['Kısa Ad (slug)', 'slug'],
  ['Instagram Kullanıcı Adı', 'ig_handle'],
  ['Görünen Ad', 'display_name'],
  ['İlçe', 'district'],
  ['İl', 'city'],
  ['Birincil Telefon', 'phone_primary'],
  ['İkincil Telefon', 'phone_secondary'],
  ['Telefon', 'phone_primary'],
  ['Adres', 'address'],
  ['Başvuru Web Adresi', 'application_url'],
  ['Marka Sloganı', 'brand_tagline'],
  ['Birincil Renk', 'primary_color'],
  ['İkincil Renk', 'secondary_color'],
  ['Logo Dosyası', 'logo_file'],
  ['Koyu Zemin Logosu', 'logo_dark_file'],
  ['İletişim Tonu', 'tone_notes'],
  ["Varsayılan Hashtag'ler", 'local_hashtags'],
]

function mapBranchErrorToFields(
  detail: string,
  explicitFieldErrors?: Record<string, string>,
): { fieldErrors: Record<string, string>; summary: string } {
  const mapped: Record<string, string> = { ...(explicitFieldErrors ?? {}) }

  // Match known Turkish Pydantic/service prefixes inside combined error text
  for (const [label, fieldKey] of LABEL_TO_FIELD) {
    const escaped = label.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
    const pattern = new RegExp(`${escaped}:\\s*([^.]+\\.?)(?:\\s|$)`, 'i')
    const match = pattern.exec(detail)
    if (match && !mapped[fieldKey]) {
      mapped[fieldKey] = match[1].trim()
    }
  }

  // Fallback heuristics for BranchServiceError / UploadValidationError messages
  const lower = detail.toLowerCase()
  if (Object.keys(mapped).length === 0) {
    if (lower.includes('slug') || lower.includes('kısa ad')) {
      mapped.slug = detail
    } else if (lower.includes('instagram') || lower.includes('handle') || lower.includes('kullanıcı adı')) {
      mapped.ig_handle = detail
    } else if (lower.includes('ilçe')) {
      mapped.district = detail
    } else if (lower.includes('şehir') || lower.includes('il ')) {
      mapped.city = detail
    } else if (lower.includes('telefon')) {
      mapped.phone_primary = detail
    } else if (lower.includes('renk') || lower.includes('hex')) {
      mapped.primary_color = detail
    } else if (lower.includes('koyu zemin')) {
      mapped.logo_dark_file = detail
    } else if (lower.includes('logo') || lower.includes('dosya')) {
      mapped.logo_file = detail
    }
  }

  return {
    fieldErrors: mapped,
    summary: humanizeWarning(detail),
  }
}

function branchToFormState(branch: BranchItem): BranchFormState {
  return {
    display_name: branch.display_name ?? '',
    ig_handle: branch.ig_handle || branch.handle || '',
    slug: branch.slug ?? '',
    city: branch.city ?? '',
    district: branch.district ?? '',
    phone_primary: branch.phone_primary || branch.phone || '',
    phone_secondary: branch.phone_secondary ?? '',
    address: branch.address ?? '',
    application_url: branch.application_url ?? '',
    brand_tagline: branch.brand_tagline ?? '',
    primary_color: branch.primary_color || '#1E3A8A',
    secondary_color: branch.secondary_color || '#F59E0B',
    local_hashtags: (branch.default_hashtags ?? []).join(', '),
    tone_notes: branch.tone_notes ?? '',
    is_active: branch.is_active,
  }
}

function appendLogoVersion(url: string | null, branch: BranchItem, rev: number): string | null {
  if (!url) return null
  const sep = url.includes('?') ? '&' : '?'
  const stamp = encodeURIComponent(`${branch.updated_at || ''}-${rev}`)
  return `${url}${sep}v=${stamp}`
}

export function BranchesPage() {
  const [branches, setBranches] = useState<BranchItem[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [togglingId, setTogglingId] = useState<number | null>(null)
  const [logoRevision, setLogoRevision] = useState(0)
  const [confirmDelete, setConfirmDelete] = useState<{
    branchId: number
    linkedJobsCount: number | null
    errorText?: string | null
  } | null>(null)
  const [deletingBranchId, setDeletingBranchId] = useState<number | null>(null)

  const [sheetOpen, setSheetOpen] = useState(false)
  const [editingBranch, setEditingBranch] = useState<BranchItem | null>(null)
  const [form, setForm] = useState<BranchFormState>(EMPTY_FORM)
  const [lightLogoFile, setLightLogoFile] = useState<File | null>(null)
  const [darkLogoFile, setDarkLogoFile] = useState<File | null>(null)
  const [lightLogoPreview, setLightLogoPreview] = useState<string | null>(null)
  const [darkLogoPreview, setDarkLogoPreview] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [formError, setFormError] = useState<string | null>(null)
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({})

  const loadBranches = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const res = await api.listBranches()
      setBranches(res.branches)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Şube listesi yüklenemedi.')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadBranches()
  }, [loadBranches])

  useEffect(() => {
    if (!lightLogoFile) {
      setLightLogoPreview(null)
      return
    }
    const url = URL.createObjectURL(lightLogoFile)
    setLightLogoPreview(url)
    return () => URL.revokeObjectURL(url)
  }, [lightLogoFile])

  useEffect(() => {
    if (!darkLogoFile) {
      setDarkLogoPreview(null)
      return
    }
    const url = URL.createObjectURL(darkLogoFile)
    setDarkLogoPreview(url)
    return () => URL.revokeObjectURL(url)
  }, [darkLogoFile])

  const openCreateSheet = () => {
    setEditingBranch(null)
    setForm(EMPTY_FORM)
    setLightLogoFile(null)
    setDarkLogoFile(null)
    setFormError(null)
    setFieldErrors({})
    setSheetOpen(true)
  }

  const openEditSheet = (branch: BranchItem) => {
    setEditingBranch(branch)
    setForm(branchToFormState(branch))
    setLightLogoFile(null)
    setDarkLogoFile(null)
    setFormError(null)
    setFieldErrors({})
    setSheetOpen(true)
  }

  const closeSheet = () => {
    if (submitting) return
    setSheetOpen(false)
    setEditingBranch(null)
    setLightLogoFile(null)
    setDarkLogoFile(null)
    setFormError(null)
    setFieldErrors({})
  }

  const updateField = <K extends keyof BranchFormState>(
    key: K,
    value: BranchFormState[K],
  ) => {
    setForm((prev) => ({ ...prev, [key]: value }))
    setFieldErrors((prev) => {
      if (!prev[key]) return prev
      const next = { ...prev }
      delete next[key]
      return next
    })
  }

  const handleToggleActive = async (branch: BranchItem) => {
    setTogglingId(branch.id)
    setError(null)
    try {
      const res = await api.toggleBranchActive(branch.id)
      setBranches((prev) =>
        prev.map((item) => (item.id === branch.id ? res.branch : item)),
      )
    } catch (err) {
      setError(
        err instanceof ApiError ? err.message : 'Şube durumu güncellenemedi.',
      )
    } finally {
      setTogglingId(null)
    }
  }

  const handleConfirmDeleteBranch = async (branch: BranchItem, cascade: boolean) => {
    setDeletingBranchId(branch.id)
    setError(null)
    setNotice(null)
    try {
      const res = await api.deleteBranch(branch.id, cascade)
      setBranches((prev) => prev.filter((item) => item.id !== branch.id))
      setConfirmDelete(null)
      const jobsSuffix =
        res.deleted_jobs_count > 0 ? ` (${res.deleted_jobs_count} bağlı iş temizlendi.)` : ''
      setNotice(`"${branch.display_name}" şubesi silindi.${jobsSuffix}`)
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        const linkedCount = Number(err.data?.linked_jobs_count ?? 0)
        if (linkedCount > 0 && !cascade) {
          setConfirmDelete({
            branchId: branch.id,
            linkedJobsCount: linkedCount,
            errorText: null,
          })
          return
        }
        setConfirmDelete({
          branchId: branch.id,
          linkedJobsCount: null,
          errorText: err.message,
        })
      } else {
        setError(err instanceof ApiError ? err.message : 'Şube silinemedi.')
        setConfirmDelete(null)
      }
    } finally {
      setDeletingBranchId(null)
    }
  }

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault()
    setFormError(null)
    setFieldErrors({})

    const formData = new FormData()
    formData.append('display_name', form.display_name.trim())
    formData.append('ig_handle', form.ig_handle.trim())
    formData.append('slug', form.slug.trim())
    formData.append('city', form.city.trim())
    formData.append('district', form.district.trim())
    formData.append('phone_primary', form.phone_primary.trim())
    formData.append('phone_secondary', form.phone_secondary.trim())
    formData.append('address', form.address.trim())
    formData.append('application_url', form.application_url.trim())
    formData.append('brand_tagline', form.brand_tagline.trim())
    formData.append('primary_color', form.primary_color.trim() || '#1E3A8A')
    formData.append('secondary_color', form.secondary_color.trim() || '#F59E0B')
    formData.append('local_hashtags', form.local_hashtags.trim())
    formData.append('tone_notes', form.tone_notes.trim())
    formData.append('is_active_present', '1')
    formData.append('is_active', form.is_active ? 'true' : 'false')

    if (lightLogoFile) {
      formData.append('logo_file', lightLogoFile)
    }
    if (darkLogoFile) {
      formData.append('logo_dark_file', darkLogoFile)
    }

    setSubmitting(true)
    try {
      if (editingBranch) {
        const res = await api.updateBranch(editingBranch.id, formData)
        setBranches((prev) =>
          prev.map((b) => (b.id === res.branch.id ? res.branch : b)),
        )
        setNotice(`"${res.branch.display_name}" şube profili güncellendi.`)
      } else {
        const res = await api.createBranch(formData)
        setBranches((prev) => [...prev, res.branch])
        setNotice(`"${res.branch.display_name}" şubesi oluşturuldu.`)
      }
      setLogoRevision((r) => r + 1)
      setSheetOpen(false)
      setEditingBranch(null)
      setLightLogoFile(null)
      setDarkLogoFile(null)
    } catch (err) {
      if (err instanceof ApiError) {
        const parsed = mapBranchErrorToFields(err.message, err.fieldErrors)
        setFieldErrors(parsed.fieldErrors)
        setFormError(parsed.summary)
      } else {
        setFormError('Şube kaydedilirken beklenmeyen bir hata oluştu.')
      }
    } finally {
      setSubmitting(false)
    }
  }

  const activeCount = branches.filter((b) => b.is_active).length

  const effectiveLightLogoUrl =
    lightLogoPreview ??
    (editingBranch ? appendLogoVersion(editingBranch.logo_url, editingBranch, logoRevision) : null)
  const effectiveDarkLogoUrl =
    darkLogoPreview ??
    (editingBranch
      ? appendLogoVersion(editingBranch.logo_dark_url, editingBranch, logoRevision)
      : null)

  return (
    <div className="space-y-6">
      {/* Page Header */}
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-foreground">
            Şubeler
          </h1>
          <p className="mt-1 text-sm text-muted-foreground">
            {loading ? (
              'Şube profilleri yükleniyor...'
            ) : (
              <span className="text-xs tabular-nums">
                {branches.length} kayıtlı şube · {activeCount} aktif
              </span>
            )}
          </p>
        </div>

        {/* Single primary action button */}
        <Button variant="primary" size="md" onClick={openCreateSheet}>
          <Plus className="h-4 w-4" />
          Yeni Şube
        </Button>
      </div>

      {notice && (
        <div
          role="status"
          className="rounded-md border border-status-emerald/30 bg-status-emerald-bg px-3.5 py-2 text-xs text-status-emerald"
        >
          {notice}
        </div>
      )}

      {error && (
        <div className="rounded-md border border-status-rose/30 bg-status-rose-bg px-3.5 py-2 text-xs text-status-rose">
          {error}
        </div>
      )}

      {loading ? (
        <div className="space-y-2.5">
          {Array.from({ length: 4 }).map((_, idx) => (
            <Skeleton key={idx} className="h-16 w-full" />
          ))}
        </div>
      ) : branches.length === 0 ? (
        <EmptyState
          icon={<Building2 className="h-4 w-4" />}
          title="Kayıtlı şube bulunamadı"
          description="İlk şube profilinizi ekleyerek afiş üretiminde marka kimliğini kullanmaya başlayın."
          action={
            <Button variant="outline" size="md" onClick={openCreateSheet}>
              <Plus className="h-4 w-4" />
              Yeni Şube Ekle
            </Button>
          }
        />
      ) : (
        <div className="divide-y divide-border overflow-hidden rounded-lg border border-border bg-surface">
          {branches.map((branch) => {
            const isToggling = togglingId === branch.id
            const isConfirmingDelete = confirmDelete?.branchId === branch.id
            const isDeleting = deletingBranchId === branch.id
            const cleanedWarnings = branch.warnings.map(humanizeWarning)
            const lightLogoSrc = appendLogoVersion(branch.logo_url, branch, logoRevision)
            const darkLogoSrc = appendLogoVersion(branch.logo_dark_url, branch, logoRevision)

            return (
              <div key={branch.id} className="px-4 py-3.5">
                <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                  <div className="flex min-w-0 items-start gap-3.5">
                    {/* Contrasting mini logo boxes: dark bg (light logo) & light bg (dark logo) */}
                    <div className="flex shrink-0 items-center gap-1.5">
                      <div
                        title="Koyu Zemin Logosu (Light Logo)"
                        className="flex h-10 w-10 items-center justify-center overflow-hidden rounded-md border border-border bg-zinc-950 p-1"
                      >
                        {lightLogoSrc ? (
                          <img
                            src={lightLogoSrc}
                            alt={`${branch.display_name} açık logo`}
                            className="h-full w-full object-contain"
                          />
                        ) : (
                          <Building2 className="h-3.5 w-3.5 text-zinc-600" />
                        )}
                      </div>
                      <div
                        title="Açık Zemin Logosu (Dark Logo)"
                        className="flex h-10 w-10 items-center justify-center overflow-hidden rounded-md border border-border bg-zinc-50 p-1"
                      >
                        {darkLogoSrc ? (
                          <img
                            src={darkLogoSrc}
                            alt={`${branch.display_name} koyu logo`}
                            className="h-full w-full object-contain"
                          />
                        ) : (
                          <Building2 className="h-3.5 w-3.5 text-zinc-400" />
                        )}
                      </div>
                    </div>

                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <h2 className="truncate text-sm font-medium tracking-tight text-foreground">
                          {branch.display_name}
                        </h2>
                        <Badge tone={branch.is_active ? 'emerald' : 'neutral'} dot>
                          {branch.is_active ? 'Aktif' : 'Pasif'}
                        </Badge>
                        {cleanedWarnings.length > 0 && (
                          <Badge tone="amber">Eksik Profil</Badge>
                        )}
                      </div>

                      <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-xs text-muted-foreground">
                        <span className="font-mono text-[11px]">{branch.handle}</span>
                        <span>
                          {branch.city}
                          {branch.district ? ` / ${branch.district}` : ''}
                        </span>
                        {(branch.phone_primary || branch.phone) && (
                          <span className="font-mono text-[11px] tabular-nums">
                            {branch.phone_primary || branch.phone}
                          </span>
                        )}
                      </div>

                      {cleanedWarnings.length > 0 && (
                        <p className="mt-1.5 text-[11px] text-status-amber">
                          Eksik alan: {cleanedWarnings.join(' · ')}
                        </p>
                      )}
                    </div>
                  </div>

                  {/* Controls: Active Toggle + Edit + Delete */}
                  <div className="flex flex-wrap items-center gap-2.5 self-end sm:self-center">
                    <div className="flex items-center gap-2">
                      <span className="text-xs text-muted-foreground">
                        {branch.is_active ? 'Aktif' : 'Pasif'}
                      </span>
                      <button
                        type="button"
                        role="switch"
                        aria-checked={branch.is_active}
                        aria-label={`${branch.display_name} aktif/pasif durumu`}
                        disabled={isToggling || isDeleting}
                        onClick={() => void handleToggleActive(branch)}
                        className={cn(
                          'relative inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full border transition-colors duration-150 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-foreground/40 disabled:opacity-50',
                          branch.is_active
                            ? 'border-status-emerald/50 bg-status-emerald-bg'
                            : 'border-border-strong bg-elevated',
                        )}
                      >
                        {isToggling ? (
                          <Loader2 className="mx-auto h-3 w-3 animate-spin text-muted-foreground" />
                        ) : (
                          <span
                            className={cn(
                              'inline-block h-3.5 w-3.5 rounded-full transition-transform duration-150',
                              branch.is_active
                                ? 'translate-x-[18px] bg-status-emerald'
                                : 'translate-x-[2px] bg-muted-foreground',
                            )}
                          />
                        )}
                      </button>
                    </div>

                    <Button
                      variant="outline"
                      size="sm"
                      disabled={isDeleting}
                      onClick={() => openEditSheet(branch)}
                    >
                      <Pencil className="h-3.5 w-3.5" />
                      Düzenle
                    </Button>

                    <Button
                      variant="outline"
                      size="sm"
                      disabled={isDeleting}
                      onClick={() =>
                        setConfirmDelete(
                          isConfirmingDelete
                            ? null
                            : { branchId: branch.id, linkedJobsCount: null, errorText: null },
                        )
                      }
                      className="text-muted-foreground hover:border-status-rose/40 hover:bg-status-rose-bg hover:text-status-rose"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      Şubeyi Sil
                    </Button>
                  </div>
                </div>

                {isConfirmingDelete && confirmDelete && (
                  <div
                    role="dialog"
                    aria-label={`${branch.display_name} silme onayı`}
                    className="mt-3 flex flex-col gap-2.5 rounded-md border border-status-rose/30 bg-status-rose-bg px-3.5 py-2.5 sm:flex-row sm:items-center sm:justify-between"
                  >
                    <p className="text-xs leading-relaxed text-status-rose">
                      {confirmDelete.linkedJobsCount !== null
                        ? `Bu şubeye bağlı ${confirmDelete.linkedJobsCount} iş bulunuyor. Şubeyi ve bağlı tüm işleri birlikte silmek istiyor musunuz?`
                        : confirmDelete.errorText ||
                          `"${branch.display_name}" şubesi ve başka şubede kullanılmayan logoları kalıcı olarak silinecek.`}
                    </p>
                    <div className="flex shrink-0 items-center gap-2">
                      <Button
                        variant="ghost"
                        size="sm"
                        disabled={isDeleting}
                        onClick={() => setConfirmDelete(null)}
                      >
                        Vazgeç
                      </Button>
                      <Button
                        variant="destructive"
                        size="sm"
                        disabled={isDeleting}
                        onClick={() =>
                          void handleConfirmDeleteBranch(
                            branch,
                            confirmDelete.linkedJobsCount !== null,
                          )
                        }
                      >
                        {isDeleting ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <Trash2 className="h-3.5 w-3.5" />
                        )}
                        {confirmDelete.linkedJobsCount !== null
                          ? `Şubeyi ve ${confirmDelete.linkedJobsCount} İşi Sil`
                          : 'Evet, Sil'}
                      </Button>
                    </div>
                  </div>
                )}
              </div>
            )
          })}
        </div>
      )}

      {/* Branch Create / Edit Slide-over Sheet */}
      <Sheet
        open={sheetOpen}
        onClose={closeSheet}
        size="lg"
        title={editingBranch ? `${editingBranch.display_name} — Düzenle` : 'Yeni Şube Ekle'}
        description="Şube iletişim bilgileri, marka renkleri ve açık/koyu zemin logolarını yönetin."
        footer={
          <div className="flex items-center justify-end gap-2.5">
            <Button
              variant="ghost"
              size="md"
              disabled={submitting}
              onClick={closeSheet}
            >
              Vazgeç
            </Button>
            <Button
              type="submit"
              form="branch-form"
              variant="primary"
              size="md"
              disabled={submitting}
            >
              {submitting && <Loader2 className="h-4 w-4 animate-spin" />}
              {editingBranch ? 'Değişiklikleri Kaydet' : 'Şubeyi Oluştur'}
            </Button>
          </div>
        }
      >
        <form id="branch-form" onSubmit={handleSubmit} className="space-y-6" noValidate>
          {formError && (
            <div className="rounded-md border border-status-rose/30 bg-status-rose-bg px-3.5 py-2.5 text-xs leading-relaxed text-status-rose">
              {formError}
            </div>
          )}

          {/* Logos Section */}
          <section className="space-y-3">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
              Şube Logoları
            </h3>
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              {/* Dark Logo (for Light backgrounds) */}
              <div className="space-y-2 rounded-lg border border-border bg-elevated/40 p-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-medium text-foreground">
                    Açık Zemin Logosu (Dark Logo)
                  </span>
                </div>
                <div className="flex h-20 w-full items-center justify-center overflow-hidden rounded-md border border-border bg-zinc-50 p-2">
                  {effectiveDarkLogoUrl ? (
                    <img
                      src={effectiveDarkLogoUrl}
                      alt="Açık zemin logosu önizleme"
                      className="max-h-full max-w-full object-contain"
                    />
                  ) : (
                    <span className="text-[11px] text-zinc-500">Önizleme yok</span>
                  )}
                </div>
                <label className="flex cursor-pointer items-center justify-center gap-1.5 rounded-md border border-border bg-surface px-3 py-1.5 text-xs font-medium text-foreground hover:border-border-strong hover:bg-elevated">
                  <Upload className="h-3.5 w-3.5" />
                  <span className="truncate">
                    {darkLogoFile ? darkLogoFile.name : 'Dosya Seç (.png/.webp/.svg)'}
                  </span>
                  <input
                    type="file"
                    accept=".png,.webp,.svg,.jpg,.jpeg,image/*"
                    className="sr-only"
                    onChange={(e) => {
                      setDarkLogoFile(e.target.files?.[0] ?? null)
                      setFieldErrors((prev) => {
                        const next = { ...prev }
                        delete next.logo_dark_file
                        return next
                      })
                    }}
                  />
                </label>
                {fieldErrors.logo_dark_file && (
                  <p className="text-[11px] text-status-rose">
                    {fieldErrors.logo_dark_file}
                  </p>
                )}
              </div>

              {/* Light Logo (for Dark backgrounds) */}
              <div className="space-y-2 rounded-lg border border-border bg-elevated/40 p-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-medium text-foreground">
                    Koyu Zemin Logosu (Light Logo)
                  </span>
                </div>
                <div className="flex h-20 w-full items-center justify-center overflow-hidden rounded-md border border-border bg-zinc-950 p-2">
                  {effectiveLightLogoUrl ? (
                    <img
                      src={effectiveLightLogoUrl}
                      alt="Koyu zemin logosu önizleme"
                      className="max-h-full max-w-full object-contain"
                    />
                  ) : (
                    <span className="text-[11px] text-zinc-400">Önizleme yok</span>
                  )}
                </div>
                <label className="flex cursor-pointer items-center justify-center gap-1.5 rounded-md border border-border bg-surface px-3 py-1.5 text-xs font-medium text-foreground hover:border-border-strong hover:bg-elevated">
                  <Upload className="h-3.5 w-3.5" />
                  <span className="truncate">
                    {lightLogoFile ? lightLogoFile.name : 'Dosya Seç (.png/.webp/.svg)'}
                  </span>
                  <input
                    type="file"
                    accept=".png,.webp,.svg,.jpg,.jpeg,image/*"
                    className="sr-only"
                    onChange={(e) => {
                      setLightLogoFile(e.target.files?.[0] ?? null)
                      setFieldErrors((prev) => {
                        const next = { ...prev }
                        delete next.logo_file
                        return next
                      })
                    }}
                  />
                </label>
                {fieldErrors.logo_file && (
                  <p className="text-[11px] text-status-rose">{fieldErrors.logo_file}</p>
                )}
              </div>
            </div>
          </section>

          {/* Identity Fields */}
          <section className="space-y-3.5">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
              Kimlik &amp; Konum
            </h3>
            <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
              <div className="space-y-1.5 sm:col-span-2">
                <label
                  htmlFor="branch-display-name"
                  className="text-xs font-medium text-foreground"
                >
                  Görünen Ad <span className="text-status-rose">*</span>
                </label>
                <Input
                  id="branch-display-name"
                  value={form.display_name}
                  placeholder="ör. Kadıköy Şubesi"
                  aria-invalid={Boolean(fieldErrors.display_name)}
                  onChange={(e) => updateField('display_name', e.target.value)}
                />
                {fieldErrors.display_name && (
                  <p className="text-[11px] text-status-rose">
                    {fieldErrors.display_name}
                  </p>
                )}
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor="branch-ig-handle"
                  className="text-xs font-medium text-foreground"
                >
                  Instagram Kullanıcı Adı <span className="text-status-rose">*</span>
                </label>
                <Input
                  id="branch-ig-handle"
                  value={form.ig_handle}
                  placeholder="@kurum_kadikoy"
                  className="font-mono text-xs"
                  aria-invalid={Boolean(fieldErrors.ig_handle)}
                  onChange={(e) => updateField('ig_handle', e.target.value)}
                />
                {fieldErrors.ig_handle && (
                  <p className="text-[11px] text-status-rose">{fieldErrors.ig_handle}</p>
                )}
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor="branch-slug"
                  className="text-xs font-medium text-foreground"
                >
                  Kısa Ad (Slug)
                </label>
                <Input
                  id="branch-slug"
                  value={form.slug}
                  placeholder="Boş bırakılırsa otomatik üretilir"
                  className="font-mono text-xs"
                  aria-invalid={Boolean(fieldErrors.slug)}
                  onChange={(e) => updateField('slug', e.target.value)}
                />
                {fieldErrors.slug && (
                  <p className="text-[11px] text-status-rose">{fieldErrors.slug}</p>
                )}
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor="branch-city"
                  className="text-xs font-medium text-foreground"
                >
                  İl <span className="text-status-rose">*</span>
                </label>
                <Input
                  id="branch-city"
                  value={form.city}
                  placeholder="İstanbul"
                  aria-invalid={Boolean(fieldErrors.city)}
                  onChange={(e) => updateField('city', e.target.value)}
                />
                {fieldErrors.city && (
                  <p className="text-[11px] text-status-rose">{fieldErrors.city}</p>
                )}
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor="branch-district"
                  className="text-xs font-medium text-foreground"
                >
                  İlçe <span className="text-status-rose">*</span>
                </label>
                <Input
                  id="branch-district"
                  value={form.district}
                  placeholder="Kadıköy"
                  aria-invalid={Boolean(fieldErrors.district)}
                  onChange={(e) => updateField('district', e.target.value)}
                />
                {fieldErrors.district && (
                  <p className="text-[11px] text-status-rose">{fieldErrors.district}</p>
                )}
              </div>
            </div>
          </section>

          {/* Contact Fields */}
          <section className="space-y-3.5">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
              İletişim Bilgileri
            </h3>
            <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
              <div className="space-y-1.5">
                <label
                  htmlFor="branch-phone-primary"
                  className="text-xs font-medium text-foreground"
                >
                  Birincil Telefon
                </label>
                <Input
                  id="branch-phone-primary"
                  value={form.phone_primary}
                  placeholder="0216 000 00 00"
                  className="font-mono text-xs"
                  aria-invalid={Boolean(fieldErrors.phone_primary)}
                  onChange={(e) => updateField('phone_primary', e.target.value)}
                />
                {fieldErrors.phone_primary && (
                  <p className="text-[11px] text-status-rose">
                    {fieldErrors.phone_primary}
                  </p>
                )}
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor="branch-phone-secondary"
                  className="text-xs font-medium text-foreground"
                >
                  İkincil Telefon
                </label>
                <Input
                  id="branch-phone-secondary"
                  value={form.phone_secondary}
                  placeholder="0555 000 00 00"
                  className="font-mono text-xs"
                  aria-invalid={Boolean(fieldErrors.phone_secondary)}
                  onChange={(e) => updateField('phone_secondary', e.target.value)}
                />
                {fieldErrors.phone_secondary && (
                  <p className="text-[11px] text-status-rose">
                    {fieldErrors.phone_secondary}
                  </p>
                )}
              </div>

              <div className="space-y-1.5 sm:col-span-2">
                <label
                  htmlFor="branch-address"
                  className="text-xs font-medium text-foreground"
                >
                  Adres
                </label>
                <Input
                  id="branch-address"
                  value={form.address}
                  placeholder="Açık şube adresi"
                  aria-invalid={Boolean(fieldErrors.address)}
                  onChange={(e) => updateField('address', e.target.value)}
                />
                {fieldErrors.address && (
                  <p className="text-[11px] text-status-rose">{fieldErrors.address}</p>
                )}
              </div>

              <div className="space-y-1.5 sm:col-span-2">
                <label
                  htmlFor="branch-application-url"
                  className="text-xs font-medium text-foreground"
                >
                  Başvuru Web Adresi
                </label>
                <Input
                  id="branch-application-url"
                  value={form.application_url}
                  placeholder="https://ornek.edu.tr/basvuru"
                  aria-invalid={Boolean(fieldErrors.application_url)}
                  onChange={(e) => updateField('application_url', e.target.value)}
                />
                {fieldErrors.application_url && (
                  <p className="text-[11px] text-status-rose">
                    {fieldErrors.application_url}
                  </p>
                )}
              </div>
            </div>
          </section>

          {/* Brand & Content Settings */}
          <section className="space-y-3.5">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
              Marka &amp; Yayın Ayarları
            </h3>
            <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
              <div className="space-y-1.5 sm:col-span-2">
                <label
                  htmlFor="branch-tagline"
                  className="text-xs font-medium text-foreground"
                >
                  Marka Sloganı
                </label>
                <Input
                  id="branch-tagline"
                  value={form.brand_tagline}
                  placeholder="Şube afiş alt sloganı"
                  aria-invalid={Boolean(fieldErrors.brand_tagline)}
                  onChange={(e) => updateField('brand_tagline', e.target.value)}
                />
                {fieldErrors.brand_tagline && (
                  <p className="text-[11px] text-status-rose">
                    {fieldErrors.brand_tagline}
                  </p>
                )}
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor="branch-primary-color"
                  className="text-xs font-medium text-foreground"
                >
                  Birincil Renk
                </label>
                <div className="flex items-center gap-2">
                  <input
                    type="color"
                    aria-label="Birincil renk seçici"
                    value={
                      /^#[0-9A-Fa-f]{6}$/.test(form.primary_color)
                        ? form.primary_color
                        : '#1E3A8A'
                    }
                    onChange={(e) => updateField('primary_color', e.target.value.toUpperCase())}
                    className="h-9 w-11 shrink-0 cursor-pointer rounded-md border border-border bg-elevated p-1"
                  />
                  <Input
                    id="branch-primary-color"
                    value={form.primary_color}
                    placeholder="#1E3A8A"
                    className="font-mono text-xs"
                    aria-invalid={Boolean(fieldErrors.primary_color)}
                    onChange={(e) => updateField('primary_color', e.target.value)}
                  />
                </div>
                {fieldErrors.primary_color && (
                  <p className="text-[11px] text-status-rose">
                    {fieldErrors.primary_color}
                  </p>
                )}
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor="branch-secondary-color"
                  className="text-xs font-medium text-foreground"
                >
                  İkincil Renk
                </label>
                <div className="flex items-center gap-2">
                  <input
                    type="color"
                    aria-label="İkincil renk seçici"
                    value={
                      /^#[0-9A-Fa-f]{6}$/.test(form.secondary_color)
                        ? form.secondary_color
                        : '#F59E0B'
                    }
                    onChange={(e) =>
                      updateField('secondary_color', e.target.value.toUpperCase())
                    }
                    className="h-9 w-11 shrink-0 cursor-pointer rounded-md border border-border bg-elevated p-1"
                  />
                  <Input
                    id="branch-secondary-color"
                    value={form.secondary_color}
                    placeholder="#F59E0B"
                    className="font-mono text-xs"
                    aria-invalid={Boolean(fieldErrors.secondary_color)}
                    onChange={(e) => updateField('secondary_color', e.target.value)}
                  />
                </div>
                {fieldErrors.secondary_color && (
                  <p className="text-[11px] text-status-rose">
                    {fieldErrors.secondary_color}
                  </p>
                )}
              </div>

              <div className="space-y-1.5 sm:col-span-2">
                <label
                  htmlFor="branch-hashtags"
                  className="text-xs font-medium text-foreground"
                >
                  Varsayılan Hashtag&apos;ler
                </label>
                <Input
                  id="branch-hashtags"
                  value={form.local_hashtags}
                  placeholder="#kadikoy, #yks2026"
                  aria-invalid={Boolean(fieldErrors.local_hashtags)}
                  onChange={(e) => updateField('local_hashtags', e.target.value)}
                />
                {fieldErrors.local_hashtags && (
                  <p className="text-[11px] text-status-rose">
                    {fieldErrors.local_hashtags}
                  </p>
                )}
              </div>

              <div className="space-y-1.5 sm:col-span-2">
                <label
                  htmlFor="branch-tone-notes"
                  className="text-xs font-medium text-foreground"
                >
                  İletişim Tonu
                </label>
                <Textarea
                  id="branch-tone-notes"
                  value={form.tone_notes}
                  placeholder="Şube metin üretiminde dikkate alınacak üslup notları"
                  className="min-h-[68px] text-xs"
                  aria-invalid={Boolean(fieldErrors.tone_notes)}
                  onChange={(e) => updateField('tone_notes', e.target.value)}
                />
                {fieldErrors.tone_notes && (
                  <p className="text-[11px] text-status-rose">
                    {fieldErrors.tone_notes}
                  </p>
                )}
              </div>

              <div className="sm:col-span-2">
                <label className="inline-flex cursor-pointer items-center gap-2.5 rounded-md border border-border bg-elevated px-3 py-2 text-xs text-foreground">
                  <input
                    type="checkbox"
                    checked={form.is_active}
                    onChange={(e) => updateField('is_active', e.target.checked)}
                    className="h-3.5 w-3.5 accent-foreground"
                  />
                  <span>Şube aktif (kampanya seçimlerinde listelenir)</span>
                </label>
              </div>
            </div>
          </section>
        </form>
      </Sheet>
    </div>
  )
}
