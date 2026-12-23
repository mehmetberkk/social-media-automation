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

export type TemplateOrigin = 'builtin' | 'custom'
export type CustomFormat = 'POST' | 'REELS'
export type CustomEngineMode =
  | 'ai_full_art'
  | 'vision_layout'
  | 'structured_card'
  | 'video_overlay'
export type CustomEnginePreference = 'auto' | CustomEngineMode
export type HeadlineHighlight = 'none' | 'red_strip' | 'yellow_strip'
export type CustomFieldType = 'text' | 'textarea' | 'list' | 'number' | 'date'

export interface CustomTemplateFieldSpec {
  name: string
  label: string
  type: CustomFieldType
  required: boolean
  max_chars?: number | null
  placeholder?: string
  default?: string | number | string[] | null
}

export interface ReelOverlayDefaults {
  overlay_style: 'minimal_bottom' | 'top_title_and_bottom' | 'frame_band'
  include_outro: boolean
  keep_original_audio: boolean
  auto_hide_top_title: boolean
  theme_variant: 'navy' | 'yellow' | 'light'
}

export interface CustomTemplateRecipe {
  schema_version: 1
  format: CustomFormat
  engine_mode: CustomEngineMode
  engine_rationale_tr: string
  headline_highlight: HeadlineHighlight
  footer_style: FooterStyle
  lock_brand_palette: boolean
  style_reference_ids: string[]
  art_preset: string
  art_direction_tr: string
  art_direction_en: string
  fields: CustomTemplateFieldSpec[]
  sample_values: Record<string, unknown>
  overlay_defaults: ReelOverlayDefaults
}

export interface DesignTemplateDraftRequest {
  name: string
  format: CustomFormat
  engine_preference: CustomEnginePreference
  brief_tr: string
  lock_brand_palette: boolean
  footer_style: FooterStyle
  style_reference_ids: string[]
  current_recipe?: CustomTemplateRecipe | null
  revision_note?: string | null
}

export interface DesignDraftResponse {
  ok: boolean
  provider: string
  fallback_used: boolean
  fallback_reason: string | null
  suggested_code: string
  render_engine: 'AgencyPosterPost' | 'BrandedReelVideo' | string
  recipe: CustomTemplateRecipe
}

export interface PreviewTemplateDraftRequest {
  name: string
  brief_tr: string
  recipe: CustomTemplateRecipe
  sample_values?: Record<string, unknown>
  revision_note?: string | null
}

export interface PreviewDraftResponse {
  ok: boolean
  preview_id: string
  preview_filename: string
  preview_image_path?: string | null
  preview_url: string
  raw_preview_url?: string | null
  width: number
  height: number
  recipe: CustomTemplateRecipe
  sample_values: Record<string, unknown>
  provider: string
  proof_source: string
  proof_renderer?: 'remotion' | 'pillow' | string
  preview_renderer?: 'remotion' | 'pillow_fallback' | string
  fallback_used: boolean
  fallback_reason: string | null
}

export interface PreviewRegionBox {
  x: number
  y: number
  width: number
  height: number
}

export interface EditTemplatePreviewRequest {
  preview_image_path: string
  recipe: CustomTemplateRecipe
  edit_instruction_tr: string
  region_box?: PreviewRegionBox | null
  name?: string
  sample_values?: Record<string, unknown>
}

export interface ReframeTemplatePreviewRequest {
  preview_image_path: string
  recipe: CustomTemplateRecipe
  scale: number
  offset_x: number
  offset_y: number
  name?: string
  sample_values?: Record<string, unknown>
}

export interface PreviewMutationResponse {
  ok: boolean
  preview_id?: string
  preview_filename?: string
  preview_image_path: string
  preview_url: string
  raw_preview_url: string | null
  preview_source: 'ai_edit' | 'mock_edit' | 'local_reframe' | string
  proof_renderer?: 'remotion' | 'pillow' | string
  preview_renderer?: 'remotion' | 'pillow_fallback' | string
  fallback_reason?: string | null
  width?: number
  height?: number
}

