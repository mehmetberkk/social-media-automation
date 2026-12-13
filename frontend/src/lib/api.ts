export interface DashboardJob {
  id: number
  batch_id: number
  branch_id: number
  branch_name: string
  branch_display_name: string
  branch_handle: string
  branch_slug: string
  concept_code: string
  concept_name: string
  media_type: string
  target_date: string
  status: string
  status_label: string
  text_fields: Record<string, string>
  caption: string
  hashtags: string[]
  media_url: string | null
  download_url: string | null
  editor_url: string | null
  is_video: boolean
  error_message: string | null
  published_at: string | null
  created_at: string | null
  updated_at: string | null
}

export interface DashboardResponse {
  filters: {
    date: string | null
    all_dates: boolean
    branch_id: number | null
    concept_code: string | null
    status: string
    today: string
  }
  summary: {
    total: number
    pending: number
    rendered: number
    approved: number
    published: number
    revision: number
    error: number
  }
  filter_options: {
    branches: Array<{
      id: number
      slug: string
      display_name: string
      handle: string
      is_active: boolean
    }>
    concepts: Array<{
      code: string
      name: string
      media_type: string
      is_active: boolean
    }>
    statuses: Array<{
      value: string
      label: string
    }>
  }
  jobs: DashboardJob[]
}

export interface TextFieldSpec {
  name: string
  label: string
  max_chars?: number | null
  required?: boolean
  type?: string
  max_lines?: number | null
  placeholder?: string | null
}

export interface SharedFieldSpec {
  name: string
  label: string
  type: string
  required?: boolean
  max_chars?: number | null
  placeholder?: string | null
  default?: unknown
  options?: string[]
  help_text?: string | null
}

export interface StudioTemplate {
  code: string
  name: string
  format: string
  media_type: string
  width: number
  height: number
  duration_seconds: number | null
  fps: number | null
  version: string
  description: string | null
  safe_zone: {
    top: number
    bottom: number
    left: number
    right: number
  }
  is_active: boolean
  visual_approved: boolean
  overflow_validated: boolean
  is_selectable: boolean
  is_editor_enabled: boolean
  approved_at: string | null
  text_field_specs: TextFieldSpec[]
  shared_field_specs: SharedFieldSpec[]
  required_brand_fields: string[]
  pool_count: number
  preview_url: string | null
}

export interface BackgroundPreset {
  designVariant?: string | null
  themeVariant?: string | null
  logoTone?: string | null
}

export interface BackgroundPoolItem {
  filename: string
  url: string
  size_bytes: number
  preset: BackgroundPreset | null
}

export interface BackgroundPoolResponse {
  concept_code: string
  count: number
  backgrounds: BackgroundPoolItem[]
}

export interface BackgroundUploadResponse {
  ok: boolean
  concept_code: string
  uploaded: string[]
  count: number
  backgrounds: BackgroundPoolItem[]
}

export interface BackgroundDeleteResponse {
  ok: boolean
  deleted: string
  concept_code: string
  count: number
  backgrounds: BackgroundPoolItem[]
}

export interface BranchItem {
  id: number
  slug: string
  handle: string
  ig_handle: string | null
  display_name: string
  city: string
  district: string | null
  phone: string | null
  phone_primary: string | null
  phone_secondary: string | null
  address: string | null
  application_url: string | null
  brand_tagline: string | null
  primary_color: string | null
  secondary_color: string | null
  font_family: string | null
  tone_notes: string | null
  default_hashtags: string[]
  is_active: boolean
  logo_url: string | null
  logo_dark_url: string | null
  warnings: string[]
  missing_fields: string[]
  created_at: string | null
  updated_at: string | null
}

export interface BatchSummaryItem {
  id: number
  concept_code: string
  concept_name: string
  media_type: string
  target_date: string
  created_at: string | null
  total_jobs: number
  completed_jobs: number
  pending_jobs: number
  error_jobs: number
}

export interface BatchQueueSummary {
  total: number
  ready_count: number
  queued_count: number
  rendered_count: number
  awaiting_approval_count: number
  approved_count: number
  revision_count: number
  error_count: number
  manual_entry_needed_count: number
  has_queued: boolean
}

