import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import {
  ArrowLeft,
  Check,
  CheckCheck,
  Download,
  ExternalLink,
  Image as ImageIcon,
  Loader2,
  PackageCheck,
  Play,
  RefreshCw,
  RotateCcw,
  Save,
  ScanEye,
  Sparkles,
  Trash2,
  Wrench,
} from 'lucide-react'
import {
  api,
  ApiError,
  type VisualQAIssue,
  type VisualQAReport,
  type AIBackgroundTheme,
  type BackgroundPoolItem,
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
import { useStudioDialog } from '@/components/StudioDialogProvider'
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

const QA_LABELS: Record<string, { label: string; tone: 'emerald' | 'amber' | 'rose' | 'neutral' }> = {
  PASS: { label: 'QA Geçti', tone: 'emerald' },
  WARN: { label: 'QA Uyarı', tone: 'amber' },
  FAIL: { label: 'QA Sorunlu', tone: 'rose' },
  SKIPPED: { label: 'QA Atlandı', tone: 'neutral' },
}

const QA_METRIC_LABELS: Record<string, string> = {
  center_luma_stddev: 'Orta alan doluluğu',
  center_contrast_ratio: 'Orta alan kontrastı',
  logo_band_luma_stddev: 'Logo bandı doluluğu',
  logo_band_contrast_ratio: 'Logo bandı kontrastı',
  design_variant: 'İskelet',
  score_10: 'AI puanı',
}

const QA_ISSUE_LABELS_TR: Record<string, string> = {
  DEAD_CENTER_VOID: 'Orta alan boş veya tekdüze görünüyor.',
  EMPTY_LOGO_BAND: 'Alt logo bandı boş veya okunaksız görünüyor.',
  OUTDATED_YEAR: 'Afiş metninde geçmiş yıl tespit edildi.',
  INVALID_RESOLUTION: 'Çözünürlük standart 4:5 (1080×1350) ölçüsüne uymuyor.',
  EDGE_CLIP: 'Metin veya rozet güvenli kenar boşluğuna taşıyor.',
  SAFE_ZONE_VIOLATION: 'Metin veya rozet güvenli kenar boşluğuna taşıyor.',
  EDGE_OVERFLOW: 'Metin veya rozet güvenli kenar boşluğuna taşıyor.',
  BACKGROUND_MISMATCH: 'Seçili iskelet ile arka plan kompozisyonu uyumsuz.',
  BACKGROUND_VARIANT_MISMATCH: 'Seçili iskelet ile arka plan kompozisyonu uyumsuz.',
  MISSING_INSTITUTION_TYPE: 'Logo alanında kurum türü (KURS) veya marka bilgisi eksik.',
  MISSING_LOGO_TEXT: 'Logo alanında kurum türü (KURS) veya marka bilgisi eksik.',
  LOW_CONTRAST: 'Metin ve arka plan arasındaki kontrast yetersiz.',
  TEXT_OVERFLOW: 'Başlık veya rozet kenarlarla çakışıyor.',
  BADGE_CLIP: 'Başlık veya rozet kenarlarla çakışıyor.',
  CORRUPT_IMAGE: 'Görsel dosyası okunamadı veya bozuk.',
  UNKNOWN_VARIANT: 'Bilinmeyen iskelet; iskelete özgü kontroller atlandı.',
  TURKISH_TYPO_IN_IMAGE: 'Görsele gömülü Türkçe tipografide imla veya harf hatası şüphesi var.',
  SUBJECT_OCCLUSION: 'Dinamik metin kutusu görseldeki yüz veya ana özneyle çakışıyor.',
  IN_SCENE_GIBBERISH_TEXT:
    'Sahnedeki defter, kitap, tahta veya kağıt üzerinde okunaksız/sahte (gibberish) yazı tespit edildi.',
  FORBIDDEN_PALETTE_LEAK:
    'Marka DNA renk kilidi dışına çıkan (yasaklı pastel/neon vb.) renk sızıntısı tespit edildi.',
  MISSING_BACKGROUND: 'Görsel arka planı eksik veya boş render edildi.',
  EMPTY_AI_POSTER: 'AI afiş arka planı boş veya tekdüze düz renk olarak üretilmiş.',
  REELS_EMPTY_SAFE_ZONE: 'Reels 9:16 orta güvenli alanı boş veya tekdüze görünüyor.',
  REELS_BOTTOM_UI_OVERLAP: 'Reels alt %16 Instagram arayüz bölgesinde taşma/çakışma riski var.',
  REELS_RIGHT_UI_RISK: 'Reels sağ %14 Instagram ikon bölgesinde içerik sıkışması riski var.',
  REELS_FRAME_EXTRACTION_FAILED: 'Reels videosundan kalite kontrol kareleri okunamadı.',
}

function resolveQaIssueDisplay(issue: VisualQAIssue): { code: string; label: string } {
  const code = String(issue.code ?? '').trim().toUpperCase()
  if (code && QA_ISSUE_LABELS_TR[code]) {
    return { code, label: QA_ISSUE_LABELS_TR[code] }
  }
  const msgTr = String(issue.message_tr ?? '').trim()
  if (msgTr && msgTr.toUpperCase() !== code) {
    return { code, label: msgTr }
  }
  const msg = String(issue.message ?? '').trim()
  if (msg && msg.toUpperCase() !== code) {
    return { code, label: msg }
  }
  return { code: code || msg, label: '' }
}

function QaPanel({
  job,
  busy,
  autoFixBusy,
  disabled,
  onVision,
  onAutoFix,
}: {
  job: BatchJob
  busy: boolean
  autoFixBusy: boolean
  disabled: boolean
  onVision: () => void
  onAutoFix: () => void
}) {
  const [open, setOpen] = useState(false)
  const status = job.visual_qa_status ?? null
  const report: VisualQAReport | null = job.visual_qa_report ?? null
  const meta = status ? QA_LABELS[status] : null
  const isActionableQa = status === 'FAIL' || status === 'WARN'
  const isPublished = job.status === 'PAYLASILDI'
  const metricRows = report
    ? Object.entries(report.metrics ?? {}).filter(
        ([key, val]) => key in QA_METRIC_LABELS && val !== null && val !== '',
      )
    : []

  return (
    <div className="space-y-2 rounded-md border border-border bg-elevated/40 px-3 py-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          {meta ? (
            <button
              type="button"
              onClick={() => setOpen((v) => !v)}
              aria-expanded={open}
              className="cursor-pointer"
            >
              <Badge tone={meta.tone} dot>
                {meta.label}
              </Badge>
            </button>
          ) : (
            <span className="text-[11px] text-muted-foreground">Görsel QA henüz çalışmadı</span>
          )}
          {report && (
            <span className="text-[10px] text-muted-foreground">
              {report.source === 'vision' ? 'AI Vision' : 'Piksel denetimi'}
              {typeof report.score_10 === 'number' ? ` · ${report.score_10}/10` : ''}
              {(job.visual_qa_retry_count ?? 0) > 0 ? ' · otomatik düzeltme denendi' : ''}
            </span>
          )}
        </div>
        {!job.is_video && (
          <Button
            variant="ghost"
            size="sm"
            disabled={disabled}
            onClick={onVision}
            className="h-7 px-2 text-[11px]"
          >
            {busy ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <ScanEye className="h-3.5 w-3.5" />
            )}
            {busy ? 'Denetleniyor...' : 'AI Gözüyle Denetle'}
          </Button>
        )}
      </div>

      {report && (open || status === 'FAIL' || report.source === 'vision') && (
        <div className="space-y-1.5 text-[11px] leading-relaxed text-muted-foreground">
          {report.issues.length === 0 && report.status !== 'SKIPPED' && (
            <p>Sorun bulunmadı.</p>
          )}
          {report.issues.length > 0 && (
            <ul className="list-disc space-y-1 pl-4">
              {report.issues.map((issue, idx) => {
                const { code, label } = resolveQaIssueDisplay(issue)
                return (
                  <li key={`${code || 'issue'}-${idx}`}>
                    <p className="text-foreground">
                      {code && (
                        <span className="font-mono text-[10px] text-muted-foreground">{code}</span>
                      )}
                      {code && label ? ' — ' : ''}
                      {label}
                    </p>
                    {issue.suggestion_tr && <p>Öneri: {issue.suggestion_tr}</p>}
                  </li>
                )
              })}
            </ul>
          )}
          {(report.suggestions_tr ?? []).map((tip, idx) => (
            <p key={`tip-${idx}`}>Öneri: {tip}</p>
          ))}
          {metricRows.length > 0 && (
            <p className="font-mono text-[10px] tabular-nums">
              {metricRows.map(([key, val]) => `${QA_METRIC_LABELS[key]}: ${String(val)}`).join(' · ')}
            </p>
          )}
        </div>
      )}

      {isActionableQa && !job.is_video && (
        <div className="flex flex-wrap items-center gap-2 border-t border-border/70 pt-2">
          {isPublished ? (
            <p className="text-[11px] text-muted-foreground">
              Paylaşıldı durumundaki işler kilitlidir; düzeltmek için yeni kampanya açın.
            </p>
          ) : (
            <>
              <Button
                variant="outline"
                size="sm"
                disabled={disabled}
                onClick={onAutoFix}
                className="h-7 px-2.5 text-[11px]"
              >
                {autoFixBusy ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Wrench className="h-3.5 w-3.5" />
                )}
                {autoFixBusy ? 'Düzeltiliyor...' : 'Otomatik Düzelt ve Yeniden Render Al'}
              </Button>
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
                  Editörde Düzelt
                </a>
              )}
            </>
          )}
        </div>
      )}
    </div>
  )
}