export interface CreateCustomTemplateRequest {
  name: string
  brief_tr: string
  recipe: CustomTemplateRecipe
  preview_filename?: string | null
  activate_immediately: boolean
}

export interface UpdateCustomTemplateRequest {
  name: string
  brief_tr: string
  recipe: CustomTemplateRecipe
  preview_filename?: string | null
  activate_immediately?: boolean | null
}

export interface DuplicateTemplateRequest {
  name?: string | null
  activate_immediately?: boolean
}

export interface CustomTemplateMutationResponse {
  ok: boolean
  template: StudioTemplate
}

export interface DuplicateTemplateResponse {
  ok: boolean
  source_code: string
  template: StudioTemplate
}

export interface StudioTemplate {
  code: string
  name: string
  origin?: TemplateOrigin
  render_engine?: 'AgencyPosterPost' | 'BrandedReelVideo' | string | null
  recipe?: CustomTemplateRecipe | null
  brief_tr?: string | null
  preview_image_path?: string | null
  linked_batches_count?: number
  linked_jobs_count?: number
  format: string
  media_type: string
  aspect_ratio?: string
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
  is_deleted?: boolean
  deleted_at?: string | null
  is_selectable: boolean
  is_editor_enabled: boolean
  approved_at: string | null
  text_field_specs: TextFieldSpec[]
  shared_field_specs: SharedFieldSpec[]
  required_brand_fields: string[]
  pool_count: number
  preview_url: string | null
  sample_preview_url?: string | null
  sample_video_url?: string | null
}

