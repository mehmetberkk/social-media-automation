import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent } from 'react'
import {
  CheckCircle2,
  ChevronDown,
  Image as ImageIcon,
  Layers,
  Loader2,
  Play,
  RotateCcw,
  Trash2,
  Upload,
} from 'lucide-react'
import {
  api,
  ApiError,
  type AIBackgroundCandidate,
  type AIBackgroundLayout,
  type AIBackgroundTheme,
  type AIStatusResponse,
  type BackgroundPoolItem,
  type BackgroundPreset,
  type StudioTemplate,
} from '@/lib/api'
import {
  cn,
  formatAspectRatio,
  formatMediaTypeLabel,
  formatTemplateCardTitle,
  humanizeWarning,
} from '@/lib/utils'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { EmptyState } from '@/components/ui/empty-state'
import { Sheet } from '@/components/ui/sheet'
import { Skeleton } from '@/components/ui/skeleton'

type TemplateFilter = 'all' | 'active' | 'pending'

const DESIGN_VARIANT_LABELS: Record<string, string> = {
  top_hero: 'Üst Başlık',
  split_left: 'Sol-Sağ',
  center_stage: 'Merkez Sahne',
  bottom_band: 'Alt Bant',
}

const THEME_VARIANT_LABELS: Record<string, string> = {
  navy: 'Lacivert',
  yellow: 'Sarı',
  light: 'Açık',
}

const AI_LAYOUT_OPTIONS: Array<{ value: AIBackgroundLayout; label: string }> = [
  { value: 'top_hero', label: 'Üst Başlık' },
  { value: 'split_left', label: 'Sol-Sağ' },
  { value: 'center_stage', label: 'Merkez Sahne' },
  { value: 'bottom_band', label: 'Alt Bant' },
]

const AI_THEME_OPTIONS: Array<{
  value: AIBackgroundTheme
  label: string
  dotClass: string
}> = [
  { value: 'navy', label: 'Lacivert', dotClass: 'bg-[#1e3a8a]' },
  { value: 'yellow', label: 'Sarı', dotClass: 'bg-[#eab308]' },
  { value: 'light', label: 'Açık', dotClass: 'bg-[#f8fafc]' },
]

const ALLOWED_BG_EXTENSIONS = new Set(['.jpg', '.jpeg', '.png', '.webp'])

function formatPresetLabel(preset: BackgroundPreset | null | undefined): string {
  if (!preset) return 'Özel Tasarım'
  const parts: string[] = []
  if (preset.designVariant) {
    parts.push(DESIGN_VARIANT_LABELS[preset.designVariant] ?? preset.designVariant)
  }
  if (preset.themeVariant) {
    parts.push(THEME_VARIANT_LABELS[preset.themeVariant] ?? preset.themeVariant)
  }
  return parts.length > 0 ? parts.join(' · ') : 'Özel Tasarım'
}

function formatFileSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 KB'
  if (bytes < 1024 * 1024) {
    return `${Math.max(1, Math.round(bytes / 1024))} KB`
  }
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

function isSupportedBackgroundFile(file: File): boolean {
  const lower = file.name.toLowerCase()
  const dotIdx = lower.lastIndexOf('.')
  const ext = dotIdx >= 0 ? lower.slice(dotIdx) : ''
  return ALLOWED_BG_EXTENSIONS.has(ext)
}

function isVertical916Template(tpl: StudioTemplate | null | undefined): boolean {
  if (!tpl) return false
  if (tpl.aspect_ratio === '9:16') return true
  if (
    tpl.media_type === 'REELS' ||
    tpl.media_type === 'VIDEO_STORY' ||
    tpl.media_type === 'STATIC_STORY'
  ) {
    return true
  }
  return tpl.width > 0 && tpl.height / tpl.width >= 1.5
}

function getTemplateAspectRatioLabel(tpl: StudioTemplate | null | undefined): '4:5' | '9:16' {
  return isVertical916Template(tpl) ? '9:16' : '4:5'
}

function withCacheBust(url: string | null | undefined, token: number): string | null {
  if (!url) return null
  if (!token) return url
  return `${url}${url.includes('?') ? '&' : '?'}v=${token}`
}

function formatDeletedAt(iso: string | null | undefined): string | null {
  if (!iso) return null
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return null
  return d.toLocaleString('tr-TR', { dateStyle: 'short', timeStyle: 'short' })
}

