import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  Check,
  CheckCircle2,
  Copy,
  Download,
  ExternalLink,
  FolderOpen,
  Image as ImageIcon,
  Loader2,
  Plus,
  RotateCcw,
  Send,
  SlidersHorizontal,
} from 'lucide-react'
import { api, ApiError, type DashboardJob, type DashboardResponse } from '@/lib/api'
import {
  copyTextToClipboard,
  formatMediaTypeLabel,
  formatShortDate,
  getJobStatusTone,
  isJobInProgressStatus,
} from '@/lib/utils'
import { Badge } from '@/components/ui/badge'
import { Button, buttonVariants } from '@/components/ui/button'
import { EmptyState } from '@/components/ui/empty-state'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'

export function DashboardPage() {
  const [data, setData] = useState<DashboardResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const [selectedDate, setSelectedDate] = useState<string>('')
  const [allDates, setAllDates] = useState<boolean>(true)
  const [branchId, setBranchId] = useState<string>('')
  const [conceptCode, setConceptCode] = useState<string>('')
  const [status, setStatus] = useState<string>('all')

  const [busyJobId, setBusyJobId] = useState<number | null>(null)
  const [copiedJobId, setCopiedJobId] = useState<number | null>(null)
  const [exportingZip, setExportingZip] = useState(false)
  const [includeRenderedInZip, setIncludeRenderedInZip] = useState(false)
  const [toast, setToast] = useState<{ text: string; tone: 'neutral' | 'rose' } | null>(null)

  const showToast = useCallback((text: string, tone: 'neutral' | 'rose' = 'neutral') => {
    setToast({ text, tone })
  }, [])

  useEffect(() => {
    if (!toast) return
    const timer = window.setTimeout(() => setToast(null), 3000)
    return () => window.clearTimeout(timer)
  }, [toast])

  const fetchDashboard = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const res = await api.getDashboard({
        date: allDates ? null : selectedDate || undefined,
        allDates,
        branchId: branchId || null,
        conceptCode: conceptCode || null,
        status,
      })
      setData(res)
      if (!selectedDate && res.filters.today) {
        setSelectedDate(res.filters.today)
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Pano verileri yüklenemedi.')
    } finally {
      setLoading(false)
    }
  }, [allDates, branchId, conceptCode, selectedDate, status])

  useEffect(() => {
    void fetchDashboard()
  }, [fetchDashboard])

  const replaceJob = (updated: DashboardJob) => {
    setData((prev) => {
      if (!prev) return prev
      return {
        ...prev,
        jobs: prev.jobs.map((j) => (j.id === updated.id ? updated : j)),
      }
    })
  }

  const handleApprove = async (job: DashboardJob) => {
    setBusyJobId(job.id)
    try {
      const res = await api.approveJob(job.id)
      replaceJob(res.job)
      showToast(`${job.branch_display_name} içeriği onaylandı.`)
    } catch (err) {
      showToast(err instanceof ApiError ? err.message : 'Onay işlemi başarısız.', 'rose')
    } finally {
      setBusyJobId(null)
    }
  }

  const handleMarkPublished = async (job: DashboardJob) => {
    setBusyJobId(job.id)
    try {
      const res = await api.markJobPublished(job.id)
      replaceJob(res.job)
      showToast(`${job.branch_display_name} paylaşıldı olarak işaretlendi.`)
    } catch (err) {
      showToast(err instanceof ApiError ? err.message : 'İşlem başarısız.', 'rose')
    } finally {
      setBusyJobId(null)
    }
  }

  const handleRetryRender = async (job: DashboardJob) => {
    setBusyJobId(job.id)
    try {
      const res = await api.retryRenderJob(job.id)
      replaceJob(res.job)
      showToast(`${job.branch_display_name} tekrar render kuyruğuna alındı.`)
    } catch (err) {
      showToast(err instanceof ApiError ? err.message : 'Yeniden render başlatılamadı.', 'rose')
    } finally {
      setBusyJobId(null)
    }
  }

  const handleOpenFolder = async (job: DashboardJob) => {
    setBusyJobId(job.id)
    try {
      await api.openJobFolder(job.id)
      showToast('Çıktı klasörü açıldı.')
    } catch (err) {
      showToast(err instanceof ApiError ? err.message : 'Klasör açılamadı.', 'rose')
    } finally {
      setBusyJobId(null)
    }
  }

  const handleCopyCaption = async (job: DashboardJob) => {
    const hashtagLine = job.hashtags.length > 0 ? `\n\n${job.hashtags.join(' ')}` : ''
    const fullCaption = `${job.caption || ''}${hashtagLine}`.trim()
    if (!fullCaption) {
      showToast('Kopyalanacak açıklama metni bulunamadı.', 'rose')
      return
    }
    const ok = await copyTextToClipboard(fullCaption)
    if (ok) {
      setCopiedJobId(job.id)
      window.setTimeout(() => {
        setCopiedJobId((curr) => (curr === job.id ? null : curr))
      }, 1800)
    } else {
      showToast('Pano erişimi başarısız oldu.', 'rose')
    }
  }

  const hasActiveFilters = !allDates || Boolean(branchId) || Boolean(conceptCode) || status !== 'all'

  const resetFilters = () => {
    setAllDates(true)
    setBranchId('')
    setConceptCode('')
    setStatus('all')
  }

  const handleDownloadDashboardZip = async () => {
    setExportingZip(true)
    try {
      const url = api.buildDashboardExportUrl({
        date: allDates ? null : selectedDate || undefined,
        allDates,
        branchId: branchId || null,
        conceptCode: conceptCode || null,
        status,
        includeRendered: includeRenderedInZip,
      })
      const { filename } = await api.downloadZipArchive(url, 'dagitim-paketi.zip')
      showToast(`Dağıtım paketi indirildi: ${filename}`)
    } catch (err) {
      showToast(
        err instanceof ApiError ? err.message : 'ZIP paketi indirilemedi.',
        'rose',
      )
    } finally {
      setExportingZip(false)
    }
  }

  const jobs = data?.jobs ?? []
  const summary = data?.summary

  return (
    <div className="space-y-6">
      {/* Page Header */}
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-foreground">
            Dağıtım Panosu
          </h1>
          <p className="mt-1 text-sm text-muted-foreground">
            {summary ? (
              <span className="text-xs tabular-nums">
                {summary.total} içerik · {summary.pending} bekleyen · {summary.approved} onaylı ·{' '}
                {summary.published} paylaşıldı
              </span>
            ) : (
              'Üretilen şube afişlerini inceleyin, onaylayın ve dışa aktarın.'
            )}
          </p>
        </div>

        {/* Single primary filled button on this screen */}
        <Link
          to="/studio/new"
          className={buttonVariants({ variant: 'primary', size: 'md' })}
        >
          <Plus className="h-4 w-4" />
          Yeni Kampanya
        </Link>
      </div>

      {/* Single-row Filter Bar */}
      <div className="flex flex-wrap items-center gap-2.5 rounded-lg border border-border bg-surface p-2.5">
        <div className="flex items-center gap-1.5">
          <Input
            type="date"
            aria-label="Tarih filtresi"
            value={selectedDate || data?.filters.today || ''}
            onChange={(e) => {
              setSelectedDate(e.target.value)
              setAllDates(false)
            }}
            className={`h-8 w-[144px] font-mono text-xs tabular-nums transition-opacity ${
              allDates
                ? 'opacity-45 text-muted-foreground'
                : 'opacity-100 border-border-strong'
            }`}
          />
          <Button
            variant={allDates ? 'subtle' : 'outline'}
            size="sm"
            aria-pressed={allDates}
            onClick={() => setAllDates((prev) => !prev)}
            className={`h-8 ${
              allDates
                ? 'border border-border-strong'
                : 'text-muted-foreground opacity-75 hover:opacity-100'
            }`}
          >
            Tüm Tarihler
          </Button>
        </div>

        <div className="w-full sm:w-44">
          <Select
            aria-label="Şube filtresi"
            value={branchId}
            onChange={(e) => setBranchId(e.target.value)}
            className="h-8 text-xs"
          >
            <option value="">Tüm Şubeler</option>
            {data?.filter_options.branches.map((b) => (
              <option key={b.id} value={String(b.id)}>
                {b.display_name}
              </option>
            ))}
          </Select>
        </div>

        <div className="w-full sm:w-52">
          <Select
            aria-label="Konsept filtresi"
            value={conceptCode}
            onChange={(e) => setConceptCode(e.target.value)}
            className="h-8 text-xs"
          >
            <option value="">Tüm Konseptler</option>
            {data?.filter_options.concepts.map((c) => (
              <option key={c.code} value={c.code}>
                {c.name}
              </option>
            ))}
          </Select>
        </div>

        <div className="w-full sm:w-40">
          <Select
            aria-label="Durum filtresi"
            value={status}
            onChange={(e) => setStatus(e.target.value)}
            className="h-8 text-xs"
          >
            {(
              data?.filter_options.statuses ?? [
                { value: 'all', label: 'Tüm Durumlar' },
                { value: 'pending', label: 'Bekleyen / Hazır' },
                { value: 'published', label: 'Paylaşıldı' },
                { value: 'error', label: 'Hata / Revize' },
              ]
            ).map((s) => (
              <option key={s.value} value={s.value}>
                {s.value === 'all' ? 'Tüm Durumlar' : s.label}
              </option>
            ))}
          </Select>
        </div>

        <div className="ml-auto flex flex-wrap items-center gap-2">
          {hasActiveFilters && (
            <Button variant="ghost" size="sm" onClick={resetFilters} className="h-8">
              Sıfırla
            </Button>
          )}
          <label className="inline-flex cursor-pointer select-none items-center gap-1.5 text-[11px] text-muted-foreground hover:text-foreground">
            <input
              type="checkbox"
              checked={includeRenderedInZip}
              onChange={(e) => setIncludeRenderedInZip(e.target.checked)}
              className="h-3.5 w-3.5 rounded border-border accent-zinc-900 dark:accent-zinc-100"
            />
            <span>Render dahil</span>
          </label>
          <Button
            variant="outline"
            size="sm"
            disabled={exportingZip}
            onClick={() => void handleDownloadDashboardZip()}
            className="h-8"
          >
            {exportingZip ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Download className="h-3.5 w-3.5" />
            )}
            Paketi İndir (ZIP)
          </Button>
        </div>
      </div>

      {/* Inline feedback banner */}
      {toast && (
        <div
          role="status"
          className={
            toast.tone === 'rose'
              ? 'rounded-md border border-status-rose/30 bg-status-rose-bg px-3.5 py-2 text-xs text-status-rose'
              : 'rounded-md border border-border bg-surface px-3.5 py-2 text-xs text-foreground'
          }
        >
          {toast.text}
        </div>
      )}

      {error && (
        <div className="flex items-center justify-between rounded-md border border-status-rose/30 bg-status-rose-bg px-4 py-3 text-xs text-status-rose">
          <span>{error}</span>
          <Button variant="outline" size="sm" onClick={() => void fetchDashboard()}>
            Tekrar Dene
          </Button>
        </div>
      )}

      {/* Grid Content */}
      {loading && !data ? (
        <div className="grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {Array.from({ length: 4 }).map((_, idx) => (
            <div
              key={idx}
              className="overflow-hidden rounded-lg border border-border bg-surface"
            >
              <Skeleton className="aspect-[4/5] w-full rounded-none" />
              <div className="space-y-2.5 p-3.5">
                <Skeleton className="h-4 w-2/3" />
                <Skeleton className="h-3 w-1/2" />
                <Skeleton className="h-8 w-full" />
              </div>
            </div>
          ))}
        </div>
      ) : jobs.length === 0 ? (
        <EmptyState
          icon={<SlidersHorizontal className="h-4 w-4" />}
          title={hasActiveFilters ? 'Filtrelere uygun içerik bulunamadı' : 'Henüz üretilmiş afiş yok'}
          description={
            hasActiveFilters
              ? 'Tarih, şube veya durum filtrelerini genişleterek diğer içerikleri görebilirsiniz.'
              : 'İlk şube kampanyanızı oluşturarak 4:5 hazır afişler üretmeye başlayın.'
          }
          action={
            hasActiveFilters ? (
              <Button variant="outline" size="md" onClick={resetFilters}>
                Filtreleri Temizle
              </Button>
            ) : (
              <Link
                to="/studio/new"
                className={buttonVariants({ variant: 'outline', size: 'md' })}
              >
                <Plus className="h-4 w-4" />
                Yeni Kampanya Oluştur
              </Link>
            )
          }
        />
      ) : (
        <div className="grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {jobs.map((job) => {
            const tone = getJobStatusTone(job.status)
            const isBusy = busyJobId === job.id
            const isCopied = copiedJobId === job.id
            const mediaSrc = job.media_url
              ? `${job.media_url}?v=${encodeURIComponent(job.updated_at || String(job.id))}`
              : null

            return (
              <article
                key={job.id}
                className="flex flex-col overflow-hidden rounded-lg border border-border bg-surface transition-colors duration-150 hover:border-border-strong"
              >
                {/* 4:5 Visual Preview */}
                <div className="relative aspect-[4/5] w-full overflow-hidden border-b border-border bg-elevated">
                  {mediaSrc ? (
                    job.is_video ? (
                      <video
                        src={mediaSrc}
                        controls
                        className="h-full w-full object-cover"
                      />
                    ) : (
                      <img
                        src={mediaSrc}
                        alt={`${job.branch_display_name} — ${job.concept_name}`}
                        loading="lazy"
                        className="h-full w-full object-cover"
                      />
                    )
                  ) : (
                    <div className="flex h-full w-full flex-col items-center justify-center gap-2 px-4 text-center text-subtle-foreground">
                      {isJobInProgressStatus(job.status) ? (
                        <>
                          <Loader2 className="h-5 w-5 animate-spin text-status-amber" />
                          <span className="text-xs text-muted-foreground">
                            Görsel hazırlanıyor
                          </span>
                        </>
                      ) : (
                        <>
                          <ImageIcon className="h-5 w-5" />
                          <span className="text-xs text-muted-foreground">
                            Önizleme henüz oluşmadı
                          </span>
                        </>
                      )}
                    </div>
                  )}
                </div>

                {/* Card Meta & Actions */}
                <div className="flex flex-1 flex-col p-3.5">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <h2 className="truncate text-sm font-medium tracking-tight text-foreground">
                        {job.branch_display_name}
                      </h2>
                      <p className="mt-0.5 truncate text-xs text-muted-foreground">
                        {job.concept_name}
                      </p>
                    </div>
                    <Badge tone={tone} dot>
                      {job.status_label}
                    </Badge>
                  </div>

                  <div className="mt-2.5 flex items-center justify-between text-[11px] tabular-nums text-muted-foreground">
                    <span>
                      {formatMediaTypeLabel(job.media_type)} ·{' '}
                      <span className="font-mono tabular-nums">
                        {formatShortDate(job.target_date)}
                      </span>
                    </span>
                    <Link
                      to={`/studio/batches/${job.batch_id}`}
                      className="text-muted-foreground hover:text-foreground"
                    >
                      Parti <span className="font-mono tabular-nums">#{job.batch_id}</span>
                    </Link>
                  </div>

                  {job.error_message && (
                    <p className="mt-2.5 rounded border border-status-rose/25 bg-status-rose-bg px-2.5 py-1.5 text-[11px] leading-relaxed text-status-rose">
                      {job.error_message}
                    </p>
                  )}

                  {/* Actions Footer */}
                  <div className="mt-auto pt-3.5">
                    <div className="flex flex-wrap items-center gap-1.5">
                      {job.editor_url && (
                        <a
                          href={`${job.editor_url}?from=studio&batch=${job.batch_id}`}
                          className={buttonVariants({
                            variant: 'outline',
                            size: 'sm',
                            className: 'flex-1',
                          })}
                        >
                          <ExternalLink className="h-3.5 w-3.5" />
                          Editörde Aç
                        </a>
                      )}

                      {job.status === 'RENDER_EDILDI' && (
                        <Button
                          variant="outline"
                          size="sm"
                          disabled={isBusy}
                          onClick={() => void handleApprove(job)}
                          className="flex-1"
                        >
                          <CheckCircle2 className="h-3.5 w-3.5" />
                          Onayla
                        </Button>
                      )}

                      {job.status === 'ONAYLANDI' && (
                        <Button
                          variant="outline"
                          size="sm"
                          disabled={isBusy}
                          onClick={() => void handleMarkPublished(job)}
                          className="flex-1"
                        >
                          <Send className="h-3.5 w-3.5" />
                          Paylaşıldı
                        </Button>
                      )}

                      {job.status === 'HATA' && (
                        <Button
                          variant="outline"
                          size="sm"
                          disabled={isBusy}
                          onClick={() => void handleRetryRender(job)}
                          className="flex-1"
                        >
                          <RotateCcw className="h-3.5 w-3.5" />
                          Tekrar Dene
                        </Button>
                      )}
                    </div>

                    <div className="mt-1.5 flex items-center justify-between gap-1 border-t border-border pt-2">
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => void handleCopyCaption(job)}
                        className="h-7 px-2 text-[11px]"
                      >
                        {isCopied ? (
                          <>
                            <Check className="h-3.5 w-3.5 text-status-emerald" />
                            <span className="text-status-emerald">Kopyalandı</span>
                          </>
                        ) : (
                          <>
                            <Copy className="h-3.5 w-3.5" />
                            Açıklama Kopyala
                          </>
                        )}
                      </Button>

                      <div className="flex items-center gap-0.5">
                        {job.download_url && (
                          <a
                            href={job.download_url}
                            download
                            title="İndir"
                            aria-label="Görseli indir"
                            className={buttonVariants({
                              variant: 'ghost',
                              size: 'icon',
                              className: 'h-7 w-7',
                            })}
                          >
                            <Download className="h-3.5 w-3.5" />
                          </a>
                        )}
                        <Button
                          variant="ghost"
                          size="icon"
                          disabled={isBusy}
                          onClick={() => void handleOpenFolder(job)}
                          title="Klasörü Aç"
                          aria-label="Klasörü Aç"
                          className="h-7 w-7"
                        >
                          <FolderOpen className="h-3.5 w-3.5" />
                        </Button>
                      </div>
                    </div>
                  </div>
                </div>
              </article>
            )
          })}
        </div>
      )}
    </div>
  )
}
