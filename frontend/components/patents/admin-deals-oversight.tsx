"use client"

import { useLiveQuery } from "@/lib/use-live-query"
import { RefreshStatus } from "@/components/refresh-status"
import React, { useCallback, useState } from "react"
import Link from "next/link"
import {
  AlertCircle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  ExternalLink,
  FileText,
  Handshake,
  History,
  Loader2,
  PenTool,
  Play,
  ShieldCheck,
  XCircle,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { AuditTimeline } from "@/components/deals/audit-timeline"
import {
  adminCancelESign,
  adminCompleteDeal,
  adminCreateESign,
  adminGetAuditLogs,
  adminInitiateESign,
  adminListDeals,
  getDealAuditLogs,
  getDealDocuments,
  getDealESignRequests,
  getDocumentRequests,
  type AdminDealSummary,
} from "@/lib/api"

function DealOversightCard({
  deal,
  token,
  onUpdated,
}: {
  deal: AdminDealSummary
  token: string
  onUpdated: () => Promise<void>
}) {
  const [expanded, setExpanded] = useState(false)
  const [working, setWorking] = useState(false)
  const [actionError, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const [selected, setSelected] = useState("")
  const [adminNotes, setAdminNotes] = useState("")
  const [completeNotes, setCompleteNotes] = useState("")

  const details = useLiveQuery(useCallback(() => Promise.all([
    getDealDocuments(deal.id, token),
    getDocumentRequests(deal.id, token),
    getDealESignRequests(deal.id, token),
    getDealAuditLogs(deal.id, token),
  ]), [deal.id, token]), expanded)
  const { refresh: loadDetails, loading: loadingDetails } = details
  const [docs = [], docReqs = [], esigns = [], auditLogs = []] = details.data ?? []
  const error = actionError || details.error
  const nonNdaDocs = docs.filter(d => d.doc_type !== "nda" && d.doc_type !== "patent_proof")
  const selectedDocId = selected || String(nonNdaDocs[0]?.id ?? "")
  const alreadyRequested = esigns.some(request =>
    request.document_id === Number(selectedDocId) &&
    (request.status === "pending_admin" || request.status === "pending_parties")
  )

  const handleCreateEsign = async () => {
    const docId = Number(selectedDocId)
    if (!docId || alreadyRequested) return
    setWorking(true)
    setError(null)
    setNotice(null)
    try {
      await adminCreateESign(deal.id, { document_id: docId, admin_notes: adminNotes.trim() || undefined }, token)
      setAdminNotes("")
      setNotice("E-sign request created (PENDING_ADMIN). Review and click Initiate to release to parties.")
      await Promise.all([loadDetails(), onUpdated()])
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create e-sign request.")
    } finally {
      setWorking(false)
    }
  }

  const handleInitiate = async (esignId: number) => {
    setWorking(true)
    setError(null)
    setNotice(null)
    try {
      await adminInitiateESign(esignId, undefined, token)
      setNotice(`E-sign #${esignId} initiated — both seller and buyer can now sign.`)
      await Promise.all([loadDetails(), onUpdated()])
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to initiate e-sign.")
    } finally {
      setWorking(false)
    }
  }

  const handleCancelEsign = async (esignId: number) => {
    setWorking(true)
    setError(null)
    setNotice(null)
    try {
      await adminCancelESign(esignId, token)
      setNotice(`E-sign #${esignId} cancelled.`)
      await Promise.all([loadDetails(), onUpdated()])
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to cancel e-sign.")
    } finally {
      setWorking(false)
    }
  }

  const handleCompleteDeal = async () => {
    if (!window.confirm(`Complete deal #${deal.id}? This marks the patent sold and cancels competing open deals.`)) return
    setWorking(true)
    setError(null)
    setNotice(null)
    try {
      await adminCompleteDeal(
        deal.id,
        completeNotes.trim() ? { notes: completeNotes.trim() } : undefined,
        token,
      )
      setCompleteNotes("")
      setNotice("Deal COMPLETED and patent marked SOLD (removed from search).")
      await Promise.all([loadDetails(), onUpdated()])
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to complete deal.")
    } finally {
      setWorking(false)
    }
  }

  const canCreateEsign =
    deal.nda_complete &&
    (deal.status === "negotiating" || deal.status === "pending_signature") &&
    nonNdaDocs.length > 0

  return (
    <div
      className="rounded-2xl transition-all"
      style={{
        background: "hsl(222 18% 10%)",
        border: `1px solid ${expanded ? "hsl(243 75% 65% / 0.4)" : "hsl(222 16% 18%)"}`,
      }}
    >
      <div className="p-5 flex flex-col sm:flex-row items-start justify-between gap-4">
        <div className="min-w-0 w-full flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-mono opacity-45">Deal #{deal.id}</span>
            <span className="rounded-full bg-primary/15 px-2.5 py-0.5 text-xs font-semibold text-primary capitalize">
              {deal.status.replaceAll("_", " ")}
            </span>
            <span
              className={`rounded-full px-2.5 py-0.5 text-xs font-semibold capitalize ${
                deal.patent_status === "sold"
                  ? "bg-emerald-500/15 text-emerald-300"
                  : "bg-secondary text-foreground/70"
              }`}
            >
              Patent: {deal.patent_status}
            </span>
            {deal.esign_status && (
              <span className="rounded-full bg-amber-500/15 px-2.5 py-0.5 text-xs font-semibold text-amber-300 capitalize">
                {deal.awaiting_admin + deal.awaiting_parties > 0
                  ? `Signing · ${deal.awaiting_admin} with admin · ${deal.awaiting_parties} with parties`
                  : `E-sign · ${deal.esign_status}`}
              </span>
            )}
          </div>

          <h3 className="mt-2 font-bold text-base">{deal.patent_title}</h3>
          <p className="mt-1 text-xs opacity-60">
            Seller: {deal.seller_email ?? `#${deal.seller_id}`} · Buyer: {deal.buyer_email ?? `#${deal.buyer_id}`}
          </p>
          <p className="mt-1 text-xs opacity-45">
            {deal.nda_complete ? "NDA complete ✓" : `NDA ${deal.nda_signed_by.length}/2 signed`} ·{" "}
            {deal.document_count} deal docs · {deal.pending_doc_requests} pending doc requests
          </p>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          <Button asChild variant="outline" size="sm">
            <Link href={`/deals/${deal.id}`}>
              Open Deal <ExternalLink className="ml-1.5 h-3.5 w-3.5" />
            </Link>
          </Button>
          <button
            onClick={() => setExpanded((v) => !v)}
            className="ipx-control rounded-lg p-2 opacity-60 hover:opacity-100"
            aria-expanded={expanded}
            aria-label={`Toggle details for deal ${deal.id}`}
          >
            {expanded ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
          </button>
        </div>
      </div>

      {expanded && (
        <div className="px-5 pb-5 pt-4 flex flex-col gap-5 border-t border-white/10">
          {loadingDetails && (
            <div className="flex items-center gap-2 text-xs opacity-50">
              <Loader2 className="h-4 w-4 animate-spin" /> Loading deal oversight data…
            </div>
          )}

          {error && (
            <div className="flex items-center gap-2 rounded-xl bg-red-500/10 border border-red-500/30 p-3 text-xs text-red-300">
              <AlertCircle className="h-4 w-4 shrink-0" />
              {error}
            </div>
          )}

          {notice && (
            <div className="flex items-center gap-2 rounded-xl bg-emerald-500/10 border border-emerald-500/30 p-3 text-xs text-emerald-300">
              <CheckCircle2 className="h-4 w-4 shrink-0" />
              {notice}
            </div>
          )}

          {/* Deal Docs + Requests summary */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div className="rounded-xl bg-secondary/40 p-4">
              <p className="text-xs font-semibold uppercase tracking-wider opacity-50 mb-2 flex items-center gap-1.5">
                <FileText className="h-3.5 w-3.5" /> Documents ({docs.length})
              </p>
              {docs.length === 0 ? (
                <p className="text-xs opacity-45">No documents attached.</p>
              ) : (
                <ul className="flex flex-col gap-1.5 text-xs">
                  {docs.map((doc) => (
                    <li key={doc.id} className="flex items-center justify-between gap-2">
                      <span className="truncate">#{doc.id} {doc.file_name}</span>
                      <span className="opacity-50 capitalize shrink-0">{doc.doc_type.replaceAll("_", " ")}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <div className="rounded-xl bg-secondary/40 p-4">
              <p className="text-xs font-semibold uppercase tracking-wider opacity-50 mb-2">
                Document Requests ({docReqs.length})
              </p>
              {docReqs.length === 0 ? (
                <p className="text-xs opacity-45">No buyer requests yet.</p>
              ) : (
                <ul className="flex flex-col gap-1.5 text-xs">
                  {docReqs.map((req) => (
                    <li key={req.id} className="flex items-center justify-between gap-2">
                      <span className="truncate">#{req.id} {req.description}</span>
                      <span className="capitalize font-semibold opacity-75 shrink-0">{req.status}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>

          {/* Admin-Overseen E-Sign Control */}
          <div className="rounded-xl bg-secondary/30 p-4 border border-white/10">
            <p className="text-xs font-semibold uppercase tracking-wider opacity-60 mb-3 flex items-center gap-1.5">
              <PenTool className="h-3.5 w-3.5 text-primary" /> Admin-Overseen E-Sign Flow
            </p>

            {esigns.length > 0 && (
              <div className="flex flex-col gap-2.5 mb-4">
                {esigns.map((es) => (
                  <div key={es.id} className="rounded-lg bg-background/50 p-3 text-xs border border-white/10">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <span className="font-bold">E-Sign #{es.id}:</span> {es.document_name}
                        <span className="ml-2 opacity-60">
                          (Signed {es.signed_by.length}/2{es.rejected_by.length > 0 ? `, Rejected ${es.rejected_by.length}` : ""})
                        </span>
                      </div>
                      <span className="rounded-full bg-primary/15 px-2.5 py-0.5 font-semibold capitalize text-primary">
                        {es.status.replaceAll("_", " ")}
                      </span>
                    </div>
                    {es.admin_notes && <p className="mt-1 opacity-65">Notes: {es.admin_notes}</p>}
                    {(es.status === "pending_admin" || es.status === "pending_parties") && (
                      <div className="mt-2.5 flex flex-wrap gap-2">
                        {es.status === "pending_admin" && (
                          <Button size="sm" onClick={() => void handleInitiate(es.id)} disabled={working}>
                            <Play className="mr-1.5 h-3.5 w-3.5" />
                            Initiate signing
                          </Button>
                        )}
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => void handleCancelEsign(es.id)}
                          disabled={working}
                          className="border-red-500/30 text-red-400 hover:bg-red-500/10"
                        >
                          <XCircle className="mr-1.5 h-3.5 w-3.5" />
                          Cancel E-Sign
                        </Button>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}

            {canCreateEsign ? (
              <div className="flex flex-col gap-2.5">
                <p className="text-xs opacity-60">{alreadyRequested
                  ? "This document already has an active signing request."
                  : "Choose a shared agreement to send for signing."}</p>
                <div className="flex flex-wrap items-center gap-2">
                  <select
                    aria-label="Agreement document"
                    value={selectedDocId}
                    onChange={(e) => setSelected(e.target.value)}
                    className="rounded-lg bg-secondary px-3 py-2 text-xs outline-none border border-white/10"
                  >
                    {nonNdaDocs.map((doc) => (
                      <option key={doc.id} value={String(doc.id)}>
                        #{doc.id} {doc.file_name} ({doc.doc_type})
                      </option>
                    ))}
                  </select>
                  <input
                    type="text"
                    value={adminNotes}
                    onChange={(e) => setAdminNotes(e.target.value)}
                    aria-label="Admin witness notes"
                    placeholder="Admin witness notes (optional)…"
                    className="flex-1 min-w-[200px] rounded-lg bg-background/60 px-3 py-2 text-xs outline-none border border-white/10"
                  />
                  <Button size="sm" onClick={() => void handleCreateEsign()} disabled={!selectedDocId || working || alreadyRequested}>
                    <PenTool className="mr-1.5 h-3.5 w-3.5" />
                    Create E-Sign Request
                  </Button>
                </div>
              </div>
            ) : (
              deal.status !== "signed" &&
              deal.status !== "completed" &&
              deal.status !== "cancelled" && (
                <p className="text-xs opacity-50">
                  {!deal.nda_complete
                    ? "Waiting for both parties to sign the NDA before creating an e-sign request."
                    : "Upload/share at least one non-NDA deal document (e.g., Assignment or License Agreement) to initiate e-sign."}
                </p>
              )
            )}
          </div>

          {/* Complete Deal & Mark Patent Sold */}
          {deal.status === "signed" && (
            <div className="rounded-xl bg-emerald-500/10 border border-emerald-500/35 p-4">
              <p className="text-sm font-bold text-emerald-200 flex items-center gap-2">
                <ShieldCheck className="h-4 w-4 text-emerald-400" />
                Ready to Complete Deal & Mark Patent Sold
              </p>
              <p className="mt-1 text-xs opacity-75">
                Both parties have completed e-signing. Finalizing will complete Deal #{deal.id}, mark Patent #{deal.patent_id} as SOLD, and remove it from public search.
              </p>
              <div className="mt-3 flex flex-wrap items-center gap-2">
                <input
                  type="text"
                  value={completeNotes}
                  onChange={(e) => setCompleteNotes(e.target.value)}
                  placeholder="Optional closing settlement notes…"
                  className="flex-1 min-w-[220px] rounded-lg bg-background/70 px-3 py-2 text-xs outline-none border border-white/15"
                />
                <Button
                  size="sm"
                  onClick={() => void handleCompleteDeal()}
                  disabled={working}
                  style={{ background: "hsl(142 71% 42%)", color: "#fff" }}
                >
                  {working ? <Loader2 className="mr-1.5 h-4 w-4 animate-spin" /> : <CheckCircle2 className="mr-1.5 h-4 w-4" />}
                  Complete Deal & Mark Patent Sold
                </Button>
              </div>
            </div>
          )}

          {/* Deal Audit Trail */}
          <div>
            <p className="text-xs font-semibold uppercase tracking-wider opacity-50 mb-2 flex items-center gap-1.5">
              <History className="h-3.5 w-3.5" /> Deal Audit Trail ({auditLogs.length})
            </p>
            <AuditTimeline logs={auditLogs} />
          </div>
        </div>
      )}
    </div>
  )
}

export function AdminDealsOversight({ token }: { token: string }) {
  const [statusFilter, setStatusFilter] = useState("")
  const list = useLiveQuery(useCallback(() => adminListDeals(token), [token]))
  const { data = [], loading, error, refresh: loadDeals } = list
  const stages = [
    { key: "prepare", label: "Prepare agreement", match: (d: AdminDealSummary) => d.status === "negotiating" },
    { key: "release", label: "Awaiting admin", match: (d: AdminDealSummary) => d.status === "pending_signature" && d.awaiting_admin > 0 },
    { key: "sign", label: "Awaiting parties", match: (d: AdminDealSummary) => d.status === "pending_signature" && d.awaiting_parties > 0 },
    { key: "close", label: "Ready to close", match: (d: AdminDealSummary) => d.status === "signed" },
  ]
  const stage = stages.find(item => item.key === statusFilter)
  const deals = stage ? data.filter(stage.match) : data.filter(d => !statusFilter || d.status === statusFilter)

  return (
    <div className="w-full max-w-4xl mx-auto px-4 py-8">
      <div className="flex flex-wrap items-center justify-between gap-4 mb-6">
        <div className="flex items-center gap-3">
          <div className="h-10 w-10 shrink-0 rounded-xl flex items-center justify-center" style={{ background: "hsl(243 75% 65% / 0.15)", color: "hsl(243 75% 65%)" }}>
            <Handshake className="h-5 w-5" />
          </div>
          <div>
            <h2 className="text-xl font-black tracking-tight">Signing queue & deals</h2>
            <p className="text-sm opacity-50">Initiate e-signing, monitor agreements, and finalize patent sales</p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="Filter deals"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="rounded-lg bg-secondary px-3 py-1.5 text-xs font-semibold outline-none border border-white/10"
          >
            <option value="">All deals</option>
            {stages.map(s => <option key={s.key} value={s.key}>{s.label}</option>)}
            <option value="initiated">Initiated</option>
            <option value="negotiating">Negotiating</option>
            <option value="pending_signature">Pending Signature</option>
            <option value="signed">Signed</option>
            <option value="completed">Completed</option>
            <option value="cancelled">Cancelled</option>
          </select>
          <RefreshStatus query={list} />
        </div>
      </div>

      {list.data && <div className="mb-6 grid grid-cols-2 gap-3 sm:grid-cols-4">
        {stages.map(s => (
          <button key={s.key} aria-pressed={s.key === statusFilter}
            className="rounded-2xl border bg-card p-4 text-left hover:border-violet-400 aria-pressed:border-violet-400 aria-pressed:bg-violet-500/15"
            onClick={() => setStatusFilter(s.key === statusFilter ? "" : s.key)}>
            <span className="block text-xs text-slate-300">{s.label}</span>
            <strong className="mt-1 block text-2xl text-violet-300">{data.filter(s.match).length}</strong>
          </button>
        ))}
      </div>}

      {error && (
        <div className="mb-5 flex items-center gap-2 rounded-xl bg-red-500/10 border border-red-500/30 p-4 text-sm text-red-300">
          <AlertCircle className="h-4 w-4 shrink-0" />
          {error}
        </div>
      )}

      {loading ? (
        <div className="flex items-center justify-center gap-3 py-16 opacity-60">
          <Loader2 className="h-5 w-5 animate-spin" />
          Loading deals…
        </div>
      ) : !list.data ? null : deals.length === 0 ? (
        <Card className="glass-card border-0">
          <CardContent className="p-10 text-center text-sm opacity-55">
            No deals found for this filter.
          </CardContent>
        </Card>
      ) : (
        <div className="flex flex-col gap-4">
          {deals.map((deal) => (
            <DealOversightCard key={deal.id} deal={deal} token={token} onUpdated={loadDeals} />
          ))}
        </div>
      )}
    </div>
  )
}

export function AdminPlatformAuditTrail({ token }: { token: string }) {
  const [resourceType, setResourceType] = useState("")
  const [outcome, setOutcome] = useState("")
  const [queryText, setQueryText] = useState("")
  const [exporting, setExporting] = useState(false)
  const audit = useLiveQuery(useCallback(() => adminGetAuditLogs(token, {
    resource_type: resourceType || undefined,
    outcome: outcome || undefined,
    q: queryText.trim() || undefined,
    limit: 150,
  }), [outcome, queryText, resourceType, token]))
  const { data: logs = [], loading, error } = audit

  const handleExportCsv = async () => {
    setExporting(true)
    try {
      const { adminExportAuditLogs } = await import("@/lib/api")
      const blob = await adminExportAuditLogs(token, {
        resource_type: resourceType || undefined,
        outcome: outcome || undefined,
        q: queryText.trim() || undefined,
      })
      const url = URL.createObjectURL(blob)
      const a = document.createElement("a")
      a.href = url
      a.download = "ipx_audit_logs.csv"
      a.click()
      URL.revokeObjectURL(url)
    } finally {
      setExporting(false)
    }
  }

  return (
    <div className="w-full max-w-4xl mx-auto px-4 py-8">
      <div className="flex flex-wrap items-center justify-between gap-4 mb-6">
        <div className="flex items-center gap-3">
          <div className="h-10 w-10 shrink-0 rounded-xl flex items-center justify-center" style={{ background: "hsl(243 75% 65% / 0.15)", color: "hsl(243 75% 65%)" }}>
            <History className="h-5 w-5" />
          </div>
          <div>
            <h2 className="text-xl font-black tracking-tight">Platform Audit Trail</h2>
            <p className="text-sm opacity-50">Immutable event log across auth, patents, deals, documents, analytics, and security</p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="Filter audit events"
            value={resourceType}
            onChange={(e) => setResourceType(e.target.value)}
            className="rounded-lg bg-secondary px-3 py-1.5 text-xs font-semibold outline-none border border-white/10"
          >
            <option value="">All Resource Types</option>
            <option value="user">Auth / User</option>
            <option value="security">Security / Rate Limit</option>
            <option value="patent">Patent</option>
            <option value="deal">Deal</option>
            <option value="document">Document</option>
            <option value="document_request">Document Request</option>
            <option value="esign_request">E-Sign Request</option>
            <option value="analytics">Analytics</option>
          </select>
          <select
            aria-label="Filter outcome"
            value={outcome}
            onChange={(e) => setOutcome(e.target.value)}
            className="rounded-lg bg-secondary px-3 py-1.5 text-xs font-semibold outline-none border border-white/10"
          >
            <option value="">All Outcomes</option>
            <option value="success">Success</option>
            <option value="failure">Failure / Blocked</option>
          </select>
          <input
            type="search"
            value={queryText}
            onChange={(e) => setQueryText(e.target.value)}
            placeholder="Search detail…"
            className="rounded-lg bg-background/60 px-3 py-1.5 text-xs outline-none border border-white/10"
          />
          <Button variant="outline" size="sm" onClick={() => void handleExportCsv()} disabled={exporting}>
            Export CSV
          </Button>
          <RefreshStatus query={audit} />
        </div>
      </div>

      {error && (
        <div className="mb-5 flex items-center gap-2 rounded-xl bg-red-500/10 border border-red-500/30 p-4 text-sm text-red-300">
          <AlertCircle className="h-4 w-4 shrink-0" />
          {error}
        </div>
      )}

      {loading ? (
        <div className="flex items-center justify-center gap-3 py-16 opacity-60">
          <Loader2 className="h-5 w-5 animate-spin" />
          Loading audit logs…
        </div>
      ) : (
        <AuditTimeline logs={logs} />
      )}
    </div>
  )
}
