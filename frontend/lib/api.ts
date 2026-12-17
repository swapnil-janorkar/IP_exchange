/**
 * IPX API client — thin fetch wrappers for every backend endpoint.
 * All functions accept an access_token so callers can pass it from
 * the auth context without coupling this module to React.
 */

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000"

// ─── Types ─────────────────────────────────────────────────────────────────

export type PatentStatus =
  | "draft"
  | "pending_verification"
  | "verified"
  | "listed"
  | "sold"
  | "rejected"
  | "additional_info_requested"

export interface Patent {
  id: number
  owner_id: number
  title: string
  description: string
  keywords: string
  status: PatentStatus
  ai_summary: string | null
  rejection_reason: string | null
  proof_document_url: string | null
  created_at: string
  updated_at: string
  deleted_at?: string | null
  deleted_by?: number | null
}

export interface ListedPatent {
  id: number
  title: string
  description: string
  keywords: string
  ai_summary: string | null
  created_at: string
}

export interface PatentDocument {
  id: number
  file_name: string
  storage_url: string
  mime_type: string
  size_bytes: number
  doc_type: string
  created_at: string
}

export interface DealSummary {
  id: number
  patent_id: number
  seller_id: number
  buyer_id: number
  status: "initiated" | "negotiating" | "pending_signature" | "signed" | "completed" | "cancelled"
  price_cents: number | null
  currency: string
  notes: string | null
  created_at: string
  updated_at: string
  patent_title: string
  nda_document_id: number | null
  nda_signed_by: number[]
  nda_complete: boolean
}

export interface DealDocument {
  id: number
  file_name: string
  doc_type: string
  mime_type: string
  size_bytes: number
  created_at: string
  download_url: string
  access_expires_at?: string | null
  is_expired?: boolean
  deleted_at?: string | null
}

export interface DocumentShareLink {
  token: string
  share_url: string
  expires_at: string
  document_id: number
}

export interface AuthSessionItem {
  id: number
  ip_address: string | null
  user_agent: string | null
  expires_at: string
  created_at: string
}

export interface AnalyticsOverview {
  role: string
  generated_at: string
  patents: {
    total_active: number
    by_status: Record<string, number>
    with_ai_summary: number
    soft_deleted: number
    listed_embedding_models: Record<string, number>
  }
  deals: {
    total: number
    by_status: Record<string, number>
    pending_doc_requests: number
    esign_awaiting_admin: number
    esign_awaiting_parties: number
    expired_documents: number
    expiring_within_24h: number
  }
  search: {
    total_recorded: number
    by_mode: Record<string, number>
    top_queries: { query: string; count: number }[]
  }
  security_and_activity: {
    events_24h: number
    failures_24h: number
  }
  suggested_prompts: string[]
}

export interface AnalyticsAskResponse {
  prompt: string
  engine: "openai" | "local_analyst"
  answer: string
  highlights: string[]
  suggested_prompts: string[]
  metrics: AnalyticsOverview
}

export interface DealDetail extends DealSummary {
  nda_document: DealDocument | null
}

export type DealDocType =
  | "patent_proof"
  | "assignment"
  | "license"
  | "nda"
  | "work_product"
  | "other"

export type DocRequestStatus = "pending" | "approved" | "declined"

export interface DocumentRequestItem {
  id: number
  deal_id: number
  requester_id: number
  requester_email: string | null
  description: string
  requested_doc_type: DealDocType | null
  status: DocRequestStatus
  declined_reason: string | null
  fulfilled_document_id: number | null
  fulfilled_document: DealDocument | null
  created_at: string
  updated_at: string
}

export type ESignStatus = "pending_admin" | "pending_parties" | "completed" | "cancelled"

export interface ESignSignatureInfo {
  signer_id: number
  signer_email: string | null
  status: "pending" | "signed" | "rejected"
  document_hash: string | null
  rejection_reason: string | null
  signed_at: string | null
}

