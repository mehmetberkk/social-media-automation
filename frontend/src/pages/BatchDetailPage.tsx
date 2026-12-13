import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import {
  ArrowLeft,
  CheckCheck,
  Download,
  ExternalLink,
  Image as ImageIcon,
  Loader2,
  Play,
  RefreshCw,
  RotateCcw,
  Save,
} from 'lucide-react'
import {
  api,
  ApiError,
  type BatchDetailResponse,
  type BatchJob,
  type TextFieldSpec,
} from '@/lib/api'
import {
  formatShortDate,
  getJobStatusTone,
  humanizeWarning,
  isJobInProgressStatus,
} from '@/lib/utils'
import { Badge } from '@/components/ui/badge'
import { Button, buttonVariants } from '@/components/ui/button'
import { EmptyState } from '@/components/ui/empty-state'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { Textarea } from '@/components/ui/textarea'

interface JobDraft {
  text_fields: Record<string, string>
  caption: string
  dirty: boolean
}

function buildDraftFromJob(job: BatchJob, specs: TextFieldSpec[]): JobDraft {
  const fields: Record<string, string> = {}
  for (const spec of specs) {
    fields[spec.name] = String(job.text_fields?.[spec.name] ?? '')
  }
  for (const [key, val] of Object.entries(job.text_fields ?? {})) {
    if (!(key in fields)) {
      fields[key] = String(val ?? '')
    }
  }
  return {
    text_fields: fields,
    caption: job.caption ?? '',
    dirty: false,
  }
}