export interface TemplateSamplePreviewResponse {
  ok: boolean
  concept_code: string
  aspect_ratio: string
  preview_url: string | null
  sample_preview_url: string | null
  sample_video_url: string | null
  size_bytes: number
  poster_size_bytes: number
  template: StudioTemplate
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

export type AIBackgroundLayout =
  | 'top_hero'
  | 'split_left'
  | 'center_stage'
  | 'bottom_band'

export type AIBackgroundTheme = 'navy' | 'yellow' | 'light'

export interface AIStatusResponse {
  configured: boolean
  mode: string
  text_model: string
  image_model: string
}

export interface AIBackgroundCandidate {
  draft_id: string
  source_draft_id?: string
  preview_url: string
  prompt_used: string
  layout: AIBackgroundLayout | string
  theme: AIBackgroundTheme | string
  concept_code: string
  aspect_ratio?: string
  model: string
}

export interface AIBackgroundGenerateResponse {
  ok: boolean
  candidates: AIBackgroundCandidate[]
}

export interface AIBackgroundEditResponse {
  ok: boolean
  candidate: AIBackgroundCandidate
}

export type FooterStyle =
  | 'centered_emblem'
  | 'solid_bar'
  | 'floating_pill'
  | 'minimal_transparent'

export interface ArtDirectionPreset {
  id: string
  label_tr: string
  description_tr: string
  prompt_directive_en: string
  default_footer_style: FooterStyle
  recommended_footer_style?: FooterStyle
  recommended_modes: Array<'vision_layout' | 'ai_full_art'>
  reference_categories?: string[]
  is_primary?: boolean
  alias_of?: string | null
}

export interface StyleReferenceItem {
  id: string
  filename: string
  url: string
  thumbnail_url?: string
  label: string
  category?: string
  size_bytes?: number
  mime_type?: string
  width?: number | null
  height?: number | null
  aspect_ratio?: number | null
  is_sliced_single?: boolean
  is_hero?: boolean
  source_file?: string | null
  dominant_hexes?: string[]
  recommended_presets?: string[]
}

export interface AISaveDraftToPoolResponse {
  ok: boolean
  draft_id: string
  concept_code: string
  filename: string
  path: string
  url: string
  size_bytes: number
  preset: BackgroundPreset | null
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

export type BranchMode = 'logo_only' | 'branch_varied'

export interface BatchSummaryItem {
  id: number
  concept_code: string
  concept_name: string
  media_type: string
  target_date: string
  branch_mode?: BranchMode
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

export interface VisualQAIssue {
  code: string
  severity: 'FAIL' | 'WARN' | string
  message?: string
  message_tr?: string
  suggestion_tr?: string
}

export interface VisualQAReport {
  status: 'PASS' | 'WARN' | 'FAIL' | 'SKIPPED'
  issues: VisualQAIssue[]
  metrics: Record<string, unknown>
  checked_at: string
  source: 'pixel' | 'vision'
  score_10?: number
  red_flags?: string[]
  suggestions_tr?: string[]
}

export interface VisualQAAutoFixResponse {
  ok: boolean
  fixed_actions_tr: string[]
  requeued: boolean
  job: BatchJob
  queue_summary?: BatchQueueSummary
}

export interface BatchJob {
  id: number
  visual_qa_status?: 'PASS' | 'WARN' | 'FAIL' | 'SKIPPED' | null
  visual_qa_report?: VisualQAReport | null
  visual_qa_retry_count?: number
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
  background_filename?: string | null
  layout_overrides?: Record<string, unknown>
  reel_overlay_settings?: {
    overlay_style: 'minimal_bottom' | 'top_title_and_bottom' | 'frame_band'
    include_outro: boolean
    keep_original_audio: boolean
    auto_hide_top_title: boolean
    source_video_path: string
    source_video_duration_seconds?: number | null
    duration_frames?: number | null
  } | null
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
    branch_mode?: BranchMode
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
    render_engine?: string | null
    recipe?: CustomTemplateRecipe | null
    text_field_specs: TextFieldSpec[]
    shared_field_specs: SharedFieldSpec[]
    caption_rules: Record<string, unknown>
  }
  queue_summary: BatchQueueSummary
  jobs: BatchJob[]
}

export interface BatchVisualQaResponse extends BatchDetailResponse {
  ok: boolean
  batch_id: number
  mode: 'pixel' | 'vision' | string
  checked_count: number
  pass_count: number
  warn_count: number
  fail_count: number
  skipped_count: number
  error_count: number
  errors: Array<{ job_id: number; branch_name: string; detail: string }>
}

export interface BulkPublishSkippedReason {
  job_id: number
  branch_name: string
  status: string
  reason: string
}

export interface BatchBulkPublishResponse extends BatchDetailResponse {
  ok: boolean
  batch_id: number
  updated_count: number
  skipped_count: number
  updated_job_ids: number[]
  skipped_reasons: BulkPublishSkippedReason[]
}

export interface JobDeleteResponse {
  ok: boolean
  deleted_id: number
  batch_id: number
  branch_id: number
  removed_files_count: number
  removed_files: string[]
  forced: boolean
}

export interface BulkDeleteJobsResponse {
  ok: boolean
  deleted_ids: number[]
  skipped_ids: number[]
  skipped_reasons: Record<string, string>
  removed_files_count: number
}

export interface BatchDeleteResponse {
  ok: boolean
  deleted_batch_id: number
  deleted_job_ids: number[]
  deleted_jobs_count: number
  removed_files_count: number
  removed_campaign_assets_count: number
  forced: boolean
}

export interface BranchDeleteResponse {
  ok: boolean
  deleted_branch_id: number
  deleted_job_ids: number[]
  deleted_jobs_count: number
  removed_files_count: number
  removed_logos_count: number
}

export interface BackgroundAssetDeleteResponse {
  ok: boolean
  deleted: string
  filename: string
  concept_code: string | null
}

export interface TemplateDeleteResponse {
  ok: boolean
  deleted_code: string
  is_deleted: boolean
  deleted_at: string | null
  deleted_batch_ids: number[]
  deleted_batches_count: number
  deleted_job_ids: number[]
  deleted_jobs_count: number
  removed_files_count: number
  removed_campaign_assets_count: number
  forced: boolean
}

export interface BulkDeleteTemplatesResponse {
  ok: boolean
  deleted_codes: string[]
  skipped_codes: string[]
  skipped_reasons: Record<string, string>
  linked_summary: {
    total_batches: number
    total_jobs: number
    deleted_batches: number
    deleted_jobs: number
    by_code: Record<
      string,
      { linked_batches_count: number; linked_jobs_count: number }
    >
  }
  deleted_batches_count: number
  deleted_jobs_count: number
  removed_files_count: number
  removed_campaign_assets_count: number
  forced: boolean
}

export interface TemplateRestoreResponse {
  ok: boolean
  restored_code: string
  is_deleted: boolean
  deleted_at: string | null
  template: StudioTemplate
}

export class ApiError extends Error {
  status: number
  fieldErrors?: Record<string, string>
  data?: Record<string, unknown>