export function TemplatesPage() {
  const [templates, setTemplates] = useState<StudioTemplate[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [filter, setFilter] = useState<TemplateFilter>('all')

  const [selectedCode, setSelectedCode] = useState<string | null>(null)
  const [approvingCode, setApprovingCode] = useState<string | null>(null)
  const [generatingSampleCode, setGeneratingSampleCode] = useState<string | null>(null)
  const [sampleError, setSampleError] = useState<string | null>(null)
  const [sampleNotice, setSampleNotice] = useState<string | null>(null)
  const [previewCacheToken, setPreviewCacheToken] = useState<number>(0)

  const [backgrounds, setBackgrounds] = useState<BackgroundPoolItem[]>([])
  const [poolLoading, setPoolLoading] = useState(false)
  const [poolError, setPoolError] = useState<string | null>(null)
  const [uploading, setUploading] = useState(false)
  const [uploadError, setUploadError] = useState<string | null>(null)
  const [uploadNotice, setUploadNotice] = useState<string | null>(null)
  const [dragActive, setDragActive] = useState(false)
  const [confirmDeleteName, setConfirmDeleteName] = useState<string | null>(null)
  const [deletingName, setDeletingName] = useState<string | null>(null)

  const [selectedPendingCodes, setSelectedPendingCodes] = useState<string[]>([])
  const [bulkConfirmOpen, setBulkConfirmOpen] = useState(false)
  const [bulkDeleting, setBulkDeleting] = useState(false)
  const [bulkConflict, setBulkConflict] = useState<{
    codes: string[]
    totalBatches: number
    totalJobs: number
  } | null>(null)

  const [cardConfirmCode, setCardConfirmCode] = useState<string | null>(null)
  const [cardConflict, setCardConflict] = useState<{
    code: string
    batches: number
    jobs: number
  } | null>(null)
  const [cardDeletingCode, setCardDeletingCode] = useState<string | null>(null)
  const [restoringCode, setRestoringCode] = useState<string | null>(null)

  const [poolTab, setPoolTab] = useState<'pool' | 'ai'>('pool')
  const [aiStatus, setAiStatus] = useState<AIStatusResponse | null>(null)
  const [aiStatusLoading, setAiStatusLoading] = useState(true)
  const [aiLayout, setAiLayout] = useState<AIBackgroundLayout>('top_hero')
  const [aiTheme, setAiTheme] = useState<AIBackgroundTheme>('navy')
  const [aiIdea, setAiIdea] = useState('')
  const [aiCount, setAiCount] = useState<1 | 2>(1)
  const [aiDraftSlots, setAiDraftSlots] = useState<AIBackgroundCandidate[][]>([])
  const [aiActiveSlotIdx, setAiActiveSlotIdx] = useState(0)
  const [aiActiveVersionIdx, setAiActiveVersionIdx] = useState(0)
  const [aiRevisionText, setAiRevisionText] = useState('')
  const [aiSaveLabel, setAiSaveLabel] = useState('')
  const [aiGenerating, setAiGenerating] = useState(false)
  const [aiEditing, setAiEditing] = useState(false)
  const [aiSaving, setAiSaving] = useState(false)
  const [aiError, setAiError] = useState<string | null>(null)
  const [aiNotice, setAiNotice] = useState<string | null>(null)

  const fileInputRef = useRef<HTMLInputElement | null>(null)

  const loadTemplates = useCallback(async (silent = false) => {
    if (!silent) {
      setLoading(true)
      setError(null)
    }
    try {
      const res = await api.listTemplates(true)
      setTemplates(res.templates)
    } catch (err) {
      if (!silent) {
        setError(err instanceof ApiError ? err.message : 'Şablonlar yüklenemedi.')
      }
    } finally {
      if (!silent) {
        setLoading(false)
      }
    }
  }, [])

  useEffect(() => {
    void loadTemplates()
  }, [loadTemplates])

  useEffect(() => {
    let cancelled = false
    setAiStatusLoading(true)
    api
      .getAIStatus()
      .then((res) => {
        if (!cancelled) setAiStatus(res)
      })
      .catch(() => {
        if (!cancelled) {
          setAiStatus({
            configured: false,
            mode: 'unconfigured',
            text_model: '',
            image_model: '',
          })
        }
      })
      .finally(() => {
        if (!cancelled) setAiStatusLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [])

  const selectedTemplate = useMemo(
    () => templates.find((t) => t.code === selectedCode) ?? null,
    [templates, selectedCode],
  )

  const loadBackgrounds = useCallback(async (conceptCode: string) => {
    setPoolLoading(true)
    setPoolError(null)
    try {
      const res = await api.listTemplateBackgrounds(conceptCode)
      setBackgrounds(res.backgrounds)
    } catch (err) {
      setPoolError(
        err instanceof ApiError ? err.message : 'Arka plan havuzu yüklenemedi.',
      )
    } finally {
      setPoolLoading(false)
    }
  }, [])

  const resetAiState = () => {
    setAiDraftSlots([])
    setAiActiveSlotIdx(0)
    setAiActiveVersionIdx(0)
    setAiRevisionText('')
    setAiSaveLabel('')
    setAiError(null)
    setAiNotice(null)
    setAiGenerating(false)
    setAiEditing(false)
    setAiSaving(false)
  }

  const openTemplateSheet = (tpl: StudioTemplate) => {
    setSelectedCode(tpl.code)
    setBackgrounds([])
    setPoolError(null)
    setUploadError(null)
    setUploadNotice(null)
    setSampleError(null)
    setSampleNotice(null)
    setConfirmDeleteName(null)
    setDragActive(false)
    setPoolTab('pool')
    setAiLayout(tpl.code === 'exam_schedule_post' ? 'center_stage' : 'top_hero')
    resetAiState()
    void loadBackgrounds(tpl.code)
  }

  const closeTemplateSheet = () => {
    setSelectedCode(null)
    setConfirmDeleteName(null)
    setUploadError(null)
    setUploadNotice(null)
    setSampleError(null)
    setSampleNotice(null)
    setDragActive(false)
    setPoolTab('pool')
    resetAiState()
  }

  const handleGenerateSamplePreview = async (tpl: StudioTemplate) => {
    setGeneratingSampleCode(tpl.code)
    setSampleError(null)
    setSampleNotice(null)
    try {
      const res = await api.generateTemplateSamplePreview(tpl.code)
      const nowToken = Date.now()
      setPreviewCacheToken(nowToken)
      setTemplates((prev) =>
        prev.map((item) => (item.code === tpl.code ? res.template : item)),
      )
      setSampleNotice(
        res.sample_video_url
          ? '9:16 örnek Reels provası ve poster karesi üretildi.'
          : '4:5 örnek prova görseli üretildi.',
      )
    } catch (err) {
      setSampleError(
        err instanceof ApiError
          ? err.message
          : 'Örnek prova üretilirken hata oluştu.',
      )
    } finally {
      setGeneratingSampleCode(null)
    }
  }

  const handleApprove = async (tpl: StudioTemplate) => {
    setApprovingCode(tpl.code)
    setNotice(null)
    setError(null)
    setUploadError(null)
    try {
      const res = await api.approveTemplate(tpl.code)
      setTemplates((prev) =>
        prev.map((item) => (item.code === tpl.code ? res.template : item)),
      )
      setNotice(`"${res.template.name}" onaylandı ve kampanya seçiminde aktif hale getirildi.`)
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? humanizeWarning(err.message)
          : 'Şablon onaylanırken hata oluştu.'
      setError(msg)
      setPoolError(msg)
    } finally {
      setApprovingCode(null)
    }
  }

  const handleUploadFiles = async (rawFiles: FileList | File[]) => {
    if (!selectedTemplate) return
    const fileArray = Array.from(rawFiles)
    if (fileArray.length === 0) return

    const invalid = fileArray.filter((f) => !isSupportedBackgroundFile(f))
    if (invalid.length > 0) {
      setUploadError(
        `Desteklenmeyen dosya formatı (${invalid.map((f) => f.name).join(', ')}). Yalnızca .jpg, .jpeg, .png, .webp yüklenebilir.`,
      )
      return
    }

    setUploading(true)
    setUploadError(null)
    setUploadNotice(null)
    setConfirmDeleteName(null)
    try {
      const res = await api.uploadTemplateBackgrounds(selectedTemplate.code, fileArray)
      setBackgrounds(res.backgrounds)
      setTemplates((prev) =>
        prev.map((item) =>
          item.code === selectedTemplate.code
            ? {
                ...item,
                pool_count: res.count,
                preview_url: res.backgrounds[0]?.url ?? item.preview_url,
              }
            : item,
        ),
      )
      setUploadNotice(`${res.uploaded.length} görsel havuza eklendi.`)
      void loadTemplates(true)
    } catch (err) {
      setUploadError(
        err instanceof ApiError
          ? err.message
          : 'Görseller yüklenirken hata oluştu.',
      )
    } finally {
      setUploading(false)
      if (fileInputRef.current) {
        fileInputRef.current.value = ''
      }
    }
  }

  const handleDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault()
    event.stopPropagation()
    setDragActive(false)
    if (uploading) return
    if (event.dataTransfer.files && event.dataTransfer.files.length > 0) {
      void handleUploadFiles(event.dataTransfer.files)
    }
  }

  const handleDeleteBackground = async (filename: string) => {
    if (!selectedTemplate) return
    setDeletingName(filename)
    setPoolError(null)
    setUploadNotice(null)
    try {
      const res = await api.deleteTemplateBackground(selectedTemplate.code, filename)
      setBackgrounds(res.backgrounds)
      setConfirmDeleteName(null)
      setTemplates((prev) =>
        prev.map((item) =>
          item.code === selectedTemplate.code
            ? {
                ...item,
                pool_count: res.count,
                preview_url: res.backgrounds[0]?.url ?? null,
              }
            : item,
        ),
      )
      void loadTemplates(true)
    } catch (err) {
      setPoolError(
        err instanceof ApiError ? err.message : 'Görsel silinirken hata oluştu.',
      )
    } finally {
      setDeletingName(null)
    }
  }

  const activeChain = aiDraftSlots[aiActiveSlotIdx] ?? []
  const activeDraft = activeChain[aiActiveVersionIdx] ?? null
  const aiConfigured = Boolean(aiStatus?.configured)
  const aiBusy = aiGenerating || aiEditing || aiSaving

  const handleAIGenerate = async () => {
    if (!selectedTemplate || !aiConfigured || aiBusy) return
    setAiGenerating(true)
    setAiError(null)
    setAiNotice(null)
    try {
      const res = await api.generateAIBackgrounds({
        concept_code: selectedTemplate.code,
        layout: aiLayout,
        theme: aiTheme,
        user_idea_tr: aiIdea.trim(),
        count: aiCount,
      })
      const slots = (res.candidates ?? []).map((cand) => [cand])
      setAiDraftSlots(slots)
      setAiActiveSlotIdx(0)
      setAiActiveVersionIdx(0)
      setAiRevisionText('')
    } catch (err) {
      setAiError(
        err instanceof ApiError
          ? err.message
          : 'AI arka plan taslağı üretilirken hata oluştu.',
      )
    } finally {
      setAiGenerating(false)
    }
  }

  const handleAIEdit = async () => {
    if (!selectedTemplate || !activeDraft || !aiConfigured || aiBusy) return
    const instruction = aiRevisionText.trim()
    if (!instruction) {
      setAiError('Lütfen bir revize talimatı yazın.')
      return
    }
    setAiEditing(true)
    setAiError(null)
    setAiNotice(null)
    try {
      const res = await api.editAIBackground({
        draft_id: activeDraft.draft_id,
        instruction_tr: instruction,
        concept_code: selectedTemplate.code,
        layout: activeDraft.layout,
        theme: activeDraft.theme,
      })
      const nextVersionIdx = activeChain.length
      setAiDraftSlots((prev) =>
        prev.map((chain, idx) =>
          idx === aiActiveSlotIdx ? [...chain, res.candidate] : chain,
        ),
      )
      setAiActiveVersionIdx(nextVersionIdx)
      setAiRevisionText('')
    } catch (err) {
      setAiError(
        err instanceof ApiError
          ? err.message
          : 'Taslak revize edilirken hata oluştu.',
      )
    } finally {
      setAiEditing(false)
    }
  }

  const handleAISaveToPool = async () => {
    if (!selectedTemplate || !activeDraft || aiBusy) return
    setAiSaving(true)
    setAiError(null)
    setAiNotice(null)
    try {
      const res = await api.saveAIDraftToPool({
        draft_id: activeDraft.draft_id,
        concept_code: selectedTemplate.code,
        layout: activeDraft.layout,
        theme: activeDraft.theme,
        label: aiSaveLabel.trim() || null,
      })
      setAiSaveLabel('')
      setAiNotice(`"${res.filename}" arka plan havuzuna kaydedildi.`)
      await loadBackgrounds(selectedTemplate.code)
      void loadTemplates(true)
    } catch (err) {
      setAiError(
        err instanceof ApiError
          ? err.message
          : 'Taslak havuza kaydedilirken hata oluştu.',
      )
    } finally {
      setAiSaving(false)
    }
  }

  const liveTemplates = useMemo(
    () => templates.filter((t) => !t.is_deleted),
    [templates],
  )
  const activeTemplates = useMemo(
    () => liveTemplates.filter((t) => t.is_active && t.visual_approved),
    [liveTemplates],
  )
  const pendingTemplates = useMemo(
    () => liveTemplates.filter((t) => !(t.is_active && t.visual_approved)),
    [liveTemplates],
  )
  const deletedTemplates = useMemo(
    () => templates.filter((t) => Boolean(t.is_deleted)),
    [templates],
  )
  const effectiveSelectedPendingCodes = useMemo(() => {
    const valid = new Set(pendingTemplates.map((t) => t.code))
    return selectedPendingCodes.filter((code) => valid.has(code))
  }, [pendingTemplates, selectedPendingCodes])

  const handleTogglePendingSelect = (code: string) => {
    setBulkConflict(null)
    setSelectedPendingCodes((prev) =>
      prev.includes(code) ? prev.filter((item) => item !== code) : [...prev, code],
    )
  }

  const handleDeleteCardTemplate = async (tpl: StudioTemplate, cascade = false) => {
    setCardDeletingCode(tpl.code)
    setError(null)
    setNotice(null)
    try {
      const res = await api.deleteTemplate(tpl.code, cascade, false)
      setCardConfirmCode(null)
      setCardConflict(null)
      setSelectedPendingCodes((prev) => prev.filter((c) => c !== tpl.code))
      if (selectedCode === tpl.code) {
        closeTemplateSheet()
      }
      await loadTemplates(true)
      const linkedNote =
        res.deleted_batches_count > 0 || res.deleted_jobs_count > 0
          ? ` (${res.deleted_batches_count} parti, ${res.deleted_jobs_count} iş temizlendi)`
          : ''
      setNotice(
        `"${tpl.name}" listeden kaldırıldı${linkedNote}. Diskteki manifest dosyaları korundu.`,
      )
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        const batches = Number(err.data?.linked_batches_count ?? 0)
        const jobs = Number(err.data?.linked_jobs_count ?? 0)
        setCardConfirmCode(tpl.code)
        setCardConflict({ code: tpl.code, batches, jobs })
      } else {
        setError(
          err instanceof ApiError ? err.message : 'Şablon silinirken hata oluştu.',
        )
      }
    } finally {
      setCardDeletingCode(null)
    }
  }

  const handleBulkDeletePending = async (cascade = false) => {
    const targetCodes =
      cascade && bulkConflict
        ? bulkConflict.codes
        : effectiveSelectedPendingCodes.length > 0
          ? effectiveSelectedPendingCodes
          : pendingTemplates.map((t) => t.code)

    if (targetCodes.length === 0) {
      setBulkConfirmOpen(false)
      setBulkConflict(null)
      return
    }

    setBulkDeleting(true)
    setError(null)
    setNotice(null)
    try {
      const res = await api.bulkDeleteTemplates(targetCodes, cascade, false)
      if (selectedCode && res.deleted_codes.includes(selectedCode)) {
        closeTemplateSheet()
      }
      await loadTemplates(true)

      const linkedCodes = Object.keys(res.linked_summary?.by_code ?? {})
      const hasLinkedConflict =
        !cascade &&
        linkedCodes.length > 0 &&
        (res.linked_summary.total_batches > 0 || res.linked_summary.total_jobs > 0)

      if (hasLinkedConflict) {
        setBulkConfirmOpen(true)
        setBulkConflict({
          codes: linkedCodes,
          totalBatches: res.linked_summary.total_batches,
          totalJobs: res.linked_summary.total_jobs,
        })
        setSelectedPendingCodes(linkedCodes)
        if (res.deleted_codes.length > 0) {
          setNotice(
            `${res.deleted_codes.length} şablon kaldırıldı; ${linkedCodes.length} şablonda bağlı kayıt bulunduğu için onayınız bekleniyor.`,
          )
        }
      } else {
        setBulkConfirmOpen(false)
        setBulkConflict(null)
        setSelectedPendingCodes([])
        const linkedNote =
          res.deleted_batches_count > 0 || res.deleted_jobs_count > 0
            ? ` (${res.deleted_batches_count} parti, ${res.deleted_jobs_count} iş temizlendi)`
            : ''
        setNotice(
          `${res.deleted_codes.length} şablon listeden kaldırıldı${linkedNote}. Diskteki manifest dosyaları korundu.`,
        )
      }
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : 'Onay bekleyen şablonlar silinirken hata oluştu.',
      )
    } finally {
      setBulkDeleting(false)
    }
  }

  const handleRestoreTemplate = async (tpl: StudioTemplate) => {
    setRestoringCode(tpl.code)
    setError(null)
    setNotice(null)
    try {
      await api.restoreTemplate(tpl.code)
      await loadTemplates(true)
      setNotice(`"${tpl.name}" geri yüklendi.`)
    } catch (err) {
      setError(
        err instanceof ApiError ? err.message : 'Şablon geri yüklenirken hata oluştu.',
      )
    } finally {
      setRestoringCode(null)
    }
  }

  const renderPendingSectionHeader = () => {
    const selectedCount = effectiveSelectedPendingCodes.length
    const isSelectionMode = selectedCount > 0
    const pendingCount = pendingTemplates.length

    return (
      <div className="space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2">
          <div className="flex items-center gap-2">
            <h2 className="text-sm font-medium tracking-tight text-foreground">
              Onay Bekleyenler
            </h2>
            <span className="inline-flex h-5 min-w-5 items-center justify-center rounded-full bg-elevated px-1.5 font-mono text-[11px] tabular-nums text-muted-foreground">
              {pendingCount}
            </span>
          </div>

          {pendingCount > 0 && (
            <div className="flex items-center gap-2">
              {isSelectionMode && (
                <button
                  type="button"
                  disabled={bulkDeleting}
                  onClick={() => {
                    setSelectedPendingCodes([])
                    setBulkConflict(null)
                  }}
                  className="cursor-pointer text-[11px] text-muted-foreground transition-colors hover:text-foreground disabled:opacity-50"
                >
                  Seçimi Temizle
                </button>
              )}
              <Button
                variant="outline"
                size="sm"
                disabled={bulkDeleting}
                onClick={() => {
                  setBulkConflict(null)
                  setBulkConfirmOpen((prev) => !prev)
                }}
                className="h-7 px-2.5 text-[11px] text-muted-foreground hover:border-status-rose/40 hover:text-status-rose"
              >
                <Trash2 className="h-3 w-3" />
                {isSelectionMode
                  ? `Seçilenleri Sil (${selectedCount})`
                  : 'Onay Bekleyenleri Temizle'}
              </Button>
            </div>
          )}
        </div>

        {bulkConfirmOpen && pendingCount > 0 && (
          <div
            role="region"
            aria-label="Toplu şablon silme onayı"
            className={cn(
              'flex flex-col gap-2.5 rounded-lg border px-3.5 py-2.5 text-xs sm:flex-row sm:items-center sm:justify-between',
              bulkConflict
                ? 'border-status-amber/40 bg-status-amber-bg'
                : 'border-border-strong bg-elevated/80',
            )}
          >
            <p className="text-foreground">
              {bulkConflict ? (
                <>
                  <span className="font-medium tabular-nums">
                    {bulkConflict.codes.length} şablonda
                  </span>{' '}
                  toplam{' '}
                  <span className="font-medium tabular-nums">
                    {bulkConflict.totalBatches} parti / {bulkConflict.totalJobs} bağlı iş
                  </span>{' '}
                  bulundu. Bağlı kayıt ve çıktılarla birlikte silinsin mi?
                </>
              ) : isSelectionMode ? (
                <>
                  Seçili{' '}
                  <span className="font-medium tabular-nums">{selectedCount}</span> onay
                  bekleyen şablon listeden kaldırılacak. Devam edilsin mi?
                </>
              ) : (
                <>
                  Onay bekleyen{' '}
                  <span className="font-medium tabular-nums">{pendingCount}</span> şablon
                  listeden kaldırılacak. Devam edilsin mi?
                </>
              )}
            </p>
            <div className="flex shrink-0 items-center gap-2">
              {bulkConflict ? (
                <Button
                  variant="destructive"
                  size="sm"
                  disabled={bulkDeleting}
                  onClick={() => void handleBulkDeletePending(true)}
                  className="h-7 px-3 text-[11px]"
                >
                  {bulkDeleting && <Loader2 className="h-3 w-3 animate-spin" />}
                  Birlikte Sil
                </Button>
              ) : (
                <Button
                  variant="destructive"
                  size="sm"
                  disabled={bulkDeleting}
                  onClick={() => void handleBulkDeletePending(false)}
                  className="h-7 px-3 text-[11px]"
                >
                  {bulkDeleting && <Loader2 className="h-3 w-3 animate-spin" />}
                  {isSelectionMode ? `Seçilenleri Sil (${selectedCount})` : 'Tümünü Sil'}
                </Button>
              )}
              <Button
                variant="outline"
                size="sm"
                disabled={bulkDeleting}
                onClick={() => {
                  setBulkConfirmOpen(false)
                  setBulkConflict(null)
                }}
                className="h-7 px-2.5 text-[11px]"
              >
                İptal
              </Button>
            </div>
          </div>
        )}
      </div>
    )
  }

  const renderTemplateGrid = (
    items: StudioTemplate[],
    options?: { selectablePending?: boolean },
  ) => (
    <div className="grid grid-cols-2 gap-4 md:grid-cols-3 xl:grid-cols-4">
      {items.map((tpl) => {
        const isApproved = tpl.is_active && tpl.visual_approved
        const ratio = formatAspectRatio(tpl.width, tpl.height)
        const mediaLabel = formatMediaTypeLabel(tpl.media_type)
        const displayTitle = formatTemplateCardTitle(tpl.name)
        const isSelectedForBulk =
          Boolean(options?.selectablePending) &&
          effectiveSelectedPendingCodes.includes(tpl.code)
        const isCardConfirming = cardConfirmCode === tpl.code
        const activeCardConflict =
          cardConflict && cardConflict.code === tpl.code ? cardConflict : null
        const isCardDeleting = cardDeletingCode === tpl.code

        return (
          <div
            key={tpl.code}
            role="button"
            tabIndex={0}
            title={tpl.name}
            onClick={() => openTemplateSheet(tpl)}
            onKeyDown={(e) => {
              if (e.target === e.currentTarget && (e.key === 'Enter' || e.key === ' ')) {
                e.preventDefault()
                openTemplateSheet(tpl)
              }
            }}
            className={cn(
              'group flex cursor-pointer flex-col overflow-hidden rounded-lg border bg-surface text-left transition-colors duration-150 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-foreground/30',
              isSelectedForBulk
                ? 'border-foreground'
                : 'border-border hover:border-border-strong',
            )}
          >
            <div className="relative aspect-[4/5] w-full overflow-hidden border-b border-border bg-elevated">
              {tpl.preview_url ? (
                <img
                  src={withCacheBust(tpl.preview_url, previewCacheToken) ?? tpl.preview_url}
                  alt={tpl.name}
                  loading="lazy"
                  className="h-full w-full object-cover transition-transform duration-300 group-hover:scale-[1.02]"
                />
              ) : (
                <div className="flex h-full w-full flex-col items-center justify-center gap-2 text-muted-foreground">
                  <ImageIcon className="h-5 w-5" />
                  <span className="font-mono text-[11px] tabular-nums">
                    {tpl.width}×{tpl.height}
                  </span>
                </div>
              )}

              {options?.selectablePending && (
                <label
                  onClick={(e) => e.stopPropagation()}
                  title={`${displayTitle} şablonunu seç`}
                  className={cn(
                    'absolute left-2 top-2 inline-flex h-6 w-6 cursor-pointer items-center justify-center rounded border backdrop-blur-sm transition-colors duration-150',
                    isSelectedForBulk
                      ? 'border-white bg-zinc-950/90'
                      : 'border-white/30 bg-zinc-950/60 hover:border-white/60',
                  )}
                >
                  <input
                    type="checkbox"
                    checked={isSelectedForBulk}
                    aria-label={`${tpl.name} şablonunu toplu silme için seç`}
                    onChange={() => handleTogglePendingSelect(tpl.code)}
                    onClick={(e) => e.stopPropagation()}
                    className="h-3.5 w-3.5 cursor-pointer accent-zinc-100"
                  />
                </label>
              )}
            </div>

            <div className="flex flex-1 flex-col p-3">
              <div className="flex items-start justify-between gap-2">
                <h3 className="line-clamp-2 text-sm font-medium leading-snug tracking-tight text-foreground">
                  {displayTitle}
                </h3>
                <Badge tone={isApproved ? 'emerald' : 'amber'} dot>
                  {isApproved ? 'Aktif' : 'Onay Bekliyor'}
                </Badge>
              </div>

              {tpl.description && (
                <p className="mt-1.5 line-clamp-2 text-xs leading-relaxed text-muted-foreground">
                  {tpl.description}
                </p>
              )}

              <div className="mt-auto pt-2.5">
                {isCardConfirming ? (
                  <div
                    onClick={(e) => e.stopPropagation()}
                    className={cn(
                      'flex flex-col gap-1.5 rounded-md border px-2 py-1.5',
                      activeCardConflict
                        ? 'border-status-amber/40 bg-status-amber-bg'
                        : 'border-border-strong bg-elevated',
                    )}
                  >
                    <p className="text-[11px] font-medium leading-snug text-foreground tabular-nums">
                      {activeCardConflict
                        ? `${activeCardConflict.batches} parti / ${activeCardConflict.jobs} bağlı iş var.`
                        : 'Silinsin mi?'}
                    </p>
                    <div className="flex items-center gap-1.5">
                      {activeCardConflict ? (
                        <Button
                          variant="destructive"
                          size="sm"
                          disabled={isCardDeleting}
                          onClick={(e) => {
                            e.stopPropagation()
                            void handleDeleteCardTemplate(tpl, true)
                          }}
                          className="h-6 px-2 text-[11px]"
                        >
                          {isCardDeleting && (
                            <Loader2 className="h-3 w-3 animate-spin" />
                          )}
                          Birlikte Sil
                        </Button>
                      ) : (
                        <Button
                          variant="destructive"
                          size="sm"
                          disabled={isCardDeleting}
                          onClick={(e) => {
                            e.stopPropagation()
                            void handleDeleteCardTemplate(tpl, false)
                          }}
                          className="h-6 px-2 text-[11px]"
                        >
                          {isCardDeleting && (
                            <Loader2 className="h-3 w-3 animate-spin" />
                          )}
                          Sil
                        </Button>
                      )}
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={isCardDeleting}
                        onClick={(e) => {
                          e.stopPropagation()
                          setCardConfirmCode(null)
                          setCardConflict(null)
                        }}
                        className="h-6 px-2 text-[11px]"
                      >
                        İptal
                      </Button>
                    </div>
                  </div>
                ) : (
                  <div className="flex items-center justify-between gap-2 border-t border-border pt-2 text-[11px] tabular-nums text-muted-foreground">
                    <span className="truncate">
                      <span className="font-mono tabular-nums">{ratio}</span> {mediaLabel} ·{' '}
                      {tpl.pool_count} görsel
                    </span>
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation()
                        setCardConfirmCode(tpl.code)
                        setCardConflict(null)
                      }}
                      aria-label={`${tpl.name} şablonunu sil`}
                      className="inline-flex h-6 shrink-0 cursor-pointer items-center gap-1 rounded border border-border bg-elevated/60 px-2 text-[11px] font-medium text-muted-foreground transition-colors duration-150 hover:border-status-rose/40 hover:bg-status-rose-bg hover:text-status-rose"
                    >
                      <Trash2 className="h-3 w-3" />
                      Sil
                    </button>
                  </div>
                )}
              </div>
            </div>
          </div>
        )
      })}
    </div>
  )

  return (
    <div className="max-w-[1380px] space-y-6">
      {/* Page Header & Filter Tabs */}
      <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-foreground">
            Şablonlar &amp; Havuz
          </h1>
          <p className="mt-1 text-sm text-muted-foreground">
            {loading ? (
              'Kayıtlı tasarım şablonları yükleniyor...'
            ) : (
              <span className="text-xs tabular-nums">
                {liveTemplates.length} kayıtlı şablon · {activeTemplates.length} aktif ·{' '}
                {pendingTemplates.length} onay bekliyor
                {deletedTemplates.length > 0 ? ` · ${deletedTemplates.length} silinen` : ''}
              </span>
            )}
          </p>
        </div>

        {!loading && liveTemplates.length > 0 && (
          <div
            role="tablist"
            aria-label="Şablon durum filtresi"
            className="inline-flex rounded-lg border border-border bg-surface p-1"
          >
            {(
              [
                { id: 'all', label: `Tümü (${liveTemplates.length})` },
                { id: 'active', label: `Aktif Şablonlar (${activeTemplates.length})` },
                { id: 'pending', label: `Onay Bekleyenler (${pendingTemplates.length})` },
              ] as const
            ).map((tab) => {
              const active = filter === tab.id
              return (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => setFilter(tab.id)}
                  className={cn(
                    'cursor-pointer rounded-md px-3 py-1.5 text-xs font-medium transition-colors duration-150',
                    active
                      ? 'bg-elevated text-foreground'
                      : 'text-muted-foreground hover:text-foreground',
                  )}
                >
                  {tab.label}
                </button>
              )
            })}
          </div>
        )}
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
        <div className="grid grid-cols-2 gap-4 md:grid-cols-3 xl:grid-cols-4">
          {Array.from({ length: 4 }).map((_, idx) => (
            <div key={idx} className="overflow-hidden rounded-lg border border-border bg-surface">
              <Skeleton className="aspect-[4/5] w-full rounded-none" />
              <div className="space-y-2 p-3">
                <Skeleton className="h-4 w-3/4" />
                <Skeleton className="h-3 w-1/2" />
              </div>
            </div>
          ))}
        </div>
      ) : liveTemplates.length === 0 ? (
        <EmptyState
          icon={<Layers className="h-4 w-4" />}
          title="Aktif veya onay bekleyen şablon bulunamadı"
          description={
            deletedTemplates.length > 0
              ? 'Tüm şablonlar kaldırılmış görünüyor. Aşağıdaki "Silinen Şablonlar" bölümünden geri yükleyebilirsiniz.'
              : 'Şablon dizininde tanımlı tasarım şablonları burada listelenir.'
          }
        />
      ) : filter === 'all' ? (
        <div className="space-y-6">
          <section className="space-y-3">
            <div className="flex items-center gap-2 border-b border-border pb-2">
              <h2 className="text-sm font-medium tracking-tight text-foreground">
                Aktif Şablonlar
              </h2>
              <span className="inline-flex h-5 min-w-5 items-center justify-center rounded-full bg-elevated px-1.5 font-mono text-[11px] tabular-nums text-muted-foreground">
                {activeTemplates.length}
              </span>
            </div>
            {activeTemplates.length === 0 ? (
              <p className="rounded-lg border border-border bg-surface px-4 py-6 text-center text-xs text-muted-foreground">
                Henüz görsel onayı verilmiş aktif şablon bulunmuyor.
              </p>
            ) : (
              renderTemplateGrid(activeTemplates)
            )}
          </section>

          {pendingTemplates.length > 0 && (
            <section className="space-y-3">
              {renderPendingSectionHeader()}
              {renderTemplateGrid(pendingTemplates, { selectablePending: true })}
            </section>
          )}
        </div>
      ) : filter === 'active' ? (
        activeTemplates.length === 0 ? (
          <EmptyState
            icon={<Layers className="h-4 w-4" />}
            title="Aktif şablon yok"
            description="Onay Bekleyenler sekmesinden bir şablona görsel onay verebilirsiniz."
          />
        ) : (
          renderTemplateGrid(activeTemplates)
        )
      ) : pendingTemplates.length === 0 ? (
        <EmptyState
          icon={<CheckCircle2 className="h-4 w-4" />}
          title="Onay bekleyen şablon yok"
          description="Tüm kayıtlı şablonlar onaylı ve kullanıma hazır durumda."
        />
      ) : (
        <section className="space-y-3">
          {renderPendingSectionHeader()}
          {renderTemplateGrid(pendingTemplates, { selectablePending: true })}
        </section>
      )}

      {/* Soft-deleted Templates Drawer / Accordion */}
      {!loading && deletedTemplates.length > 0 && (
        <details className="group rounded-lg border border-border bg-surface">
          <summary className="flex cursor-pointer list-none items-center justify-between gap-3 px-4 py-3 text-xs font-medium text-foreground select-none">
            <div className="flex flex-wrap items-center gap-2">
              <span>Silinen Şablonlar ({deletedTemplates.length})</span>
              <span className="text-[11px] font-normal text-muted-foreground">
                Diskteki manifest dosyaları korunur; tek tıkla geri yükleyebilirsiniz.
              </span>
            </div>
            <ChevronDown className="h-4 w-4 shrink-0 text-muted-foreground transition-transform duration-150 group-open:rotate-180" />
          </summary>
          <div className="divide-y divide-border border-t border-border">
            {deletedTemplates.map((tpl) => {
              const deletedLabel = formatDeletedAt(tpl.deleted_at)
              const isRestoring = restoringCode === tpl.code
              return (
                <div
                  key={tpl.code}
                  className="flex flex-wrap items-center justify-between gap-3 px-4 py-3"
                >
                  <div className="flex min-w-0 items-center gap-3">
                    <div className="h-12 w-10 shrink-0 overflow-hidden rounded border border-border bg-elevated">
                      {tpl.preview_url ? (
                        <img
                          src={
                            withCacheBust(tpl.preview_url, previewCacheToken) ??
                            tpl.preview_url
                          }
                          alt={tpl.name}
                          className="h-full w-full object-cover opacity-70"
                        />
                      ) : (
                        <div className="flex h-full w-full items-center justify-center text-muted-foreground">
                          <ImageIcon className="h-3.5 w-3.5" />
                        </div>
                      )}
                    </div>
                    <div className="min-w-0 space-y-0.5">
                      <p className="truncate text-xs font-medium text-foreground">
                        {tpl.name}
                      </p>
                      <p className="truncate text-[11px] tabular-nums text-muted-foreground">
                        <code className="font-mono text-subtle-foreground">{tpl.code}</code> ·{' '}
                        {formatAspectRatio(tpl.width, tpl.height)}{' '}
                        {formatMediaTypeLabel(tpl.media_type)}
                        {deletedLabel ? ` · Silindi: ${deletedLabel}` : ''}
                      </p>
                    </div>
                  </div>
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={isRestoring}
                    onClick={() => void handleRestoreTemplate(tpl)}
                    className="h-7 shrink-0 px-2.5 text-[11px]"
                  >
                    {isRestoring ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : (
                      <RotateCcw className="h-3 w-3" />
                    )}
                    Geri Yükle
                  </Button>
                </div>
              )
            })}
          </div>
        </details>
      )}

      {/* Template Detail & Background Pool Slide-over Sheet */}
      <Sheet
        open={Boolean(selectedTemplate)}
        onClose={closeTemplateSheet}
        title={selectedTemplate?.name ?? ''}
        description={selectedTemplate?.description ?? undefined}
        size="xl"
        headerExtra={
          selectedTemplate ? (
            <Badge
              tone={
                selectedTemplate.is_active && selectedTemplate.visual_approved
                  ? 'emerald'
                  : 'amber'
              }
              dot
            >
              {selectedTemplate.is_active && selectedTemplate.visual_approved
                ? 'Aktif'
                : 'Onay Bekliyor'}
            </Badge>
          ) : null
        }
      >
        {selectedTemplate && (
          <div className="space-y-6">
            {/* Sample Preview & Verification Gate Section */}
            <section className="space-y-3 rounded-lg border border-border bg-elevated/35 p-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h3 className="text-sm font-medium tracking-tight text-foreground">
                    Örnek Prova &amp; Doğrulama Kontrol Listesi
                  </h3>
                  <p className="mt-0.5 text-[11px] text-muted-foreground">
                    Gerçekçi yerel örnek verilerle ($0 maliyet) şablon çıktısını ve güvenli alanı inceleyin.
                  </p>
                </div>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={generatingSampleCode === selectedTemplate.code}
                  onClick={() => void handleGenerateSamplePreview(selectedTemplate)}
                >
                  {generatingSampleCode === selectedTemplate.code ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Play className="h-3.5 w-3.5" />
                  )}
                  Örnek Prova Üret
                </Button>
              </div>

              {sampleNotice && (
                <div
                  role="status"
                  className="rounded-md border border-status-emerald/30 bg-status-emerald-bg px-3 py-2 text-xs text-status-emerald"
                >
                  {sampleNotice}
                </div>
              )}

              {sampleError && (
                <div
                  role="alert"
                  className="rounded-md border border-status-rose/30 bg-status-rose-bg px-3 py-2 text-xs text-status-rose"
                >
                  {sampleError}
                </div>
              )}

              <div className="grid grid-cols-1 gap-4 sm:grid-cols-[200px_minmax(0,1fr)]">
                {/* Real Sample Preview Box (4:5 or 9:16) */}
                <div
                  className={cn(
                    'mx-auto w-full overflow-hidden rounded-lg border border-border bg-elevated',
                    isVertical916Template(selectedTemplate)
                      ? 'aspect-[9/16] max-w-[180px]'
                      : 'aspect-[4/5] max-w-[200px]',
                  )}
                >
                  {generatingSampleCode === selectedTemplate.code ? (
                    <div className="flex h-full w-full flex-col items-center justify-center gap-2 p-3 text-center text-muted-foreground">
                      <Loader2 className="h-5 w-5 animate-spin" />
                      <span className="text-[11px]">
                        {getTemplateAspectRatioLabel(selectedTemplate)} örnek prova render ediliyor...
                      </span>
                    </div>
                  ) : selectedTemplate.sample_video_url ? (
                    <video
                      src={
                        withCacheBust(selectedTemplate.sample_video_url, previewCacheToken) ??
                        selectedTemplate.sample_video_url
                      }
                      poster={
                        withCacheBust(
                          selectedTemplate.sample_preview_url ?? selectedTemplate.preview_url,
                          previewCacheToken,
                        ) ?? undefined
                      }
                      controls
                      playsInline
                      className="h-full w-full object-cover"
                    />
                  ) : selectedTemplate.sample_preview_url || selectedTemplate.preview_url ? (
                    <img
                      src={
                        withCacheBust(
                          selectedTemplate.sample_preview_url ?? selectedTemplate.preview_url,
                          previewCacheToken,
                        ) ?? undefined
                      }
                      alt={`${selectedTemplate.name} örnek prova`}
                      className="h-full w-full object-cover"
                    />
                  ) : (
                    <div className="flex h-full w-full flex-col items-center justify-center gap-1.5 p-3 text-center text-muted-foreground">
                      <ImageIcon className="h-5 w-5" />
                      <span className="text-[11px]">
                        Henüz örnek prova üretilmedi
                      </span>
                    </div>
                  )}
                </div>

                {/* SafeZone / Format / Pool Checklist */}
                <div className="flex flex-col justify-center space-y-2 text-xs">
                  <div className="flex items-start gap-2 rounded-md border border-border bg-surface px-3 py-2">
                    <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-status-emerald" />
                    <div>
                      <p className="font-medium text-foreground">
                        Format &amp; Çözünürlük ({getTemplateAspectRatioLabel(selectedTemplate)})
                      </p>
                      <p className="font-mono text-[11px] tabular-nums text-muted-foreground">
                        {selectedTemplate.width}×{selectedTemplate.height} px ·{' '}
                        {formatMediaTypeLabel(selectedTemplate.media_type)}
                      </p>
                    </div>
                  </div>

                  <div className="flex items-start gap-2 rounded-md border border-border bg-surface px-3 py-2">
                    <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-status-emerald" />
                    <div>
                      <p className="font-medium text-foreground">
                        Instagram SafeZone Uyumu
                      </p>
                      <p className="font-mono text-[11px] tabular-nums text-muted-foreground">
                        {isVertical916Template(selectedTemplate)
                          ? 'Üst: 220px · Alt: 420px · Sol: 60px · Sağ: 140px (Reels UI korumalı)'
                          : `Üst: ${selectedTemplate.safe_zone.top}px · Alt: ${selectedTemplate.safe_zone.bottom}px · Sol: ${selectedTemplate.safe_zone.left}px · Sağ: ${selectedTemplate.safe_zone.right}px`}
                      </p>
                    </div>
                  </div>

                  <div className="flex items-start gap-2 rounded-md border border-border bg-surface px-3 py-2">
                    <CheckCircle2
                      className={cn(
                        'mt-0.5 h-3.5 w-3.5 shrink-0',
                        backgrounds.length > 0
                          ? 'text-status-emerald'
                          : 'text-status-amber',
                      )}
                    />
                    <div>
                      <p className="font-medium text-foreground">
                        Yerel Arka Plan Havuzu ({backgrounds.length} görsel)
                      </p>
                      <p className="text-[11px] text-muted-foreground">
                        {backgrounds.length > 0
                          ? `Havuzda ${getTemplateAspectRatioLabel(selectedTemplate)} uyumlu görseller hazır.`
                          : 'Havuz boş; tema zeminiyle çalışır veya aşağıdan görsel/AI taslak ekleyebilirsiniz.'}
                      </p>
                    </div>
                  </div>
                </div>
              </div>
            </section>

            {/* Approval Gate Banner */}
            {!(selectedTemplate.is_active && selectedTemplate.visual_approved) && (
              <div className="flex flex-col gap-3 rounded-lg border border-status-amber/30 bg-status-amber-bg p-4 sm:flex-row sm:items-center sm:justify-between">
                <div className="space-y-1">
                  <p className="text-xs font-semibold text-foreground">
                    Görsel İnceleme Onayı Bekliyor
                  </p>
                  <p className="text-xs leading-relaxed text-muted-foreground">
                    Bu şablon Yeni Kampanya ekranında seçilebilmesi için görsel onay
                    gerektirir.
                  </p>
                </div>
                <Button
                  variant="primary"
                  size="md"
                  disabled={approvingCode === selectedTemplate.code}
                  onClick={() => void handleApprove(selectedTemplate)}
                  className="shrink-0"
                >
                  {approvingCode === selectedTemplate.code ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : (
                    <CheckCircle2 className="h-4 w-4" />
                  )}
                  Görsel Onay Ver ve Aktifleştir
                </Button>
              </div>
            )}

            {/* Background Pool & AI Generation */}
            <section className="space-y-3.5">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-2">
                  <h3 className="text-sm font-medium tracking-tight text-foreground">
                    Arka Plan Havuzu
                  </h3>
                  <span className="inline-flex h-5 items-center rounded-full bg-elevated px-2 text-[11px] tabular-nums text-muted-foreground">
                    {backgrounds.length} görsel
                  </span>
                </div>

                <div
                  role="tablist"
                  aria-label="Arka plan havuz sekmeleri"
                  className="inline-flex rounded-lg border border-border bg-surface p-1"
                >
                  {(
                    [
                      { id: 'pool', label: 'Havuz & Yükle' },
                      { id: 'ai', label: 'AI ile Üret' },
                    ] as const
                  ).map((tab) => {
                    const active = poolTab === tab.id
                    return (
                      <button
                        key={tab.id}
                        type="button"
                        role="tab"
                        aria-selected={active}
                        onClick={() => setPoolTab(tab.id)}
                        className={cn(
                          'cursor-pointer rounded-md px-3 py-1 text-xs font-medium transition-colors duration-150',
                          active
                            ? 'bg-elevated text-foreground'
                            : 'text-muted-foreground hover:text-foreground',
                        )}
                      >
                        {tab.label}
                      </button>
                    )
                  })}
                </div>
              </div>

              {poolTab === 'pool' ? (
                <>
                  {/* Dropzone */}
              <div
                onDragEnter={(e) => {
                  e.preventDefault()
                  e.stopPropagation()
                  setDragActive(true)
                }}
                onDragOver={(e) => {
                  e.preventDefault()
                  e.stopPropagation()
                  if (!dragActive) setDragActive(true)
                }}
                onDragLeave={(e) => {
                  e.preventDefault()
                  e.stopPropagation()
                  setDragActive(false)
                }}
                onDrop={handleDrop}
                onClick={() => {
                  if (!uploading) fileInputRef.current?.click()
                }}
                onKeyDown={(e) => {
                  if ((e.key === 'Enter' || e.key === ' ') && !uploading) {
                    e.preventDefault()
                    fileInputRef.current?.click()
                  }
                }}
                role="button"
                tabIndex={0}
                aria-label="Arka plan görselleri yükle"
                className={cn(
                  'flex cursor-pointer flex-col items-center justify-center gap-2 rounded-lg border border-dashed px-4 py-7 text-center transition-colors duration-150 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-foreground/30',
                  dragActive
                    ? 'border-foreground bg-elevated'
                    : 'border-border-strong bg-elevated/50 hover:border-foreground/50 hover:bg-elevated',
                  uploading && 'pointer-events-none opacity-65',
                )}
              >
                <input
                  ref={fileInputRef}
                  type="file"
                  multiple
                  accept=".jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp"
                  className="sr-only"
                  onChange={(e) => {
                    if (e.target.files) {
                      void handleUploadFiles(e.target.files)
                    }
                  }}
                />
                <div className="flex h-9 w-9 items-center justify-center rounded-md border border-border bg-surface text-foreground">
                  {uploading ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : (
                    <Upload className="h-4 w-4" />
                  )}
                </div>
                <div className="space-y-1">
                  <p className="text-xs font-medium text-foreground">
                    {uploading
                      ? 'Görseller havuza yükleniyor...'
                      : 'Görselleri buraya sürükleyip bırakın veya seçmek için tıklayın'}
                  </p>
                  <p className="text-[11px] text-muted-foreground">
                    Çoklu seçim desteklenir · .jpg, .jpeg, .png, .webp (maks. 15 MB)
                  </p>
                </div>
              </div>

              <p className="text-[11px] text-muted-foreground">
                İpucu: <code className="font-mono text-foreground">top_navy_01.jpg</code>,{' '}
                <code className="font-mono text-foreground">split_yellow_01.jpg</code> gibi
                önekler otomatik iskelet ve tema seçer.
              </p>

              {uploadNotice && (
                <div
                  role="status"
                  className="rounded-md border border-status-emerald/30 bg-status-emerald-bg px-3 py-2 text-xs text-status-emerald"
                >
                  {uploadNotice}
                </div>
              )}

              {uploadError && (
                <div className="rounded-md border border-status-rose/30 bg-status-rose-bg px-3 py-2 text-xs text-status-rose">
                  {uploadError}
                </div>
              )}

              {poolError && (
                <div className="rounded-md border border-status-rose/30 bg-status-rose-bg px-3 py-2 text-xs text-status-rose">
                  {poolError}
                </div>
              )}

              {/* Pool Thumbnail Grid */}
              {poolLoading ? (
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 md:grid-cols-4">
                  {Array.from({ length: 4 }).map((_, idx) => (
                    <Skeleton
                      key={idx}
                      className={cn(
                        'w-full',
                        isVertical916Template(selectedTemplate)
                          ? 'aspect-[9/16]'
                          : 'aspect-[4/5]',
                      )}
                    />
                  ))}
                </div>
              ) : backgrounds.length === 0 ? (
                <div className="rounded-lg border border-border bg-elevated/40 px-4 py-8 text-center">
                  <ImageIcon className="mx-auto h-5 w-5 text-subtle-foreground" />
                  <p className="mt-2 text-xs font-medium text-foreground">
                    Havuzda henüz görsel yok
                  </p>
                  <p className="mt-1 text-[11px] text-muted-foreground">
                    Yukarıdaki alandan sürükleyip bırakarak hazır tasarım arka planları
                    ekleyebilirsiniz.
                  </p>
                </div>
              ) : (
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 md:grid-cols-4">
                  {backgrounds.map((bg) => {
                    const isConfirming = confirmDeleteName === bg.filename
                    const isDeleting = deletingName === bg.filename

                    return (
                      <div
                        key={bg.filename}
                        className="group relative flex flex-col overflow-hidden rounded-lg border border-border bg-elevated/40"
                      >
                        <div
                          className={cn(
                            'relative w-full overflow-hidden bg-elevated',
                            isVertical916Template(selectedTemplate)
                              ? 'aspect-[9/16]'
                              : 'aspect-[4/5]',
                          )}
                        >
                          <img
                            src={bg.url}
                            alt={bg.filename}
                            loading="lazy"
                            className="h-full w-full object-cover"
                          />

                          {/* Hover / Confirm Delete Controls */}
                          {isConfirming ? (
                            <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-black/75 p-2 text-center">
                              <p className="text-[11px] font-medium text-white">
                                Havuzdan silinsin mi?
                              </p>
                              <div className="flex items-center gap-1.5">
                                <Button
                                  variant="destructive"
                                  size="sm"
                                  disabled={isDeleting}
                                  onClick={() => void handleDeleteBackground(bg.filename)}
                                  className="h-7 px-2.5 text-[11px]"
                                >
                                  {isDeleting ? (
                                    <Loader2 className="h-3 w-3 animate-spin" />
                                  ) : (
                                    'Onayla'
                                  )}
                                </Button>
                                <Button
                                  variant="outline"
                                  size="sm"
                                  disabled={isDeleting}
                                  onClick={() => setConfirmDeleteName(null)}
                                  className="h-7 border-white/25 bg-zinc-900/90 px-2.5 text-[11px] text-white hover:bg-zinc-800"
                                >
                                  İptal
                                </Button>
                              </div>
                            </div>
                          ) : (
                            <button
                              type="button"
                              onClick={() => setConfirmDeleteName(bg.filename)}
                              title={`${bg.filename} görselini sil`}
                              aria-label={`${bg.filename} görselini sil`}
                              className="absolute right-2 top-2 inline-flex h-7 w-7 cursor-pointer items-center justify-center rounded-md border border-white/15 bg-black/70 text-white opacity-75 transition-opacity duration-150 hover:bg-rose-600 focus-visible:opacity-100 group-hover:opacity-100"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          )}
                        </div>

                        <div className="space-y-1 p-2.5">
                          <p className="truncate text-[11px] font-medium text-foreground">
                            {formatPresetLabel(bg.preset)}
                          </p>
                          <div className="flex items-center justify-between gap-1 font-mono text-[10px] text-muted-foreground">
                            <span className="truncate" title={bg.filename}>
                              {bg.filename}
                            </span>
                            <span className="shrink-0 tabular-nums">
                              {formatFileSize(bg.size_bytes)}
                            </span>
                          </div>
                        </div>
                      </div>
                    )
                  })}
                </div>
              )}
                </>
              ) : (
                <div className="space-y-4 rounded-lg border border-border bg-surface p-4">
                  {/* AI Model Status */}
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-3">
                    <span className="text-xs font-medium text-foreground">
                      {getTemplateAspectRatioLabel(selectedTemplate)} Şablon Uyumlu Arka Plan Üretimi
                    </span>
                    {aiStatusLoading ? (
                      <span className="font-mono text-[11px] text-muted-foreground">
                        Durum kontrol ediliyor...
                      </span>
                    ) : aiConfigured && aiStatus?.image_model ? (
                      <span className="rounded border border-border bg-elevated px-2 py-0.5 font-mono text-[11px] text-muted-foreground">
                        {aiStatus.image_model}
                      </span>
                    ) : (
                      <span className="rounded border border-status-amber/30 bg-status-amber-bg px-2 py-0.5 font-mono text-[11px] text-status-amber">
                        Yapılandırılmadı
                      </span>
                    )}
                  </div>

                  {!aiStatusLoading && !aiConfigured && (
                    <div
                      role="alert"
                      className="rounded-md border border-status-amber/30 bg-status-amber-bg px-3 py-2 text-xs leading-relaxed text-foreground"
                    >
                      Google AI görsel üretimi yapılandırılmamış. Kullanmak için proje
                      kökündeki <code className="font-mono">.env</code> dosyasında{' '}
                      <code className="font-mono">GEMINI_API_KEY</code> (veya Vertex AI)
                      ayarını tanımlayın.
                    </div>
                  )}

                  {/* 1. Layout Selector (2x2) */}
                  <div className="space-y-1.5">
                    <span className="block text-xs font-medium text-muted-foreground">
                      İskelet Seçimi
                    </span>
                    <div className="grid grid-cols-2 gap-2">
                      {(selectedTemplate.code === 'exam_schedule_post'
                        ? AI_LAYOUT_OPTIONS.filter((o) => o.value !== 'split_left')
                        : AI_LAYOUT_OPTIONS
                      ).map((opt) => {
                        const active = aiLayout === opt.value
                        return (
                          <button
                            key={opt.value}
                            type="button"
                            disabled={!aiConfigured || aiBusy}
                            aria-pressed={active}
                            onClick={() => setAiLayout(opt.value)}
                            className={cn(
                              'flex cursor-pointer items-center justify-between rounded-md border px-3 py-2 text-left text-xs font-medium transition-colors duration-150 disabled:cursor-not-allowed disabled:opacity-45',
                              active
                                ? 'border-border-strong bg-elevated text-foreground'
                                : 'border-border bg-surface text-muted-foreground hover:border-border-strong hover:text-foreground',
                            )}
                          >
                            <span>{opt.label}</span>
                            <code className="font-mono text-[10px] text-subtle-foreground">
                              {opt.value}
                            </code>
                          </button>
                        )
                      })}
                    </div>
                  </div>

                  {/* 2. Theme Selector (3 color-dot buttons) */}
                  <div className="space-y-1.5">
                    <span className="block text-xs font-medium text-muted-foreground">
                      Tema Seçimi
                    </span>
                    <div className="grid grid-cols-3 gap-2">
                      {AI_THEME_OPTIONS.map((opt) => {
                        const active = aiTheme === opt.value
                        return (
                          <button
                            key={opt.value}
                            type="button"
                            disabled={!aiConfigured || aiBusy}
                            aria-pressed={active}
                            onClick={() => setAiTheme(opt.value)}
                            className={cn(
                              'flex cursor-pointer items-center justify-center gap-2 rounded-md border px-3 py-2 text-xs font-medium transition-colors duration-150 disabled:cursor-not-allowed disabled:opacity-45',
                              active
                                ? 'border-border-strong bg-elevated text-foreground'
                                : 'border-border bg-surface text-muted-foreground hover:border-border-strong hover:text-foreground',
                            )}
                          >
                            <span
                              className={cn(
                                'h-2.5 w-2.5 shrink-0 rounded-full border border-border-strong',
                                opt.dotClass,
                              )}
                              aria-hidden="true"
                            />
                            <span>{opt.label}</span>
                          </button>
                        )
                      })}
                    </div>
                  </div>

                  {/* 3. Turkish Scene Idea */}
                  <div className="space-y-1.5">
                    <label
                      htmlFor="ai-scene-idea-input"
                      className="block text-xs font-medium text-muted-foreground"
                    >
                      Sahne Fikri (Türkçe)
                    </label>
                    <textarea
                      id="ai-scene-idea-input"
                      rows={2}
                      value={aiIdea}
                      disabled={!aiConfigured || aiBusy}
                      onChange={(e) => setAiIdea(e.target.value)}
                      placeholder="Lise öğrencisi elinde tablet tutuyor, enerjik stüdyo ışığı"
                      className="w-full rounded-md border border-border bg-elevated/60 px-3 py-2 text-xs leading-relaxed text-foreground placeholder:text-subtle-foreground focus:border-border-strong focus:outline-none disabled:cursor-not-allowed disabled:opacity-45"
                    />
                  </div>

                  {/* 4 & 5. Candidate Count + Generate CTA */}
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div className="flex items-center gap-2">
                      <span className="text-xs font-medium text-muted-foreground">
                        Adet:
                      </span>
                      <div
                        role="group"
                        aria-label="Üretilecek aday sayısı"
                        className="inline-flex rounded-md border border-border bg-elevated/50 p-0.5"
                      >
                        {([1, 2] as const).map((cnt) => {
                          const active = aiCount === cnt
                          return (
                            <button
                              key={cnt}
                              type="button"
                              disabled={!aiConfigured || aiBusy}
                              aria-pressed={active}
                              onClick={() => setAiCount(cnt)}
                              className={cn(
                                'cursor-pointer rounded px-2.5 py-1 font-mono text-xs font-medium tabular-nums transition-colors duration-150 disabled:cursor-not-allowed disabled:opacity-45',
                                active
                                  ? 'bg-surface text-foreground shadow-none ring-1 ring-border-strong'
                                  : 'text-muted-foreground hover:text-foreground',
                              )}
                            >
                              {cnt} Aday
                            </button>
                          )
                        })}
                      </div>
                    </div>

                    <Button
                      variant={activeDraft ? 'outline' : 'primary'}
                      size="md"
                      disabled={!aiConfigured || aiBusy}
                      onClick={() => void handleAIGenerate()}
                    >
                      {aiGenerating && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                      {getTemplateAspectRatioLabel(selectedTemplate)} Taslak Üret
                    </Button>
                  </div>

                  {/* Full-text Error & Status Messages */}
                  {aiError && (
                    <div
                      role="alert"
                      className="rounded-md border border-status-rose/30 bg-status-rose-bg px-3 py-2.5 text-xs leading-relaxed whitespace-pre-wrap break-words text-status-rose"
                    >
                      {aiError}
                    </div>
                  )}

                  {aiNotice && (
                    <div
                      role="status"
                      className="rounded-md border border-status-emerald/30 bg-status-emerald-bg px-3 py-2 text-xs text-status-emerald"
                    >
                      {aiNotice}
                    </div>
                  )}

                  {/* Calm 4:5 or 9:16 Skeleton while Generating */}
                  {aiGenerating && (
                    <div
                      className={cn(
                        'grid gap-3 pt-1',
                        aiCount === 2 ? 'grid-cols-2' : 'mx-auto max-w-[260px] grid-cols-1',
                      )}
                    >
                      {Array.from({ length: aiCount }).map((_, idx) => (
                        <div
                          key={idx}
                          className={cn(
                            'flex w-full flex-col items-center justify-center gap-2 rounded-lg border border-border bg-elevated/70 p-4 text-center',
                            isVertical916Template(selectedTemplate)
                              ? 'aspect-[9/16]'
                              : 'aspect-[4/5]',
                          )}
                        >
                          <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
                          <span className="text-[11px] text-muted-foreground">
                            {getTemplateAspectRatioLabel(selectedTemplate)} taslak üretiliyor...
                          </span>
                        </div>
                      ))}
                    </div>
                  )}

                  {/* Draft Preview & Chat-like Revision Area */}
                  {!aiGenerating && activeDraft && (
                    <div className="space-y-3.5 border-t border-border pt-4">
                      {/* Candidate Switcher (when 2 candidates generated) */}
                      {aiDraftSlots.length > 1 && (
                        <div className="grid grid-cols-2 gap-2">
                          {aiDraftSlots.map((chain, slotIdx) => {
                            const latest = chain[chain.length - 1]
                            const isSelected = slotIdx === aiActiveSlotIdx
                            return (
                              <button
                                key={latest.draft_id}
                                type="button"
                                disabled={aiBusy}
                                onClick={() => {
                                  setAiActiveSlotIdx(slotIdx)
                                  setAiActiveVersionIdx(chain.length - 1)
                                }}
                                className={cn(
                                  'flex cursor-pointer items-center gap-2.5 rounded-md border p-1.5 text-left transition-colors duration-150',
                                  isSelected
                                    ? 'border-border-strong bg-elevated text-foreground'
                                    : 'border-border bg-surface text-muted-foreground hover:border-border-strong hover:text-foreground',
                                )}
                              >
                                <img
                                  src={latest.preview_url}
                                  alt={`Aday ${slotIdx + 1}`}
                                  className="h-12 w-10 shrink-0 rounded border border-border object-cover"
                                />
                                <div className="min-w-0">
                                  <p className="text-xs font-medium text-foreground">
                                    Aday {slotIdx + 1}
                                  </p>
                                  <p className="truncate font-mono text-[10px] text-muted-foreground">
                                    {chain.length > 1
                                      ? `${chain.length} sürüm`
                                      : 'İlk taslak'}
                                  </p>
                                </div>
                              </button>
                            )
                          })}
                        </div>
                      )}

                      {/* Revision History Switcher */}
                      {activeChain.length > 1 && (
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="text-[11px] text-muted-foreground">
                            Sürüm:
                          </span>
                          {activeChain.map((ver, vIdx) => {
                            const isCurrent = vIdx === aiActiveVersionIdx
                            return (
                              <button
                                key={ver.draft_id}
                                type="button"
                                disabled={aiBusy}
                                onClick={() => setAiActiveVersionIdx(vIdx)}
                                className={cn(
                                  'cursor-pointer rounded border px-2 py-0.5 text-[11px] font-medium transition-colors duration-150',
                                  isCurrent
                                    ? 'border-border-strong bg-elevated text-foreground'
                                    : 'border-border bg-surface text-muted-foreground hover:text-foreground',
                                )}
                              >
                                {vIdx === 0 ? 'İlk Taslak' : `Revize ${vIdx}`}
                              </button>
                            )
                          })}
                        </div>
                      )}

                      {/* 4:5 or 9:16 Draft Image Preview */}
                      <div
                        className={cn(
                          'relative mx-auto w-full overflow-hidden rounded-lg border border-border bg-elevated',
                          isVertical916Template(selectedTemplate)
                            ? 'aspect-[9/16] max-w-[230px]'
                            : 'aspect-[4/5] max-w-[300px]',
                        )}
                      >
                        <img
                          src={activeDraft.preview_url}
                          alt={`Üretilen ${getTemplateAspectRatioLabel(selectedTemplate)} AI taslak görseli`}
                          className="h-full w-full object-cover"
                        />
                        {aiEditing && (
                          <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-zinc-950/70 text-white">
                            <Loader2 className="h-5 w-5 animate-spin" />
                            <span className="text-xs font-medium">
                              Taslak revize ediliyor...
                            </span>
                          </div>
                        )}
                      </div>

                      {/* Used Prompt Accordion (closed by default) */}
                      <details className="group rounded-lg border border-border bg-elevated/35">
                        <summary className="flex cursor-pointer list-none items-center justify-between px-3 py-2 text-xs font-medium text-foreground select-none">
                          <span>Kullanılan Prompt</span>
                          <ChevronDown className="h-3.5 w-3.5 text-muted-foreground transition-transform duration-150 group-open:rotate-180" />
                        </summary>
                        <div className="border-t border-border px-3 py-2.5 font-mono text-[11px] leading-relaxed whitespace-pre-wrap break-words text-muted-foreground">
                          {activeDraft.prompt_used}
                        </div>
                      </details>

                      {/* Revision Row */}
                      <form
                        onSubmit={(e) => {
                          e.preventDefault()
                          void handleAIEdit()
                        }}
                        className="flex items-center gap-2"
                      >
                        <input
                          type="text"
                          value={aiRevisionText}
                          disabled={!aiConfigured || aiBusy}
                          onChange={(e) => setAiRevisionText(e.target.value)}
                          placeholder="Ceketi lacivert yap, sol boşluğu biraz aç..."
                          aria-label="Taslak revize talimatı"
                          className="min-w-0 flex-1 rounded-md border border-border bg-elevated/60 px-3 py-1.5 text-xs text-foreground placeholder:text-subtle-foreground focus:border-border-strong focus:outline-none disabled:cursor-not-allowed disabled:opacity-45"
                        />
                        <Button
                          type="submit"
                          variant="outline"
                          size="sm"
                          disabled={!aiConfigured || aiBusy || !aiRevisionText.trim()}
                          className="shrink-0"
                        >
                          {aiEditing && (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          )}
                          Revize Et
                        </Button>
                      </form>

                      {/* Save to Pool Row */}
                      <div className="flex items-center gap-2 border-t border-border pt-3">
                        <input
                          type="text"
                          value={aiSaveLabel}
                          disabled={aiBusy}
                          onChange={(e) => setAiSaveLabel(e.target.value)}
                          placeholder="Kısa etiket (opsiyonel, ör. tablet, ogrenci)"
                          aria-label="Havuz dosya etiketi"
                          className="min-w-0 flex-1 rounded-md border border-border bg-elevated/60 px-3 py-1.5 text-xs text-foreground placeholder:text-subtle-foreground focus:border-border-strong focus:outline-none disabled:cursor-not-allowed disabled:opacity-45"
                        />
                        <Button
                          variant="primary"
                          size="sm"
                          disabled={aiBusy}
                          onClick={() => void handleAISaveToPool()}
                          className="shrink-0"
                        >
                          {aiSaving && (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          )}
                          Havuza Kaydet
                        </Button>
                      </div>
                    </div>
                  )}
                </div>
              )}
            </section>

            {/* Technical Specs Accordion (closed by default) */}
            <details className="group rounded-lg border border-border bg-elevated/35">
              <summary className="flex cursor-pointer list-none items-center justify-between px-4 py-3 text-xs font-medium text-foreground select-none">
                <span>Teknik Özellikler</span>
                <ChevronDown className="h-4 w-4 text-muted-foreground transition-transform duration-150 group-open:rotate-180" />
              </summary>
              <div className="space-y-4 border-t border-border px-4 py-3.5 text-xs">
                <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3">
                  <div>
                    <dt className="text-[11px] text-muted-foreground">Çözünürlük</dt>
                    <dd className="mt-0.5 font-mono tabular-nums text-foreground">
                      {selectedTemplate.width}×{selectedTemplate.height} px (
                      {formatAspectRatio(selectedTemplate.width, selectedTemplate.height)})
                    </dd>
                  </div>
                  <div>
                    <dt className="text-[11px] text-muted-foreground">Format / Sürüm</dt>
                    <dd className="mt-0.5 tabular-nums text-foreground">
                      {formatMediaTypeLabel(selectedTemplate.media_type)} ·{' '}
                      <span className="font-mono">v{selectedTemplate.version}</span>
                    </dd>
                  </div>
                  <div>
                    <dt className="text-[11px] text-muted-foreground">Şablon Kodu</dt>
                    <dd className="mt-0.5 font-mono text-foreground">
                      {selectedTemplate.code}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-[11px] text-muted-foreground">Güvenli Alan (SafeZone)</dt>
                    <dd className="mt-0.5 font-mono tabular-nums text-foreground">
                      Ü:{selectedTemplate.safe_zone.top} A:{selectedTemplate.safe_zone.bottom}{' '}
                      S:{selectedTemplate.safe_zone.left} Sağ:{selectedTemplate.safe_zone.right}{' '}
                      px
                    </dd>
                  </div>
                  {selectedTemplate.duration_seconds && (
                    <div>
                      <dt className="text-[11px] text-muted-foreground">Süre / FPS</dt>
                      <dd className="mt-0.5 font-mono tabular-nums text-foreground">
                        {selectedTemplate.duration_seconds} sn
                        {selectedTemplate.fps ? ` · ${selectedTemplate.fps} fps` : ''}
                      </dd>
                    </div>
                  )}
                </dl>

                {selectedTemplate.text_field_specs.length > 0 && (
                  <div className="space-y-1.5 border-t border-border pt-3">
                    <p className="text-[11px] font-medium text-muted-foreground">
                      Metin Alan Limitleri
                    </p>
                    <ul className="space-y-1">
                      {selectedTemplate.text_field_specs.map((spec) => (
                        <li
                          key={spec.name}
                          className="flex items-center justify-between gap-2 text-[11px]"
                        >
                          <span className="text-foreground">
                            {spec.label}
                            {spec.required ? ' *' : ''}
                          </span>
                          <span className="tabular-nums text-muted-foreground">
                            {spec.max_chars ? `maks. ${spec.max_chars} krk` : '—'}
                            {spec.max_lines ? ` · ${spec.max_lines} satır` : ''}
                          </span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>
            </details>
          </div>
        )}
      </Sheet>
    </div>
  )
}
