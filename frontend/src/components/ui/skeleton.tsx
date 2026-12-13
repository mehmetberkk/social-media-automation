import * as React from 'react'
import { cn } from '@/lib/utils'

export function Skeleton({ className, ...props }: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn('rounded-md bg-elevated/90 animate-pulse', className)}
      aria-hidden="true"
      {...props}
    />
  )
}
