"use client"

import React, { useState, useCallback, useRef, useEffect } from "react"
import {
  Shield,
  CheckCircle2,
  XCircle,
  List,
  AlertCircle,
  Loader2,
  FileText,
  Eye,
  ChevronDown,
  ChevronUp,
  MessageSquare,
  Sparkles,
  TrendingUp,
  CircleDot,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import {
  allPatents, getVerificationQueue,
  getPatentDocuments,
  approvePatent,
  rejectPatent,
  listPatent,
  requestPatentInfo,
  markPatentSold,
  type Patent,
} from "@/lib/api"
import { StatusBadge } from "./patent-listing-form"

import { useLiveQuery } from "@/lib/use-live-query"
import { RefreshStatus } from "@/components/refresh-status"
import { ProofDownload } from "@/components/patents/proof-download"

// ─── Workflow status order for display ───────────────────────────────────────

const STATUS_FLOW = [
  { key: "draft",                     label: "Draft",           color: "hsl(215 20% 55%)" },
  { key: "pending_verification",      label: "Pending Review",  color: "hsl(38 92% 60%)"  },
  { key: "additional_info_requested", label: "Info Requested",  color: "hsl(280 70% 65%)" },
  { key: "verified",                  label: "Verified",        color: "hsl(142 71% 55%)" },
  { key: "listed",                    label: "Listed",          color: "hsl(243 75% 65%)" },
  { key: "sold",                      label: "Sold",            color: "hsl(20 80% 55%)"  },
]

// ─── Modal Base ───────────────────────────────────────────────────────────────

function ModalBase({
  onClose,
  children,
}: {
  onClose: () => void
  children: React.ReactNode
}) {
  const modal = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const el = modal.current!
    el.showModal()
    return () => el.close()
  }, [])
  return (
    <dialog ref={modal} aria-labelledby="review-heading" onCancel={onClose}
      className="m-auto max-h-[90dvh] w-[calc(100%_-_2rem)] max-w-md overflow-y-auto rounded-2xl bg-card text-foreground backdrop:bg-black/70">
      <div
        className="w-full max-w-md rounded-2xl p-6 flex flex-col gap-5 animate-scale-in"
        style={{
          background: "hsl(222 18% 11%)",
          border: "1px solid hsl(222 16% 22%)",
          boxShadow: "0 24px 64px hsl(0 0% 0% / 0.5)",
        }}
      >
        {children}
      </div>
    </dialog>
  )
}

// ─── Reject Modal ─────────────────────────────────────────────────────────────