export interface ESignRequestItem {
  id: number
  deal_id: number
  document_id: number
  initiated_by: number
  status: ESignStatus
  admin_notes: string | null
  initiated_at: string | null
  completed_at: string | null
  created_at: string
  updated_at: string
  signed_by: number[]
  rejected_by: number[]
  signatures: ESignSignatureInfo[]
  document_name: string
  document_doc_type: string
}

export interface AdminDealSummary extends DealSummary {
  patent_status: string
  seller_email: string | null
  buyer_email: string | null
  document_count: number
  pending_doc_requests: number
  esign_status: ESignStatus | null
  awaiting_admin: number
  awaiting_parties: number
}

export interface AuditLogEntry {
  id: number
  actor_id: number | null
  actor_email: string | null
  actor_role: string | null
  resource_type: string
  resource_id: number | null
  action: string
  outcome: string
  detail: string | null
  ip_address: string | null
  created_at: string
}

export interface PatentCreate {
  title: string
  description: string
  keywords?: string
}

export interface PatentUpdate {
  title?: string
  description?: string
  keywords?: string
  proof_document_url?: string
}

// ─── Helpers ────────────────────────────────────────────────────────────────

type RefreshTokenHandler = () => Promise<string | null>
let refreshTokenHandler: RefreshTokenHandler | null = null

export function registerRefreshHandler(handler: RefreshTokenHandler | null) {
  refreshTokenHandler = handler
}

async function request<T>(
  path: string,
  options: RequestInit & { token?: string; _retried?: boolean } = {}
): Promise<T> {
  const { token, _retried, ...fetchOptions } = options
  const headers: Record<string, string> = {
    ...(fetchOptions.headers as Record<string, string>),
  }
  if (token) headers["Authorization"] = `Bearer ${token}`
  if (!(fetchOptions.body instanceof FormData)) {
    headers["Content-Type"] = "application/json"
  }

  const res = await fetch(`${API_BASE}${path}`, {
    ...fetchOptions,
    signal: fetchOptions.signal ?? (!fetchOptions.method ? AbortSignal.timeout(12000) : undefined),
    headers,
  })

  if (res.status === 401 && token && !_retried && refreshTokenHandler) {
    const newToken = await refreshTokenHandler()
    if (newToken) {
      return request<T>(path, { ...options, token: newToken, _retried: true })
    }
  }

  if (!res.ok) {
    const data = await res.json().catch(() => ({}))
    throw new Error(
      res.status === 401 ? "Session expired. Sign out and sign in again." :
      Array.isArray(data?.detail) ? data.detail.map((d: { msg: string }) => d.msg).join(", ") :
      data?.detail ?? `Request failed: ${res.status} ${res.statusText}`
    )
  }

  if (res.status === 204) return undefined as T
  return res.json() as Promise<T>
}

// ─── Patents API ─────────────────────────────────────────────────────────────

/** Create a new patent draft */
export const createPatent = (body: PatentCreate, token: string) =>
  request<Patent>("/patents", {
    method: "POST",
    body: JSON.stringify(body),
    token,
  })

/** Get all of the current user's patents */
export const getMyPatents = (token: string, limit = 20, offset = 0) =>
  request<Patent[]>(`/patents/mine?limit=${limit}&offset=${offset}`, { token })

/**
 * Browse publicly listed patents with optional keyword search.
 */
export const getListedPatents = (
  token: string,
  q = "",
  limit = 20,
  offset = 0
) => {
  const params = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
  })

  if (q.trim()) {
    params.set("q", q.trim())
  }

  return request<ListedPatent[]>(`/patents?${params.toString()}`, { token })
}

/** Get a single patent by ID */
export const getPatent = (id: number, token: string) =>
  request<Patent>(`/patents/${id}`, { token })

/** Update a patent (DRAFT or REJECTED only) */
export const updatePatent = (id: number, body: PatentUpdate, token: string) =>
  request<Patent>(`/patents/${id}`, {
    method: "PATCH",
    body: JSON.stringify(body),
    token,
  })

/** Upload a PDF proof document (can be called multiple times for multi-doc support) */
export const uploadDocument = (id: number, file: File, token: string) => {
  const form = new FormData()
  form.append("file", file)
  return request<Patent>(`/patents/${id}/upload-document`, {
    method: "POST",
    body: form,
    token,
  })
}

