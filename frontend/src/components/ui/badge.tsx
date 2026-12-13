import * as React from 'react'
import { cva, type VariantProps } from 'class-variance-authority'
import { cn, type StatusTone } from '@/lib/utils'

const badgeVariants = cva(
  'inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 text-xs font-medium leading-4 whitespace-nowrap',
  {
    variants: {
      tone: {
        neutral: 'border-border bg-elevated text-muted-foreground',
        ready: 'border-border-strong bg-elevated text-zinc-700 dark:text-zinc-200',
        emerald: 'border-status-emerald/25 bg-status-emerald-bg text-status-emerald',
        amber: 'border-status-amber/25 bg-status-amber-bg text-status-amber',
        rose: 'border-status-rose/25 bg-status-rose-bg text-status-rose',
      },
    },
    defaultVariants: {
      tone: 'neutral',
    },
  },
)

const dotColors: Record<StatusTone, string> = {
  neutral: 'bg-muted-foreground',
  ready: 'bg-status-emerald/80',
  emerald: 'bg-status-emerald',
  amber: 'bg-status-amber',
  rose: 'bg-status-rose',
}

export interface BadgeProps
  extends React.HTMLAttributes<HTMLSpanElement>,
    VariantProps<typeof badgeVariants> {
  dot?: boolean
}

export function Badge({
  className,
  tone = 'neutral',
  dot = false,
  children,
  ...props
}: BadgeProps) {
  const safeTone: StatusTone = tone ?? 'neutral'
  return (
    <span className={cn(badgeVariants({ tone: safeTone, className }))} {...props}>
      {dot && <span className={cn('h-1.5 w-1.5 rounded-full shrink-0', dotColors[safeTone])} />}
      {children}
    </span>
  )
}
