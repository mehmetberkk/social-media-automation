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
import { AlertTriangle, CheckCircle2, Info, XCircle } from 'lucide-react'

export type ConfirmTone = 'default' | 'danger' | 'warning'
export type NotifyTone = 'success' | 'error' | 'warning' | 'info'

export interface ConfirmOptions {
  title: string
  description: string
  details?: string[]
  confirmLabel?: string
  cancelLabel?: string
  tone?: ConfirmTone
}

export interface NotifyOptions {
  title: string
  description: string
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

function renderIconBox(kind: 'confirm' | 'notify', tone: ConfirmTone | NotifyTone) {
  if (kind === 'notify' && tone === 'success') {
    return (
      <div className="flex h-11 w-11 items-center justify-center rounded-xl border border-emerald-500/30 bg-emerald-500/10 text-emerald-400">
        <CheckCircle2 className="h-5 w-5" aria-hidden="true" />
      </div>
    )
  }

  if (tone === 'danger' || tone === 'error') {
    return (
      <div className="flex h-11 w-11 items-center justify-center rounded-xl border border-rose-500/30 bg-rose-500/10 text-rose-400">
        {tone === 'error' ? (
          <XCircle className="h-5 w-5" aria-hidden="true" />
        ) : (
          <AlertTriangle className="h-5 w-5" aria-hidden="true" />
        )}
      </div>
    )
  }

  if (tone === 'warning') {
    return (
      <div className="flex h-11 w-11 items-center justify-center rounded-xl border border-amber-500/30 bg-amber-500/10 text-amber-400">
        <AlertTriangle className="h-5 w-5" aria-hidden="true" />
      </div>
    )
  }

  return (
    <div className="flex h-11 w-11 items-center justify-center rounded-xl border border-zinc-700 bg-zinc-900 text-zinc-100">
      <Info className="h-5 w-5" aria-hidden="true" />
    </div>
  )
}

function getConfirmButtonClass(tone: ConfirmTone): string {
  if (tone === 'danger') {
    return 'bg-rose-600 text-white hover:bg-rose-500 focus-visible:ring-rose-400/60'
  }
  if (tone === 'warning') {
    return 'bg-amber-500 text-zinc-950 hover:bg-amber-400 focus-visible:ring-amber-300/60'
  }
  return 'bg-zinc-100 text-zinc-950 hover:bg-white focus-visible:ring-zinc-300/60'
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
            className={`fixed inset-0 z-50 flex items-center justify-center bg-black/65 backdrop-blur-sm p-4 transition-opacity duration-150 ease-out motion-reduce:transition-none ${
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
              className={`w-full max-w-[420px] rounded-2xl border border-zinc-800 bg-zinc-950 p-6 shadow-2xl transition-all duration-150 ease-out motion-reduce:scale-100 motion-reduce:transition-none ${
                entered ? 'scale-100 opacity-100' : 'scale-95 opacity-0'
              }`}
            >
              <div className="space-y-4">
                {renderIconBox(
                  active.kind,
                  active.kind === 'confirm'
                    ? (active.options.tone ?? 'default')
                    : (active.options.tone ?? 'info'),
                )}

                <div className="space-y-2">
                  <h2
                    id={titleId}
                    className="text-base font-semibold leading-snug tracking-tight text-zinc-100"
                  >
                    {active.options.title}
                  </h2>
                  <p
                    id={descId}
                    className="whitespace-pre-wrap break-words text-sm leading-relaxed text-zinc-400"
                  >
                    {active.options.description}
                  </p>
                </div>

                {active.options.details && active.options.details.length > 0 && (
                  <ul className="space-y-1.5 rounded-xl border border-zinc-800/80 bg-zinc-900/60 px-3.5 py-2.5 text-xs leading-relaxed text-zinc-300">
                    {active.options.details.map((item, idx) => (
                      <li key={`${idx}-${item}`} className="flex items-start gap-2">
                        <span
                          aria-hidden="true"
                          className="mt-1.5 h-1 w-1 shrink-0 rounded-full bg-zinc-500"
                        />
                        <span className="break-words">{item}</span>
                      </li>
                    ))}
                  </ul>
                )}

                <div className="flex items-center justify-end gap-2.5 pt-2">
                  {active.kind === 'confirm' ? (
                    <>
                      <button
                        ref={cancelBtnRef}
                        type="button"
                        onClick={() => settleActive(false)}
                        className="inline-flex h-9 cursor-pointer items-center justify-center rounded-lg border border-zinc-800 bg-zinc-900 px-4 text-sm font-medium text-zinc-300 transition-colors hover:bg-zinc-800 hover:text-zinc-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-zinc-500/60"
                      >
                        {active.options.cancelLabel ?? 'Vazgeç'}
                      </button>
                      <button
                        ref={confirmBtnRef}
                        type="button"
                        onClick={() => settleActive(true)}
                        className={`inline-flex h-9 cursor-pointer items-center justify-center rounded-lg px-4 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 ${getConfirmButtonClass(
                          active.options.tone ?? 'default',
                        )}`}
                      >
                        {active.options.confirmLabel ?? 'Onayla'}
                      </button>
                    </>
                  ) : (
                    <button
                      ref={notifyBtnRef}
                      type="button"
                      onClick={() => settleActive(true)}
                      className="inline-flex h-9 cursor-pointer items-center justify-center rounded-lg bg-zinc-100 px-5 text-sm font-medium text-zinc-950 transition-colors hover:bg-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-zinc-300/60"
                    >
                      {active.options.confirmLabel ?? 'Tamam'}
                    </button>
                  )}
                </div>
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