/** Get all documents attached to a patent */
export const getPatentDocuments = (id: number, token: string) =>
  request<PatentDocument[]>(`/patents/${id}/documents`, { token })

/** Delete a specific document from a patent (DRAFT or REJECTED only) */
export const deletePatentDocument = (
  patentId: number,
  docId: number,
  token: string
) =>
  request<void>(`/patents/${patentId}/documents/${docId}`, {
    method: "DELETE",
    token,
  })

/** Submit patent for admin verification */
export const submitPatent = (
  id: number,
  token: string,
  proof_document_url?: string
) =>
  request<Patent>(`/patents/${id}/submit`, {
    method: "POST",
    body: JSON.stringify({ proof_document_url: proof_document_url ?? null }),
    token,
  })

/** Delete a patent (DRAFT or REJECTED only) */
export const deletePatent = (id: number, token: string) =>
  request<void>(`/patents/${id}`, { method: "DELETE", token })

// ─── Verification API (Admin only) ──────────────────────────────────────────

/** Get the verification queue — patents awaiting admin review */
export const getVerificationQueue = (
  token: string,
  limit = 20,
  offset = 0
) =>
  request<Patent[]>(
    `/verification/queue?limit=${limit}&offset=${offset}`,
    { token }
  )

/** Approve a patent (PENDING_VERIFICATION or ADDITIONAL_INFO_REQUESTED → VERIFIED) */
export const approvePatent = (id: number, token: string) =>
  request<Patent>(`/verification/${id}/approve`, { method: "POST", token })

/** Reject a patent (PENDING_VERIFICATION or ADDITIONAL_INFO_REQUESTED → REJECTED) */
export const rejectPatent = (id: number, reason: string, token: string) =>
  request<Patent>(`/verification/${id}/reject`, {
    method: "POST",
    body: JSON.stringify({ reason }),
    token,
  })

/** Move a VERIFIED patent to LISTED */
export const listPatent = (id: number, token: string) =>
  request<Patent>(`/verification/${id}/list`, { method: "POST", token })

/** Request additional information from the applicant (PENDING_VERIFICATION → ADDITIONAL_INFO_REQUESTED) */
export const requestPatentInfo = (id: number, message: string, token: string) =>
  request<Patent>(`/verification/${id}/request-info`, {
    method: "POST",
    body: JSON.stringify({ message }),
    token,
  })

/** Mark a LISTED patent as SOLD */
export const markPatentSold = (id: number, token: string) =>
  request<Patent>(`/verification/${id}/mark-sold`, { method: "POST", token })

// ─── Semantic Search ──────────────────────────────────────────────────────────

export interface SemanticResult {
  patent: ListedPatent
  score: number
  search_type: "semantic" | "keyword_fallback"
}

/**
 * Semantic search: embeds query with OpenAI, scores by cosine similarity.
 * Falls back to keyword search when no API key is configured.
 */
export const semanticSearch = (
  query: string,
  token: string,
  top_k = 10,
): Promise<SemanticResult[]> =>
  request<SemanticResult[]>("/search/semantic", {
    method: "POST",
    body: JSON.stringify({ query, top_k }),
    token,
  })

/** Fetch a single LISTED patent by ID for the public detail view */
export const getPublicPatent = (id: number, token: string) =>
  request<ListedPatent>(`/search/patents/${id}`, { token })

// ─── Deals and NDA-gated documents ──────────────────────────────────────────

/** Create a deal by expressing interest in a listed patent. */
export const expressInterest = (patent_id: number, token: string) =>
  request<DealSummary>("/deals", {
    method: "POST",
    body: JSON.stringify({ patent_id }),
    token,
  })

/** List the deals involving the current user. */
export const getMyDeals = (token: string) =>
  request<DealSummary[]>("/deals/mine", { token })

/** Get a deal and its NDA signing state. */
export const getDeal = (id: number, token: string) =>
  request<DealDetail>(`/deals/${id}`, { token })