function RejectModal({
  patent,
  onConfirm,
  error,
  onCancel,
  isLoading,
}: {
  patent: Patent
  onConfirm: (reason: string) => void
  onCancel: () => void
  error: string | null
  isLoading: boolean
}) {
  const [reason, setReason] = useState("")
  const [focused, setFocused] = useState(false)
  const valid = reason.trim().length >= 5

  return (
    <ModalBase onClose={onCancel}>
      <div className="flex items-start gap-3">
        <div className="h-10 w-10 rounded-xl flex items-center justify-center shrink-0" style={{ background: "hsl(0 84% 60%/0.12)", color: "hsl(0 84% 60%)" }}>
          <XCircle className="h-5 w-5" />
        </div>
        <div>
          <h3 id="review-heading" className="font-bold text-sm" style={{ color: "hsl(210 40% 98%)" }}>Reject Patent</h3>
          <p className="text-xs opacity-50 mt-0.5 leading-relaxed">
            Provide a clear reason so the innovator knows what to fix before resubmitting.
          </p>
        </div>
      </div>

      <div className="rounded-xl p-3 text-xs" style={{ background: "hsl(222 16% 9%)", border: "1px solid hsl(222 16% 18%)" }}>
        <span className="opacity-40">Patent: </span>
        <span className="font-semibold" style={{ color: "hsl(210 40% 98%)" }}>{patent.title}</span>
        <span className="opacity-40"> (#{patent.id})</span>
      </div>

      <div className="flex flex-col gap-2">
        <label htmlFor="review-feedback" className="text-xs font-semibold" style={{ color: "hsl(210 40% 75%)" }}>
          Rejection Reason <span style={{ color: "hsl(0 84% 60%)" }}>*</span>
        </label>
        <textarea id="review-feedback"
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          placeholder="e.g. Missing proof of filing, description too vague, duplicate submission…"
          rows={4}
          style={{
            background: "hsl(222 16% 9%)",
            border: `1px solid ${!valid && reason.length > 0 ? "hsl(0 84% 60%/0.5)" : focused ? "hsl(0 84% 60%/0.5)" : "hsl(222 16% 20%)"}`,
            color: "hsl(210 40% 98%)",
            borderRadius: "0.75rem",
            padding: "0.65rem 0.875rem",
            fontSize: "0.875rem",
            outline: "none",
            width: "100%",
            resize: "vertical" as const,
            transition: "border-color 0.15s",
          }}
          onFocus={() => setFocused(true)}
          onBlur={() => setFocused(false)}
        />
        {!valid && reason.length > 0 && (
          <p className="text-xs" style={{ color: "hsl(0 84% 60%)" }}>Reason must be at least 5 characters.</p>
        )}
      </div>

      {error && <p role="alert" className="text-sm text-red-300">{error}</p>}
      <div className="flex flex-wrap gap-3 justify-end pt-1">
        <Button variant="ghost" onClick={onCancel} disabled={isLoading}>Cancel</Button>
        <Button
          onClick={() => onConfirm(reason.trim())}
          disabled={!valid || isLoading}
          style={{ background: "hsl(0 84% 55%)", color: "#fff" }}
        >
          {isLoading ? <><Loader2 className="h-4 w-4 mr-2 animate-spin" />Rejecting…</> : <><XCircle className="h-4 w-4 mr-2" />Reject Patent</>}
        </Button>
      </div>
    </ModalBase>
  )
}

// ─── Request Info Modal ───────────────────────────────────────────────────────

function RequestInfoModal({
  patent,
  onConfirm,
  error,
  onCancel,
  isLoading,
}: {
  patent: Patent
  onConfirm: (message: string) => void
  onCancel: () => void
  error: string | null
  isLoading: boolean
}) {
  const [message, setMessage] = useState("")
  const [focused, setFocused] = useState(false)
  const valid = message.trim().length >= 10

  return (
    <ModalBase onClose={onCancel}>
      <div className="flex items-start gap-3">
        <div className="h-10 w-10 rounded-xl flex items-center justify-center shrink-0" style={{ background: "hsl(280 70% 65%/0.12)", color: "hsl(280 70% 65%)" }}>
          <MessageSquare className="h-5 w-5" />
        </div>
        <div>
          <h3 id="review-heading" className="font-bold text-sm" style={{ color: "hsl(210 40% 98%)" }}>Request Additional Information</h3>
          <p className="text-xs opacity-50 mt-0.5 leading-relaxed">
            Ask the innovator to provide more information before you can approve.
          </p>
        </div>
      </div>

      <div className="rounded-xl p-3 text-xs" style={{ background: "hsl(222 16% 9%)", border: "1px solid hsl(222 16% 18%)" }}>
        <span className="opacity-40">Patent: </span>
        <span className="font-semibold" style={{ color: "hsl(210 40% 98%)" }}>{patent.title}</span>
        <span className="opacity-40"> (#{patent.id})</span>
      </div>

      <div className="flex flex-col gap-2">
        <label htmlFor="review-feedback" className="text-xs font-semibold" style={{ color: "hsl(210 40% 75%)" }}>
          Information Requested <span style={{ color: "hsl(0 84% 60%)" }}>*</span>
        </label>
        <textarea id="review-feedback"
          value={message}
          onChange={(e) => setMessage(e.target.value)}
          placeholder="e.g. Please provide the official filing number and jurisdiction. Also attach a notarized copy of the grant certificate…"
          rows={4}
          style={{
            background: "hsl(222 16% 9%)",
            border: `1px solid ${focused ? "hsl(280 70% 65%/0.5)" : "hsl(222 16% 20%)"}`,
            color: "hsl(210 40% 98%)",
            borderRadius: "0.75rem",
            padding: "0.65rem 0.875rem",
            fontSize: "0.875rem",
            outline: "none",
            width: "100%",
            resize: "vertical" as const,
            transition: "border-color 0.15s",
          }}
          onFocus={() => setFocused(true)}
          onBlur={() => setFocused(false)}
        />
        {!valid && message.length > 0 && (
          <p className="text-xs" style={{ color: "hsl(38 92% 60%)" }}>Message must be at least 10 characters.</p>
        )}
      </div>

      {error && <p role="alert" className="text-sm text-red-300">{error}</p>}
      <div className="flex flex-wrap gap-3 justify-end pt-1">
        <Button variant="ghost" onClick={onCancel} disabled={isLoading}>Cancel</Button>
        <Button
          onClick={() => onConfirm(message.trim())}
          disabled={!valid || isLoading}
          style={{ background: "hsl(280 70% 55%)", color: "#fff" }}
        >
          {isLoading
            ? <><Loader2 className="h-4 w-4 mr-2 animate-spin" />Sending…</>
            : <><MessageSquare className="h-4 w-4 mr-2" />Send Request</>}
        </Button>
      </div>
    </ModalBase>
  )
}

// ─── Status Flow Diagram (inline) ────────────────────────────────────────────

function StatusFlowDiagram({ currentStatus }: { currentStatus: string }) {
  return (
    <div className="flex items-center gap-1 flex-wrap mt-2">
      {STATUS_FLOW.map((s, i) => {
        const isActive = s.key === currentStatus
        const isPast = STATUS_FLOW.findIndex((x) => x.key === currentStatus) > i
        return (
          <React.Fragment key={s.key}>
            <div
              className="flex items-center gap-1 px-2 py-0.5 rounded-full text-xs font-medium transition-all"
              style={{
                background: isActive ? `color-mix(in srgb, ${s.color} 14%, transparent)` : isPast ? "hsl(142 71% 55%/0.08)" : "transparent",
                color: isActive ? s.color : isPast ? "hsl(142 71% 55%)" : "hsl(215 20% 40%)",
                border: `1px solid ${isActive ? s.color : isPast ? "hsl(142 71% 55%/0.2)" : "hsl(222 16% 20%)"}`,
              }}
            >
              {isActive && <CircleDot className="h-3 w-3" />}
              {s.label}
            </div>
            {i < STATUS_FLOW.length - 1 && (
              <span className="text-xs opacity-20">→</span>
            )}
          </React.Fragment>
        )
      })}
    </div>
  )
}

// ─── Patent Queue Card ────────────────────────────────────────────────────────

function PatentDocumentList({ patent, token }: { patent: Patent; token: string }) {
  const { data: docs = [], loading, error } =
    useLiveQuery(useCallback(() => getPatentDocuments(patent.id, token), [patent.id, token]))
  if (error) return <p role="alert" className="text-sm text-amber-300">{error}</p>
  if (loading) return <div className="flex items-center gap-2 py-1 opacity-40"><Loader2 className="h-3.5 w-3.5 animate-spin" /><span className="text-xs">Loading documents…</span></div>
  if (docs.length === 0) {
    return (
      <div className="flex items-center gap-2.5 rounded-xl px-3.5 py-2.5" style={{ background: "hsl(38 92% 60%/0.06)", border: "1px solid hsl(38 92% 60%/0.2)" }}>
        <AlertCircle className="h-4 w-4 shrink-0" style={{ color: "hsl(38 92% 60%)" }} />
        <span className="text-xs font-medium" style={{ color: "hsl(38 92% 60%)" }}>No proof documents provided</span>
      </div>
    )
  }
  return (
    <div className="flex flex-col gap-1.5">
      <p className="text-xs uppercase tracking-wider opacity-40 font-semibold">Proof Documents ({docs.length})</p>
      {docs.map((doc) => (
        <div key={doc.id} className="flex items-center gap-2.5 rounded-xl px-3.5 py-2.5" style={{ background: "hsl(142 71% 55%/0.06)", border: "1px solid hsl(142 71% 55%/0.2)" }}>
          <FileText className="h-4 w-4 shrink-0" style={{ color: "hsl(142 71% 55%)" }} />
          <span className="text-xs font-medium flex-1 truncate" style={{ color: "hsl(142 71% 55%)" }}>{doc.file_name}</span>
          <span className="text-xs opacity-40">{(doc.size_bytes / (1024 * 1024)).toFixed(1)} MB</span>
          <ProofDownload patentId={patent.id} doc={doc} token={token} />
        </div>
      ))}
    </div>
  )
}

function PatentQueueCard({
  patent,
  token,
  onApprove,
  onReject,
  onList,
  onRequestInfo,
  onMarkSold,
  actionLoading,
}: {
  patent: Patent
  token: string
  onApprove: () => void
  onReject: () => void
  onList: () => void
  onRequestInfo: () => void
  onMarkSold: () => void
  actionLoading: boolean
}) {
  const [expanded, setExpanded] = useState(false)
  const submittedAt = new Date(patent.updated_at).toLocaleDateString("en-US", {
    day: "numeric", month: "short", year: "numeric",
  })
  const isVerified = patent.status === "verified"
  const isPending = patent.status === "pending_verification"
  const isInfoRequested = patent.status === "additional_info_requested"
  const isListed = patent.status === "listed"

  return (
    <div
      className="rounded-2xl transition-all duration-200"
      style={{
        background: "hsl(222 18% 10%)",
        border: `1px solid ${expanded ? "hsl(222 16% 26%)" : isInfoRequested ? "hsl(280 70% 65%/0.3)" : "hsl(222 16% 18%)"}`,
        boxShadow: expanded ? "0 8px 32px hsl(0 0% 0%/0.3)" : "none",
      }}
    >
      {/* Header */}
      <div className="p-5 flex items-start gap-4">
        <div
          className="h-10 w-10 rounded-xl flex items-center justify-center shrink-0"
          style={{ background: "hsl(243 75% 65%/0.1)", color: "hsl(243 75% 65%)" }}
        >
          <FileText className="h-5 w-5" />
        </div>

        <div className="flex-1 min-w-0">
          <div className="flex items-start justify-between gap-3 flex-wrap">
            <div className="min-w-0">
              <p className="font-bold text-sm" style={{ color: "hsl(210 40% 98%)" }}>{patent.title}</p>
              <div className="flex items-center gap-2 mt-0.5 flex-wrap">
                <span className="text-xs opacity-40 font-mono">#{patent.id}</span>
                <span className="opacity-20">·</span>
                <span className="text-xs opacity-40">Updated {submittedAt}</span>
                <span className="opacity-20">·</span>
                <span className="text-xs opacity-40">Owner #{patent.owner_id}</span>
              </div>
            </div>
            <StatusBadge status={patent.status} />
          </div>

          {patent.keywords && (
            <div className="flex flex-wrap gap-1 mt-2">
              {patent.keywords.split(",").filter(Boolean).slice(0, 4).map((kw, i) => (
                <span key={i} className="px-2 py-0.5 rounded-full text-xs" style={{ background: "hsl(243 75% 65%/0.08)", color: "hsl(243 75% 70%)", border: "1px solid hsl(243 75% 65%/0.15)" }}>
                  {kw.trim()}
                </span>
              ))}
              {patent.keywords.split(",").filter(Boolean).length > 4 && (
                <span className="text-xs opacity-30 self-center">+{patent.keywords.split(",").filter(Boolean).length - 4} more</span>
              )}
            </div>
          )}
        </div>

        <button
          aria-expanded={expanded} aria-label={`Toggle details for ${patent.title}`} onClick={() => setExpanded((v) => !v)}
          className="ipx-control p-2 opacity-40 hover:opacity-70 transition-opacity shrink-0"
        >
          {expanded ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
        </button>
      </div>

      {/* Expanded details */}
      {expanded && (
        <div className="px-5 pb-5 flex flex-col gap-4 animate-fade-in" style={{ borderTop: "1px solid hsl(222 16% 16%)" }}>
          {/* Status flow diagram */}
          <div className="pt-4">
            <p className="text-xs uppercase tracking-wider opacity-40 mb-2">Status Workflow</p>
            <StatusFlowDiagram currentStatus={patent.status} />
          </div>

          <div>
            <p className="text-xs uppercase tracking-wider opacity-40 mb-2">Description</p>
            <p className="text-sm opacity-70 leading-relaxed">{patent.description}</p>
          </div>

          {/* Proof documents (multi-doc support) */}
          <PatentDocumentList patent={patent} token={token} />

          {/* Info request message */}
          {isInfoRequested && patent.rejection_reason && (
            <div className="flex flex-col gap-2 rounded-xl p-4" style={{ background: "hsl(280 70% 65%/0.06)", border: "1px solid hsl(280 70% 65%/0.25)" }}>
              <div className="flex items-center gap-2">
                <MessageSquare className="h-3.5 w-3.5" style={{ color: "hsl(280 70% 65%)" }} />
                <span className="text-xs font-semibold uppercase tracking-wider" style={{ color: "hsl(280 70% 65%)" }}>
                  Info Requested from Innovator
                </span>
              </div>
              <p className="text-xs opacity-70 leading-relaxed">{patent.rejection_reason}</p>
            </div>
          )}

          {/* AI Summary */}
          {patent.ai_summary && (
            <div className="flex flex-col gap-2 rounded-xl p-4" style={{ background: "hsl(243 75% 65%/0.06)", border: "1px solid hsl(243 75% 65%/0.2)" }}>
              <div className="flex items-center gap-2">
                <Sparkles className="h-3.5 w-3.5" style={{ color: "hsl(243 75% 70%)" }} />
                <span className="text-xs font-semibold uppercase tracking-wider" style={{ color: "hsl(243 75% 70%)" }}>
                  AI-Generated Summary
                </span>
              </div>
              <p className="text-xs opacity-70 leading-relaxed italic">{patent.ai_summary}</p>
            </div>
          )}
        </div>
      )}

      {/* Actions */}
      <div
        className="px-5 py-4 flex items-center gap-2 flex-wrap"
        style={{ borderTop: "1px solid hsl(222 16% 14%)" }}
      >
        <button
          aria-expanded={expanded} aria-label={`Toggle details for ${patent.title}`} onClick={() => setExpanded((v) => !v)}
          className="flex items-center gap-1.5 text-xs font-semibold opacity-40 hover:opacity-70 transition-opacity"
        >
          <Eye className="h-3.5 w-3.5" />
          {expanded ? "Hide details" : "View details"}
        </button>

        <div className="flex-1" />

        {/* PENDING_VERIFICATION actions */}
        {isPending && (
          <>
            <Button
              variant="outline"
              size="sm"
              onClick={onReject}
              disabled={actionLoading}
              className="border-red-500/30 text-red-400 hover:bg-red-500/10"
            >
              <XCircle className="h-4 w-4 mr-1.5" />
              Reject
            </Button>
            <Button
              size="sm"
              onClick={onRequestInfo}
              disabled={actionLoading}
              style={{ background: "hsl(280 70% 55%)", color: "#fff" }}
            >
              <MessageSquare className="h-4 w-4 mr-1.5" />
              Request Info
            </Button>
            <Button
              size="sm"
              onClick={onApprove}
              disabled={actionLoading}
              style={{ background: "hsl(142 71% 45%)", color: "#fff", boxShadow: "0 4px 16px hsl(142 71% 45%/0.3)" }}
            >
              {actionLoading ? <Loader2 className="h-4 w-4 mr-1.5 animate-spin" /> : <CheckCircle2 className="h-4 w-4 mr-1.5" />}
              Approve
            </Button>
          </>
        )}

        {/* ADDITIONAL_INFO_REQUESTED — can still approve or reject */}
        {isInfoRequested && (
          <>
            <Button
              variant="outline"
              size="sm"
              onClick={onReject}
              disabled={actionLoading}
              className="border-red-500/30 text-red-400 hover:bg-red-500/10"
            >
              <XCircle className="h-4 w-4 mr-1.5" />
              Reject
            </Button>
            <Button
              size="sm"
              onClick={onApprove}
              disabled={actionLoading}
              style={{ background: "hsl(142 71% 45%)", color: "#fff" }}
            >
              {actionLoading ? <Loader2 className="h-4 w-4 mr-1.5 animate-spin" /> : <CheckCircle2 className="h-4 w-4 mr-1.5" />}
              Approve Anyway
            </Button>
          </>
        )}

        {/* VERIFIED — publish to marketplace */}
        {isVerified && (
          <Button
            size="sm"
            onClick={onList}
            disabled={actionLoading}
            style={{ background: "hsl(243 75% 65%)", color: "#fff", boxShadow: "0 4px 16px hsl(243 75% 65%/0.3)" }}
          >
            {actionLoading ? <Loader2 className="h-4 w-4 mr-1.5 animate-spin" /> : <List className="h-4 w-4 mr-1.5" />}
            Publish to Marketplace
          </Button>
        )}

        {/* LISTED — mark as sold */}
        {isListed && (
          <Button
            size="sm"
            onClick={onMarkSold}
            disabled={actionLoading}
            style={{ background: "hsl(20 80% 50%)", color: "#fff", boxShadow: "0 4px 16px hsl(20 80% 50%/0.3)" }}
          >
            {actionLoading ? <Loader2 className="h-4 w-4 mr-1.5 animate-spin" /> : <TrendingUp className="h-4 w-4 mr-1.5" />}
            Mark as Sold
          </Button>
        )}
      </div>
    </div>
  )
}

// ─── Main Component ───────────────────────────────────────────────────────────

type FilterTab = "all" | "pending_verification" | "additional_info_requested" | "verified" | "listed"

interface AdminVerificationQueueProps {
  token: string
}

export default function AdminVerificationQueue({ token }: AdminVerificationQueueProps) {
  const queue = useLiveQuery(useCallback(() => allPatents(token, getVerificationQueue), [token]))
  const { data: patents = [], loading: isLoading } = queue
  const [actionError, setError] = useState<string | null>(null)
  const error = actionError || queue.error
  const [actionLoading, setActionLoading] = useState<number | null>(null)
  const [rejectTarget, setRejectTarget] = useState<Patent | null>(null)
  const [infoTarget, setInfoTarget] = useState<Patent | null>(null)
  const [filter, setFilter] = useState<FilterTab>("all")

  const handleApprove = async (patent: Patent) => {
    setError(null)
    setActionLoading(patent.id)
    try {
      await approvePatent(patent.id, token)
      await queue.refresh()
    } catch (err) {
      setError(err instanceof Error ? err.message : "Approval failed.")
    } finally { setActionLoading(null) }
  }

  const handleRejectConfirm = async (reason: string) => {
    if (!rejectTarget) return
    setError(null)
    setActionLoading(rejectTarget.id)
    try {
      await rejectPatent(rejectTarget.id, reason, token)
      await queue.refresh()
      setRejectTarget(null)
    } catch (err) {
      setError(err instanceof Error ? err.message : "Rejection failed.")
    } finally { setActionLoading(null) }
  }

  const handleRequestInfoConfirm = async (message: string) => {
    if (!infoTarget) return
    setError(null)
    setActionLoading(infoTarget.id)
    try {
      await requestPatentInfo(infoTarget.id, message, token)
      await queue.refresh()
      setInfoTarget(null)
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to send info request.")
    } finally { setActionLoading(null) }
  }

  const handleList = async (patent: Patent) => {
    setError(null)
    setActionLoading(patent.id)
    try {
      await listPatent(patent.id, token)
      await queue.refresh()
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to publish patent.")
    } finally { setActionLoading(null) }
  }

  const handleMarkSold = async (patent: Patent) => {
    if (!window.confirm(`Mark patent #${patent.id} as sold and remove it from search?`)) return
    setError(null)
    setActionLoading(patent.id)
    try {
      await markPatentSold(patent.id, token)
      await queue.refresh()
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to mark as sold.")
    } finally { setActionLoading(null) }
  }

  const FILTER_TABS: { key: FilterTab; label: string }[] = [
    { key: "all",                       label: "All submissions" },
    { key: "pending_verification",      label: "Pending" },
    { key: "additional_info_requested", label: "Info Requested" },
    { key: "verified",                  label: "Verified → Publish" },
    { key: "listed",                    label: "Listed → Sold" },
  ]

  const filtered = filter === "all"
    ? [...patents].sort((a, b) => Number(a.status === "listed") - Number(b.status === "listed"))
    : patents.filter(p => p.status === filter)

  const badgeCount = (key: FilterTab) =>
    key === "all" ? patents.length : patents.filter((p) => p.status === key).length

  const badgeColor: Record<FilterTab, string> = {
    all:                       "hsl(243 75% 65%)",
    pending_verification:      "hsl(38 92% 60%)",
    additional_info_requested: "hsl(280 70% 65%)",
    verified:                  "hsl(142 71% 55%)",
    listed:                    "hsl(243 75% 65%)",
  }

  return (
    <div className="w-full max-w-4xl mx-auto px-4 py-8">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-4 mb-6 animate-float-up">
        <div className="flex items-center gap-3">
          <div className="h-10 w-10 shrink-0 rounded-xl flex items-center justify-center" style={{ background: "hsl(243 75% 65%/0.15)", color: "hsl(243 75% 65%)" }}>
            <Shield className="h-5 w-5" />
          </div>
          <div>
            <h1 className="text-xl font-black tracking-tight" style={{ color: "hsl(210 40% 98%)" }}>
              Verification Queue
            </h1>
            <p className="text-sm opacity-50">Review, approve, and manage patent submissions</p>
          </div>
        </div>
        <RefreshStatus query={queue} />
      </div>

      {/* Error */}
      {error && (
        <div className="flex items-start gap-2.5 rounded-xl px-4 py-3 mb-5 animate-fade-in" style={{ background: "hsl(0 84% 60%/0.1)", border: "1px solid hsl(0 84% 60%/0.3)" }}>
          <AlertCircle className="h-4 w-4 mt-0.5 shrink-0" style={{ color: "hsl(0 84% 60%)" }} />
          <p className="text-sm font-medium" style={{ color: "hsl(0 84% 60%)" }}>{error}</p>
        </div>
      )}

      {queue.data && (
        <div role="group" aria-label="Filter verification queue" className="mb-6 grid grid-cols-2 gap-2 sm:grid-cols-5">
          {FILTER_TABS.map(tab => (
            <button key={tab.key} onClick={() => setFilter(tab.key)} aria-pressed={tab.key === filter}
              className="rounded-xl border bg-card px-3 py-3 text-left hover:border-violet-400 aria-pressed:border-violet-400 aria-pressed:bg-violet-500/15 first:col-span-2 sm:first:col-span-1">
              <span className="block text-xs text-slate-300">{tab.label}</span>
              <span className="block text-xl font-bold" style={{ color: badgeColor[tab.key] }}>{badgeCount(tab.key)}</span>
            </button>
          ))}
        </div>
      )}

      {/* Loading */}
      {isLoading && (
        <div className="flex items-center justify-center py-20">
          <div className="flex flex-col items-center gap-4">
            <Loader2 className="h-8 w-8 animate-spin" style={{ color: "hsl(243 75% 65%)" }} />
            <p className="text-sm opacity-40">Loading queue…</p>
          </div>
        </div>
      )}

      {/* Empty state */}
      {!isLoading && !error && filtered.length === 0 && (
        <Card className="glass-card border-0">
          <CardContent className="p-12 flex flex-col items-center gap-4 text-center">
            <div className="h-16 w-16 rounded-2xl flex items-center justify-center" style={{ background: "hsl(142 71% 55%/0.1)", color: "hsl(142 71% 55%)" }}>
              <CheckCircle2 className="h-8 w-8" />
            </div>
            <div>
              <p className="font-bold text-base" style={{ color: "hsl(210 40% 98%)" }}>
                {patents.length === 0 ? "Queue is empty" : "No patents match this filter"}
              </p>
              <p className="text-sm opacity-40 mt-1">
                {patents.length === 0
                  ? "No patents are awaiting review right now."
                  : "Try switching to a different filter tab."}
              </p>
            </div>
          </CardContent>
        </Card>
      )}

      {/* Queue items */}
      {!isLoading && filtered.length > 0 && (
        <div className="flex flex-col gap-4 stagger">
          {filtered.map((patent) => (
            <div key={patent.id} className="animate-float-up opacity-0">
              <PatentQueueCard
                patent={patent}
                token={token}
                onApprove={() => handleApprove(patent)}
                onReject={() => { setError(null); setRejectTarget(patent) }}
                onList={() => handleList(patent)}
                onRequestInfo={() => { setError(null); setInfoTarget(patent) }}
                onMarkSold={() => handleMarkSold(patent)}
                actionLoading={actionLoading === patent.id}
              />
            </div>
          ))}
        </div>
      )}

      {/* Workflow legend */}
      {!isLoading && (
        <div
          className="mt-8 rounded-2xl p-5 flex flex-col gap-3"
          style={{ background: "hsl(222 18% 9%)", border: "1px solid hsl(222 16% 16%)" }}
        >
          <p className="text-xs uppercase tracking-wider opacity-40 font-semibold">Admin Workflow</p>
          <div className="flex items-center gap-2 flex-wrap text-xs opacity-60">
            <span className="font-semibold" style={{ color: "hsl(38 92% 60%)" }}>Pending Review</span>
            <span>→ Approve →</span>
            <span className="font-semibold" style={{ color: "hsl(142 71% 55%)" }}>Verified</span>
            <span>→ Publish →</span>
            <span className="font-semibold" style={{ color: "hsl(243 75% 65%)" }}>Listed</span>
            <span>→ Mark Sold →</span>
            <span className="font-semibold" style={{ color: "hsl(20 80% 55%)" }}>Sold</span>
            <span className="opacity-30 mx-1">|</span>
            <span>Pending → Request Info →</span>
            <span className="font-semibold" style={{ color: "hsl(280 70% 65%)" }}>Info Requested</span>
            <span className="opacity-30 mx-1">|</span>
            <span>Pending → Reject →</span>
            <span className="font-semibold" style={{ color: "hsl(0 84% 60%)" }}>Rejected</span>
          </div>
          <p className="text-xs opacity-30 flex items-center gap-1.5">
            <Sparkles className="h-3 w-3" />
            AI summary + embedding generated automatically on approval
          </p>
        </div>
      )}

      {/* Modals */}
      {rejectTarget && (
        <RejectModal
          patent={rejectTarget}
          error={actionError}
          onConfirm={handleRejectConfirm}
          onCancel={() => setRejectTarget(null)}
          isLoading={actionLoading === rejectTarget.id}
        />
      )}
      {infoTarget && (
        <RequestInfoModal
          patent={infoTarget}
          error={actionError}
          onConfirm={handleRequestInfoConfirm}
          onCancel={() => setInfoTarget(null)}
          isLoading={actionLoading === infoTarget.id}
        />
      )}
    </div>
  )
}