export interface BatchJob {
  id: number
  batch_id: number
  branch_id: number
  branch_name: string
  branch_handle: string
  branch_slug: string
  status: string
  status_label: string
  text_fields: Record<string, string>
  caption: string
  hashtags: string[]
  media_url: string | null
  download_url: string | null
  editor_url: string | null
  background_image_path: string | null
  is_video: boolean
  warnings: string[]
  error_message: string | null
  published_at: string | null
  created_at: string | null
  updated_at: string | null
}

export interface BatchDetailResponse {
  batch: {
    id: number
    concept_code: string
    concept_name: string
    concept_version: string
    media_type: string
    target_date: string
    shared_params: Record<string, unknown>
    created_at: string | null
  }
  template: {
    code: string
    name: string
    format: string
    width: number
    height: number
    is_editor_enabled: boolean
    text_field_specs: TextFieldSpec[]
    shared_field_specs: SharedFieldSpec[]
    caption_rules: Record<string, unknown>
  }
  queue_summary: BatchQueueSummary
  jobs: BatchJob[]
}

export class ApiError extends Error {
  status: number
  fieldErrors?: Record<string, string>

  constructor(message: string, status: number, fieldErrors?: Record<string, string>) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.fieldErrors = fieldErrors
  }
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    ...init,
    headers: {
      Accept: 'application/json',
      ...(init?.headers ?? {}),
    },
  })

  let body: Record<string, unknown> | null = null
  try {
    body = (await res.json()) as Record<string, unknown>
  } catch {
    body = null
  }

  if (!res.ok) {
    const detail =
      (body && typeof body.detail === 'string' && body.detail) ||
      `İstek başarısız oldu (${res.status}).`
    const fieldErrors =
      body && body.field_errors && typeof body.field_errors === 'object'
        ? (body.field_errors as Record<string, string>)
        : undefined
    throw new ApiError(detail, res.status, fieldErrors)
  }

  return body as T
}

