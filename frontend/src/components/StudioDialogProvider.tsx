import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react'
import { createPortal } from 'react-dom'

export type ConfirmTone = 'default' | 'danger' | 'warning'
export type NotifyTone = 'success' | 'error' | 'warning' | 'info'

export interface DialogRow {
  label: string
  value: string
}

export interface ConfirmOptions {
  title: string
  description: string
  rows?: DialogRow[]
  details?: string[]
  confirmLabel?: string
  cancelLabel?: string
  tone?: ConfirmTone
}

export interface NotifyOptions {
  title: string
  description: string
  rows?: DialogRow[]
  details?: string[]
  tone?: NotifyTone
  confirmLabel?: string
}

interface StudioDialogContextValue {
  confirm: (options: ConfirmOptions) => Promise<boolean>
  notify: (options: NotifyOptions) => Promise<void>
}

type PendingDialog =
  | {
      kind: 'confirm'
      options: ConfirmOptions
      resolve: (value: boolean) => void
    }
  | {
      kind: 'notify'
      options: NotifyOptions
      resolve: () => void
    }

const StudioDialogContext = createContext<StudioDialogContextValue | null>(null)

function renderDialogIcon(kind: 'confirm' | 'notify', tone: ConfirmTone | NotifyTone) {
  if (kind === 'notify' && tone === 'success') {
    return (
      <svg
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth={2}
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
        className="mx-auto h-14 w-14 text-green-500"
      >
        <circle cx="12" cy="12" r="10" />
        <path d="m8.5 12.5 2.5 2.5 4.5-5" />
      </svg>
    )
  }

  if (tone === 'danger' || tone === 'error') {
    return (
      <svg
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth={2}
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
        className="mx-auto h-14 w-14 text-red-500"
      >
        <circle cx="12" cy="12" r="10" />
        <path d="m9 9 6 6" />
        <path d="m15 9-6 6" />
      </svg>
    )
  }

  if (tone === 'warning') {
    return (
      <svg
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth={2}
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
        className="mx-auto h-14 w-14 text-amber-400"
      >
        <circle cx="12" cy="12" r="10" />
        <path d="M12 8v4.5" />
        <path d="M12 16h.01" />
      </svg>
    )
  }

  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className="mx-auto h-14 w-14 text-zinc-200"
    >
      <circle cx="12" cy="12" r="10" />
      {kind === 'confirm' ? (
        <path d="m8.5 12.5 2.5 2.5 4.5-5" />
      ) : (
        <>
          <path d="M12 16v-4" />
          <path d="M12 8h.01" />
        </>
      )}
    </svg>
  )
}

function getConfirmButtonClass(tone: ConfirmTone): string {
  if (tone === 'danger') {
    return 'bg-red-600 hover:bg-red-500 text-white focus-visible:ring-red-400/60'
  }
  if (tone === 'warning') {
    return 'bg-amber-500 hover:bg-amber-400 text-zinc-950 focus-visible:ring-amber-300/60'
  }
  return 'bg-zinc-200 hover:bg-white text-zinc-950 focus-visible:ring-zinc-300/60'
}