/** Upload the seller's configurable NDA document for a deal. */
export const uploadDealNda = (dealId: number, file: File, token: string) => {
  const form = new FormData()
  form.append("file", file)
  form.append("doc_type", "nda")
  form.append("deal_id", String(dealId))
  return request<{
    id: number
    file_name: string
    doc_type: string
    mime_type: string
    size_bytes: number
    created_at: string
  }>("/documents/upload", {
    method: "POST",
    body: form,
    token,
  })
}

/** Record the authenticated party's assent to the uploaded NDA. */
export const signDealNda = (id: number, token: string) =>
  request<DealDetail>(`/deals/${id}/nda/sign`, { method: "POST", token })

/** List the NDA or, after both signatures, all documents shared in the deal. */
export const getDealDocuments = (id: number, token: string) =>
  request<DealDocument[]>(`/deals/${id}/documents`, { token })

/** Download an NDA or a document shared through a signed deal. */
export const downloadDealDocument = async (
  dealId: number,
  documentId: number,
  token: string,
): Promise<Blob> => {
  const res = await fetch(
    `${API_BASE}/deals/${dealId}/documents/${documentId}/download`,
    { headers: { Authorization: `Bearer ${token}` } },
  )

  if (!res.ok) {
    const data = await res.json().catch(() => ({}))
    throw new Error(data?.detail ?? `Download failed: ${res.status} ${res.statusText}`)
  }

  return res.blob()
}

/** Upload and share a non-NDA document on a deal (allowed after NDA is signed). */
export const uploadDealDocument = (
  dealId: number,
  file: File,
  docType: Exclude<DealDocType, "nda">,
  token: string,
  expiresInHours?: number | null,
) => {
  const form = new FormData()
  form.append("file", file)
  form.append("doc_type", docType)
  form.append("deal_id", String(dealId))
  if (expiresInHours !== undefined && expiresInHours !== null) {
    form.append("expires_in_hours", String(expiresInHours))
  }
  return request<{
    id: number
    file_name: string
    doc_type: string
    mime_type: string
    size_bytes: number
    access_expires_at?: string | null
    created_at: string
  }>("/documents/upload", {
    method: "POST",
    body: form,
    token,
  })
}

/** Buyer requests a specific document after NDA completion. */
export const createDocumentRequest = (
  dealId: number,
  body: { description: string; requested_doc_type?: DealDocType | null },
  token: string,
) =>
  request<DocumentRequestItem>(`/deals/${dealId}/document-requests`, {
    method: "POST",
    body: JSON.stringify(body),
    token,
  })

/** List document requests for a deal. */
export const getDocumentRequests = (dealId: number, token: string) =>
  request<DocumentRequestItem[]>(`/deals/${dealId}/document-requests`, { token })

/** Seller or admin approves (linking a doc ID) or declines a document request. */
export const respondToDocumentRequest = (
  dealId: number,
  reqId: number,
  body: {
    action: "approve" | "decline"
    fulfilled_document_id?: number
    declined_reason?: string
  },
  token: string,
) =>
  request<DocumentRequestItem>(`/deals/${dealId}/document-requests/${reqId}/respond`, {
    method: "PATCH",
    body: JSON.stringify(body),
    token,
  })

/** List e-sign requests for a deal (party or admin). */
export const getDealESignRequests = (dealId: number, token: string) =>
  request<ESignRequestItem[]>(`/deals/${dealId}/esign-requests`, { token })

/** Party signs an initiated e-sign request. */
export const signESignRequest = (esignId: number, token: string) =>
  request<ESignRequestItem>(`/esign-requests/${esignId}/sign`, {
    method: "POST",
    token,
  })

/** Party rejects/declines an initiated e-sign request. */
export const rejectESignRequest = (esignId: number, reason: string, token: string) =>
  request<ESignRequestItem>(`/esign-requests/${esignId}/reject`, {
    method: "POST",
    body: JSON.stringify({ reason }),
    token,
  })