export function BatchDetailPage() {
  const { batchId } = useParams<{ batchId: string }>()
  const numericBatchId = Number(batchId)

  const [detail, setDetail] = useState<BatchDetailResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const [drafts, setDrafts] = useState<Record<number, JobDraft>>({})
  const [busyBatchAction, setBusyBatchAction] = useState<'enqueue' | 'approve' | null>(null)
  const [busyJobAction, setBusyJobAction] = useState<Record<number, string>>({})
  const [jobNotices, setJobNotices] = useState<Record<number, { text: string; tone: 'emerald' | 'rose' }>>({})

  const draftsRef = useRef(drafts)
  draftsRef.current = drafts

  const syncDraftsFromDetail = useCallback((payload: BatchDetailResponse) => {
    setDrafts((prev) => {
      const next: Record<number, JobDraft> = { ...prev }
      for (const job of payload.jobs) {
        if (!prev[job.id] || !prev[job.id].dirty) {
          next[job.id] = buildDraftFromJob(job, payload.template.text_field_specs)
        }
      }
      return next
    })
  }, [])

  const fetchBatch = useCallback(
    async (silent = false) => {
      if (!Number.isFinite(numericBatchId) || numericBatchId <= 0) {
        setError('Geçersiz parti kimliği.')
        setLoading(false)
        return
      }
      if (!silent) {
        setLoading(true)
        setError(null)
      }
      try {
        const res = await api.getBatchDetail(numericBatchId)
        setDetail(res)
        syncDraftsFromDetail(res)
      } catch (err) {
        if (!silent) {
          setError(err instanceof ApiError ? err.message : 'Parti bilgileri yüklenemedi.')
        }
      } finally {
        if (!silent) setLoading(false)
      }
    },
    [numericBatchId, syncDraftsFromDetail],
  )

  useEffect(() => {
    void fetchBatch(false)
  }, [fetchBatch])

  const hasActiveRender = useMemo(() => {
    if (!detail) return false
    if (detail.queue_summary.has_queued) return true
    return detail.jobs.some((job) => isJobInProgressStatus(job.status))
  }, [detail])

  // Silent 2.5s polling while any job is queued/rendering; stops automatically when done
  useEffect(() => {
    if (!hasActiveRender) return
    const interval = window.setInterval(() => {
      void fetchBatch(true)
    }, 2500)
    return () => window.clearInterval(interval)
  }, [hasActiveRender, fetchBatch])

  const setJobNotice = (jobId: number, text: string, tone: 'emerald' | 'rose' = 'emerald') => {
    setJobNotices((prev) => ({ ...prev, [jobId]: { text, tone } }))
    window.setTimeout(() => {
      setJobNotices((prev) => {
        if (prev[jobId]?.text !== text) return prev
        const copy = { ...prev }
        delete copy[jobId]
        return copy
      })
    }, 3200)
  }

  const updateDraftField = (jobId: number, fieldName: string, value: string) => {
    setDrafts((prev) => {
      const current = prev[jobId]
      if (!current) return prev
      return {
        ...prev,
        [jobId]: {
          ...current,
          dirty: true,
          text_fields: {
            ...current.text_fields,
            [fieldName]: value,
          },
        },
      }
    })
  }

  const updateDraftCaption = (jobId: number, value: string) => {
    setDrafts((prev) => {
      const current = prev[jobId]
      if (!current) return prev
      return {
        ...prev,
        [jobId]: {
          ...current,
          dirty: true,
          caption: value,
        },
      }
    })
  }

  const handleEnqueueAll = async () => {
    if (!detail) return
    setBusyBatchAction('enqueue')
    try {
      const res = await api.enqueueBatch(detail.batch.id)
      setDetail({
        batch: res.batch,
        template: res.template,
        queue_summary: res.queue_summary,
        jobs: res.jobs,
      })
      syncDraftsFromDetail(res)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Render kuyruğuna alınamadı.')
    } finally {
      setBusyBatchAction(null)
    }
  }

  const handleApproveAll = async () => {
    if (!detail) return
    setBusyBatchAction('approve')
    try {
      const res = await api.approveAllBatchJobs(detail.batch.id)
      setDetail({
        batch: res.batch,
        template: res.template,
        queue_summary: res.queue_summary,
        jobs: res.jobs,
      })
      syncDraftsFromDetail(res)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Toplu onay işlemi başarısız.')
    } finally {
      setBusyBatchAction(null)
    }
  }

  const handleSaveJob = async (job: BatchJob) => {
    if (!detail) return
    const draft = draftsRef.current[job.id]
    if (!draft) return

    setBusyJobAction((prev) => ({ ...prev, [job.id]: 'save' }))
    try {
      const res = await api.saveBatchJobText(detail.batch.id, job.id, {
        text_fields: draft.text_fields,
        caption: draft.caption,
      })
      setDetail((prev) =>
        prev
          ? {
              ...prev,
              queue_summary: res.queue_summary,
              jobs: prev.jobs.map((j) => (j.id === job.id ? res.job : j)),
            }
          : prev,
      )
      setDrafts((prev) => ({
        ...prev,
        [job.id]: buildDraftFromJob(res.job, detail.template.text_field_specs),
      }))
      setJobNotice(job.id, 'Metinler kaydedildi.', 'emerald')
    } catch (err) {
      setJobNotice(
        job.id,
        err instanceof ApiError ? err.message : 'Kaydedilemedi.',
        'rose',
      )
    } finally {
      setBusyJobAction((prev) => {
        const copy = { ...prev }
        delete copy[job.id]
        return copy
      })
    }
  }

  const handleRegenerateJob = async (job: BatchJob) => {
    if (!detail) return
    setBusyJobAction((prev) => ({ ...prev, [job.id]: 'regenerate' }))
    try {
      const res = await api.regenerateBatchJob(detail.batch.id, job.id)
      setDetail((prev) =>
        prev
          ? {
              ...prev,
              queue_summary: res.queue_summary,
              jobs: prev.jobs.map((j) => (j.id === job.id ? res.job : j)),
            }
          : prev,
      )
      setDrafts((prev) => ({
        ...prev,
        [job.id]: buildDraftFromJob(res.job, detail.template.text_field_specs),
      }))
      if (res.error) {
        setJobNotice(job.id, res.error, 'rose')
      } else {
        setJobNotice(job.id, res.notice || 'Varyasyon yenilendi.', 'emerald')
      }
    } catch (err) {
      setJobNotice(
        job.id,
        err instanceof ApiError ? err.message : 'Varyasyon yenilenemedi.',
        'rose',
      )
    } finally {
      setBusyJobAction((prev) => {
        const copy = { ...prev }
        delete copy[job.id]
        return copy
      })
    }
  }

  const handleRetryOrEnqueueJob = async (job: BatchJob) => {
    if (!detail) return
    setBusyJobAction((prev) => ({ ...prev, [job.id]: 'retry' }))
    try {
      if (job.status === 'HATA') {
        const res = await api.retryBatchJob(detail.batch.id, job.id)
        setDetail((prev) =>
          prev
            ? {
                ...prev,
                queue_summary: res.queue_summary,
                jobs: prev.jobs.map((j) => (j.id === job.id ? res.job : j)),
              }
            : prev,
        )
        setJobNotice(job.id, 'Tekrar render kuyruğuna alındı.', 'emerald')
      } else {
        const res = await api.enqueueBatch(detail.batch.id, [job.id])
        setDetail({
          batch: res.batch,
          template: res.template,
          queue_summary: res.queue_summary,
          jobs: res.jobs,
        })
        setJobNotice(job.id, 'Render kuyruğuna eklendi.', 'emerald')
      }
    } catch (err) {
      setJobNotice(
        job.id,
        err instanceof ApiError ? err.message : 'Render başlatılamadı.',
        'rose',
      )
    } finally {
      setBusyJobAction((prev) => {
        const copy = { ...prev }
        delete copy[job.id]
        return copy
      })
    }
  }

  if (loading && !detail) {
    return (
      <div className="max-w-5xl space-y-6 pt-1">
        <Skeleton className="h-8 w-64" />
        <Skeleton className="h-1 w-full max-w-md" />
        <div className="space-y-5">
          {Array.from({ length: 2 }).map((_, idx) => (
            <div
              key={idx}
              className="grid grid-cols-1 overflow-hidden rounded-lg border border-border bg-surface lg:grid-cols-[310px_minmax(0,1fr)]"
            >
              <Skeleton className="aspect-[4/5] w-full rounded-none" />
              <div className="space-y-4 p-5">
                <Skeleton className="h-6 w-1/3" />
                <Skeleton className="h-10 w-full" />
                <Skeleton className="h-24 w-full" />
              </div>
            </div>
          ))}
        </div>
      </div>
    )
  }

  if (error && !detail) {
    return (
      <EmptyState
        title="Parti bulunamadı"
        description={error}
        action={
          <Link to="/studio" className={buttonVariants({ variant: 'outline', size: 'md' })}>
            Dağıtım Panosuna Dön
          </Link>
        }
      />
    )
  }

  if (!detail) return null

  const { batch, template, queue_summary: summary, jobs } = detail
  const progressRatio =
    summary.total > 0 ? Math.min(1, summary.rendered_count / summary.total) : 0

  const canEnqueue = summary.ready_count > 0
  const canApproveAll = summary.awaiting_approval_count > 0

  return (
    <div className="max-w-5xl space-y-6 overflow-visible pt-1">
      {/* Header */}
      <div className="space-y-4">
        <Link
          to="/studio"
          className="inline-flex items-center gap-1.5 text-xs text-muted-foreground hover:text-foreground"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          Dağıtım Panosu
        </Link>

        <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <div className="flex flex-wrap items-center gap-2.5">
              <h1 className="text-xl font-semibold tracking-tight text-foreground">
                {batch.concept_name}
              </h1>
              <span className="text-xs text-muted-foreground">
                Parti{' '}
                <span className="font-mono tabular-nums">#{batch.id}</span> ·{' '}
                <span className="font-mono tabular-nums">
                  {formatShortDate(batch.target_date)}
                </span>
              </span>
            </div>
            <p className="mt-1 text-xs tabular-nums text-muted-foreground">
              <span className="font-mono tabular-nums">
                {summary.rendered_count}/{summary.total}
              </span>{' '}
              tamamlandı
              {summary.queued_count > 0 && ` · ${summary.queued_count} kuyrukta`}
              {summary.ready_count > 0 && ` · ${summary.ready_count} metin hazır`}
              {summary.error_count > 0 && ` · ${summary.error_count} hata`}
            </p>
          </div>

          {/* Contextual header actions (strictly at most 1 filled primary button) */}
          <div className="flex items-center gap-2">
            {canEnqueue && canApproveAll && (
              <Button
                variant="outline"
                size="md"
                disabled={busyBatchAction !== null}
                onClick={() => void handleApproveAll()}
              >
                {busyBatchAction === 'approve' ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <CheckCheck className="h-4 w-4" />
                )}
                Tümünü Onayla
              </Button>
            )}

            {canEnqueue ? (
              <Button
                variant="primary"
                size="md"
                disabled={busyBatchAction !== null}
                onClick={() => void handleEnqueueAll()}
              >
                {busyBatchAction === 'enqueue' ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <Play className="h-4 w-4" />
                )}
                Render Kuyruğuna Al
              </Button>
            ) : canApproveAll ? (
              <Button
                variant="primary"
                size="md"
                disabled={busyBatchAction !== null}
                onClick={() => void handleApproveAll()}
              >
                {busyBatchAction === 'approve' ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <CheckCheck className="h-4 w-4" />
                )}
                Tümünü Onayla
              </Button>
            ) : null}
          </div>
        </div>

        {/* Thin Progress Bar (scaleX) */}
        <div className="max-w-md space-y-1.5">
          <div className="h-1 w-full overflow-hidden rounded-full bg-zinc-200 dark:bg-zinc-800">
            <div
              className={`h-full w-full origin-left transition-transform duration-300 ease-out ${
                progressRatio >= 1 && summary.error_count === 0
                  ? 'bg-status-emerald/80'
                  : 'bg-zinc-500 dark:bg-zinc-400'
              }`}
              style={{ transform: `scaleX(${progressRatio})` }}
            />
          </div>
          {hasActiveRender && (
            <div className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
              <Loader2 className="h-3 w-3 animate-spin text-status-amber" />
              <span>Render kuyruğu işleniyor, durum otomatik güncelleniyor.</span>
            </div>
          )}
        </div>
      </div>

      {error && (
        <div className="rounded-md border border-status-rose/30 bg-status-rose-bg px-3.5 py-2.5 text-xs text-status-rose">
          {error}
        </div>
      )}

      {/* Branch Job Cards (2-column horizontal studio layout on desktop) */}
      <div className="space-y-5">
        {jobs.map((job) => {
          const draft = drafts[job.id] ?? buildDraftFromJob(job, template.text_field_specs)
          const tone = getJobStatusTone(job.status)
          const busyAction = busyJobAction[job.id]
          const isQueued = isJobInProgressStatus(job.status)
          const notice = jobNotices[job.id]
          const mediaSrc = job.media_url
            ? `${job.media_url}?v=${encodeURIComponent(job.updated_at || String(job.id))}`
            : null

          return (
            <section
              key={job.id}
              className="grid grid-cols-1 overflow-hidden rounded-lg border border-border bg-surface lg:grid-cols-[310px_minmax(0,1fr)]"
            >
              {/* Left: 4:5 Preview */}
              <div className="border-b border-border bg-elevated/50 lg:border-b-0 lg:border-r">
                <div className="relative aspect-[4/5] w-full overflow-hidden bg-elevated">
                  {mediaSrc ? (
                    job.is_video ? (
                      <video src={mediaSrc} controls className="h-full w-full object-cover" />
                    ) : (
                      <img
                        src={mediaSrc}
                        alt={`${job.branch_name} önizleme`}
                        className="h-full w-full object-cover"
                      />
                    )
                  ) : (
                    <div className="flex h-full w-full flex-col items-center justify-center gap-2 px-4 text-center text-muted-foreground">
                      {isQueued ? (
                        <>
                          <Loader2 className="h-5 w-5 animate-spin text-status-amber" />
                          <span className="text-xs text-muted-foreground">
                            Render ediliyor...
                          </span>
                        </>
                      ) : (
                        <>
                          <ImageIcon className="h-5 w-5" />
                          <span className="text-xs text-muted-foreground">
                            Metin onaylandığında görsel burada görünür
                          </span>
                        </>
                      )}
                    </div>
                  )}
                </div>
              </div>

              {/* Right: Header, Warnings, Editable Fields, Actions */}
              <div className="flex min-w-0 flex-col">
                <div className="flex items-center justify-between gap-3 border-b border-border px-5 py-3.5">
                  <div className="min-w-0">
                    <h2 className="truncate text-sm font-medium tracking-tight text-foreground">
                      {job.branch_name}
                    </h2>
                    <p className="truncate font-mono text-[11px] text-muted-foreground">
                      {job.branch_handle}
                    </p>
                  </div>
                  <Badge tone={tone} dot>
                    {job.status_label}
                  </Badge>
                </div>

                <div className="flex flex-1 flex-col gap-3.5 p-5">
                  {job.warnings.length > 0 && (
                    <div className="rounded border border-status-amber/25 bg-status-amber-bg px-3 py-2 text-[11px] leading-relaxed text-status-amber">
                      {job.warnings.map(humanizeWarning).join(' · ')}
                    </div>
                  )}

                  {job.error_message && (
                    <div className="rounded border border-status-rose/25 bg-status-rose-bg px-3 py-2 text-[11px] leading-relaxed text-status-rose">
                      {job.error_message}
                    </div>
                  )}

                  {notice && (
                    <div
                      className={
                        notice.tone === 'rose'
                          ? 'rounded border border-status-rose/25 bg-status-rose-bg px-3 py-2 text-[11px] text-status-rose'
                          : 'rounded border border-status-emerald/25 bg-status-emerald-bg px-3 py-2 text-[11px] text-status-emerald'
                      }
                    >
                      {notice.text}
                    </div>
                  )}

                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    {template.text_field_specs.map((spec) => {
                      const val = draft.text_fields[spec.name] ?? ''
                      const isTextarea = spec.type === 'textarea'
                      return (
                        <div
                          key={spec.name}
                          className={isTextarea ? 'space-y-1 sm:col-span-2' : 'space-y-1'}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <label
                              htmlFor={`job-${job.id}-${spec.name}`}
                              className="text-[11px] font-medium text-muted-foreground"
                            >
                              {spec.label}
                            </label>
                            {spec.max_chars && (
                              <span className="font-mono text-[10px] tabular-nums text-muted-foreground">
                                {val.length}/{spec.max_chars}
                              </span>
                            )}
                          </div>
                          {isTextarea ? (
                            <Textarea
                              id={`job-${job.id}-${spec.name}`}
                              value={val}
                              disabled={isQueued || Boolean(busyAction)}
                              placeholder={spec.placeholder ?? ''}
                              maxLength={spec.max_chars ?? undefined}
                              onChange={(e) =>
                                updateDraftField(job.id, spec.name, e.target.value)
                              }
                              className="min-h-[60px] text-xs"
                            />
                          ) : (
                            <Input
                              id={`job-${job.id}-${spec.name}`}
                              value={val}
                              disabled={isQueued || Boolean(busyAction)}
                              placeholder={spec.placeholder ?? ''}
                              maxLength={spec.max_chars ?? undefined}
                              onChange={(e) =>
                                updateDraftField(job.id, spec.name, e.target.value)
                              }
                              className="h-8 text-xs"
                            />
                          )}
                        </div>
                      )
                    })}

                    <div className="space-y-1 sm:col-span-2">
                      <label
                        htmlFor={`job-${job.id}-caption`}
                        className="text-[11px] font-medium text-muted-foreground"
                      >
                        Paylaşım Açıklaması
                      </label>
                      <Textarea
                        id={`job-${job.id}-caption`}
                        value={draft.caption}
                        disabled={isQueued || Boolean(busyAction)}
                        onChange={(e) => updateDraftCaption(job.id, e.target.value)}
                        className="min-h-[68px] text-xs"
                      />
                    </div>
                  </div>

                  {/* Card Actions */}
                  <div className="mt-auto flex flex-wrap items-center justify-between gap-2 border-t border-border pt-3.5">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={isQueued || Boolean(busyAction)}
                        onClick={() => void handleSaveJob(job)}
                      >
                        {busyAction === 'save' ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <Save className="h-3.5 w-3.5" />
                        )}
                        {draft.dirty ? 'Kaydet *' : 'Kaydet'}
                      </Button>

                      <Button
                        variant="outline"
                        size="sm"
                        disabled={isQueued || Boolean(busyAction)}
                        onClick={() => void handleRegenerateJob(job)}
                      >
                        {busyAction === 'regenerate' ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <RefreshCw className="h-3.5 w-3.5" />
                        )}
                        Varyasyonu Yenile
                      </Button>
                    </div>

                    <div className="flex flex-wrap items-center gap-1">
                      {(job.status === 'HATA' || job.status === 'METIN_HAZIR') && (
                        <Button
                          variant="ghost"
                          size="sm"
                          disabled={isQueued || Boolean(busyAction)}
                          onClick={() => void handleRetryOrEnqueueJob(job)}
                          className="h-7 px-2 text-[11px]"
                        >
                          <RotateCcw className="h-3.5 w-3.5" />
                          Tekrar Render
                        </Button>
                      )}

                      {job.editor_url && (
                        <a
                          href={`${job.editor_url}?from=studio&batch=${job.batch_id}`}
                          className={buttonVariants({
                            variant: 'ghost',
                            size: 'sm',
                            className: 'h-7 px-2 text-[11px]',
                          })}
                        >
                          <ExternalLink className="h-3.5 w-3.5" />
                          Editörde Aç
                        </a>
                      )}

                      {job.download_url && (
                        <a
                          href={job.download_url}
                          download
                          className={buttonVariants({
                            variant: 'ghost',
                            size: 'sm',
                            className: 'h-7 px-2 text-[11px]',
                          })}
                        >
                          <Download className="h-3.5 w-3.5" />
                          İndir
                        </a>
                      )}
                    </div>
                  </div>
                </div>
              </div>
            </section>
          )
        })}
      </div>
    </div>
  )
}
