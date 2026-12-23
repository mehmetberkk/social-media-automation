import { memo, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import {
  ArrowLeft,
  ArrowRight,
  Check,
  Maximize2,
  Trash2,
  X,
  ZoomIn,
} from 'lucide-react'
import type { StyleReferenceItem } from '@/lib/api'
import { cn } from '@/lib/utils'

const DEFAULT_STYLE_CATEGORIES: Array<{ id: string; label: string }> = [
  { id: 'all', label: 'Tümü' },
  { id: 'royal_blue_doodle', label: 'Elektrik Mavi' },
  { id: 'white_notebook_collage', label: 'Beyaz Defter' },
  { id: 'red_yellow_announcement', label: 'Kırmızı–Sarı' },
  { id: 'special_day', label: 'Özel Gün' },
]

const CATEGORY_LABELS: Record<string, string> = {
  royal_blue_doodle: 'Elektrik Mavi',
  white_notebook_collage: 'Beyaz Defter',
  red_yellow_announcement: 'Kırmızı–Sarı',
  special_day: 'Özel Gün',
}

function getCategoryLabel(category?: string): string {
  if (!category) return 'Genel'
  return CATEGORY_LABELS[category] ?? category
}

const CARD_CONTENT_VISIBILITY_STYLE = {
  contentVisibility: 'auto' as const,
  containIntrinsicSize: 'auto 320px',
}

interface GalleryStyleCardProps {
  item: StyleReferenceItem
  selectedOrder: number | undefined
  disabled: boolean
  onToggle: (refId: string, isSelected: boolean) => void
  onInspect: (refId: string) => void
}

const GalleryStyleCard = memo(function GalleryStyleCard({
  item,
  selectedOrder,
  disabled,
  onToggle,
  onInspect,
}: GalleryStyleCardProps) {
  const selected = selectedOrder !== undefined
  return (
    <div
      style={CARD_CONTENT_VISIBILITY_STYLE}
      className={cn(
        'group relative flex flex-col overflow-hidden rounded-lg border bg-zinc-900 transition-colors',
        selected
          ? 'border-emerald-400 ring-2 ring-emerald-400/50'
          : 'border-zinc-800 hover:border-zinc-600',
      )}
    >
      <button
        type="button"
        disabled={disabled}
        onClick={() => onToggle(item.id, selected)}
        className="flex flex-1 cursor-pointer flex-col text-left disabled:cursor-not-allowed disabled:opacity-60"
      >
        <div className="relative aspect-[4/5] w-full overflow-hidden border-b border-zinc-800/80 bg-zinc-900">
          <img
            src={item.thumbnail_url ?? item.url}
            alt={item.label}
            loading="lazy"
            decoding="async"
            draggable={false}
            className="aspect-[4/5] w-full object-cover"
          />
        </div>
        <div className="flex flex-1 flex-col justify-between gap-1.5 p-2.5">
          <p className="line-clamp-2 text-xs font-medium leading-snug text-zinc-100">
            {item.label}
          </p>
          <span className="text-[11px] text-zinc-400">
            {getCategoryLabel(item.category)}
          </span>
        </div>
      </button>

      {selected && (
        <span
          aria-label={`Seçim sırası ${selectedOrder}`}
          className="pointer-events-none absolute left-2 top-2 z-10 inline-flex h-6 min-w-6 items-center justify-center rounded-full border border-emerald-200/70 bg-emerald-400 px-1.5 font-mono text-xs font-bold text-zinc-950"
        >
          {selectedOrder}
        </span>
      )}

      <button
        type="button"
        aria-label={`${item.label} tam ekran incele`}
        title="Tam ekranda incele"
        onClick={(e) => {
          e.stopPropagation()
          onInspect(item.id)
        }}
        className="absolute right-2 top-2 z-10 flex h-7 w-7 cursor-pointer items-center justify-center rounded-md border border-zinc-700/90 bg-zinc-950/85 text-zinc-100 transition-colors hover:border-zinc-400 hover:bg-zinc-900"
      >
        <ZoomIn className="h-3.5 w-3.5" />
      </button>
    </div>
  )
})

export interface StyleReferencePickerProps {
  references: StyleReferenceItem[]
  selectedIds: string[]
  maxSelected?: number
  disabled?: boolean
  onToggle: (refId: string) => void
  onClear: () => void
  title?: string
  subtitle?: string
  countLabel?: string
  emptyMessage?: ReactNode
  toolbarActions?: ReactNode
  onDeleteReference?: (ref: StyleReferenceItem) => void
  deleteBusy?: boolean
  category?: string
  onCategoryChange?: (category: string) => void
  onOverlayOpenChange?: (open: boolean) => void
  mode?: 'inline' | 'compact'
  className?: string
}

/**
 * Shared 3-layer style reference picker:
 * 1) Compact inline grid with quick select and zoom-in action (or modal-only chip bar in `compact` mode)
 * 2) Expanded dark gallery modal (createPortal z-[60])
 * 3) Fullscreen single-reference lightbox with arrow navigation (createPortal z-[70])
 */
export function StyleReferencePicker({
  references,
  selectedIds,
  maxSelected = 3,
  disabled = false,
  onToggle,
  onClear,
  title = 'Stil Referansları',
  subtitle = 'İsteğe bağlı olarak 0–3 arası görsel stili AI şablon mimarına rehber olarak seçin.',
  countLabel,
  emptyMessage = 'Stil referansı havuzu boş (referanssız devam edebilirsiniz).',
  toolbarActions,
  onDeleteReference,
  deleteBusy = false,
  category: controlledCategory,
  onCategoryChange,
  onOverlayOpenChange,
  mode = 'inline',
  className,
}: StyleReferencePickerProps) {
  const [internalCategory, setInternalCategory] = useState<string>('all')
  const [galleryOpen, setGalleryOpen] = useState(false)
  const [lightboxRefId, setLightboxRefId] = useState<string | null>(null)
  const [galleryLimitNotice, setGalleryLimitNotice] = useState(false)
  const galleryScrollRef = useRef<HTMLDivElement | null>(null)
  const onOverlayOpenChangeRef = useRef(onOverlayOpenChange)
  onOverlayOpenChangeRef.current = onOverlayOpenChange

  const activeCategory = controlledCategory ?? internalCategory
  const setActiveCategory = (nextCategory: string) => {
    if (controlledCategory === undefined) {
      setInternalCategory(nextCategory)
    }
    onCategoryChange?.(nextCategory)
  }

  const validIdSet = useMemo(
    () => new Set(references.map((ref) => ref.id)),
    [references],
  )

  // Preserve maxSelected cap and exclude deleted/missing reference IDs
  const effectiveSelectedIds = useMemo(() => {
    if (references.length === 0) {
      return selectedIds.slice(0, maxSelected)
    }
    return selectedIds.filter((id) => validIdSet.has(id)).slice(0, maxSelected)
  }, [references.length, selectedIds, validIdSet, maxSelected])

  const selectedOrderMap = useMemo(() => {
    const map = new Map<string, number>()
    effectiveSelectedIds.forEach((id, index) => {
      map.set(id, index + 1)
    })
    return map
  }, [effectiveSelectedIds])

  const categories = useMemo(() => {
    const knownIds = new Set(DEFAULT_STYLE_CATEGORIES.map((c) => c.id))
    const extra: Array<{ id: string; label: string }> = []
    for (const ref of references) {
      if (ref.category && !knownIds.has(ref.category)) {
        knownIds.add(ref.category)
        extra.push({
          id: ref.category,
          label: getCategoryLabel(ref.category),
        })
      }
    }
    return [...DEFAULT_STYLE_CATEGORIES, ...extra]
  }, [references])

  const categoryCounts = useMemo(() => {
    const counts: Record<string, number> = { all: references.length }
    for (const ref of references) {
      if (ref.category) {
        counts[ref.category] = (counts[ref.category] ?? 0) + 1
      }
    }
    return counts
  }, [references])

  const filteredReferences = useMemo(
    () =>
      activeCategory === 'all'
        ? references
        : references.filter((ref) => ref.category === activeCategory),
    [references, activeCategory],
  )

  const activeLightboxIndex = useMemo(() => {
    if (!lightboxRefId) return -1
    return filteredReferences.findIndex((ref) => ref.id === lightboxRefId)
  }, [filteredReferences, lightboxRefId])

  const activeLightboxRef =
    activeLightboxIndex >= 0 ? filteredReferences[activeLightboxIndex] : null
  const lightboxOpen = activeLightboxRef !== null

  // Close lightbox if the referenced item disappears from the active filtered list
  useEffect(() => {
    if (lightboxRefId !== null && activeLightboxIndex === -1) {
      setLightboxRefId(null)
    }
  }, [lightboxRefId, activeLightboxIndex])

  // Clear inline limit notice once selection drops below maxSelected
  useEffect(() => {
    if (effectiveSelectedIds.length < maxSelected && galleryLimitNotice) {
      setGalleryLimitNotice(false)
    }
  }, [effectiveSelectedIds.length, maxSelected, galleryLimitNotice])

  // Notify parent (e.g. CustomTemplateWizard Sheet) when an overlay layer is active
  useEffect(() => {
    onOverlayOpenChangeRef.current?.(lightboxOpen || galleryOpen)
  }, [lightboxOpen, galleryOpen])

  useEffect(() => {
    return () => {
      onOverlayOpenChangeRef.current?.(false)
    }
  }, [])

  // Layered capture-phase Esc protection + ArrowLeft/ArrowRight navigation in Lightbox
  useEffect(() => {
    if (!lightboxOpen && !galleryOpen) return

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        event.stopPropagation()
        event.stopImmediatePropagation()
        if (lightboxOpen) {
          setLightboxRefId(null)
        } else if (galleryOpen) {
          setGalleryOpen(false)
        }
        return
      }

      if (!lightboxOpen) return

      if (event.key === 'ArrowLeft') {
        event.preventDefault()
        event.stopPropagation()
        event.stopImmediatePropagation()
        setLightboxRefId((currentId) => {
          if (!currentId) return currentId
          const idx = filteredReferences.findIndex((r) => r.id === currentId)
          return idx > 0 ? filteredReferences[idx - 1].id : currentId
        })
      } else if (event.key === 'ArrowRight') {
        event.preventDefault()
        event.stopPropagation()
        event.stopImmediatePropagation()
        setLightboxRefId((currentId) => {
          if (!currentId) return currentId
          const idx = filteredReferences.findIndex((r) => r.id === currentId)
          return idx >= 0 && idx < filteredReferences.length - 1
            ? filteredReferences[idx + 1].id
            : currentId
        })
      }
    }

    window.addEventListener('keydown', handleKeyDown, true)
    return () => {
      window.removeEventListener('keydown', handleKeyDown, true)
    }
  }, [lightboxOpen, galleryOpen, filteredReferences])

  const selectedCount = effectiveSelectedIds.length
  const isAtLimit = selectedCount >= maxSelected
  const resolvedCountLabel = countLabel ?? `${selectedCount}/${maxSelected} seçili`

  const isAtLimitRef = useRef(isAtLimit)
  isAtLimitRef.current = isAtLimit
  const onToggleRef = useRef(onToggle)
  onToggleRef.current = onToggle

  useEffect(() => {
    if (!galleryOpen) return
    const el = galleryScrollRef.current
    if (el) {
      el.scrollTop = 0
    }
  }, [galleryOpen, activeCategory])

  const handleGalleryCardClick = useCallback(
    (refId: string, isSelected: boolean) => {
      if (disabled) return
      if (!isSelected && isAtLimitRef.current) {
        setGalleryLimitNotice(true)
        return
      }
      setGalleryLimitNotice(false)
      onToggleRef.current(refId)
    },
    [disabled],
  )

  const handleInspectCard = useCallback((refId: string) => {
    setLightboxRefId(refId)
  }, [])

  const handleClear = () => {
    if (disabled) return
    setGalleryLimitNotice(false)
    onClear()
  }

  const activeLightboxSelectedOrder = activeLightboxRef
    ? selectedOrderMap.get(activeLightboxRef.id)
    : undefined
  const activeLightboxIsSelected = activeLightboxSelectedOrder !== undefined
  const activeLightboxLimitBlocked = !activeLightboxIsSelected && isAtLimit

  const referenceById = useMemo(() => {
    const map = new Map<string, StyleReferenceItem>()
    for (const ref of references) {
      map.set(ref.id, ref)
    }
    return map
  }, [references])

  return (
    <>
      {mode === 'compact' ? (
        <div className={cn('space-y-2.5', className)}>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="min-w-0">
              <p className="text-xs font-medium text-foreground">{title}</p>
              {selectedCount === 0 && (
                <p className="mt-0.5 text-[11px] text-zinc-400">
                  {references.length === 0
                    ? 'Referans havuzu boş · Şablonlar ekranından ekleyin.'
                    : countLabel ?? 'Seçili değil (preset için oto 2)'}
                </p>
              )}
            </div>

            <button
              type="button"
              disabled={disabled || references.length === 0}
              onClick={() => {
                setGalleryLimitNotice(false)
                setGalleryOpen(true)
              }}
              className="inline-flex shrink-0 cursor-pointer items-center gap-1.5 rounded-md border border-border bg-surface px-2.5 py-1.5 text-xs font-medium text-foreground transition-colors hover:border-border-strong hover:bg-elevated disabled:cursor-not-allowed disabled:opacity-45"
            >
              <Maximize2 className="h-3.5 w-3.5" />
              <span>
                Galeriden Seç ({selectedCount}/{maxSelected})
              </span>
            </button>
          </div>

          {selectedCount > 0 && (
            <div className="flex flex-wrap gap-2">
              {effectiveSelectedIds.map((id) => {
                const ref = referenceById.get(id)
                if (!ref) return null
                return (
                  <div
                    key={ref.id}
                    className="flex max-w-full items-center gap-2 rounded-lg bg-elevated/80 p-1 pr-2"
                  >
                    <img
                      src={ref.thumbnail_url ?? ref.url}
                      alt={ref.label}
                      loading="lazy"
                      decoding="async"
                      draggable={false}
                      className="h-10 w-8 shrink-0 rounded bg-zinc-800 object-cover"
                    />
                    <span
                      className="max-w-[140px] truncate text-xs font-medium text-foreground"
                      title={ref.label}
                    >
                      {ref.label}
                    </span>
                    <button
                      type="button"
                      disabled={disabled}
                      aria-label={`${ref.label} kaldır`}
                      title="Kaldır"
                      onClick={() => onToggle(ref.id)}
                      className="inline-flex h-5 w-5 shrink-0 cursor-pointer items-center justify-center rounded text-zinc-400 transition-colors hover:bg-zinc-700/60 hover:text-zinc-100 disabled:cursor-not-allowed disabled:opacity-45"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </div>
                )
              })}
            </div>
          )}
        </div>
      ) : (
        <div
          className={cn(
            'space-y-2.5 rounded-lg border border-border bg-elevated/35 p-3.5',
            className,
          )}
        >
        {/* Header Row */}
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0">
            <p className="text-xs font-medium text-foreground">
              {title}{' '}
              <span className="font-mono text-[11px] text-muted-foreground">
                ({resolvedCountLabel})
              </span>
            </p>
            {subtitle && (
              <p className="mt-0.5 text-[11px] text-muted-foreground">{subtitle}</p>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {selectedCount > 0 && (
              <button
                type="button"
                disabled={disabled}
                onClick={handleClear}
                className="cursor-pointer text-[11px] text-muted-foreground transition-colors hover:text-foreground disabled:cursor-not-allowed disabled:opacity-45"
              >
                Seçimi Temizle
              </button>
            )}

            <button
              type="button"
              disabled={references.length === 0}
              onClick={() => {
                setGalleryLimitNotice(false)
                setGalleryOpen(true)
              }}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-md border border-border bg-surface px-2.5 py-1 text-[11px] font-medium text-foreground transition-colors hover:border-border-strong hover:bg-elevated disabled:cursor-not-allowed disabled:opacity-45"
            >
              <Maximize2 className="h-3 w-3" />
              <span>Galeriyi Büyüt</span>
            </button>
          </div>
        </div>

        {/* Category Filter Chips + Optional Toolbar Actions */}
        {(references.length > 0 || toolbarActions) && (
          <div className="flex flex-wrap items-center justify-between gap-2">
            {references.length > 0 ? (
              <div className="flex flex-wrap gap-1.5">
                {categories.map((cat) => {
                  const active = activeCategory === cat.id
                  return (
                    <button
                      key={cat.id}
                      type="button"
                      onClick={() => setActiveCategory(cat.id)}
                      className={cn(
                        'cursor-pointer rounded-full border px-2.5 py-0.5 text-[10px] font-medium transition-colors',
                        active
                          ? 'border-foreground bg-surface text-foreground'
                          : 'border-border bg-transparent text-muted-foreground hover:text-foreground',
                      )}
                    >
                      {cat.label}
                    </button>
                  )
                })}
              </div>
            ) : (
              <div />
            )}

            {toolbarActions && (
              <div className="flex flex-wrap items-center gap-1.5">
                {toolbarActions}
              </div>
            )}
          </div>
        )}

        {/* Compact Card Grid */}
        {references.length === 0 ? (
          <p className="rounded-md border border-dashed border-border bg-surface/40 px-3 py-2 text-[11px] text-muted-foreground">
            {emptyMessage}
          </p>
        ) : filteredReferences.length === 0 ? (
          <div className="flex items-center justify-between gap-2 rounded-md border border-dashed border-border bg-surface/40 px-3 py-2 text-[11px] text-muted-foreground">
            <span>Bu kategoride stil referansı bulunmuyor.</span>
            <button
              type="button"
              onClick={() => setActiveCategory('all')}
              className="cursor-pointer font-medium text-foreground underline-offset-2 hover:underline"
            >
              Tümünü Göster
            </button>
          </div>
        ) : (
          <div className="grid max-h-64 grid-cols-3 gap-2.5 overflow-y-auto pr-1 sm:grid-cols-4 md:grid-cols-5">
            {filteredReferences.map((ref) => {
              const selectedOrder = selectedOrderMap.get(ref.id)
              const selected = selectedOrder !== undefined
              return (
                <div
                  key={ref.id}
                  className={cn(
                    'group relative overflow-hidden rounded-md border bg-surface transition-colors',
                    selected
                      ? 'border-emerald-400/90 ring-1 ring-emerald-400/60'
                      : 'border-border hover:border-border-strong',
                  )}
                >
                  <button
                    type="button"
                    disabled={disabled}
                    onClick={() => onToggle(ref.id)}
                    title={ref.label}
                    className="block w-full cursor-pointer text-left disabled:cursor-not-allowed disabled:opacity-60"
                  >
                    <div className="relative aspect-[4/5] w-full overflow-hidden bg-elevated">
                      <img
                        src={ref.thumbnail_url ?? ref.url}
                        alt={ref.label}
                        loading="lazy"
                        decoding="async"
                        draggable={false}
                        className="aspect-[4/5] w-full object-cover"
                      />
                    </div>
                    <span className="block truncate px-1.5 py-1 text-[10px] font-medium text-foreground">
                      {ref.label}
                    </span>
                  </button>

                  {selected && (
                    <span
                      aria-label={`Seçim sırası ${selectedOrder}`}
                      className="pointer-events-none absolute left-1.5 top-1.5 z-10 inline-flex h-5 min-w-5 items-center justify-center rounded-full border border-emerald-200/70 bg-emerald-400 px-1 font-mono text-[10px] font-bold text-zinc-950 shadow-sm"
                    >
                      {selectedOrder}
                    </span>
                  )}

                  <div className="absolute right-1.5 top-1.5 z-10 flex items-center gap-1">
                    {onDeleteReference && (
                      <button
                        type="button"
                        aria-label={`${ref.label} sil`}
                        title={`${ref.label} sil`}
                        disabled={disabled || deleteBusy}
                        onClick={(e) => {
                          e.stopPropagation()
                          onDeleteReference(ref)
                        }}
                        className="flex h-6 w-6 cursor-pointer items-center justify-center rounded-md border border-white/15 bg-zinc-950/80 text-zinc-100 opacity-100 shadow-sm transition-opacity hover:bg-rose-600 focus-visible:opacity-100 disabled:opacity-40 sm:opacity-0 sm:group-hover:opacity-100 sm:group-focus-within:opacity-100"
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    )}

                    <button
                      type="button"
                      aria-label={`${ref.label} görselini büyüt`}
                      title="Tam ekranda incele"
                      onClick={(e) => {
                        e.stopPropagation()
                        setLightboxRefId(ref.id)
                      }}
                      className="flex h-6 w-6 cursor-pointer items-center justify-center rounded-md border border-white/15 bg-zinc-950/85 text-zinc-100 opacity-100 shadow-sm transition-colors hover:border-zinc-400 hover:bg-zinc-900 focus-visible:opacity-100 sm:opacity-0 sm:group-hover:opacity-100 sm:group-focus-within:opacity-100"
                    >
                      <ZoomIn className="h-3 w-3" />
                    </button>
                  </div>
                </div>
              )
              })}
            </div>
          )}
        </div>
      )}

      {/* Layer 2: Expanded Gallery Modal (z-[60]) */}
      {galleryOpen &&
        typeof document !== 'undefined' &&
        createPortal(
          <div
            role="dialog"
            aria-modal="true"
            aria-label="Stil Referansı Galerisi"
            onMouseDown={(e) => e.stopPropagation()}
            onClick={(e) => {
              e.stopPropagation()
              if (e.target === e.currentTarget) {
                setGalleryOpen(false)
              }
            }}
            className="fixed inset-0 z-[60] flex items-center justify-center bg-black/85 p-3 font-sans text-zinc-100 sm:p-6"
          >
            <div className="flex max-h-[88vh] w-full max-w-5xl flex-col overflow-hidden rounded-xl border border-zinc-800 bg-zinc-950 shadow-2xl">
              {/* Modal Top Bar */}
              <header className="space-y-3 border-b border-zinc-800 bg-zinc-950 px-4 py-3.5 sm:px-6">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2.5">
                    <h2 className="text-sm font-semibold tracking-tight text-zinc-100">
                      {title} Galerisi
                    </h2>
                    <span
                      className={cn(
                        'rounded-full border px-2.5 py-0.5 font-mono text-[11px] tabular-nums',
                        selectedCount > 0
                          ? 'border-emerald-400/50 bg-emerald-500/15 text-emerald-300'
                          : 'border-zinc-700 bg-zinc-900 text-zinc-300',
                      )}
                    >
                      {selectedCount}/{maxSelected} seçili
                    </span>
                  </div>

                  <div className="flex items-center gap-2">
                    {selectedCount > 0 && (
                      <button
                        type="button"
                        disabled={disabled}
                        onClick={handleClear}
                        className="cursor-pointer rounded-md border border-zinc-800 bg-zinc-900 px-2.5 py-1.5 text-xs font-medium text-zinc-300 transition-colors hover:border-zinc-700 hover:text-zinc-100 disabled:cursor-not-allowed disabled:opacity-45"
                      >
                        Seçimi Temizle
                      </button>
                    )}

                    <button
                      type="button"
                      aria-label="Galeriyi kapat"
                      onClick={() => setGalleryOpen(false)}
                      className="inline-flex cursor-pointer items-center gap-1.5 rounded-md border border-zinc-700 bg-zinc-900 px-2.5 py-1.5 text-xs font-medium text-zinc-200 transition-colors hover:bg-zinc-800"
                    >
                      <X className="h-3.5 w-3.5" />
                      <span className="hidden sm:inline">Kapat (Esc)</span>
                    </button>
                  </div>
                </div>

                {/* Category Filter Chips */}
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap gap-1.5">
                    {categories.map((cat) => {
                      const active = activeCategory === cat.id
                      const catCount = categoryCounts[cat.id] ?? 0
                      return (
                        <button
                          key={cat.id}
                          type="button"
                          onClick={() => setActiveCategory(cat.id)}
                          className={cn(
                            'inline-flex cursor-pointer items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium transition-colors',
                            active
                              ? 'border-zinc-100 bg-zinc-100 text-zinc-950'
                              : 'border-zinc-800 bg-zinc-900/70 text-zinc-400 hover:border-zinc-700 hover:text-zinc-100',
                          )}
                        >
                          <span>{cat.label}</span>
                          <span
                            className={cn(
                              'font-mono text-[10px] tabular-nums',
                              active ? 'text-zinc-700' : 'text-zinc-500',
                            )}
                          >
                            {catCount}
                          </span>
                        </button>
                      )
                    })}
                  </div>

                  {galleryLimitNotice && (
                    <span className="rounded-md border border-amber-500/40 bg-amber-500/10 px-2.5 py-1 text-[11px] font-medium text-amber-200">
                      En fazla {maxSelected} referans seçilebilir
                    </span>
                  )}
                </div>
              </header>

              {/* Scrollable 4:5 Card Grid */}
              <div
                ref={galleryScrollRef}
                className="flex-1 overflow-y-auto bg-zinc-950/60 p-4 sm:p-6"
              >
                {filteredReferences.length === 0 ? (
                  <div className="flex flex-col items-center justify-center gap-3 rounded-lg border border-dashed border-zinc-800 bg-zinc-900/40 px-4 py-12 text-center">
                    <p className="text-xs text-zinc-400">
                      Bu kategoride stil referansı bulunmuyor.
                    </p>
                    <button
                      type="button"
                      onClick={() => setActiveCategory('all')}
                      className="cursor-pointer rounded-md border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-xs font-medium text-zinc-100 hover:bg-zinc-800"
                    >
                      Tümünü Göster
                    </button>
                  </div>
                ) : (
                  <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4">
                    {filteredReferences.map((ref) => (
                      <GalleryStyleCard
                        key={ref.id}
                        item={ref}
                        selectedOrder={selectedOrderMap.get(ref.id)}
                        disabled={disabled}
                        onToggle={handleGalleryCardClick}
                        onInspect={handleInspectCard}
                      />
                    ))}
                  </div>
                )}
              </div>

              {/* Modal Footer */}
              <footer className="flex flex-wrap items-center justify-between gap-3 border-t border-zinc-800 bg-zinc-950 px-4 py-3 sm:px-6">
                <p className="text-[11px] text-zinc-400">
                  Kart gövdesiyle seçin; büyüteçle tam ekranda ayrıntılı inceleyin.
                </p>

                <button
                  type="button"
                  onClick={() => setGalleryOpen(false)}
                  className="inline-flex cursor-pointer items-center gap-1.5 rounded-md bg-zinc-100 px-4 py-2 text-xs font-semibold text-zinc-950 transition-colors hover:bg-white"
                >
                  <Check className="h-3.5 w-3.5" />
                  <span>
                    Seçimi Tamamla ({selectedCount}/{maxSelected})
                  </span>
                </button>
              </footer>
            </div>
          </div>,
          document.body,
        )}

      {/* Layer 3: Fullscreen Single-Reference Lightbox (z-[70]) */}
      {activeLightboxRef &&
        typeof document !== 'undefined' &&
        createPortal(
          <div
            role="dialog"
            aria-modal="true"
            aria-label={`${activeLightboxRef.label} tam ekran inceleme`}
            onMouseDown={(e) => e.stopPropagation()}
            onClick={(e) => {
              e.stopPropagation()
              if (e.target === e.currentTarget) {
                setLightboxRefId(null)
              }
            }}
            className="fixed inset-0 z-[70] flex flex-col bg-black/85 font-sans text-zinc-100"
          >
            {/* Top Bar */}
            <header className="flex items-center justify-between gap-3 border-b border-zinc-800/80 bg-zinc-950/90 px-4 py-3 sm:px-6">
              <div className="flex items-center gap-2">
                <span className="text-xs font-medium text-zinc-300">
                  Referans İnceleme
                </span>
                {activeLightboxIsSelected && (
                  <span className="rounded-full border border-emerald-400/50 bg-emerald-500/15 px-2.5 py-0.5 font-mono text-[11px] font-semibold text-emerald-300">
                    Seçili #{activeLightboxSelectedOrder}
                  </span>
                )}
              </div>

              <button
                type="button"
                aria-label="Tam ekran önizlemeyi kapat"
                onClick={() => setLightboxRefId(null)}
                className="inline-flex cursor-pointer items-center gap-1.5 rounded-md border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-xs font-medium text-zinc-100 transition-colors hover:bg-zinc-800"
              >
                <X className="h-3.5 w-3.5" />
                <span>Kapat (Esc)</span>
              </button>
            </header>

            {/* Center Image Stage with Prev / Next Buttons */}
            <div
              onClick={(e) => {
                if (e.target === e.currentTarget) {
                  setLightboxRefId(null)
                }
              }}
              className="relative flex min-h-0 flex-1 items-center justify-center px-14 py-4 sm:px-20"
            >
              <button
                type="button"
                aria-label="Önceki referans"
                title="Önceki (Sol Ok)"
                disabled={activeLightboxIndex <= 0}
                onClick={(e) => {
                  e.stopPropagation()
                  if (activeLightboxIndex > 0) {
                    setLightboxRefId(filteredReferences[activeLightboxIndex - 1].id)
                  }
                }}
                className="absolute left-3 top-1/2 flex h-10 w-10 -translate-y-1/2 cursor-pointer items-center justify-center rounded-full border border-zinc-700 bg-zinc-900/90 text-zinc-100 shadow-lg transition-colors hover:border-zinc-500 hover:bg-zinc-800 disabled:cursor-not-allowed disabled:opacity-35 sm:left-5"
              >
                <ArrowLeft className="h-4 w-4" />
              </button>

              <img
                src={activeLightboxRef.url}
                alt={activeLightboxRef.label}
                onClick={(e) => e.stopPropagation()}
                className="max-h-[calc(100vh-170px)] max-w-full rounded-lg border border-zinc-800 bg-zinc-900 object-contain shadow-2xl select-none"
              />

              <button
                type="button"
                aria-label="Sonraki referans"
                title="Sonraki (Sağ Ok)"
                disabled={activeLightboxIndex >= filteredReferences.length - 1}
                onClick={(e) => {
                  e.stopPropagation()
                  if (activeLightboxIndex < filteredReferences.length - 1) {
                    setLightboxRefId(filteredReferences[activeLightboxIndex + 1].id)
                  }
                }}
                className="absolute right-3 top-1/2 flex h-10 w-10 -translate-y-1/2 cursor-pointer items-center justify-center rounded-full border border-zinc-700 bg-zinc-900/90 text-zinc-100 shadow-lg transition-colors hover:border-zinc-500 hover:bg-zinc-800 disabled:cursor-not-allowed disabled:opacity-35 sm:right-5"
              >
                <ArrowRight className="h-4 w-4" />
              </button>
            </div>

            {/* Bottom Control Bar */}
            <footer className="flex flex-wrap items-center justify-between gap-3 border-t border-zinc-800 bg-zinc-950/95 px-4 py-3.5 sm:px-6">
              <div className="flex min-w-0 flex-wrap items-center gap-2.5">
                <p className="truncate text-sm font-medium text-zinc-100">
                  {activeLightboxRef.label}
                </p>
                <span className="rounded-full border border-zinc-700 bg-zinc-900 px-2.5 py-0.5 text-[11px] text-zinc-300">
                  {getCategoryLabel(activeLightboxRef.category)}
                </span>
                <span className="font-mono text-xs tabular-nums text-zinc-400">
                  {activeLightboxIndex + 1} / {filteredReferences.length}
                </span>
              </div>

              <button
                type="button"
                disabled={disabled || activeLightboxLimitBlocked}
                onClick={() => onToggle(activeLightboxRef.id)}
                className={cn(
                  'inline-flex cursor-pointer items-center gap-2 rounded-md px-4 py-2 text-xs font-semibold transition-colors disabled:cursor-not-allowed',
                  activeLightboxIsSelected
                    ? 'border border-emerald-400/60 bg-emerald-500/15 text-emerald-200 hover:bg-emerald-500/25 disabled:opacity-50'
                    : activeLightboxLimitBlocked
                      ? 'border border-zinc-700 bg-zinc-900 text-zinc-400 opacity-85'
                      : 'bg-zinc-100 text-zinc-950 hover:bg-white disabled:opacity-50',
                )}
              >
                {activeLightboxIsSelected ? (
                  <>
                    <X className="h-3.5 w-3.5" />
                    <span>Seçimi Kaldır</span>
                  </>
                ) : activeLightboxLimitBlocked ? (
                  <span>En fazla {maxSelected} referans seçilebilir</span>
                ) : (
                  <>
                    <Check className="h-3.5 w-3.5" />
                    <span>
                      Bu Referansı Seç ({selectedCount}/{maxSelected})
                    </span>
                  </>
                )}
              </button>
            </footer>
          </div>,
          document.body,
        )}
    </>
  )
}