/** Cancel an open deal. */
export const cancelDeal = (dealId: number, token: string) =>
  request<DealSummary>(`/deals/${dealId}/cancel`, { method: "POST", token })

/** Fetch chronological audit trail scoped to a deal. */
export const getDealAuditLogs = (dealId: number, token: string) =>
  request<AuditLogEntry[]>(`/deals/${dealId}/audit-logs`, { token })

// ─── Admin Deals, E-Sign Oversight & Platform Audit Logs ─────────────────────

export const adminListDeals = (token: string, status?: string) => {
  const qs = status ? `?status=${encodeURIComponent(status)}` : ""
  return request<AdminDealSummary[]>(`/admin/deals${qs}`, { token })
}

export const adminCreateESign = (
  dealId: number,
  body: { document_id: number; admin_notes?: string },
  token: string,
) =>
  request<ESignRequestItem>(`/admin/deals/${dealId}/esign-requests`, {
    method: "POST",
    body: JSON.stringify(body),
    token,
  })

export const adminInitiateESign = (
  esignId: number,
  adminNotes: string | undefined,
  token: string,
) =>
  request<ESignRequestItem>(`/admin/esign-requests/${esignId}/initiate`, {
    method: "POST",
    body: JSON.stringify(adminNotes ? { admin_notes: adminNotes } : {}),
    token,
  })

export const adminCancelESign = (esignId: number, token: string) =>
  request<ESignRequestItem>(`/admin/esign-requests/${esignId}/cancel`, {
    method: "POST",
    token,
  })

export const adminCompleteDeal = (
  dealId: number,
  body: { price_cents?: number; currency?: string; notes?: string } | undefined,
  token: string,
) =>
  request<DealSummary>(`/admin/deals/${dealId}/complete`, {
    method: "POST",
    body: JSON.stringify(body ?? {}),
    token,
  })

export const adminGetAuditLogs = (
  token: string,
  params?: {
    resource_type?: string
    resource_id?: number
    action?: string
    outcome?: string
    q?: string
    limit?: number
  },
) => {
  const qs = new URLSearchParams()
  if (params?.resource_type) qs.set("resource_type", params.resource_type)
  if (params?.resource_id) qs.set("resource_id", String(params.resource_id))
  if (params?.action) qs.set("action", params.action)
  if (params?.outcome) qs.set("outcome", params.outcome)
  if (params?.q) qs.set("q", params.q)
  if (params?.limit) qs.set("limit", String(params.limit))
  const suffix = qs.toString() ? `?${qs.toString()}` : ""
  return request<AuditLogEntry[]>(`/admin/audit-logs${suffix}`, { token })
}

export const adminExportAuditLogs = async (
  token: string,
  params?: { resource_type?: string; outcome?: string; q?: string },
): Promise<Blob> => {
  const qs = new URLSearchParams()
  if (params?.resource_type) qs.set("resource_type", params.resource_type)
  if (params?.outcome) qs.set("outcome", params.outcome)
  if (params?.q) qs.set("q", params.q)
  const suffix = qs.toString() ? `?${qs.toString()}` : ""
  const res = await fetch(`${API_BASE}/admin/audit-logs/export${suffix}`, {
    headers: { Authorization: `Bearer ${token}` },
  })
  if (!res.ok) throw new Error("Failed to export audit logs.")
  return res.blob()
}

// ─── Soft-Delete Recovery, Document Access Expiry & Timed Share Links ────────

export const getDeletedPatents = (token: string) =>
  request<Patent[]>("/patents/trash", { token })

export const restorePatent = (id: number, token: string) =>
  request<Patent>(`/patents/${id}/restore`, { method: "POST", token })

export const purgePatent = (id: number, token: string) =>
  request<void>(`/patents/${id}?permanent=true`, { method: "DELETE", token })

export const getDeletedDealDocuments = (dealId: number, token: string) =>
  request<DealDocument[]>(`/deals/${dealId}/documents/trash`, { token })

export const softDeleteDealDocument = (dealId: number, docId: number, token: string) =>
  request<void>(`/deals/${dealId}/documents/${docId}`, { method: "DELETE", token })

