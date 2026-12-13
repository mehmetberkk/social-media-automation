import { clsx, type ClassValue } from 'clsx'
import { twMerge } from 'tailwind-merge'

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

export function formatShortDate(isoDate?: string | null): string {
  if (!isoDate) return '—'
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(isoDate)
  if (!match) return isoDate
  return `${match[3]}.${match[2]}.${match[1]}`
}

export function formatAspectRatio(width: number, height: number): string {
  if (!width || !height) return '4:5'
  const gcd = (a: number, b: number): number => (b === 0 ? a : gcd(b, a % b))
  const divisor = gcd(width, height)
  return `${Math.round(width / divisor)}:${Math.round(height / divisor)}`
}

export function formatMediaTypeLabel(mediaType?: string | null): string {
  switch (mediaType) {
    case 'POST':
      return 'Post'
    case 'REELS':
      return 'Reels'
    case 'VIDEO_STORY':
    case 'STATIC_STORY':
      return 'Hikaye'
    default:
      return 'İçerik'
  }
}

/**
 * Strips technical parenthetical field codes like "(address)" or "(phone_primary)"
 * from user-facing validation warnings so no developer jargon leaks into the UI.
 */
export function humanizeWarning(raw: string): string {
  return raw
    .replace(/\s*\([a-z0-9_]+\)/gi, '')
    .replace(/\bvisual_approved=1\b/gi, 'görsel onay')
    .trim()
}

export function formatTemplateCardTitle(name: string): string {
  const cleaned = name
    .replace(/\s*\((?:Post|Reels|Hikaye|Story|Havuzlu|Post\s*\/\s*Havuzlu)\)\s*$/i, '')
    .trim()
  return cleaned || name
}

export type StatusTone = 'emerald' | 'ready' | 'amber' | 'rose' | 'neutral'

export function getJobStatusTone(status: string): StatusTone {
  switch (status) {
    case 'ONAYLANDI':
    case 'PAYLASILDI':
      return 'emerald'
    case 'RENDER_EDILDI':
      return 'ready'
    case 'RENDER_KUYRUKTA':
    case 'RENDER_EDILIYOR':
    case 'REVIZE_GEREKLI':
      return 'amber'
    case 'HATA':
      return 'rose'
    case 'METIN_HAZIR':
    default:
      return 'neutral'
  }
}

export function isJobInProgressStatus(status: string): boolean {
  return status === 'RENDER_KUYRUKTA' || status === 'RENDER_EDILIYOR'
}

export async function copyTextToClipboard(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch {
    // Fallback below
  }

  try {
    const textarea = document.createElement('textarea')
    textarea.value = text
    textarea.style.position = 'fixed'
    textarea.style.opacity = '0'
    document.body.appendChild(textarea)
    textarea.focus()
    textarea.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(textarea)
    return ok
  } catch {
    return false
  }
}
