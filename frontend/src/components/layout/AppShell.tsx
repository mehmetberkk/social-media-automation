import { useCallback, useEffect, useState } from 'react'
import { Link, NavLink, Outlet, useLocation } from 'react-router-dom'
import {
  Building2,
  Layers,
  LayoutGrid,
  Menu,
  Moon,
  PlusSquare,
  Sun,
  X,
} from 'lucide-react'
import { api, type BatchSummaryItem } from '@/lib/api'
import { useTheme } from '@/lib/theme'
import { cn, formatShortDate } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Separator } from '@/components/ui/separator'

const NAV_ITEMS = [
  { to: '/studio', label: 'Dağıtım Panosu', icon: LayoutGrid, end: true },
  { to: '/studio/new', label: 'Yeni Kampanya', icon: PlusSquare, end: false },
  { to: '/studio/templates', label: 'Şablonlar & Havuz', icon: Layers, end: false },
  { to: '/studio/branches', label: 'Şubeler', icon: Building2, end: false },
] as const

export function AppShell() {
  const { theme, toggleTheme } = useTheme()
  const location = useLocation()
  const [mobileOpen, setMobileOpen] = useState(false)
  const [recentBatches, setRecentBatches] = useState<BatchSummaryItem[]>([])

  const loadRecentBatches = useCallback(async () => {
    try {
      const data = await api.listBatches(5)
      setRecentBatches(data.batches)
    } catch {
      // Keep previous list if offline/error
    }
  }, [])

  useEffect(() => {
    void loadRecentBatches()
  }, [loadRecentBatches, location.pathname])

  useEffect(() => {
    setMobileOpen(false)
    window.scrollTo({ top: 0, left: 0, behavior: 'auto' })
  }, [location.pathname])

  const sidebarContent = (
    <div className="flex h-full flex-col bg-surface">
      {/* Brand header + theme toggle */}
      <div className="flex h-14 items-center justify-between px-4">
        <Link
          to="/studio"
          className="flex items-center gap-2.5 text-sm font-semibold tracking-tight text-foreground"
        >
          <span className="flex h-6 w-6 items-center justify-center rounded border border-border-strong bg-elevated font-mono text-[11px] font-semibold text-foreground">
            İS
          </span>
          <span>İçerik Stüdyosu</span>
        </Link>
        <div className="flex items-center gap-1">
          <Button
            variant="ghost"
            size="icon"
            onClick={toggleTheme}
            aria-label={theme === 'dark' ? 'Açık temaya geç' : 'Koyu temaya geç'}
            title={theme === 'dark' ? 'Açık tema' : 'Koyu tema'}
          >
            {theme === 'dark' ? (
              <Sun className="h-4 w-4" />
            ) : (
              <Moon className="h-4 w-4" />
            )}
          </Button>
          <Button
            variant="ghost"
            size="icon"
            className="lg:hidden"
            onClick={() => setMobileOpen(false)}
            aria-label="Menüyü kapat"
          >
            <X className="h-4 w-4" />
          </Button>
        </div>
      </div>

      <Separator />

      {/* Main 4 nav links */}
      <nav className="flex-1 overflow-y-auto px-2.5 py-3" aria-label="Ana gezinme">
        <ul className="space-y-0.5">
          {NAV_ITEMS.map(({ to, label, icon: Icon, end }) => (
            <li key={to}>
              <NavLink
                to={to}
                end={end}
                className={({ isActive }) =>
                  cn(
                    'flex items-center gap-2.5 rounded-md px-2.5 py-2 text-[13px] font-medium transition-colors duration-150',
                    isActive
                      ? 'bg-elevated text-foreground'
                      : 'text-muted-foreground hover:bg-elevated/60 hover:text-foreground',
                  )
                }
              >
                <Icon className="h-4 w-4 shrink-0" strokeWidth={1.75} />
                <span className="truncate">{label}</span>
              </NavLink>
            </li>
          ))}
        </ul>

        {/* Recent 5 batches */}
        <div className="mt-6">
          <div className="px-2.5 pb-2 text-[11px] font-medium uppercase tracking-wider text-muted-foreground">
            Son Partiler
          </div>
          {recentBatches.length === 0 ? (
            <p className="px-2.5 py-1.5 text-xs text-muted-foreground">
              Henüz kampanya partisi yok.
            </p>
          ) : (
            <ul className="space-y-0.5">
              {recentBatches.map((batch) => {
                const targetPath = `/studio/batches/${batch.id}`
                const isActive = location.pathname === targetPath
                return (
                  <li key={batch.id}>
                    <Link
                      to={targetPath}
                      className={cn(
                        'flex flex-col rounded-md px-2.5 py-1.5 transition-colors duration-150',
                        isActive
                          ? 'bg-elevated text-foreground'
                          : 'text-muted-foreground hover:bg-elevated/60 hover:text-foreground',
                      )}
                    >
                      <div className="flex items-baseline justify-between gap-2">
                        <span className="truncate text-xs font-medium">
                          {batch.concept_name}
                        </span>
                        <span className="shrink-0 font-mono text-[11px] tabular-nums text-muted-foreground">
                          #{batch.id}
                        </span>
                      </div>
                      <span className="mt-0.5 flex items-center justify-between font-mono text-[11px] tabular-nums text-muted-foreground">
                        <span>{formatShortDate(batch.target_date)}</span>
                        <span>
                          {batch.completed_jobs}/{batch.total_jobs}
                        </span>
                      </span>
                    </Link>
                  </li>
                )
              })}
            </ul>
          )}
        </div>
      </nav>
    </div>
  )

  return (
    <div className="min-h-screen bg-background text-foreground">
      {/* Desktop fixed sidebar (224px) */}
      <aside className="fixed inset-y-0 left-0 z-30 hidden w-56 border-r border-border lg:block">
        {sidebarContent}
      </aside>

      {/* Mobile header */}
      <header className="sticky top-0 z-30 flex h-14 items-center justify-between border-b border-border bg-surface px-4 lg:hidden">
        <div className="flex items-center gap-2.5">
          <Button
            variant="ghost"
            size="icon"
            onClick={() => setMobileOpen(true)}
            aria-label="Menüyü aç"
          >
            <Menu className="h-4 w-4" />
          </Button>
          <Link
            to="/studio"
            className="text-sm font-semibold tracking-tight text-foreground"
          >
            İçerik Stüdyosu
          </Link>
        </div>
        <Button
          variant="ghost"
          size="icon"
          onClick={toggleTheme}
          aria-label={theme === 'dark' ? 'Açık temaya geç' : 'Koyu temaya geç'}
        >
          {theme === 'dark' ? (
            <Sun className="h-4 w-4" />
          ) : (
            <Moon className="h-4 w-4" />
          )}
        </Button>
      </header>

      {/* Mobile drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-50 flex lg:hidden">
          <div
            className="fixed inset-0 bg-black/60"
            onClick={() => setMobileOpen(false)}
            aria-hidden="true"
          />
          <aside className="relative z-10 h-full w-56 border-r border-border bg-surface">
            {sidebarContent}
          </aside>
        </div>
      )}

      {/* Main viewport */}
      <div className="lg:pl-56">
        <main className="mx-auto max-w-[1440px] px-5 py-7 sm:px-8 lg:px-10">
          <Outlet />
        </main>
      </div>
    </div>
  )
}