export function StudioDialogProvider({ children }: { children: ReactNode }) {
  const [active, setActive] = useState<PendingDialog | null>(null)
  const [entered, setEntered] = useState(false)

  const queueRef = useRef<PendingDialog[]>([])
  const activeRef = useRef<PendingDialog | null>(null)
  const closingRef = useRef(false)
  const pointerDownOnBackdropRef = useRef(false)
  const previousFocusRef = useRef<HTMLElement | null>(null)
  const cardRef = useRef<HTMLDivElement | null>(null)
  const cancelBtnRef = useRef<HTMLButtonElement | null>(null)
  const confirmBtnRef = useRef<HTMLButtonElement | null>(null)
  const notifyBtnRef = useRef<HTMLButtonElement | null>(null)

  const titleId = useId()
  const descId = useId()

  const showNext = useCallback(() => {
    const next = queueRef.current.shift() ?? null
    activeRef.current = next
    closingRef.current = false
    setEntered(false)
    setActive(next)
  }, [])

  const enqueue = useCallback(
    (entry: PendingDialog) => {
      if (!activeRef.current) {
        if (document.activeElement instanceof HTMLElement) {
          previousFocusRef.current = document.activeElement
        }
        activeRef.current = entry
        closingRef.current = false
        setEntered(false)
        setActive(entry)
      } else {
        queueRef.current.push(entry)
      }
    },
    [],
  )

  const settleActive = useCallback(
    (confirmed: boolean) => {
      const current = activeRef.current
      if (!current || closingRef.current) return
      closingRef.current = true

      if (current.kind === 'confirm') {
        current.resolve(confirmed)
      } else {
        current.resolve()
      }

      const restoreTarget = previousFocusRef.current
      showNext()

      if (!activeRef.current && restoreTarget && restoreTarget.isConnected) {
        previousFocusRef.current = null
        window.requestAnimationFrame(() => {
          restoreTarget.focus()
        })
      }
    },
    [showNext],
  )

  const confirm = useCallback(
    (options: ConfirmOptions) =>
      new Promise<boolean>((resolve) => {
        enqueue({ kind: 'confirm', options, resolve })
      }),
    [enqueue],
  )

  const notify = useCallback(
    (options: NotifyOptions) =>
      new Promise<void>((resolve) => {
        enqueue({ kind: 'notify', options, resolve })
      }),
    [enqueue],
  )

  useEffect(() => {
    return () => {
      const current = activeRef.current
      activeRef.current = null
      if (current) {
        if (current.kind === 'confirm') current.resolve(false)
        else current.resolve()
      }
      while (queueRef.current.length > 0) {
        const pending = queueRef.current.shift()
        if (!pending) continue
        if (pending.kind === 'confirm') pending.resolve(false)
        else pending.resolve()
      }
    }
  }, [])

  useEffect(() => {
    if (!active) return

    const frame = window.requestAnimationFrame(() => {
      setEntered(true)
      if (active.kind === 'notify') {
        notifyBtnRef.current?.focus()
      } else if (active.options.tone === 'danger') {
        cancelBtnRef.current?.focus()
      } else {
        confirmBtnRef.current?.focus()
      }
    })

    const prevOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        event.stopPropagation()
        event.stopImmediatePropagation()
        settleActive(false)
        return
      }

      if (active.kind === 'notify' && event.key === 'Enter') {
        event.preventDefault()
        event.stopPropagation()
        event.stopImmediatePropagation()
        settleActive(true)
        return
      }

      if (event.key === 'Tab' && cardRef.current) {
        const focusable = Array.from(
          cardRef.current.querySelectorAll<HTMLElement>(
            'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
          ),
        )
        if (focusable.length === 0) return
        const first = focusable[0]
        const last = focusable[focusable.length - 1]
        if (event.shiftKey) {
          if (
            document.activeElement === first ||
            !cardRef.current.contains(document.activeElement)
          ) {
            event.preventDefault()
            last.focus()
          }
        } else if (
          document.activeElement === last ||
          !cardRef.current.contains(document.activeElement)
        ) {
          event.preventDefault()
          first.focus()
        }
      }
    }

    // Capture phase prevents underlying Sheets/modals from closing on Esc
    window.addEventListener('keydown', handleKeyDown, true)

    return () => {
      window.cancelAnimationFrame(frame)
      window.removeEventListener('keydown', handleKeyDown, true)
      document.body.style.overflow = prevOverflow
    }
  }, [active, settleActive])

  const contextValue = useMemo(
    () => ({ confirm, notify }),
    [confirm, notify],
  )

  const dialogNode =
    active && typeof document !== 'undefined'
      ? createPortal(
          <div
            className={`fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm p-4 transition-opacity duration-150 ease-out motion-reduce:transition-none ${
              entered ? 'opacity-100' : 'opacity-0'
            }`}
            onMouseDown={(e) => {
              pointerDownOnBackdropRef.current = e.target === e.currentTarget
            }}
            onClick={(e) => {
              if (pointerDownOnBackdropRef.current && e.target === e.currentTarget) {
                settleActive(false)
              }
              pointerDownOnBackdropRef.current = false
            }}
          >
            <div
              ref={cardRef}
              role={
                active.kind === 'confirm' &&
                (active.options.tone === 'danger' || active.options.tone === 'warning')
                  ? 'alertdialog'
                  : active.kind === 'notify' &&
                      (active.options.tone === 'error' || active.options.tone === 'warning')
                    ? 'alertdialog'
                    : 'dialog'
              }
              aria-modal="true"
              aria-labelledby={titleId}
              aria-describedby={descId}
              className={`w-full max-w-[440px] overflow-hidden rounded-2xl border border-zinc-800/80 bg-[#0A0A0A] shadow-2xl transition-all duration-150 ease-out motion-reduce:scale-100 motion-reduce:transition-none ${
                entered ? 'scale-100 opacity-100' : 'scale-95 opacity-0'
              }`}
            >
              <div className="px-6 pt-7 pb-6 text-center">
                {renderDialogIcon(
                  active.kind,
                  active.kind === 'confirm'
                    ? (active.options.tone ?? 'default')
                    : (active.options.tone ?? 'info'),
                )}

                <h2
                  id={titleId}
                  className="mt-4 text-xl font-semibold tracking-tight text-white"
                >
                  {active.options.title}
                </h2>
                <p
                  id={descId}
                  className="mt-2 whitespace-pre-wrap break-words text-sm leading-relaxed text-zinc-400"
                >
                  {active.options.description}
                </p>

                {((active.options.rows && active.options.rows.length > 0) ||
                  (active.options.details && active.options.details.length > 0)) && (
                  <div className="mt-6 space-y-2.5 rounded-xl border border-zinc-800/70 bg-[#121212] px-4 py-3.5 text-left">
                    {active.options.rows?.map((row, idx) => (
                      <div
                        key={`${idx}-${row.label}`}
                        className="flex items-center justify-between gap-4 text-sm"
                      >
                        <span className="shrink-0 text-zinc-400">
                          {row.label.endsWith(':') ? row.label : `${row.label}:`}
                        </span>
                        <span
                          className="truncate text-right font-medium text-zinc-100"
                          title={row.value}
                        >
                          {row.value}
                        </span>
                      </div>
                    ))}
                    {active.options.details?.map((item, idx) => (
                      <p
                        key={`detail-${idx}-${item}`}
                        className="break-words text-sm leading-relaxed text-zinc-300"
                      >
                        {item}
                      </p>
                    ))}
                  </div>
                )}
              </div>

              <div className="border-t border-zinc-800/80 bg-[#0D0D0D] px-6 py-4">
                {active.kind === 'confirm' ? (
                  <div className="grid grid-cols-2 gap-3">
                    <button
                      ref={cancelBtnRef}
                      type="button"
                      onClick={() => settleActive(false)}
                      className="w-full cursor-pointer rounded-xl border border-zinc-800 bg-zinc-900 py-2.5 text-sm font-medium text-zinc-200 transition-colors hover:bg-zinc-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-zinc-500/60"
                    >
                      {active.options.cancelLabel ?? 'Vazgeç'}
                    </button>
                    <button
                      ref={confirmBtnRef}
                      type="button"
                      onClick={() => settleActive(true)}
                      className={`w-full cursor-pointer rounded-xl py-2.5 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 ${getConfirmButtonClass(
                        active.options.tone ?? 'default',
                      )}`}
                    >
                      {active.options.confirmLabel ?? 'Onayla'}
                    </button>
                  </div>
                ) : (
                  <button
                    ref={notifyBtnRef}
                    type="button"
                    onClick={() => settleActive(true)}
                    className="w-full cursor-pointer rounded-xl bg-zinc-200 py-2.5 text-sm font-medium text-zinc-950 transition-colors hover:bg-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-zinc-300/60"
                  >
                    {active.options.confirmLabel ?? 'Tamam'}
                  </button>
                )}
              </div>
            </div>
          </div>,
          document.body,
        )
      : null

  return (
    <StudioDialogContext.Provider value={contextValue}>
      {children}
      {dialogNode}
    </StudioDialogContext.Provider>
  )
}

export function useStudioDialog(): StudioDialogContextValue {
  const ctx = useContext(StudioDialogContext)
  if (!ctx) {
    throw new Error('useStudioDialog must be used within a StudioDialogProvider')
  }
  return ctx
}