export const api = {
  getDashboard(params: {
    date?: string | null
    allDates?: boolean
    branchId?: string | null
    conceptCode?: string | null
    status?: string | null
  }): Promise<DashboardResponse> {
    const query = new URLSearchParams()
    if (params.allDates) {
      query.set('all_dates', 'true')
    } else if (params.date) {
      query.set('date', params.date)
    }
    if (params.branchId) {
      query.set('branch_id', params.branchId)
    }
    if (params.conceptCode) {
      query.set('concept_code', params.conceptCode)
    }
    if (params.status) {
      query.set('status', params.status)
    }
    const qs = query.toString()
    return requestJson<DashboardResponse>(`/api/v1/dashboard${qs ? `?${qs}` : ''}`)
  },

  approveJob(jobId: number): Promise<{ ok: boolean; job: DashboardJob }> {
    return requestJson(`/api/v1/jobs/${jobId}/approve`, { method: 'POST' })
  },

  markJobPublished(jobId: number): Promise<{ ok: boolean; job: DashboardJob }> {
    return requestJson(`/api/v1/jobs/${jobId}/mark-published`, { method: 'POST' })
  },

  reviseJob(jobId: number): Promise<{ ok: boolean; job: DashboardJob }> {
    return requestJson(`/api/v1/jobs/${jobId}/revise`, { method: 'POST' })
  },

  retryRenderJob(jobId: number): Promise<{ ok: boolean; job: DashboardJob }> {
    return requestJson(`/api/v1/jobs/${jobId}/retry-render`, { method: 'POST' })
  },

  openJobFolder(jobId: number): Promise<{ ok: boolean; path: string; job: DashboardJob }> {
    return requestJson(`/api/v1/jobs/${jobId}/open-folder`, { method: 'POST' })
  },

  listTemplates(): Promise<{ templates: StudioTemplate[] }> {
    return requestJson('/api/v1/templates')
  },

  approveTemplate(conceptCode: string): Promise<{ ok: boolean; template: StudioTemplate }> {
    return requestJson(`/api/v1/templates/${encodeURIComponent(conceptCode)}/approve`, {
      method: 'POST',
    })
  },

  listTemplateBackgrounds(conceptCode: string): Promise<BackgroundPoolResponse> {
    return requestJson(`/api/v1/templates/${encodeURIComponent(conceptCode)}/backgrounds`)
  },

  uploadTemplateBackgrounds(
    conceptCode: string,
    files: File[],
  ): Promise<BackgroundUploadResponse> {
    const formData = new FormData()
    for (const file of files) {
      formData.append('files', file)
    }
    return requestJson(`/api/v1/templates/${encodeURIComponent(conceptCode)}/backgrounds`, {
      method: 'POST',
      body: formData,
    })
  },

  deleteTemplateBackground(
    conceptCode: string,
    filename: string,
  ): Promise<BackgroundDeleteResponse> {
    return requestJson(
      `/api/v1/templates/${encodeURIComponent(conceptCode)}/backgrounds/${encodeURIComponent(filename)}`,
      {
        method: 'DELETE',
      },
    )
  },

  listBranches(): Promise<{ branches: BranchItem[] }> {
    return requestJson('/api/v1/branches')
  },

  createBranch(formData: FormData): Promise<{ ok: boolean; branch: BranchItem }> {
    return requestJson('/api/v1/branches', {
      method: 'POST',
      body: formData,
    })
  },

  updateBranch(
    branchId: number,
    formData: FormData,
  ): Promise<{ ok: boolean; branch: BranchItem }> {
    return requestJson(`/api/v1/branches/${branchId}`, {
      method: 'POST',
      body: formData,
    })
  },

  toggleBranchActive(branchId: number): Promise<{ ok: boolean; branch: BranchItem }> {
    return requestJson(`/api/v1/branches/${branchId}/toggle-active`, {
      method: 'POST',
    })
  },

  listBatches(limit = 5): Promise<{ batches: BatchSummaryItem[] }> {
    return requestJson(`/api/v1/batches?limit=${limit}`)
  },

  createBatch(formData: FormData): Promise<{ batch_id: number } & BatchDetailResponse> {
    return requestJson('/api/v1/batches', {
      method: 'POST',
      body: formData,
    })
  },

  getBatchDetail(batchId: number): Promise<BatchDetailResponse> {
    return requestJson(`/api/v1/batches/${batchId}`)
  },

  enqueueBatch(
    batchId: number,
    jobIds: number[] = [],
  ): Promise<{ ok: boolean; batch_id: number; enqueued_job_ids: number[] } & BatchDetailResponse> {
    return requestJson(`/api/v1/batches/${batchId}/enqueue`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ job_ids: jobIds }),
    })
  },

  approveAllBatchJobs(
    batchId: number,
  ): Promise<{ ok: boolean; batch_id: number; approved_count: number } & BatchDetailResponse> {
    return requestJson(`/api/v1/batches/${batchId}/approve-all`, {
      method: 'POST',
    })
  },

  saveBatchJobText(
    batchId: number,
    jobId: number,
    payload: { text_fields: Record<string, string>; caption?: string },
  ): Promise<{ ok: boolean; job: BatchJob; queue_summary: BatchQueueSummary }> {
    return requestJson(`/api/v1/batches/${batchId}/jobs/${jobId}/save`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  },

  regenerateBatchJob(
    batchId: number,
    jobId: number,
  ): Promise<{
    ok: boolean
    job: BatchJob
    error: string | null
    notice: string | null
    queue_summary: BatchQueueSummary
  }> {
    return requestJson(`/api/v1/batches/${batchId}/jobs/${jobId}/regenerate`, {
      method: 'POST',
    })
  },

  retryBatchJob(
    batchId: number,
    jobId: number,
  ): Promise<{ ok: boolean; job: BatchJob; queue_summary: BatchQueueSummary }> {
    return requestJson(`/api/v1/batches/${batchId}/jobs/${jobId}/retry`, {
      method: 'POST',
    })
  },
}