export const restoreDealDocument = (dealId: number, docId: number, token: string) =>
  request<DealDocument>(`/deals/${dealId}/documents/${docId}/restore`, { method: "POST", token })

export const updateDealDocumentAccess = (
  dealId: number,
  docId: number,
  expiresInHours: number | null,
  token: string,
) =>
  request<DealDocument>(`/deals/${dealId}/documents/${docId}/access`, {
    method: "PATCH",
    body: JSON.stringify({ expires_in_hours: expiresInHours }),
    token,
  })

export const createDocumentShareLink = (
  dealId: number,
  docId: number,
  expiresInMinutes: number,
  token: string,
) =>
  request<DocumentShareLink>(
    `/deals/${dealId}/documents/${docId}/share-link?expires_in_minutes=${expiresInMinutes}`,
    { method: "POST", token },
  )

// ─── Activity Logs, Sessions & Analytics Prompts ─────────────────────────────

export const getMyActivity = (
  token: string,
  params?: { resource_type?: string; outcome?: string; q?: string; limit?: number },
) => {
  const qs = new URLSearchParams()
  if (params?.resource_type) qs.set("resource_type", params.resource_type)
  if (params?.outcome) qs.set("outcome", params.outcome)
  if (params?.q) qs.set("q", params.q)
  if (params?.limit) qs.set("limit", String(params.limit))
  const suffix = qs.toString() ? `?${qs.toString()}` : ""
  return request<AuditLogEntry[]>(`/activity/mine${suffix}`, { token })
}

export const getMySessions = (token: string) =>
  request<AuthSessionItem[]>("/auth/sessions", { token })

export const logoutAllSessions = (token: string) =>
  request<{ revoked_sessions: number }>("/auth/logout-all", { method: "POST", token })

export const getAnalyticsOverview = (token: string) =>
  request<AnalyticsOverview>("/analytics/overview", { token })

export const askAnalyticsPrompt = (prompt: string, token: string) =>
  request<AnalyticsAskResponse>("/analytics/ask", {
    method: "POST",
    body: JSON.stringify({ prompt }),
    token,
  })

export const resolveShareUrl = (sharePath: string) =>
  sharePath.startsWith("http") ? sharePath : `${API_BASE}${sharePath}`

export async function allPatents(token: string, load: typeof getMyPatents) {
  const results: Patent[] = []
  for (let offset = 0; ; offset += 100) {
    const page = await load(token, 100, offset)
    results.push(...page)
    if (page.length < 100) return results
  }
}

export type HistoryItem = {
  id: number
  query: string
  mode: "keyword" | "semantic"
  result_count: number
  created_at: string
}

export const getHistory = (token: string) => request<HistoryItem[]>("/search/history", { token })

export const clearHistory = (token: string) =>
  request<void>("/search/history", { token, method: "DELETE" })

export const keywordSearch = (token: string, query: string, top_k: number, offset = 0) =>
  request<ListedPatent[]>(`/search/keyword?offset=${offset}`, {
    token, method: "POST", body: JSON.stringify({ query, top_k }),
  })

export type InboxItem = {
  id: number
  event: string
  message: string
  path: string
  read_at: string | null
  created_at: string
}

export const getInbox = (token: string) =>
  request<{ unread: number; items: InboxItem[] }>("/notifications", { token })

export const readNotification = (id: number, token: string) =>
  request<void>(`/notifications/${id}/read`, { token, method: "PATCH" })

export const readAllNotifications = (through: number, token: string) =>
  request<void>(`/notifications/read-all?through=${through}`, { token, method: "PATCH" })

export async function downloadProof(patentId: number, doc: PatentDocument, token: string) {
  const res = await fetch(`${API_BASE}/patents/${patentId}/documents/${doc.id}/download`, {
    headers: { Authorization: `Bearer ${token}` },
  })
  if (!res.ok) throw new Error("This proof document is unavailable.")
  const link = document.createElement("a")
  link.href = URL.createObjectURL(await res.blob())
  link.download = doc.file_name
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 30000)
}