  constructor(
    message: string,
    status: number,
    fieldErrors?: Record<string, string>,
    data?: Record<string, unknown>,
  ) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.fieldErrors = fieldErrors
    this.data = data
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
    throw new ApiError(detail, res.status, fieldErrors, body ?? undefined)
  }

  return body as T
}

function extractFilenameFromDisposition(
  header: string | null,
  fallback: string,
): string {
  if (!header) return fallback
  const match = /filename="?([^";\n]+)"?/i.exec(header)
  if (match && match[1]) {
    return match[1].trim()
  }
  return fallback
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

  deleteJob(jobId: number, force = false): Promise<JobDeleteResponse> {
    return requestJson(`/api/v1/jobs/${jobId}?force=${force ? 'true' : 'false'}`, {
      method: 'DELETE',
    })
  },

  bulkDeleteJobs(jobIds: number[], force = false): Promise<BulkDeleteJobsResponse> {
    return requestJson('/api/v1/jobs/bulk-delete', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ job_ids: jobIds, force }),
    })
  },

  deleteBatch(batchId: number, force = false): Promise<BatchDeleteResponse> {
    return requestJson(`/api/v1/batches/${batchId}?force=${force ? 'true' : 'false'}`, {
      method: 'DELETE',
    })
  },

  deleteBranch(branchId: number, cascade = false): Promise<BranchDeleteResponse> {
    return requestJson(`/api/v1/branches/${branchId}?cascade=${cascade ? 'true' : 'false'}`, {
      method: 'DELETE',
    })
  },

  deleteBackgroundByPath(path: string): Promise<BackgroundAssetDeleteResponse> {
    return requestJson(`/api/v1/backgrounds?path=${encodeURIComponent(path)}`, {
      method: 'DELETE',
    })
  },

  listTemplates(includeDeleted = false): Promise<{ templates: StudioTemplate[] }> {
    return requestJson(
      `/api/v1/templates${includeDeleted ? '?include_deleted=true' : ''}`,
    )
  },

  deleteTemplate(
    conceptCode: string,
    cascade = false,
    force = false,
  ): Promise<TemplateDeleteResponse> {
    const query = new URLSearchParams({
      cascade: cascade ? 'true' : 'false',
      force: force ? 'true' : 'false',
    })
    return requestJson(
      `/api/v1/templates/${encodeURIComponent(conceptCode)}?${query.toString()}`,
      {
        method: 'DELETE',
      },
    )
  },

  bulkDeleteTemplates(
    conceptCodes: string[],
    cascade = false,
    force = false,
  ): Promise<BulkDeleteTemplatesResponse> {
    return requestJson('/api/v1/templates/bulk-delete', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        concept_codes: conceptCodes,
        cascade,
        force,
      }),
    })
  },

  restoreTemplate(conceptCode: string): Promise<TemplateRestoreResponse> {
    return requestJson(
      `/api/v1/templates/${encodeURIComponent(conceptCode)}/restore`,
      {
        method: 'POST',
      },
    )
  },

  approveTemplate(conceptCode: string): Promise<{ ok: boolean; template: StudioTemplate }> {
    return requestJson(`/api/v1/templates/${encodeURIComponent(conceptCode)}/approve`, {
      method: 'POST',
    })
  },

  generateTemplateSamplePreview(
    conceptCode: string,
    payload?: { theme?: AIBackgroundTheme; overlay_mode?: 'themed' | 'clean' },
  ): Promise<TemplateSamplePreviewResponse> {
    return requestJson(
      `/api/v1/templates/${encodeURIComponent(conceptCode)}/sample-preview`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload ?? {}),
      },
    )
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

  createBatch(
    formData: FormData,
  ): Promise<
    { batch_id: number; auto_render?: boolean; auto_enqueued_job_ids?: number[] } & BatchDetailResponse
  > {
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
  ): Promise<{
    ok: boolean
    batch_id: number
    approved_count: number
    skipped_qa_failed_job_ids?: number[]
  } & BatchDetailResponse> {
    return requestJson(`/api/v1/batches/${batchId}/approve-all`, {
      method: 'POST',
    })
  },

  runJobVisualQa(
    jobId: number,
    mode: 'pixel' | 'vision' = 'pixel',
  ): Promise<{ ok: boolean; mode: string; job: BatchJob; report: VisualQAReport }> {
    return requestJson(`/api/v1/jobs/${jobId}/visual-qa?mode=${mode}`, {
      method: 'POST',
    })
  },

  runBatchVisualQa(
    batchId: number,
    mode: 'pixel' | 'vision' = 'vision',
  ): Promise<BatchVisualQaResponse> {
    return requestJson(`/api/v1/batches/${batchId}/visual-qa?mode=${mode}`, {
      method: 'POST',
    })
  },

  autoFixJobVisualQa(jobId: number): Promise<VisualQAAutoFixResponse> {
    return requestJson(`/api/v1/jobs/${jobId}/visual-qa/auto-fix`, {
      method: 'POST',
    })
  },

  markBatchPublishedAll(batchId: number): Promise<BatchBulkPublishResponse> {
    return requestJson(`/api/v1/batches/${batchId}/mark-published-all`, {
      method: 'POST',
    })
  },

  buildBatchExportUrl(batchId: number, includeRendered = false): string {
    const query = new URLSearchParams()
    if (includeRendered) {
      query.set('include_rendered', 'true')
    }
    const qs = query.toString()
    return `/api/v1/batches/${batchId}/export.zip${qs ? `?${qs}` : ''}`
  },

  buildDashboardExportUrl(params: {
    date?: string | null
    allDates?: boolean
    branchId?: string | null
    conceptCode?: string | null
    status?: string | null
    includeRendered?: boolean
  }): string {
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
    if (params.includeRendered) {
      query.set('include_rendered', 'true')
    }
    const qs = query.toString()
    return `/api/v1/dashboard/export.zip${qs ? `?${qs}` : ''}`
  },

  async downloadZipArchive(
    url: string,
    fallbackFilename: string,
  ): Promise<{ filename: string }> {
    const res = await fetch(url, {
      method: 'GET',
      headers: {
        Accept: 'application/zip, application/json',
      },
    })

    if (!res.ok) {
      let detail = `ZIP paketi indirilemedi (${res.status}).`
      try {
        const body = (await res.json()) as Record<string, unknown>
        if (body && typeof body.detail === 'string' && body.detail.trim()) {
          detail = body.detail
        }
      } catch {
        // JSON parse fallback
      }
      throw new ApiError(detail, res.status)
    }

    const blob = await res.blob()
    const filename = extractFilenameFromDisposition(
      res.headers.get('Content-Disposition'),
      fallbackFilename,
    )
    const objectUrl = window.URL.createObjectURL(blob)
    try {
      const anchor = document.createElement('a')
      anchor.href = objectUrl
      anchor.download = filename
      document.body.appendChild(anchor)
      anchor.click()
      anchor.remove()
    } finally {
      window.URL.revokeObjectURL(objectUrl)
    }

    return { filename }
  },

  saveBatchJobText(
    batchId: number,
    jobId: number,
    payload: {
      text_fields: Record<string, string>
      caption?: string
      apply_to_batch?: boolean
    },
  ): Promise<{
    ok: boolean
    job: BatchJob
    queue_summary: BatchQueueSummary
    applied_to_batch?: boolean
    applied_sibling_job_ids?: number[]
  }> {
    return requestJson(`/api/v1/batches/${batchId}/jobs/${jobId}/save`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  },

  regenerateBatchJob(
    batchId: number,
    jobId: number,
    options?: { apply_to_batch?: boolean },
  ): Promise<{
    ok: boolean
    job: BatchJob
    error: string | null
    notice: string | null
    queue_summary: BatchQueueSummary
    apply_to_batch?: boolean
  }> {
    return requestJson(`/api/v1/batches/${batchId}/jobs/${jobId}/regenerate`, {
      method: 'POST',
      ...(options !== undefined
        ? {
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              apply_to_batch: options.apply_to_batch !== false,
            }),
          }
        : {}),
    })
  },

  retryBatchJob(
    batchId: number,
    jobId: number,
    options?: { regenerate_background?: boolean; apply_to_batch?: boolean },
  ): Promise<{
    ok: boolean
    regenerate_background?: boolean
    apply_to_batch?: boolean
    job: BatchJob
    queue_summary: BatchQueueSummary
  }> {
    return requestJson(`/api/v1/batches/${batchId}/jobs/${jobId}/retry`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        regenerate_background: Boolean(options?.regenerate_background),
        apply_to_batch: options?.apply_to_batch !== false,
      }),
    })
  },

  updateReelJobSettings(
    batchId: number,
    jobId: number,
    payload: {
      theme_variant?: AIBackgroundTheme
      overlay_mode?: 'themed' | 'clean'
      logo_tone?: 'auto' | 'light' | 'dark'
      font_preset?: 'modern' | 'poster' | 'editorial'
      selected_local_filename?: string
      overlay_style?: 'minimal_bottom' | 'top_title_and_bottom' | 'frame_band'
      include_outro?: boolean
      keep_original_audio?: boolean
      auto_hide_top_title?: boolean
      enqueue?: boolean
    },
  ): Promise<{ ok: boolean; job: BatchJob; queue_summary: BatchQueueSummary }> {
    return requestJson(`/api/v1/batches/${batchId}/jobs/${jobId}/reel-settings`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  },

  getAIStatus(): Promise<AIStatusResponse> {
    return requestJson('/api/v1/ai/status')
  },

  listAgencyPresets(): Promise<{ presets: ArtDirectionPreset[] }> {
    return requestJson('/api/v1/agency/presets')
  },

  listStyleReferences(category?: string): Promise<{
    references: StyleReferenceItem[]
    count: number
    categories?: Record<string, number>
  }> {
    const query = category && category.trim() ? `?category=${encodeURIComponent(category.trim())}` : ''
    return requestJson(`/api/v1/agency/style-references${query}`)
  },

  syncStyleReferencesArchive(): Promise<{
    ok: boolean
    total_references: number
    category_counts: Record<string, number>
    skipped_duplicates: number
    skipped_low_quality: number
    references: StyleReferenceItem[]
    count: number
  }> {
    return requestJson('/api/v1/agency/style-references/sync-archive', {
      method: 'POST',
    })
  },

  uploadStyleReference(
    file: File,
    label?: string,
    category?: string,
  ): Promise<{
    ok: boolean
    reference: StyleReferenceItem
    references: StyleReferenceItem[]
    count: number
  }> {
    const formData = new FormData()
    formData.append('file', file)
    const params = new URLSearchParams()
    if (label && label.trim()) params.set('label', label.trim())
    if (category && category.trim()) params.set('category', category.trim())
    const query = params.toString() ? `?${params.toString()}` : ''
    return requestJson(`/api/v1/agency/style-references${query}`, {
      method: 'POST',
      body: formData,
    })
  },

  deleteStyleReference(
    refId: string,
  ): Promise<{
    ok: boolean
    deleted: StyleReferenceItem
    references: StyleReferenceItem[]
    count: number
  }> {
    return requestJson(`/api/v1/agency/style-references/${encodeURIComponent(refId)}`, {
      method: 'DELETE',
    })
  },

  analyzeJobLayout(jobId: number): Promise<{
    ok: boolean
    job_id: number
    free_layout: Record<string, unknown>
    layout_overrides: Record<string, unknown>
    job: BatchJob
  }> {
    return requestJson(`/api/v1/jobs/${jobId}/analyze-layout`, {
      method: 'POST',
    })
  },

  generateAIBackgrounds(payload: {
    concept_code: string
    layout: AIBackgroundLayout
    theme: AIBackgroundTheme
    user_idea_tr: string
    count?: number
    custom_prompt?: string | null
    agency_mode?: 'vision_layout' | 'ai_full_art'
    art_preset?: string
    headline_tr?: string
    subtext_tr?: string
    lock_brand_palette?: boolean
    style_reference_ids?: string[]
    use_style_references?: boolean
  }): Promise<AIBackgroundGenerateResponse> {
    return requestJson('/api/v1/ai/backgrounds/generate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  },

  editAIBackground(payload: {
    draft_id: string
    instruction_tr: string
    concept_code: string
    layout: string
    theme: string
    agency_mode?: 'vision_layout' | 'ai_full_art'
    art_preset?: string
    lock_brand_palette?: boolean
  }): Promise<AIBackgroundEditResponse> {
    return requestJson('/api/v1/ai/backgrounds/edit', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  },

  saveAIDraftToPool(payload: {
    draft_id: string
    concept_code: string
    layout: string
    theme: string
    label?: string | null
  }): Promise<AISaveDraftToPoolResponse> {
    return requestJson('/api/v1/ai/backgrounds/save-to-pool', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  },

  designTemplateDraft(payload: DesignTemplateDraftRequest): Promise<DesignDraftResponse> {
    return requestJson('/api/v1/templates/design-draft', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  },

  previewTemplateDraft(payload: PreviewTemplateDraftRequest): Promise<PreviewDraftResponse> {
    return requestJson('/api/v1/templates/preview-draft', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  },

  editTemplatePreview(
    payload: EditTemplatePreviewRequest,
  ): Promise<PreviewMutationResponse> {
    return requestJson('/api/v1/templates/preview-edit', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  },

  reframeTemplatePreview(
    payload: ReframeTemplatePreviewRequest,
  ): Promise<PreviewMutationResponse> {
    return requestJson('/api/v1/templates/preview-reframe', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  },

  createCustomTemplate(
    payload: CreateCustomTemplateRequest,
  ): Promise<CustomTemplateMutationResponse> {
    return requestJson('/api/v1/templates/custom', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  },

  updateCustomTemplate(
    conceptCode: string,
    payload: UpdateCustomTemplateRequest,
  ): Promise<CustomTemplateMutationResponse> {
    return requestJson(`/api/v1/templates/custom/${encodeURIComponent(conceptCode)}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  },

  duplicateTemplate(
    conceptCode: string,
    payload?: DuplicateTemplateRequest,
  ): Promise<DuplicateTemplateResponse> {
    return requestJson(`/api/v1/templates/${encodeURIComponent(conceptCode)}/duplicate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload ?? {}),
    })
  },
}