export function BatchDetailPage() {
  const { confirm, notify } = useStudioDialog()
  const { batchId } = useParams<{ batchId: string }>()
  const navigate = useNavigate()
  const numericBatchId = Number(batchId)

  const [detail, setDetail] = useState<BatchDetailResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const [drafts, setDrafts] = useState<Record<number, JobDraft>>({})
  const [busyBatchAction, setBusyBatchAction] = useState<
    | 'enqueue'
    | 'approve'
    | 'export'
    | 'publish-all'
    | 'delete-batch'
    | 'bulk-delete'
    | 'batch-vision-qa'
    | null
  >(null)
  const [includeRenderedInZip, setIncludeRenderedInZip] = useState(false)
  const [applyToBatch, setApplyToBatch] = useState(true)
  const [selectedJobIds, setSelectedJobIds] = useState<number[]>([])
  const [busyJobAction, setBusyJobAction] = useState<Record<number, string>>({})
  const [mediaCacheKeys, setMediaCacheKeys] = useState<Record<number, number>>({})
  const [poolBackgrounds, setPoolBackgrounds] = useState<BackgroundPoolItem[]>([])
  const [reelSettingsDrafts, setReelSettingsDrafts] = useState<
    Record<
      number,
      {
        theme_variant: AIBackgroundTheme
        overlay_mode: 'themed' | 'clean'
        selected_local_filename: string
        overlay_style: 'minimal_bottom' | 'top_title_and_bottom' | 'frame_band'
        include_outro: boolean
        keep_original_audio: boolean
      }
    >
  >({})

  const draftsRef = useRef(drafts)
  draftsRef.current = drafts
  const prevJobStatusRef = useRef<Record<number, string>>({})

  const syncJobMediaCacheKeys = useCallback((jobs: BatchJob[]) => {
    const updates: Record<number, number> = {}
    const now = Date.now()
    for (const job of jobs) {
      const prevStatus = prevJobStatusRef.current[job.id]
      if (
        prevStatus &&
        isJobInProgressStatus(prevStatus) &&
        !isJobInProgressStatus(job.status) &&
        job.media_url
      ) {
        updates[job.id] = now
      }
      prevJobStatusRef.current[job.id] = job.status
    }
    if (Object.keys(updates).length > 0) {
      setMediaCacheKeys((prev) => ({ ...prev, ...updates }))
    }
  }, [])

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
    setReelSettingsDrafts((prev) => {
      const next = { ...prev }
      for (const job of payload.jobs) {
        if (!prev[job.id]) {
          const ov = (job.layout_overrides ?? {}) as Record<string, unknown>
          const themeRaw = String(ov.themeVariant ?? 'navy')
          const overlayRaw = String(ov.overlayMode ?? 'themed')
          const ro = job.reel_overlay_settings
          const styleRaw = String(ro?.overlay_style ?? payload.batch.shared_params?.overlay_style ?? 'minimal_bottom')
          next[job.id] = {
            theme_variant:
              themeRaw === 'yellow' || themeRaw === 'light' ? themeRaw : 'navy',
            overlay_mode: overlayRaw === 'clean' ? 'clean' : 'themed',
            selected_local_filename: job.background_filename ?? '',
            overlay_style:
              styleRaw === 'top_title_and_bottom' || styleRaw === 'frame_band'
                ? styleRaw
                : 'minimal_bottom',
            include_outro: ro?.include_outro ?? (payload.batch.shared_params?.include_outro !== false),
            keep_original_audio:
              ro?.keep_original_audio ?? (payload.batch.shared_params?.keep_original_audio !== false),
          }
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
        setSelectedJobIds((prev) =>
          prev.filter((id) => res.jobs.some((job) => job.id === id)),
        )
        syncDraftsFromDetail(res)
        syncJobMediaCacheKeys(res.jobs)
      } catch (err) {
        if (!silent) {
          setError(err instanceof ApiError ? err.message : 'Parti bilgileri yüklenemedi.')
        }
      } finally {
        if (!silent) setLoading(false)
      }
    },
    [numericBatchId, syncDraftsFromDetail, syncJobMediaCacheKeys],
  )

  useEffect(() => {
    void fetchBatch(false)
  }, [fetchBatch])

  const conceptCodeForPool = detail?.batch.concept_code ?? null
  const isReelsBatch =
    detail?.batch.media_type === 'REELS' || detail?.template.format === 'REELS'

  useEffect(() => {
    if (!conceptCodeForPool || !isReelsBatch) return
    let cancelled = false
    api
      .listTemplateBackgrounds(conceptCodeForPool)
      .then((res) => {
        if (!cancelled) setPoolBackgrounds(res.backgrounds ?? [])
      })
      .catch(() => {
        if (!cancelled) setPoolBackgrounds([])
      })
    return () => {
      cancelled = true
    }
  }, [conceptCodeForPool, isReelsBatch])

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
      syncJobMediaCacheKeys(res.jobs)
    } catch (err) {
      await notify({
        title: 'Render kuyruğuna alınamadı',
        description:
          err instanceof ApiError ? err.message : 'Render kuyruğuna alınamadı.',
        tone: 'error',
      })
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
      syncJobMediaCacheKeys(res.jobs)
      const skipped = res.skipped_qa_failed_job_ids ?? []
      if (skipped.length > 0) {
        const names = res.jobs
          .filter((j) => skipped.includes(j.id))
          .map((j) => j.branch_name)
        await notify({
          title: 'Bazı işler toplu onaydan atlandı',
          description: `${skipped.length} iş "QA Sorunlu" olduğu için toplu onaydan atlandı. Kartından veya Editörden bilinçli olarak onaylayabilirsiniz.`,
          rows: [
            { label: 'Parti', value: `#${detail.batch.id} (${detail.batch.concept_name})` },
            { label: 'Atlanan', value: `${skipped.length} iş (QA Sorunlu)` },
          ],
          details: names,
          tone: 'warning',
        })
      }
    } catch (err) {
      await notify({
        title: 'Toplu onay başarısız',
        description:
          err instanceof ApiError ? err.message : 'Toplu onay işlemi başarısız.',
        tone: 'error',
      })
    } finally {
      setBusyBatchAction(null)
    }
  }

  const handleDownloadBatchZip = async () => {
    if (!detail) return
    setBusyBatchAction('export')
    try {
      const url = api.buildBatchExportUrl(detail.batch.id, includeRenderedInZip)
      const fallbackName = `parti-${detail.batch.id}-${detail.batch.concept_code}.zip`
      const { filename } = await api.downloadZipArchive(url, fallbackName)
      await notify({
        title: 'Dağıtım paketi indirildi',
        description: `ZIP paketi hazır: ${filename}`,
        rows: [
          { label: 'Dosya', value: filename },
          { label: 'Parti', value: `#${detail.batch.id} (${detail.batch.concept_name})` },
          {
            label: 'Kapsam',
            value: includeRenderedInZip
              ? 'Onaylı ve render edilenler'
              : 'Onaylı içerikler',
          },
        ],
        tone: 'success',
      })
    } catch (err) {
      await notify({
        title: 'ZIP paketi indirilemedi',
        description:
          err instanceof ApiError ? err.message : 'ZIP paketi indirilemedi.',
        tone: 'error',
      })
    } finally {
      setBusyBatchAction(null)
    }
  }

  const runDeleteBatch = async (force: boolean): Promise<void> => {
    if (!detail) return
    setBusyBatchAction('delete-batch')
    try {
      await api.deleteBatch(detail.batch.id, force)
      const deletedId = detail.batch.id
      const deletedConceptName = detail.batch.concept_name
      const deletedJobCount = detail.jobs.length
      navigate('/studio')
      void notify({
        title: 'Parti silindi',
        description: `Parti #${deletedId} ve bağlı işler kalıcı olarak silindi.`,
        rows: [
          { label: 'Kayıt', value: `Parti #${deletedId} (${deletedConceptName})` },
          { label: 'Kapsam', value: `${deletedJobCount} bağlı iş silindi` },
          { label: 'Paylaşımlı Havuz', value: 'Korunur' },
        ],
        tone: 'success',
      })
    } catch (err) {
      if (err instanceof ApiError && err.status === 409 && err.data?.requires_force && !force) {
        setBusyBatchAction(null)
        const forceAccepted = await confirm({
          title: 'Aktif render sürüyor',
          description:
            err.message ||
            `Parti #${detail.batch.id} içinde aktif render sürüyor. Zorla silmek ister misiniz?`,
          rows: [
            { label: 'Kayıt', value: `Parti #${detail.batch.id} (${detail.batch.concept_name})` },
            { label: 'Kapsam', value: `${detail.jobs.length} iş · zorla sil` },
            { label: 'Paylaşımlı Havuz', value: 'Korunur' },
          ],
          confirmLabel: 'Zorla Sil',
          cancelLabel: 'Vazgeç',
          tone: 'danger',
        })
        if (forceAccepted) {
          await runDeleteBatch(true)
        }
        return
      }
      await notify({
        title: 'Parti silinemedi',
        description: err instanceof ApiError ? err.message : 'Parti silinemedi.',
        tone: 'error',
      })
    } finally {
      setBusyBatchAction(null)
    }
  }

  const handleDeleteBatch = async () => {
    if (!detail) return
    const accepted = await confirm({
      title: `Parti #${detail.batch.id} silinsin mi?`,
      description: `Parti #${detail.batch.id}, bağlı ${detail.jobs.length} iş ve üretilen tüm çıktı dosyaları kalıcı olarak silinecek.`,
      rows: [
        { label: 'Kayıt', value: `Parti #${detail.batch.id} (${detail.batch.concept_name})` },
        { label: 'Kapsam', value: `Parti, ${detail.jobs.length} bağlı iş ve çıktıları` },
        { label: 'Paylaşımlı Havuz', value: 'Korunur' },
      ],
      confirmLabel: 'Partiyi Sil',
      cancelLabel: 'Vazgeç',
      tone: 'danger',
    })
    if (!accepted) return
    await runDeleteBatch(false)
  }

  const toggleJobSelection = (jobId: number) => {
    setSelectedJobIds((prev) =>
      prev.includes(jobId) ? prev.filter((id) => id !== jobId) : [...prev, jobId],
    )
  }

  const runDeleteJob = async (job: BatchJob, force: boolean): Promise<void> => {
    if (!detail) return
    setBusyJobAction((prev) => ({ ...prev, [job.id]: 'delete' }))
    try {
      await api.deleteJob(job.id, force)
      setSelectedJobIds((prev) => prev.filter((id) => id !== job.id))
      await fetchBatch(true)
      await notify({
        title: 'İş silindi',
        description: `"${job.branch_name}" işi ve çıktı dosyaları kalıcı olarak silindi.`,
        rows: [
          { label: 'Kayıt', value: `${job.branch_name} (#${job.id})` },
          { label: 'Kapsam', value: 'Tekil iş ve çıktı dosyası' },
          { label: 'Paylaşımlı Havuz', value: 'Korunur' },
        ],
        tone: 'success',
      })
    } catch (err) {
      if (err instanceof ApiError && err.status === 409 && err.data?.requires_force && !force) {
        setBusyJobAction((prev) => {
          const copy = { ...prev }
          delete copy[job.id]
          return copy
        })
        const forceAccepted = await confirm({
          title: 'Aktif render sürüyor',
          description:
            err.message ||
            `"${job.branch_name}" işinde aktif render sürüyor. Zorla silmek ister misiniz?`,
          rows: [
            { label: 'Kayıt', value: `${job.branch_name} (#${job.id})` },
            { label: 'Kapsam', value: 'Aktif render zorla sil' },
            { label: 'Paylaşımlı Havuz', value: 'Korunur' },
          ],
          confirmLabel: 'Zorla Sil',
          cancelLabel: 'Vazgeç',
          tone: 'danger',
        })
        if (forceAccepted) {
          await runDeleteJob(job, true)
        }
        return
      }
      await notify({
        title: 'İş silinemedi',
        description: err instanceof ApiError ? err.message : 'İş silinemedi.',
        tone: 'error',
      })
    } finally {
      setBusyJobAction((prev) => {
        const copy = { ...prev }
        delete copy[job.id]
        return copy
      })
    }
  }

  const handleDeleteJob = async (job: BatchJob) => {
    const accepted = await confirm({
      title: 'İş kalıcı olarak silinsin mi?',
      description: `"${job.branch_name}" işi ve üretilen dosyası kalıcı olarak silinecek.`,
      rows: [
        { label: 'Kayıt', value: `${job.branch_name} (#${job.id})` },
        { label: 'Kapsam', value: 'Tekil iş ve çıktı dosyası' },
        { label: 'Paylaşımlı Havuz', value: 'Korunur' },
      ],
      confirmLabel: 'Sil',
      cancelLabel: 'Vazgeç',
      tone: 'danger',
    })
    if (!accepted) return
    await runDeleteJob(job, false)
  }

  const runBulkDeleteJobs = async (targetIds: number[], force: boolean): Promise<void> => {
    if (!detail || targetIds.length === 0) return
    setBusyBatchAction('bulk-delete')
    try {
      const res = await api.bulkDeleteJobs(targetIds, force)
      setSelectedJobIds((prev) => prev.filter((id) => !res.deleted_ids.includes(id)))
      await fetchBatch(true)
      if (res.skipped_ids.length > 0 && !force) {
        const queuedSkipped = res.skipped_ids.filter((id) =>
          (res.skipped_reasons[String(id)] ?? '').toLowerCase().includes('render'),
        )
        if (queuedSkipped.length > 0) {
          setBusyBatchAction(null)
          const forceAccepted = await confirm({
            title: 'Aktif render sürüyor',
            description: `${res.deleted_ids.length} iş silindi. ${queuedSkipped.length} işte aktif render sürüyor; zorla silmek ister misiniz?`,
            rows: [
              { label: 'Kayıt', value: `${queuedSkipped.length} aktif iş` },
              { label: 'Silinen', value: `${res.deleted_ids.length} iş` },
              { label: 'Kapsam', value: 'Aktif render zorla sil' },
              { label: 'Paylaşımlı Havuz', value: 'Korunur' },
            ],
            confirmLabel: 'Zorla Sil',
            cancelLabel: 'Vazgeç',
            tone: 'danger',
          })
          if (forceAccepted) {
            await runBulkDeleteJobs(queuedSkipped, true)
          } else if (res.deleted_ids.length > 0) {
            await notify({
              title: 'Kısmi silme tamamlandı',
              description: `${res.deleted_ids.length} iş silindi, ${res.skipped_ids.length} atlandı.`,
              rows: [
                { label: 'Silinen', value: `${res.deleted_ids.length} iş` },
                { label: 'Atlanan', value: `${res.skipped_ids.length} iş` },
                { label: 'Paylaşımlı Havuz', value: 'Korunur' },
              ],
              tone: 'info',
            })
          }
          return
        }
      }
      await notify({
        title: 'Toplu silme tamamlandı',
        description: `${res.deleted_ids.length} iş silindi${
          res.skipped_ids.length > 0 ? `, ${res.skipped_ids.length} atlandı` : ''
        }.`,
        rows: [
          { label: 'Kayıt', value: `${res.deleted_ids.length} iş silindi` },
          {
            label: 'Kapsam',
            value:
              res.skipped_ids.length > 0
                ? `${res.skipped_ids.length} iş atlandı`
                : `Parti #${detail.batch.id} seçili işleri`,
          },
          { label: 'Paylaşımlı Havuz', value: 'Korunur' },
        ],
        tone: 'success',
      })
    } catch (err) {
      if (err instanceof ApiError && err.status === 409 && err.data?.requires_force && !force) {
        setBusyBatchAction(null)
        const forceAccepted = await confirm({
          title: 'Aktif render sürüyor',
          description:
            err.message ||
            'Seçilen işlerde aktif render sürüyor. Zorla silmek ister misiniz?',
          rows: [
            { label: 'Kayıt', value: `${targetIds.length} iş` },
            { label: 'Kapsam', value: 'Aktif render zorla sil' },
            { label: 'Paylaşımlı Havuz', value: 'Korunur' },
          ],
          confirmLabel: 'Zorla Sil',
          cancelLabel: 'Vazgeç',
          tone: 'danger',
        })
        if (forceAccepted) {
          await runBulkDeleteJobs(targetIds, true)
        }
        return
      }
      await notify({
        title: 'Toplu silme başarısız',
        description:
          err instanceof ApiError ? err.message : 'Toplu silme başarısız.',
        tone: 'error',
      })
    } finally {
      setBusyBatchAction(null)
    }
  }

  const handleBulkDeleteJobs = async () => {
    if (!detail || selectedJobIds.length === 0) return
    const targetIds = [...selectedJobIds]
    const accepted = await confirm({
      title: 'Seçilen işler silinsin mi?',
      description: `Seçilen ${targetIds.length} iş ve üretilen dosyaları kalıcı olarak silinecek.`,
      rows: [
        { label: 'Kayıt', value: `${targetIds.length} seçili iş` },
        { label: 'Kapsam', value: `Parti #${detail.batch.id} iş ve çıktıları` },
        { label: 'Paylaşımlı Havuz', value: 'Korunur' },
      ],
      confirmLabel: 'Onayla ve Sil',
      cancelLabel: 'Vazgeç',
      tone: 'danger',
    })
    if (!accepted) return
    await runBulkDeleteJobs(targetIds, false)
  }

  const handleMarkPublishedAll = async () => {
    if (!detail) return
    const approvedCount = detail.jobs.filter((j) => j.status === 'ONAYLANDI').length
    if (approvedCount === 0) return
    const skippedCount = detail.jobs.length - approvedCount

    const accepted = await confirm({
      title: 'Onaylılar paylaşıldı işaretlensin mi?',
      description: `${approvedCount} onaylı iş "Paylaşıldı" durumuna geçirilecek.`,
      rows: [
        { label: 'Parti', value: `#${detail.batch.id} (${detail.batch.concept_name})` },
        { label: 'Güncellenecek', value: `${approvedCount} onaylı iş` },
        ...(skippedCount > 0 ? [{ label: 'Atlanacak', value: `${skippedCount} iş` }] : []),
        { label: 'Yeni Durum', value: 'Paylaşıldı' },
      ],
      confirmLabel: 'Onayla ve İşaretle',
      cancelLabel: 'Vazgeç',
      tone: 'warning',
    })
    if (!accepted) return

    setBusyBatchAction('publish-all')
    try {
      const res = await api.markBatchPublishedAll(detail.batch.id)
      setDetail({
        batch: res.batch,
        template: res.template,
        queue_summary: res.queue_summary,
        jobs: res.jobs,
      })
      syncDraftsFromDetail(res)
      syncJobMediaCacheKeys(res.jobs)
      const skippedText =
        res.skipped_count > 0 ? ` (${res.skipped_count} iş mevcut durumu nedeniyle atlandı.)` : ''
      await notify({
        title: 'İşler paylaşıldı işaretlendi',
        description: `${res.updated_count} onaylı iş paylaşıldı olarak işaretlendi.${skippedText}`,
        rows: [
          { label: 'Parti', value: `#${detail.batch.id} (${detail.batch.concept_name})` },
          { label: 'İşaretlenen', value: `${res.updated_count} iş` },
          ...(res.skipped_count > 0 ? [{ label: 'Atlanan', value: `${res.skipped_count} iş` }] : []),
          { label: 'Yeni Durum', value: 'Paylaşıldı' },
        ],
        tone: 'success',
      })
    } catch (err) {
      await notify({
        title: 'Toplu işaretleme başarısız',
        description:
          err instanceof ApiError ? err.message : 'Toplu paylaşıldı işaretleme başarısız.',
        tone: 'error',
      })
    } finally {
      setBusyBatchAction(null)
    }
  }

  const handleSaveJob = async (job: BatchJob) => {
    if (!detail) return
    const draft = draftsRef.current[job.id]
    if (!draft) return
    const isLogoOnly = detail.batch.branch_mode === 'logo_only'
    const shouldApplyToBatch = isLogoOnly && applyToBatch

    setBusyJobAction((prev) => ({ ...prev, [job.id]: 'save' }))
    try {
      const res = await api.saveBatchJobText(detail.batch.id, job.id, {
        text_fields: draft.text_fields,
        caption: draft.caption,
        apply_to_batch: shouldApplyToBatch,
      })
      const siblingCount = res.applied_sibling_job_ids?.length ?? 0
      if (siblingCount > 0) {
        setDrafts((prev) => {
          const next = { ...prev }
          for (const sibId of res.applied_sibling_job_ids ?? []) {
            delete next[sibId]
          }
          next[job.id] = buildDraftFromJob(res.job, detail.template.text_field_specs)
          return next
        })
        await fetchBatch(true)
      } else {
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
        syncJobMediaCacheKeys([res.job])
      }
      await notify({
        title: 'Metinler kaydedildi',
        description:
          siblingCount > 0
            ? `Ana metin güncellendi ve ${siblingCount + 1} şubeye uygulandı.`
            : `${job.branch_name} metin değişiklikleri kaydedildi.`,
        rows: [
          {
            label: 'Kapsam',
            value:
              siblingCount > 0
                ? `Tüm şubeler (${siblingCount + 1} iş)`
                : job.branch_name,
          },
          { label: 'Durum', value: 'Metinler kaydedildi' },
        ],
        tone: 'success',
      })
    } catch (err) {
      await notify({
        title: 'Kaydedilemedi',
        description: err instanceof ApiError ? err.message : 'Kaydedilemedi.',
        tone: 'error',
      })
    } finally {
      setBusyJobAction((prev) => {
        const copy = { ...prev }
        delete copy[job.id]
        return copy
      })
    }
  }

  const handleBatchVisionQa = async () => {
    if (!detail) return
    setBusyBatchAction('batch-vision-qa')
    try {
      const res = await api.runBatchVisualQa(detail.batch.id, 'vision')
      setDetail({
        batch: res.batch,
        template: res.template,
        queue_summary: res.queue_summary,
        jobs: res.jobs,
      })
      syncDraftsFromDetail(res)
      syncJobMediaCacheKeys(res.jobs)

      const summaryRows: Array<{ label: string; value: string }> = [
        { label: 'Parti', value: `#${detail.batch.id} (${detail.batch.concept_name})` },
        { label: 'Denetlenen', value: `${res.checked_count} iş` },
        { label: 'QA Geçti', value: `${res.pass_count} iş` },
        { label: 'QA Uyarı', value: `${res.warn_count} iş` },
        { label: 'QA Sorunlu', value: `${res.fail_count} iş` },
      ]
      if (res.skipped_count > 0) {
        summaryRows.push({ label: 'Atlanan', value: `${res.skipped_count} iş (henüz render edilmedi)` })
      }
      if (res.error_count > 0) {
        summaryRows.push({ label: 'Hata', value: `${res.error_count} iş` })
      }
      const errorDetails = (res.errors ?? []).map(
        (item) => `${item.branch_name} (#${item.job_id}): ${item.detail}`,
      )

      await notify({
        title: 'Toplu AI Görsel Denetimi Tamamlandı',
        description:
          res.fail_count > 0
            ? `${res.checked_count} iş denetlendi; ${res.fail_count} iş QA Sorunlu olarak işaretlendi.`
            : `${res.checked_count} iş başarıyla denetlendi.`,
        rows: summaryRows,
        details: errorDetails.length > 0 ? errorDetails : undefined,
        tone: res.fail_count > 0 || res.error_count > 0 ? 'warning' : 'success',
      })
    } catch (err) {
      await notify({
        title: 'Toplu AI denetimi başarısız',
        description:
          err instanceof ApiError ? err.message : 'Toplu AI görsel denetimi başarısız oldu.',
        tone: 'error',
      })
    } finally {
      setBusyBatchAction(null)
    }
  }

  const handleApproveSingleJob = async (job: BatchJob) => {
    if (!detail) return
    const isQaFail = job.visual_qa_status === 'FAIL'
    if (isQaFail) {
      const qaIssues = (job.visual_qa_report?.issues ?? []).map((issue) => {
        const { code, label } = resolveQaIssueDisplay(issue)
        return code && label ? `${code}: ${label}` : label || code
      })
      const accepted = await confirm({
        title: 'QA Sorunlu İş Onaylansın mı?',
        description: `"${job.branch_name}" işi kalite kontrolünden geçemedi. Yine de bilinçli olarak onaylamak istediğinize emin misiniz?`,
        rows: [
          { label: 'Şube', value: job.branch_name },
          { label: 'QA Durumu', value: 'QA Sorunlu (FAIL)' },
          ...(typeof job.visual_qa_report?.score_10 === 'number'
            ? [{ label: 'AI Puanı', value: `${job.visual_qa_report.score_10}/10` }]
            : []),
          { label: 'Yeni Durum', value: 'Onaylandı' },
        ],
        details:
          qaIssues.length > 0
            ? qaIssues
            : ['Görsel QA kritik sorun tespit etti. İsterseniz önce otomatik düzeltme veya yeniden üretim deneyebilirsiniz.'],
        confirmLabel: 'Yine de Onayla',
        cancelLabel: 'Vazgeç',
        tone: 'warning',
      })
      if (!accepted) return
    }

    setBusyJobAction((prev) => ({ ...prev, [job.id]: 'approve-single' }))
    try {
      await api.approveJob(job.id)
      await fetchBatch(true)
      await notify({
        title: 'İş onaylandı',
        description: isQaFail
          ? `"${job.branch_name}" işi QA uyarısına rağmen operatör onayı ile onaylandı.`
          : `"${job.branch_name}" işi onaylandı.`,
        rows: [
          { label: 'Şube', value: job.branch_name },
          { label: 'Yeni Durum', value: 'Onaylandı' },
        ],
        tone: 'success',
      })
    } catch (err) {
      await notify({
        title: 'İş onaylanamadı',
        description: err instanceof ApiError ? err.message : 'İş onaylanamadı.',
        tone: 'error',
      })
    } finally {
      setBusyJobAction((prev) => {
        const copy = { ...prev }
        delete copy[job.id]
        return copy
      })
    }
  }

  const handleSaveAndRegenerateBackgroundJob = async (job: BatchJob) => {
    if (!detail) return
    const draft = draftsRef.current[job.id]
    if (!draft) return
    const isLogoOnly = detail.batch.branch_mode === 'logo_only'
    const shouldApplyToBatch = isLogoOnly && applyToBatch
    const eligibleCount = detail.jobs.filter(
      (j) => j.status !== 'RENDER_KUYRUKTA' && j.status !== 'PAYLASILDI',
    ).length

    if (shouldApplyToBatch && eligibleCount > 1) {
      const accepted = await confirm({
        title: 'Ana tasarım tüm şubeler için yenilensin mi?',
        description: `Yeni metin kaydedilecek, tek bir ana AI görseli yeniden üretilecek ve ${eligibleCount} şube işi yeniden render kuyruğuna alınacak.`,
        rows: [
          { label: 'Parti', value: `#${detail.batch.id} (${detail.batch.concept_name})` },
          { label: 'Kapsam', value: `Tüm şubeler (${eligibleCount} iş)` },
          { label: 'İşlem', value: '1 yeni ana görsel üret + tümünü render al' },
        ],
        confirmLabel: 'Yeniden Üret & Render Al',
        cancelLabel: 'Vazgeç',
        tone: 'warning',
      })
      if (!accepted) return
    }

    setBusyJobAction((prev) => ({ ...prev, [job.id]: 'save-regen-bg' }))
    try {
      const saveRes = await api.saveBatchJobText(detail.batch.id, job.id, {
        text_fields: draft.text_fields,
        caption: draft.caption,
        apply_to_batch: shouldApplyToBatch,
      })
      const siblingIds = saveRes.applied_sibling_job_ids ?? []
      setDrafts((prev) => {
        const next = { ...prev }
        if (shouldApplyToBatch) {
          for (const sibId of siblingIds) {
            delete next[sibId]
          }
        }
        next[job.id] = buildDraftFromJob(saveRes.job, detail.template.text_field_specs)
        return next
      })

      const retryRes = await api.retryBatchJob(detail.batch.id, job.id, {
        regenerate_background: true,
        apply_to_batch: shouldApplyToBatch,
      })
      if (shouldApplyToBatch && siblingIds.length > 0) {
        await fetchBatch(true)
      } else {
        setDetail((prev) =>
          prev
            ? {
                ...prev,
                queue_summary: retryRes.queue_summary,
                jobs: prev.jobs.map((j) => (j.id === job.id ? retryRes.job : j)),
              }
            : prev,
        )
        syncJobMediaCacheKeys([retryRes.job])
      }
      await notify({
        title: 'Yeni metinle görsel yenileniyor',
        description: shouldApplyToBatch
          ? `Tek ana görsel güncel metinle yeniden üretiliyor ve ${siblingIds.length + 1} şube yeniden render kuyruğuna alındı.`
          : `${job.branch_name} için eski AI afiş görseli temizlendi; güncel metinle yeni görsel üretilip render alınacak.`,
        rows: [
          {
            label: 'Kapsam',
            value: shouldApplyToBatch
              ? `Tüm şubeler (${siblingIds.length + 1} iş)`
              : job.branch_name,
          },
          { label: 'İşlem', value: 'AI Görsel Yeniden Üret + Render' },
          { label: 'Yeni Durum', value: 'Render kuyruğunda' },
        ],
        tone: 'success',
      })
    } catch (err) {
      await notify({
        title: 'Görsel yenileme başarısız',
        description:
          err instanceof ApiError
            ? err.message
            : 'Yeni metinle görsel yeniden üretimi başlatılamadı.',
        tone: 'error',
      })
    } finally {
      setBusyJobAction((prev) => {
        const copy = { ...prev }
        delete copy[job.id]
        return copy
      })
    }
  }

  const handleSaveAndRenderJob = async (job: BatchJob) => {
    if (!detail) return
    const draft = draftsRef.current[job.id]
    if (!draft) return
    const isLogoOnly = detail.batch.branch_mode === 'logo_only'
    const shouldApplyToBatch = isLogoOnly && applyToBatch

    setBusyJobAction((prev) => ({ ...prev, [job.id]: 'save-render' }))
    try {
      const saveRes = await api.saveBatchJobText(detail.batch.id, job.id, {
        text_fields: draft.text_fields,
        caption: draft.caption,
        apply_to_batch: shouldApplyToBatch,
      })
      const siblingIds = saveRes.applied_sibling_job_ids ?? []
      setDrafts((prev) => {
        const next = { ...prev }
        if (shouldApplyToBatch) {
          for (const sibId of siblingIds) {
            delete next[sibId]
          }
        }
        next[job.id] = buildDraftFromJob(saveRes.job, detail.template.text_field_specs)
        return next
      })

      const retryRes = await api.retryBatchJob(detail.batch.id, job.id, {
        apply_to_batch: shouldApplyToBatch,
      })
      if (shouldApplyToBatch && siblingIds.length > 0) {
        await fetchBatch(true)
      } else {
        setDetail((prev) =>
          prev
            ? {
                ...prev,
                queue_summary: retryRes.queue_summary,
                jobs: prev.jobs.map((j) => (j.id === job.id ? retryRes.job : j)),
              }
            : prev,
        )
        syncJobMediaCacheKeys([retryRes.job])
      }
      await notify({
        title: 'Render kuyruğuna alındı',
        description: shouldApplyToBatch
          ? `Ana metin kaydedildi ve ${siblingIds.length + 1} şube yeniden render kuyruğuna alındı.`
          : `${job.branch_name} metinleri kaydedildi ve yeniden render kuyruğuna alındı.`,
        rows: [
          {
            label: 'Kapsam',
            value: shouldApplyToBatch
              ? `Tüm şubeler (${siblingIds.length + 1} iş)`
              : job.branch_name,
          },
          { label: 'Yeni Durum', value: 'Render kuyruğunda' },
        ],
        tone: 'success',
      })
    } catch (err) {
      await notify({
        title: 'İşlem başarısız',
        description:
          err instanceof ApiError ? err.message : 'Kaydetme veya render başlatma başarısız.',
        tone: 'error',
      })
    } finally {
      setBusyJobAction((prev) => {
        const copy = { ...prev }
        delete copy[job.id]
        return copy
      })
    }
  }

  const handleVisionQa = async (job: BatchJob) => {
    setBusyJobAction((prev) => ({ ...prev, [job.id]: 'vision-qa' }))
    try {
      const res = await api.runJobVisualQa(job.id, 'vision')
      setDetail((prev) =>
        prev
          ? { ...prev, jobs: prev.jobs.map((j) => (j.id === job.id ? res.job : j)) }
          : prev,
      )
      await notify({
        title: 'AI denetimi tamamlandı',
        description: `${job.branch_name} için AI görsel denetimi tamamlandı.`,
        rows: [
          { label: 'Şube', value: job.branch_name },
          { label: 'QA Durumu', value: res.job.visual_qa_status ?? 'Tamamlandı' },
        ],
        tone: 'success',
      })
    } catch (err) {
      await notify({
        title: 'AI denetimi başarısız',
        description:
          err instanceof ApiError ? err.message : 'AI görsel denetimi başarısız oldu.',
        tone: 'error',
      })
    } finally {
      setBusyJobAction((prev) => {
        const copy = { ...prev }
        delete copy[job.id]
        return copy
      })
    }
  }

  const handleAutoFixQa = async (job: BatchJob) => {
    if (!detail) return
    setBusyJobAction((prev) => ({ ...prev, [job.id]: 'auto-fix' }))
    try {
      const res = await api.autoFixJobVisualQa(job.id)
      setDetail((prev) =>
        prev
          ? {
              ...prev,
              queue_summary: res.queue_summary ?? prev.queue_summary,
              jobs: prev.jobs.map((j) => (j.id === job.id ? res.job : j)),
            }
          : prev,
      )
      setDrafts((prev) => ({
        ...prev,
        [job.id]: buildDraftFromJob(res.job, detail.template.text_field_specs),
      }))
      syncJobMediaCacheKeys([res.job])
      void fetchBatch(true)
      await notify({
        title: 'Otomatik düzeltme uygulandı',
        description:
          res.fixed_actions_tr.length > 0
            ? `${job.branch_name} için otomatik düzeltme uygulandı ve yeniden render başlatıldı.`
            : `${job.branch_name} otomatik kontrol sonrası yeniden render kuyruğuna alındı.`,
        rows: [
          { label: 'Şube', value: job.branch_name },
          {
            label: 'İşlem',
            value:
              res.fixed_actions_tr.length > 0
                ? `${res.fixed_actions_tr.length} düzeltme uygulandı`
                : 'Yeniden render başlatıldı',
          },
          { label: 'Yeni Durum', value: 'Render kuyruğunda' },
        ],
        details: res.fixed_actions_tr.length > 0 ? res.fixed_actions_tr : undefined,
        tone: 'success',
      })
    } catch (err) {
      await notify({
        title: 'Otomatik düzeltme başarısız',
        description:
          err instanceof ApiError ? err.message : 'Otomatik düzeltme başarısız oldu.',
        tone: 'error',
      })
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
    const isLogoOnly = detail.batch.branch_mode === 'logo_only'
    const shouldApplyToBatch = isLogoOnly && applyToBatch
    setBusyJobAction((prev) => ({ ...prev, [job.id]: 'regenerate' }))
    try {
      const res = await api.regenerateBatchJob(detail.batch.id, job.id, {
        apply_to_batch: shouldApplyToBatch,
      })
      if (shouldApplyToBatch) {
        setDrafts((prev) => {
          const next = { ...prev }
          for (const j of detail.jobs) {
            if (j.status !== 'RENDER_KUYRUKTA' && j.status !== 'PAYLASILDI') {
              delete next[j.id]
            }
          }
          next[job.id] = buildDraftFromJob(res.job, detail.template.text_field_specs)
          return next
        })
        await fetchBatch(true)
      } else {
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
        syncJobMediaCacheKeys([res.job])
      }
      if (res.error) {
        await notify({
          title: 'Varyasyon yenilenemedi',
          description: res.error,
          tone: 'error',
        })
      } else {
        await notify({
          title: shouldApplyToBatch ? 'Ana metin yenilendi' : 'Varyasyon yenilendi',
          description:
            res.notice ||
            (shouldApplyToBatch
              ? 'Ana metin yeniden üretildi ve tüm şubelere uygulandı.'
              : `${job.branch_name} varyasyonu yenilendi.`),
          rows: [
            {
              label: 'Kapsam',
              value: shouldApplyToBatch ? 'Tüm şubeler' : job.branch_name,
            },
            {
              label: 'Durum',
              value: shouldApplyToBatch ? 'Ana metin yenilendi' : 'Varyasyon yenilendi',
            },
          ],
          tone: 'success',
        })
      }
    } catch (err) {
      await notify({
        title: 'Varyasyon yenilenemedi',
        description:
          err instanceof ApiError ? err.message : 'Varyasyon yenilenemedi.',
        tone: 'error',
      })
    } finally {
      setBusyJobAction((prev) => {
        const copy = { ...prev }
        delete copy[job.id]
        return copy
      })
    }
  }

  const handleApplyReelSettings = async (job: BatchJob, enqueue: boolean) => {
    if (!detail) return
    const cfg = reelSettingsDrafts[job.id] ?? {
      theme_variant: 'navy' as AIBackgroundTheme,
      overlay_mode: 'themed' as const,
      selected_local_filename: job.background_filename ?? '',
      overlay_style: 'minimal_bottom' as const,
      include_outro: true,
      keep_original_audio: true,
    }
    setBusyJobAction((prev) => ({ ...prev, [job.id]: 'reel-settings' }))
    try {
      const res = await api.updateReelJobSettings(detail.batch.id, job.id, {
        theme_variant: cfg.theme_variant,
        overlay_mode: cfg.overlay_mode,
        selected_local_filename: cfg.selected_local_filename,
        overlay_style: cfg.overlay_style,
        include_outro: cfg.include_outro,
        keep_original_audio: cfg.keep_original_audio,
        enqueue,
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
      syncJobMediaCacheKeys([res.job])
      await notify({
        title: 'Reels ayarları güncellendi',
        description: enqueue
          ? 'Reels ayarları kaydedildi ve yeniden render kuyruğuna alındı.'
          : 'Reels ayarları kaydedildi.',
        rows: [
          { label: 'Şube', value: job.branch_name },
          {
            label: 'Yeni Durum',
            value: enqueue ? 'Render kuyruğunda' : 'Ayarlar kaydedildi',
          },
        ],
        tone: 'success',
      })
    } catch (err) {
      await notify({
        title: 'Reels ayarları güncellenemedi',
        description:
          err instanceof ApiError ? err.message : 'Reels ayarları güncellenemedi.',
        tone: 'error',
      })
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
        syncJobMediaCacheKeys([res.job])
        await notify({
          title: 'Render kuyruğuna alındı',
          description: `${job.branch_name} tekrar render kuyruğuna alındı.`,
          rows: [
            { label: 'Şube', value: job.branch_name },
            { label: 'Yeni Durum', value: 'Render kuyruğunda' },
          ],
          tone: 'success',
        })
      } else {
        const res = await api.enqueueBatch(detail.batch.id, [job.id])
        setDetail({
          batch: res.batch,
          template: res.template,
          queue_summary: res.queue_summary,
          jobs: res.jobs,
        })
        syncJobMediaCacheKeys(res.jobs)
        await notify({
          title: 'Render kuyruğuna eklendi',
          description: `${job.branch_name} render kuyruğuna eklendi.`,
          rows: [
            { label: 'Şube', value: job.branch_name },
            { label: 'Yeni Durum', value: 'Render kuyruğunda' },
          ],
          tone: 'success',
        })
      }
    } catch (err) {
      await notify({
        title: 'Render başlatılamadı',
        description:
          err instanceof ApiError ? err.message : 'Render başlatılamadı.',
        tone: 'error',
      })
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
  const isLogoOnlyBatch = batch.branch_mode === 'logo_only'
  const progressRatio =
    summary.total > 0 ? Math.min(1, summary.rendered_count / summary.total) : 0

  const canEnqueue = summary.ready_count > 0
  const canApproveAll = summary.awaiting_approval_count > 0
  const approvedOnlyCount = jobs.filter((job) => job.status === 'ONAYLANDI').length
  const canBulkPublish = approvedOnlyCount > 0
  const hasRenderedMedia = jobs.some(
    (job) => Boolean(job.media_url) && !isJobInProgressStatus(job.status),
  )
  const allJobsSelected =
    jobs.length > 0 && jobs.every((job) => selectedJobIds.includes(job.id))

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
              {isLogoOnlyBatch && (
                <Badge tone="ready">Tek Ana Tasarım · Sadece Logo</Badge>
              )}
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
          <div className="flex flex-col items-start gap-2 sm:items-end">
            <div className="flex flex-wrap items-center gap-2">
              {hasRenderedMedia && (
                <Button
                  variant="outline"
                  size="md"
                  disabled={busyBatchAction !== null}
                  onClick={() => void handleBatchVisionQa()}
                >
                  {busyBatchAction === 'batch-vision-qa' ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : (
                    <ScanEye className="h-4 w-4" />
                  )}
                  {busyBatchAction === 'batch-vision-qa'
                    ? 'Denetleniyor...'
                    : 'Tümünü AI Gözüyle Denetle'}
                </Button>
              )}

              <Button
                variant="outline"
                size="md"
                disabled={busyBatchAction !== null}
                onClick={() => void handleDownloadBatchZip()}
              >
                {busyBatchAction === 'export' ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <Download className="h-4 w-4" />
                )}
                ZIP İndir
              </Button>

              <Button
                variant="outline"
                size="md"
                disabled={busyBatchAction !== null}
                onClick={() => void handleDeleteBatch()}
                className="text-muted-foreground hover:border-status-rose/40 hover:bg-status-rose-bg hover:text-status-rose"
              >
                {busyBatchAction === 'delete-batch' ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <Trash2 className="h-4 w-4" />
                )}
                Partiyi Sil
              </Button>

              {canBulkPublish && (
                <Button
                  variant="outline"
                  size="md"
                  disabled={busyBatchAction !== null}
                  onClick={() => void handleMarkPublishedAll()}
                >
                  {busyBatchAction === 'publish-all' ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : (
                    <PackageCheck className="h-4 w-4" />
                  )}
                  Onaylıları Paylaşıldı İşaretle
                </Button>
              )}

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

            <label className="inline-flex cursor-pointer select-none items-center gap-1.5 text-[11px] text-muted-foreground hover:text-foreground">
              <input
                type="checkbox"
                checked={includeRenderedInZip}
                onChange={(e) => setIncludeRenderedInZip(e.target.checked)}
                className="h-3.5 w-3.5 rounded border-border accent-zinc-900 dark:accent-zinc-100"
              />
              <span>Render edilenleri de dahil et</span>
            </label>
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

      {/* Multi-select Jobs Delete Bar */}
      {jobs.length > 0 && (
        <div className="flex flex-col gap-2.5 rounded-lg border border-border bg-surface px-3.5 py-2 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex flex-wrap items-center gap-3 text-xs">
            <label className="inline-flex cursor-pointer select-none items-center gap-2 text-muted-foreground hover:text-foreground">
              <input
                type="checkbox"
                checked={allJobsSelected}
                onChange={() => {
                  setSelectedJobIds(allJobsSelected ? [] : jobs.map((j) => j.id))
                }}
                className="h-3.5 w-3.5 rounded border-border accent-zinc-900 dark:accent-zinc-100"
              />
              <span>{allJobsSelected ? 'Seçimi Kaldır' : 'Tüm İşleri Seç'}</span>
            </label>
            {selectedJobIds.length > 0 && (
              <span className="font-mono text-[11px] tabular-nums text-foreground">
                {selectedJobIds.length} iş seçili
              </span>
            )}
          </div>

          {selectedJobIds.length > 0 && (
            <div className="flex items-center gap-2">
              <Button
                variant="ghost"
                size="sm"
                disabled={busyBatchAction !== null}
                onClick={() => setSelectedJobIds([])}
                className="h-7 text-xs"
              >
                Temizle
              </Button>
              <Button
                variant="destructive"
                size="sm"
                disabled={busyBatchAction !== null}
                onClick={() => void handleBulkDeleteJobs()}
                className="h-7 text-xs"
              >
                {busyBatchAction === 'bulk-delete' ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Trash2 className="h-3.5 w-3.5" />
                )}
                Seçilen İşleri Sil ({selectedJobIds.length})
              </Button>
            </div>
          )}
        </div>
      )}

      {/* Branch Job Cards (2-column horizontal studio layout on desktop) */}
      {jobs.length === 0 ? (
        <EmptyState
          title="Bu partide kalan iş yok"
          description="Tüm işler silindi. Dilerseniz bu boş partiyi de silebilir veya dağıtım panosuna dönebilirsiniz."
          action={
            <div className="flex items-center gap-2">
              <Link to="/studio" className={buttonVariants({ variant: 'outline', size: 'md' })}>
                Dağıtım Panosuna Dön
              </Link>
              <Button
                variant="destructive"
                size="md"
                disabled={busyBatchAction !== null}
                onClick={() => void handleDeleteBatch()}
              >
                {busyBatchAction === 'delete-batch' ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <Trash2 className="h-4 w-4" />
                )}
                Partiyi Sil
              </Button>
            </div>
          }
        />
      ) : (
      <div className="space-y-5">
        {jobs.map((job) => {
          const draft = drafts[job.id] ?? buildDraftFromJob(job, template.text_field_specs)
          const tone = getJobStatusTone(job.status)
          const busyAction = busyJobAction[job.id]
          const isQueued = isJobInProgressStatus(job.status)
          const isSelected = selectedJobIds.includes(job.id)
          const versionToken = [job.updated_at || String(job.id), mediaCacheKeys[job.id]]
            .filter(Boolean)
            .join('-')
          const mediaSrc = job.media_url
            ? `${job.media_url}${job.media_url.includes('?') ? '&' : '?'}v=${encodeURIComponent(versionToken)}`
            : null

          return (
            <section
              key={job.id}
              className="grid grid-cols-1 overflow-hidden rounded-lg border border-border bg-surface lg:grid-cols-[310px_minmax(0,1fr)]"
            >
              {/* Left: 4:5 or 9:16 Preview */}
              <div className="border-b border-border bg-elevated/50 lg:border-b-0 lg:border-r">
                <div
                  className={`relative w-full overflow-hidden bg-elevated ${
                    isReelsBatch ? 'aspect-[9/16]' : 'aspect-[4/5]'
                  }`}
                >
                  {mediaSrc ? (
                    <>
                      {job.is_video || isReelsBatch ? (
                        <video
                          src={mediaSrc}
                          poster={
                            job.background_filename
                              ? `/api/v1/backgrounds/${encodeURIComponent(batch.concept_code)}/${encodeURIComponent(job.background_filename)}`
                              : `/api/v1/previews/${encodeURIComponent(batch.concept_code)}/poster.jpg`
                          }
                          controls
                          playsInline
                          className="h-full w-full object-cover"
                        />
                      ) : (
                        <img
                          src={mediaSrc}
                          alt={`${job.branch_name} önizleme`}
                          className="h-full w-full object-cover"
                        />
                      )}
                      {isQueued && (
                        <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-background/70 backdrop-blur-[1px]">
                          <Loader2 className="h-5 w-5 animate-spin text-status-amber" />
                          <span className="text-xs font-medium text-foreground">
                            Yeniden render ediliyor...
                          </span>
                        </div>
                      )}
                    </>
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
                  <div className="flex min-w-0 items-center gap-2.5">
                    <input
                      type="checkbox"
                      checked={isSelected}
                      aria-label={`${job.branch_name} işini seç`}
                      onChange={() => toggleJobSelection(job.id)}
                      className="h-4 w-4 shrink-0 cursor-pointer rounded border-border accent-zinc-900 dark:accent-zinc-100"
                    />
                    <div className="min-w-0">
                      <h2 className="truncate text-sm font-medium tracking-tight text-foreground">
                        {job.branch_name}
                      </h2>
                      <div className="flex flex-wrap items-center gap-1.5">
                        <p className="truncate font-mono text-[11px] text-muted-foreground">
                          {job.branch_handle}
                        </p>
                        {detail.batch.concept_code === 'agency_poster_post' && (() => {
                          const ov = (job.layout_overrides ?? {}) as Record<string, unknown>
                          const mode = String(ov.agencyMode ?? detail.batch.shared_params?.agency_mode ?? 'vision_layout')
                          const preset = String(ov.artPreset ?? detail.batch.shared_params?.art_preset ?? '')
                          return (
                            <>
                              <Badge tone={mode === 'ai_full_art' ? 'amber' : 'neutral'}>
                                {mode === 'ai_full_art' ? 'Komple AI Afiş' : 'Akıllı Serbest Tuval'}
                              </Badge>
                              {preset && (
                                <span className="rounded border border-border bg-elevated px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
                                  {preset}
                                </span>
                              )}
                            </>
                          )
                        })()}
                      </div>
                    </div>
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

                  {job.media_url && !isQueued && (
                    <QaPanel
                      job={job}
                      busy={busyAction === 'vision-qa'}
                      autoFixBusy={busyAction === 'auto-fix'}
                      disabled={Boolean(busyAction)}
                      onVision={() => void handleVisionQa(job)}
                      onAutoFix={() => void handleAutoFixQa(job)}
                    />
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

                  {/* Reels Video Overlay Settings */}
                  {isReelsBatch && (
                    <div className="space-y-2.5 rounded-md border border-border bg-elevated/40 p-3">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="text-[11px] font-semibold text-foreground">
                          9:16 Video Giydirme Ayarları
                        </span>
                        <Button
                          variant="outline"
                          size="sm"
                          disabled={isQueued || Boolean(busyAction)}
                          onClick={() => void handleApplyReelSettings(job, true)}
                          className="h-7 px-2.5 text-[11px]"
                        >
                          {busyAction === 'reel-settings' ? (
                            <Loader2 className="h-3 w-3 animate-spin" />
                          ) : (
                            <RotateCcw className="h-3 w-3" />
                          )}
                          Uygula &amp; Yeniden Render Al
                        </Button>
                      </div>

                      <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
                        <div className="space-y-1">
                          <label
                            htmlFor={`job-${job.id}-reel-overlay-style`}
                            className="text-[11px] font-medium text-muted-foreground"
                          >
                            Giydirme Stili
                          </label>
                          <select
                            id={`job-${job.id}-reel-overlay-style`}
                            disabled={isQueued || Boolean(busyAction)}
                            value={reelSettingsDrafts[job.id]?.overlay_style ?? 'minimal_bottom'}
                            onChange={(e) =>
                              setReelSettingsDrafts((prev) => ({
                                ...prev,
                                [job.id]: {
                                  ...(prev[job.id] ?? {
                                    theme_variant: 'navy',
                                    overlay_mode: 'themed',
                                    selected_local_filename: job.background_filename ?? '',
                                    overlay_style: 'minimal_bottom',
                                    include_outro: true,
                                    keep_original_audio: true,
                                  }),
                                  overlay_style: e.target.value as
                                    | 'minimal_bottom'
                                    | 'top_title_and_bottom'
                                    | 'frame_band',
                                },
                              }))
                            }
                            className="h-8 w-full rounded-md border border-border bg-surface px-2 text-xs text-foreground"
                          >
                            <option value="minimal_bottom">Sade Alt Giydirme</option>
                            <option value="top_title_and_bottom">Üst Başlık + Alt Giydirme</option>
                            <option value="frame_band">İnce Çerçeve Bandı</option>
                          </select>
                        </div>

                        <div className="space-y-1">
                          <label
                            htmlFor={`job-${job.id}-reel-theme`}
                            className="text-[11px] font-medium text-muted-foreground"
                          >
                            Kapanış Teması
                          </label>
                          <select
                            id={`job-${job.id}-reel-theme`}
                            disabled={isQueued || Boolean(busyAction)}
                            value={reelSettingsDrafts[job.id]?.theme_variant ?? 'navy'}
                            onChange={(e) =>
                              setReelSettingsDrafts((prev) => ({
                                ...prev,
                                [job.id]: {
                                  ...(prev[job.id] ?? {
                                    theme_variant: 'navy',
                                    overlay_mode: 'themed',
                                    selected_local_filename: job.background_filename ?? '',
                                    overlay_style: 'minimal_bottom',
                                    include_outro: true,
                                    keep_original_audio: true,
                                  }),
                                  theme_variant: e.target.value as AIBackgroundTheme,
                                },
                              }))
                            }
                            className="h-8 w-full rounded-md border border-border bg-surface px-2 text-xs text-foreground"
                          >
                            <option value="navy">Lacivert (navy)</option>
                            <option value="yellow">Sarı (yellow)</option>
                            <option value="light">Açık (light)</option>
                          </select>
                        </div>

                        <div className="space-y-1">
                          <label
                            htmlFor={`job-${job.id}-reel-bg`}
                            className="text-[11px] font-medium text-muted-foreground"
                          >
                            Yedek 9:16 Havuz Görseli
                          </label>
                          <select
                            id={`job-${job.id}-reel-bg`}
                            disabled={isQueued || Boolean(busyAction)}
                            value={
                              reelSettingsDrafts[job.id]?.selected_local_filename ??
                              job.background_filename ??
                              ''
                            }
                            onChange={(e) =>
                              setReelSettingsDrafts((prev) => ({
                                ...prev,
                                [job.id]: {
                                  ...(prev[job.id] ?? {
                                    theme_variant: 'navy',
                                    overlay_mode: 'themed',
                                    selected_local_filename: '',
                                    overlay_style: 'minimal_bottom',
                                    include_outro: true,
                                    keep_original_audio: true,
                                  }),
                                  selected_local_filename: e.target.value,
                                },
                              }))
                            }
                            className="h-8 w-full rounded-md border border-border bg-surface px-2 text-xs text-foreground"
                          >
                            <option value="">Ham Video / Otomatik</option>
                            {poolBackgrounds.map((bg) => (
                              <option key={bg.filename} value={bg.filename}>
                                {bg.filename}
                              </option>
                            ))}
                          </select>
                        </div>
                      </div>

                      <div className="flex flex-wrap items-center gap-4 pt-1">
                        <label className="inline-flex cursor-pointer items-center gap-2 text-[11px] text-foreground">
                          <input
                            type="checkbox"
                            disabled={isQueued || Boolean(busyAction)}
                            checked={reelSettingsDrafts[job.id]?.include_outro ?? true}
                            onChange={(e) =>
                              setReelSettingsDrafts((prev) => ({
                                ...prev,
                                [job.id]: {
                                  ...(prev[job.id] ?? {
                                    theme_variant: 'navy',
                                    overlay_mode: 'themed',
                                    selected_local_filename: job.background_filename ?? '',
                                    overlay_style: 'minimal_bottom',
                                    include_outro: true,
                                    keep_original_audio: true,
                                  }),
                                  include_outro: e.target.checked,
                                },
                              }))
                            }
                            className="h-3.5 w-3.5 accent-foreground"
                          />
                          <span>2 sn Kapanış Kartı (Outro)</span>
                        </label>

                        <label className="inline-flex cursor-pointer items-center gap-2 text-[11px] text-foreground">
                          <input
                            type="checkbox"
                            disabled={isQueued || Boolean(busyAction)}
                            checked={reelSettingsDrafts[job.id]?.keep_original_audio ?? true}
                            onChange={(e) =>
                              setReelSettingsDrafts((prev) => ({
                                ...prev,
                                [job.id]: {
                                  ...(prev[job.id] ?? {
                                    theme_variant: 'navy',
                                    overlay_mode: 'themed',
                                    selected_local_filename: job.background_filename ?? '',
                                    overlay_style: 'minimal_bottom',
                                    include_outro: true,
                                    keep_original_audio: true,
                                  }),
                                  keep_original_audio: e.target.checked,
                                },
                              }))
                            }
                            className="h-3.5 w-3.5 accent-foreground"
                          />
                          <span>Orijinal Sesi Koru</span>
                        </label>

                        {job.reel_overlay_settings?.source_video_duration_seconds ? (
                          <span className="ml-auto font-mono text-[10px] tabular-nums text-muted-foreground">
                            Ham süre: {job.reel_overlay_settings.source_video_duration_seconds.toFixed(1)} sn
                            {job.reel_overlay_settings.duration_frames
                              ? ` · Toplam: ${(job.reel_overlay_settings.duration_frames / 30).toFixed(1)} sn`
                              : ''}
                          </span>
                        ) : null}
                      </div>
                    </div>
                  )}

                  {/* Card Actions */}
                  {(() => {
                    const ov = (job.layout_overrides ?? {}) as Record<string, unknown>
                    const effectiveEngineMode = String(
                      ov.engineMode ??
                        ov.agencyMode ??
                        batch.shared_params?.engine_mode ??
                        batch.shared_params?.agency_mode ??
                        template.recipe?.engine_mode ??
                        '',
                    )
                    const isAiFullArtJob =
                      !job.is_video && effectiveEngineMode === 'ai_full_art'

                    return (
                      <div className="mt-auto space-y-2.5 border-t border-border pt-3.5">
                        {isLogoOnlyBatch && (
                          <label className="inline-flex cursor-pointer select-none items-center gap-2 text-[11px] font-medium text-foreground">
                            <input
                              type="checkbox"
                              checked={applyToBatch}
                              disabled={isQueued || Boolean(busyAction)}
                              onChange={(e) => setApplyToBatch(e.target.checked)}
                              className="h-3.5 w-3.5 rounded border-border accent-zinc-900 dark:accent-zinc-100"
                            />
                            <span>Tüm şubelere uygula</span>
                          </label>
                        )}
                        <div className="flex flex-wrap items-center justify-between gap-2">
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

                          {isAiFullArtJob ? (
                            <>
                              <Button
                                variant={draft.dirty ? 'primary' : 'outline'}
                                size="sm"
                                disabled={isQueued || Boolean(busyAction)}
                                onClick={() => void handleSaveAndRegenerateBackgroundJob(job)}
                              >
                                {busyAction === 'save-regen-bg' ? (
                                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                ) : (
                                  <Sparkles className="h-3.5 w-3.5" />
                                )}
                                Yeni Metinle Görseli Yeniden Üret &amp; Render Al
                              </Button>

                              <Button
                                variant="ghost"
                                size="sm"
                                disabled={isQueued || Boolean(busyAction)}
                                onClick={() => void handleSaveAndRenderJob(job)}
                              >
                                {busyAction === 'save-render' ? (
                                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                ) : (
                                  <RotateCcw className="h-3.5 w-3.5" />
                                )}
                                Yalnızca Metni Kaydet &amp; Render
                              </Button>
                            </>
                          ) : (
                            <Button
                              variant={draft.dirty ? 'primary' : 'outline'}
                              size="sm"
                              disabled={isQueued || Boolean(busyAction)}
                              onClick={() => void handleSaveAndRenderJob(job)}
                            >
                              {busyAction === 'save-render' ? (
                                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                              ) : (
                                <RotateCcw className="h-3.5 w-3.5" />
                              )}
                              {draft.dirty ? 'Kaydet ve Render Al' : 'Yeniden Render Al'}
                            </Button>
                          )}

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
                            {isLogoOnlyBatch && applyToBatch ? 'Ana Metni Yenile' : 'Varyasyonu Yenile'}
                          </Button>

                          {job.status === 'RENDER_EDILDI' && (
                            <Button
                              variant={job.visual_qa_status === 'FAIL' ? 'outline' : 'outline'}
                              size="sm"
                              disabled={isQueued || Boolean(busyAction)}
                              onClick={() => void handleApproveSingleJob(job)}
                              className={
                                job.visual_qa_status === 'FAIL'
                                  ? 'border-status-amber/40 text-status-amber hover:bg-status-amber-bg'
                                  : 'border-status-emerald/40 text-status-emerald hover:bg-status-emerald-bg'
                              }
                            >
                              {busyAction === 'approve-single' ? (
                                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                              ) : (
                                <Check className="h-3.5 w-3.5" />
                              )}
                              {job.visual_qa_status === 'FAIL' ? 'Uyarıya Rağmen Onayla' : 'Onayla'}
                            </Button>
                          )}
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

                          <Button
                            variant="ghost"
                            size="sm"
                            disabled={Boolean(busyAction)}
                            onClick={() => void handleDeleteJob(job)}
                            className="h-7 px-2 text-[11px] text-muted-foreground hover:bg-status-rose-bg hover:text-status-rose"
                          >
                            {busyAction === 'delete' ? (
                              <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            ) : (
                              <Trash2 className="h-3.5 w-3.5" />
                            )}
                            İşi Sil
                          </Button>
                        </div>
                        </div>
                      </div>
                    )
                  })()}
                </div>
              </div>
            </section>
          )
        })}
      </div>
      )}
    </div>
  )
}
