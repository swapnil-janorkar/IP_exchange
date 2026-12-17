"use client"

import { useLiveQuery } from "@/lib/use-live-query"
import { Suspense, useCallback, useRef, useState } from "react"
import Link from "next/link"
import { useParams } from "next/navigation"
import {
  Activity,
  AlertCircle,
  ArrowLeft,
  CheckCircle2,
  Clock,
  Download,
  FilePlus2,
  FileText,
  History,
  Link2,
  Loader2,
  PenTool,
  RefreshCw,
  RotateCcw,
  Send,
  ShieldCheck,
  Trash2,
  Upload,
  XCircle,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { AuditTimeline } from "@/components/deals/audit-timeline"
import { useAuth } from "@/contexts/auth-context"
import {
  cancelDeal,
  createDocumentRequest,
  createDocumentShareLink,
  downloadDealDocument,
  getDeal,
  getDealAuditLogs,
  getDealDocuments,
  getDealESignRequests,
  getDeletedDealDocuments,
  getDocumentRequests,
  rejectESignRequest,
  resolveShareUrl,
  respondToDocumentRequest,
  restoreDealDocument,
  signDealNda,
  signESignRequest,
  softDeleteDealDocument,
  updateDealDocumentAccess,
  uploadDealDocument,
  uploadDealNda,
  type DealDocType,
  type DealDocument,
  type DocumentRequestItem,
} from "@/lib/api"

const DEAL_STEPS = [
  { key: "initiated", label: "Initiated" },
  { key: "negotiating", label: "NDA Complete" },
  { key: "pending_signature", label: "E-Sign Active" },
  { key: "signed", label: "Signed" },
  { key: "completed", label: "Completed · Sold" },
]

const SHARE_DOC_TYPES: { value: Exclude<DealDocType, "nda">; label: string }[] = [
  { value: "assignment", label: "Assignment Agreement" },
  { value: "license", label: "License Agreement" },
  { value: "work_product", label: "Technical / Work Product" },
  { value: "patent_proof", label: "Patent Filing Proof" },
  { value: "other", label: "Other Supporting Document" },
]

function formatBytes(bytes: number) {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
}

export default function DealDetailPage() {
  return (
    <Suspense
      fallback={
        <main className="min-h-screen violet-gradient-bg flex items-center justify-center">
          <div className="flex items-center gap-3 opacity-60">
            <Loader2 className="h-5 w-5 animate-spin" />
            Loading deal…
          </div>
        </main>
      }
    >
      <DealDetailContent />
    </Suspense>
  )
}

function DealDetailContent() {
  const { id } = useParams<{ id: string }>()
  const { user, isAuthenticated } = useAuth()

  const [isWorking, setIsWorking] = useState(false)
  const [actionError, setError] = useState<string | null>(null)
  const [successNotice, setSuccessNotice] = useState<string | null>(null)

  // NDA consent
  const [acceptedNda, setAcceptedNda] = useState(false)
  const ndaFileInput = useRef<HTMLInputElement>(null)

  // Share document after NDA
  const [shareDocType, setShareDocType] = useState<Exclude<DealDocType, "nda">>("assignment")
  const [shareExpiryHours, setShareExpiryHours] = useState<string>("")
  const [shareLinkInfo, setShareLinkInfo] = useState<{ url: string; expiresAt: string } | null>(null)
  const shareFileInput = useRef<HTMLInputElement>(null)

  // Buyer request document form
  const [reqDesc, setReqDesc] = useState("")
  const [reqDocType, setReqDocType] = useState<DealDocType | "">("")

  // Seller fulfill / decline state keyed by request ID
  const [selectedExistingDoc, setSelectedExistingDoc] = useState<Record<number, string>>({})
  const [declineReasons, setDeclineReasons] = useState<Record<number, string>>({})
  const [fulfillDocType, setFulfillDocType] = useState<Record<number, Exclude<DealDocType, "nda">>>({})
  const fulfillFileRefs = useRef<Record<number, HTMLInputElement | null>>({})

  // E-sign consent + reject inputs keyed by esign ID
  const [esignConsent, setEsignConsent] = useState<Record<number, boolean>>({})
  const [esignRejectOpen, setEsignRejectOpen] = useState<Record<number, boolean>>({})
  const [esignRejectReason, setEsignRejectReason] = useState<Record<number, string>>({})

  const dealId = Number(id)
  const invalidDealId = !Number.isInteger(dealId) || dealId <= 0

  const token = user?.access_token ?? ""
  const query = useLiveQuery(useCallback(() => Promise.all([
    getDeal(dealId, token),
    getDealDocuments(dealId, token),
    getDocumentRequests(dealId, token),
    getDealESignRequests(dealId, token),
    getDealAuditLogs(dealId, token),
  ]), [dealId, token]), !!user && !invalidDealId)
  const [deal, documents = [], docRequests = [], esignRequests = [], auditLogs = []] = query.data ?? []
  const { loading: isLoading, refresh: loadDeal } = query
  const error = actionError || query.error

  const docTrash = useLiveQuery(
    useCallback(() => getDeletedDealDocuments(dealId, token), [dealId, token]),
    Boolean(user && !invalidDealId && deal && (user.role === "admin" || user.id === deal.seller_id)),
  )

  const handleUploadNda = async (file?: File) => {
    if (!file || !user || !deal) return
    setIsWorking(true)
    setError(null)
    setSuccessNotice(null)
    try {
      await uploadDealNda(deal.id, file, user.access_token)
      setSuccessNotice("NDA uploaded. Both parties can now review and sign.")
      await loadDeal()
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not upload the NDA.")
    } finally {
      setIsWorking(false)
    }
  }

  const handleSignNda = async () => {
    if (!user || !deal) return
    setIsWorking(true)
    setError(null)
    setSuccessNotice(null)
    try {
      await signDealNda(deal.id, user.access_token)
      setAcceptedNda(false)
      setSuccessNotice("NDA signature recorded.")
      await loadDeal()
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not sign the NDA.")
    } finally {
      setIsWorking(false)
    }
  }

  const handleDownload = async (document: DealDocument) => {
    if (!user || !deal) return
    setError(null)
    try {
      const blob = await downloadDealDocument(deal.id, document.id, user.access_token)
      const url = URL.createObjectURL(blob)
      const anchor = window.document.createElement("a")
      anchor.href = url
      anchor.download = document.file_name
      anchor.click()
      URL.revokeObjectURL(url)
      // Refresh audit logs so download event appears
      await loadDeal()
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not download the document.")
    }
  }

  const handleShareDoc = async (file?: File) => {
    if (!file || !user || !deal) return
    setIsWorking(true)
    setError(null)
    setSuccessNotice(null)
    try {
      const hours = shareExpiryHours ? Number(shareExpiryHours) : null
      await uploadDealDocument(deal.id, file, shareDocType, user.access_token, hours)
      setSuccessNotice(`Shared "${file.name}" (${shareDocType.replaceAll("_", " ")}).`)
      await loadDeal()
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not upload deal document.")
    } finally {
      setIsWorking(false)
    }
  }

  const handleSetDocExpiry = async (docId: number, hours: number | null) => {
    if (!user || !deal) return
    setIsWorking(true)
    setError(null)
    try {
      await updateDealDocumentAccess(deal.id, docId, hours, user.access_token)
      setSuccessNotice(hours ? `Document access set to expire in ${hours}h.` : "Document access expiry removed.")
      await loadDeal()
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not update expiry.")
    } finally {
      setIsWorking(false)
    }
  }

  const handleCreateShareLink = async (docId: number) => {
    if (!user || !deal) return
    setIsWorking(true)
    setError(null)
    try {
      const res = await createDocumentShareLink(deal.id, docId, 15, user.access_token)
      const fullUrl = resolveShareUrl(res.share_url)
      setShareLinkInfo({ url: fullUrl, expiresAt: res.expires_at })
      await navigator.clipboard?.writeText(fullUrl).catch(() => {})
      setSuccessNotice("15-minute signed share link generated (and copied if clipboard is available).")
      await loadDeal()
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not create share link.")
    } finally {
      setIsWorking(false)
    }
  }

  const handleSoftDeleteDoc = async (docId: number) => {
    if (!user || !deal) return
    setIsWorking(true)
    setError(null)
    try {
      await softDeleteDealDocument(deal.id, docId, user.access_token)
      setSuccessNotice("Document moved to trash (recoverable).")
      await Promise.all([loadDeal(), docTrash.refresh()])
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not move document to trash.")
    } finally {
      setIsWorking(false)
    }
  }

  const handleRestoreDoc = async (docId: number) => {
    if (!user || !deal) return
    setIsWorking(true)
    setError(null)
    try {
      await restoreDealDocument(deal.id, docId, user.access_token)
      setSuccessNotice("Document restored from trash.")
      await Promise.all([loadDeal(), docTrash.refresh()])
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not restore document.")
    } finally {
      setIsWorking(false)
    }
  }

  const handleCreateDocRequest = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!user || !deal || reqDesc.trim().length < 5) return
    setIsWorking(true)
    setError(null)
    setSuccessNotice(null)
    try {
      await createDocumentRequest(
        deal.id,
        {
          description: reqDesc.trim(),
          requested_doc_type: reqDocType || null,
        },
        user.access_token,
      )
      setReqDesc("")
      setReqDocType("")
      setSuccessNotice("Document request sent to the patent owner.")
      await loadDeal()
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not submit document request.")
    } finally {
      setIsWorking(false)
    }
  }

  const handleUploadAndFulfill = async (req: DocumentRequestItem, file?: File) => {
    if (!file || !user || !deal) return
    setIsWorking(true)
    setError(null)
    setSuccessNotice(null)
    try {
      const chosenType =
        fulfillDocType[req.id] ??
        (req.requested_doc_type && req.requested_doc_type !== "nda"
          ? req.requested_doc_type
          : "other")
      const uploaded = await uploadDealDocument(deal.id, file, chosenType, user.access_token)
      await respondToDocumentRequest(
        deal.id,
        req.id,
        { action: "approve", fulfilled_document_id: uploaded.id },
        user.access_token,
      )
      setSuccessNotice(`Uploaded "${uploaded.file_name}" and fulfilled request #${req.id}.`)
      await loadDeal()
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not upload and fulfill request.")
    } finally {
      setIsWorking(false)
    }
  }

  const handleFulfillWithExisting = async (req: DocumentRequestItem) => {
    if (!user || !deal) return
    const docId = Number(selectedExistingDoc[req.id])
    if (!docId) return
    setIsWorking(true)
    setError(null)
    setSuccessNotice(null)
    try {
      await respondToDocumentRequest(
        deal.id,
        req.id,
        { action: "approve", fulfilled_document_id: docId },
        user.access_token,
      )
      setSuccessNotice(`Approved request #${req.id}.`)
      await loadDeal()
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not fulfill request.")
    } finally {
      setIsWorking(false)
    }
  }

  const handleDeclineRequest = async (req: DocumentRequestItem) => {
    if (!user || !deal) return
    setIsWorking(true)
    setError(null)
    setSuccessNotice(null)
    try {
      await respondToDocumentRequest(
        deal.id,
        req.id,
        { action: "decline", declined_reason: declineReasons[req.id]?.trim() || undefined },
        user.access_token,
      )
      setSuccessNotice(`Declined request #${req.id}.`)
      await loadDeal()
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not decline request.")
    } finally {
      setIsWorking(false)
    }
  }

  const handleSignEsign = async (esignId: number) => {
    if (!user) return
    setIsWorking(true)
    setError(null)
    setSuccessNotice(null)
    try {
      const updated = await signESignRequest(esignId, user.access_token)
      setEsignConsent((prev) => ({ ...prev, [esignId]: false }))
      setSuccessNotice(
        updated.status === "completed"
          ? "Both parties have signed! Deal is now SIGNED and ready for admin completion."
          : "Your e-signature has been recorded.",
      )
      await loadDeal()
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not sign document.")
    } finally {
      setIsWorking(false)
    }
  }

  const handleRejectEsign = async (esignId: number) => {
    if (!user) return
    const reason = (esignRejectReason[esignId] ?? "").trim()
    if (reason.length < 3) {
      setError("Please provide at least 3 characters explaining why you declined signing.")
      return
    }
    setIsWorking(true)
    setError(null)
    setSuccessNotice(null)
    try {
      await rejectESignRequest(esignId, reason, user.access_token)
      setEsignRejectOpen((prev) => ({ ...prev, [esignId]: false }))
      setEsignRejectReason((prev) => ({ ...prev, [esignId]: "" }))
      setSuccessNotice("E-signature decline recorded for admin review.")
      await loadDeal()
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not decline e-sign.")
    } finally {
      setIsWorking(false)
    }
  }

  const handleCancelDeal = async () => {
    if (!user || !deal) return
    setIsWorking(true)
    setError(null)
    try {
      await cancelDeal(deal.id, user.access_token)
      setSuccessNotice("Deal cancelled.")
      await loadDeal()
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not cancel deal.")
    } finally {
      setIsWorking(false)
    }
  }

  if (!isAuthenticated || !user) {
    return (
      <main className="min-h-screen violet-gradient-bg flex items-center justify-center p-4">
        <Card className="glass-card border-0 max-w-md w-full">
          <CardContent className="p-10 text-center">
            <p className="text-sm opacity-60">Sign in to view this deal.</p>
            <Button asChild className="mt-4"><Link href="/">Go to sign in</Link></Button>
          </CardContent>
        </Card>
      </main>
    )
  }

  const isSeller = user.id === deal?.seller_id
  const isBuyer = user.id === deal?.buyer_id
  const isAdmin = user.role === "admin"
  const isParty = isSeller || isBuyer
  const isDealOpen = deal ? deal.status !== "cancelled" && deal.status !== "completed" : false
  const hasSignedNda = deal?.nda_signed_by.includes(user.id) ?? false
  const nonNdaDocuments = documents.filter((d) => d.doc_type !== "nda")
  const activeStepIndex = deal ? DEAL_STEPS.findIndex((s) => s.key === deal.status) : -1

  return (
    <main className="min-h-screen violet-gradient-bg">
      <div className="mx-auto max-w-4xl px-4 py-10 sm:px-6">
        <div className="mb-6 flex items-center justify-between gap-4">
          <Link href={isAdmin ? "/admin?tab=deals" : "/deals"} className="inline-flex items-center gap-2 text-sm opacity-60 hover:opacity-100">
            <ArrowLeft className="h-4 w-4" />
            {isAdmin ? "Admin dashboard" : "My deals"}
          </Link>
          <Button variant="outline" size="sm" onClick={() => void loadDeal()} disabled={isLoading || isWorking}>
            <RefreshCw className={`mr-2 h-3.5 w-3.5 ${isLoading ? "animate-spin" : ""}`} />
            Refresh
          </Button>
        </div>

        {isLoading && !invalidDealId && (
          <div className="flex items-center justify-center gap-3 py-20 opacity-60">
            <Loader2 className="h-5 w-5 animate-spin" />
            Loading deal…
          </div>
        )}

        {(invalidDealId || error) && (
          <Card className="glass-card mb-5 border-0">
            <CardContent role="alert" className="flex items-center gap-3 p-5 text-sm text-red-400">
              <AlertCircle className="h-4 w-4 shrink-0" />
              {invalidDealId ? "Invalid deal ID." : error}
            </CardContent>
          </Card>
        )}

        {successNotice && (
          <Card className="glass-card mb-5 border-0">
            <CardContent className="flex items-center gap-3 p-4 text-sm text-emerald-300">
              <CheckCircle2 className="h-4 w-4 shrink-0" />
              {successNotice}
            </CardContent>
          </Card>
        )}

        {!isLoading && deal && (
          <div className="flex flex-col gap-5">
            {/* Header & Deal State Stepper */}
            <Card className="glass-card border-0">
              <CardContent className="p-6 sm:p-8">
                <div className="flex flex-wrap items-start justify-between gap-4">
                  <div>
                    <p className="text-xs font-semibold uppercase tracking-[0.2em] opacity-40">
                      Deal #{deal.id} · Patent #{deal.patent_id}
                    </p>
                    <h1 className="mt-2 text-2xl font-black tracking-tight sm:text-3xl">
                      {deal.patent_title}
                    </h1>
                    <div className="mt-3 flex flex-wrap gap-3 text-sm opacity-65">
                      <span className="capitalize font-semibold">{deal.status.replaceAll("_", " ")}</span>
                      <span>·</span>
                      <span>
                        {deal.nda_complete
                          ? "NDA signed by both parties"
                          : `NDA signatures: ${deal.nda_signed_by.length}/2`}
                      </span>
                      <span>·</span>
                      <span>{isSeller ? "You are Seller" : isBuyer ? "You are Buyer" : "Admin Oversight"}</span>
                    </div>
                  </div>
                  {isDealOpen && (
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={handleCancelDeal}
                      disabled={isWorking}
                      className="border-red-500/30 text-red-400 hover:bg-red-500/10"
                    >
                      <XCircle className="mr-1.5 h-3.5 w-3.5" />
                      Cancel Deal
                    </Button>
                  )}
                </div>

                {deal.status === "cancelled" ? (
                  <div className="mt-5 flex items-center gap-2 rounded-xl bg-red-500/10 border border-red-500/30 px-4 py-3 text-sm text-red-300">
                    <XCircle className="h-4 w-4 shrink-0" />
                    <span>This deal has been cancelled. Document sharing and e-sign are closed.</span>
                  </div>
                ) : (
                  <div className="mt-6 flex flex-wrap items-center gap-2">
                    {DEAL_STEPS.map((step, idx) => {
                      const active = step.key === deal.status
                      const done = activeStepIndex > idx || deal.status === "completed"
                      return (
                        <div key={step.key} className="flex items-center gap-2">
                          <span
                            className="inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-semibold"
                            style={{
                              background: active
                                ? "hsl(243 75% 65% / 0.2)"
                                : done
                                  ? "hsl(142 71% 55% / 0.14)"
                                  : "hsl(222 16% 16%)",
                              color: active
                                ? "hsl(243 75% 78%)"
                                : done
                                  ? "hsl(142 71% 65%)"
                                  : "hsl(215 20% 55%)",
                              border: `1px solid ${
                                active
                                  ? "hsl(243 75% 65% / 0.45)"
                                  : done
                                    ? "hsl(142 71% 55% / 0.35)"
                                    : "hsl(222 16% 24%)"
                              }`,
                            }}
                          >
                            {done && !active && <CheckCircle2 className="h-3 w-3" />}
                            {step.label}
                          </span>
                          {idx < DEAL_STEPS.length - 1 && <span className="text-xs opacity-25">→</span>}
                        </div>
                      )
                    })}
                  </div>
                )}

                {deal.status === "completed" && (
                  <div className="mt-5 flex items-center gap-3 rounded-xl bg-emerald-500/15 border border-emerald-500/35 px-4 py-3 text-sm text-emerald-200">
                    <ShieldCheck className="h-5 w-5 shrink-0 text-emerald-400" />
                    <span>
                      Deal completed and overseen by Admin. The patent has been marked <strong>Sold</strong> and removed from public search.
                    </span>
                  </div>
                )}
              </CardContent>
            </Card>

            {/* Step 1: Mutual NDA */}
            <Card className="glass-card border-0">
              <CardContent className="p-6 sm:p-8">
                <div className="flex items-start justify-between gap-3">
                  <div className="flex items-start gap-3">
                    <FileText className="mt-0.5 h-5 w-5 shrink-0 text-primary" />
                    <div>
                      <h2 className="font-bold">1. Mutual NDA</h2>
                      <p className="mt-1 text-sm opacity-55">
                        The patent owner uploads the NDA. Both parties must review and sign before confidential documents or requests unlock.
                      </p>
                    </div>
                  </div>
                  {deal.nda_complete && (
                    <span className="shrink-0 rounded-full bg-emerald-500/15 px-3 py-1 text-xs font-semibold text-emerald-300">
                      NDA Complete
                    </span>
                  )}
                </div>

                {!deal.nda_document && (isSeller || isAdmin) && isDealOpen && (
                  <div className="mt-5 rounded-xl border border-dashed border-primary/40 p-5">
                    <p className="text-sm font-semibold">Upload the approved NDA</p>
                    <p className="mt-1 text-xs opacity-50">Accepted: PDF, DOC, DOCX, or TXT.</p>
                    <input
                      ref={ndaFileInput}
                      type="file"
                      accept=".pdf,.doc,.docx,.txt"
                      className="hidden"
                      onChange={(event) => {
                        const file = event.target.files?.[0]
                        event.target.value = ""
                        void handleUploadNda(file)
                      }}
                    />
                    <Button className="mt-4" onClick={() => ndaFileInput.current?.click()} disabled={isWorking}>
                      {isWorking ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Upload className="mr-2 h-4 w-4" />}
                      Upload NDA
                    </Button>
                  </div>
                )}

                {!deal.nda_document && !isSeller && !isAdmin && (
                  <p className="mt-5 rounded-xl bg-secondary/50 p-4 text-sm opacity-70">
                    Waiting for the patent owner to upload the deal NDA.
                  </p>
                )}

                {deal.nda_document && (
                  <div className="mt-5 flex flex-wrap items-center justify-between gap-3 rounded-xl bg-secondary/50 p-4">
                    <div className="min-w-0">
                      <p className="truncate text-sm font-semibold">{deal.nda_document.file_name}</p>
                      <p className="mt-1 text-xs opacity-50">
                        NDA · {formatBytes(deal.nda_document.size_bytes)} ·{" "}
                        {deal.nda_signed_by.includes(deal.seller_id) ? "Seller signed ✓" : "Seller pending"} ·{" "}
                        {deal.nda_signed_by.includes(deal.buyer_id) ? "Buyer signed ✓" : "Buyer pending"}
                      </p>
                    </div>
                    <Button variant="outline" size="sm" onClick={() => handleDownload(deal.nda_document!)} disabled={isWorking}>
                      <Download className="mr-2 h-4 w-4" />
                      Read NDA
                    </Button>
                  </div>
                )}

                {deal.nda_document && isParty && !hasSignedNda && isDealOpen && (
                  <div className="mt-5">
                    <label className="flex items-start gap-3 text-sm">
                      <input
                        type="checkbox"
                        checked={acceptedNda}
                        onChange={(event) => setAcceptedNda(event.target.checked)}
                        className="mt-1 accent-primary"
                      />
                      <span>I have reviewed the uploaded NDA and agree to sign it on behalf of my account.</span>
                    </label>
                    <Button className="mt-4" onClick={handleSignNda} disabled={!acceptedNda || isWorking}>
                      {isWorking && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                      Sign NDA
                    </Button>
                  </div>
                )}

                {hasSignedNda && !deal.nda_complete && (
                  <p className="mt-5 rounded-xl bg-secondary/50 p-4 text-sm opacity-70">
                    You have signed. The other party must also sign before documents and requests unlock.
                  </p>
                )}
              </CardContent>
            </Card>

            {/* Step 2: Shared Documents (unlocked after NDA) */}
            {deal.nda_complete && (
              <Card className="glass-card border-0">
                <CardContent className="p-6 sm:p-8">
                  <div className="flex flex-wrap items-center justify-between gap-4">
                    <div>
                      <h2 className="font-bold">2. Shared Documents</h2>
                      <p className="mt-1 text-sm opacity-55">
                        Confidential patent and deal documents shared between both NDA-bound parties.
                      </p>
                    </div>
                    <span className="rounded-full bg-emerald-500/15 px-3 py-1 text-xs font-semibold text-emerald-300">
                      Unlocked after NDA
                    </span>
                  </div>

                  <div className="mt-5 flex flex-col gap-2">
                    {documents.map((document) => (
                      <div key={document.id} className="flex flex-wrap items-center justify-between gap-3 rounded-xl bg-secondary/50 p-4">
                        <div className="min-w-0">
                          <div className="flex flex-wrap items-center gap-2">
                            <p className="truncate text-sm font-semibold">{document.file_name}</p>
                            {document.is_expired ? (
                              <span className="rounded-full bg-red-500/15 px-2 py-0.5 text-[11px] font-semibold text-red-300">
                                Access expired
                              </span>
                            ) : document.access_expires_at ? (
                              <span className="rounded-full bg-amber-500/15 px-2 py-0.5 text-[11px] font-semibold text-amber-200">
                                Expires {new Date(document.access_expires_at).toLocaleString()}
                              </span>
                            ) : null}
                          </div>
                          <p className="mt-1 text-xs capitalize opacity-50">
                            {document.doc_type.replaceAll("_", " ")} · {formatBytes(document.size_bytes)} · ID #{document.id}
                          </p>
                        </div>
                        <div className="flex flex-wrap items-center gap-2">
                          <Button
                            variant="outline"
                            size="sm"
                            disabled={Boolean(document.is_expired)}
                            onClick={() => handleDownload(document)}
                          >
                            <Download className="mr-1.5 h-3.5 w-3.5" />
                            {document.is_expired ? "Expired" : "Download"}
                          </Button>
                          {!document.is_expired && (
                            <Button
                              variant="outline"
                              size="sm"
                              disabled={isWorking}
                              onClick={() => void handleCreateShareLink(document.id)}
                              title="Issue 15-minute signed download URL"
                            >
                              <Link2 className="mr-1.5 h-3.5 w-3.5" />
                              15m Link
                            </Button>
                          )}
                          {(isSeller || isAdmin) && document.doc_type !== "nda" && isDealOpen && (
                            <>
                              <Button
                                variant="ghost"
                                size="sm"
                                disabled={isWorking}
                                onClick={() =>
                                  void handleSetDocExpiry(
                                    document.id,
                                    document.access_expires_at ? null : 72,
                                  )
                                }
                              >
                                {document.access_expires_at ? "Remove expiry" : "Set 72h expiry"}
                              </Button>
                              {document.doc_type !== "patent_proof" && (
                                <Button
                                  variant="ghost"
                                  size="sm"
                                  disabled={isWorking}
                                  onClick={() => void handleSoftDeleteDoc(document.id)}
                                  className="text-red-400 hover:bg-red-500/10"
                                  title="Move document to trash"
                                >
                                  <Trash2 className="h-3.5 w-3.5" />
                                </Button>
                              )}
                            </>
                          )}
                        </div>
                      </div>
                    ))}
                    {documents.length === 0 && (
                      <p className="py-4 text-sm opacity-50">No patent or deal documents shared yet.</p>
                    )}
                  </div>

                  {shareLinkInfo && (
                    <div className="mt-3 rounded-xl bg-primary/10 border border-primary/25 p-3 text-xs flex flex-wrap items-center justify-between gap-2">
                      <span className="truncate max-w-xl font-mono">
                        Timed link (expires {new Date(shareLinkInfo.expiresAt).toLocaleTimeString()}): {shareLinkInfo.url}
                      </span>
                      <a href={shareLinkInfo.url} target="_blank" rel="noopener noreferrer" className="text-primary underline font-semibold">
                        Open
                      </a>
                    </div>
                  )}

                  {isDealOpen && (
                    <div className="mt-6 rounded-xl border border-dashed border-primary/35 p-4">
                      <p className="text-sm font-semibold flex items-center gap-2">
                        <FilePlus2 className="h-4 w-4 text-primary" />
                        Share a Document on This Deal
                      </p>
                      <p className="mt-1 text-xs opacity-50">
                        Upload assignment agreements, licenses, technical specs, or supporting materials (audit-logged).
                      </p>
                      <div className="mt-3 flex flex-wrap items-center gap-3">
                        <select
                          value={shareDocType}
                          onChange={(e) => setShareDocType(e.target.value as Exclude<DealDocType, "nda">)}
                          className="rounded-lg bg-secondary px-3 py-2 text-xs font-medium outline-none border border-white/10"
                        >
                          {SHARE_DOC_TYPES.map((opt) => (
                            <option key={opt.value} value={opt.value}>
                              {opt.label}
                            </option>
                          ))}
                        </select>
                        <select
                          aria-label="Document access expiry"
                          value={shareExpiryHours}
                          onChange={(e) => setShareExpiryHours(e.target.value)}
                          className="rounded-lg bg-secondary px-3 py-2 text-xs font-medium outline-none border border-white/10"
                        >
                          <option value="">No expiry</option>
                          <option value="24">Expires in 24h</option>
                          <option value="72">Expires in 72h</option>
                          <option value="168">Expires in 7 days</option>
                        </select>
                        <input
                          ref={shareFileInput}
                          type="file"
                          accept=".pdf,.doc,.docx,.txt,.png,.jpg,.jpeg"
                          className="hidden"
                          onChange={(e) => {
                            const f = e.target.files?.[0]
                            e.target.value = ""
                            void handleShareDoc(f)
                          }}
                        />
                        <Button
                          size="sm"
                          onClick={() => shareFileInput.current?.click()}
                          disabled={isWorking}
                        >
                          {isWorking ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Upload className="mr-2 h-4 w-4" />}
                          Upload & Share
                        </Button>
                      </div>
                    </div>
                  )}

                  {(isSeller || isAdmin) && !!docTrash.data?.length && (
                    <div className="mt-5 rounded-xl bg-secondary/35 border border-white/10 p-4">
                      <p className="text-xs font-semibold uppercase tracking-wider opacity-60 mb-2">
                        Deleted Deal Documents ({docTrash.data.length})
                      </p>
                      <div className="flex flex-col gap-2">
                        {docTrash.data.map((trashed) => (
                          <div key={trashed.id} className="flex items-center justify-between gap-2 text-xs">
                            <span className="truncate opacity-80">#{trashed.id} {trashed.file_name}</span>
                            <Button
                              size="sm"
                              variant="outline"
                              disabled={isWorking}
                              onClick={() => void handleRestoreDoc(trashed.id)}
                            >
                              <RotateCcw className="mr-1.5 h-3 w-3" />
                              Restore
                            </Button>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                </CardContent>
              </Card>
            )}

            {/* Step 3: Document Requests (unlocked after NDA) */}
            {deal.nda_complete && (
              <Card className="glass-card border-0">
                <CardContent className="p-6 sm:p-8">
                  <div className="flex items-start gap-3">
                    <Send className="mt-0.5 h-5 w-5 shrink-0 text-primary" />
                    <div>
                      <h2 className="font-bold">3. Document Requests</h2>
                      <p className="mt-1 text-sm opacity-55">
                        The buyer can formally request specific due-diligence or legal documents. The seller uploads & approves or declines each request.
                      </p>
                    </div>
                  </div>

                  {isBuyer && isDealOpen && (
                    <form onSubmit={handleCreateDocRequest} className="mt-5 flex flex-col gap-3 rounded-xl bg-secondary/40 p-4 border border-white/5">
                      <label className="text-xs font-semibold uppercase tracking-wider opacity-60">
                        New Document Request
                      </label>
                      <textarea
                        value={reqDesc}
                        onChange={(e) => setReqDesc(e.target.value)}
                        rows={2}
                        placeholder="Describe the document you need (e.g., Signed IP Assignment draft, USPTO filing receipt, source benchmark report)…"
                        className="w-full rounded-lg bg-background/60 px-3 py-2 text-sm outline-none border border-white/10 focus:border-primary/60"
                      />
                      <div className="flex flex-wrap items-center justify-between gap-3">
                        <select
                          value={reqDocType}
                          onChange={(e) => setReqDocType(e.target.value as DealDocType | "")}
                          className="rounded-lg bg-secondary px-3 py-2 text-xs font-medium outline-none border border-white/10"
                        >
                          <option value="">Any Document Type</option>
                          {SHARE_DOC_TYPES.map((opt) => (
                            <option key={opt.value} value={opt.value}>
                              {opt.label}
                            </option>
                          ))}
                        </select>
                        <Button type="submit" size="sm" disabled={isWorking || reqDesc.trim().length < 5}>
                          {isWorking ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Send className="mr-2 h-4 w-4" />}
                          Request Document
                        </Button>
                      </div>
                    </form>
                  )}

                  <div className="mt-5 flex flex-col gap-3">
                    {docRequests.length === 0 ? (
                      <p className="text-sm opacity-50">No document requests have been submitted yet.</p>
                    ) : (
                      docRequests.map((req) => (
                        <div
                          key={req.id}
                          className="rounded-xl p-4"
                          style={{
                            background: "hsl(222 16% 12% / 0.7)",
                            border: "1px solid hsl(222 16% 22%)",
                          }}
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex items-center gap-2">
                              <span className="text-xs font-mono opacity-40">Request #{req.id}</span>
                              {req.requested_doc_type && (
                                <span className="rounded-full bg-primary/15 px-2.5 py-0.5 text-xs text-primary capitalize">
                                  {req.requested_doc_type.replaceAll("_", " ")}
                                </span>
                              )}
                            </div>
                            <span
                              className={`rounded-full px-2.5 py-0.5 text-xs font-semibold capitalize ${
                                req.status === "approved"
                                  ? "bg-emerald-500/15 text-emerald-300"
                                  : req.status === "declined"
                                    ? "bg-red-500/15 text-red-300"
                                    : "bg-amber-500/15 text-amber-300"
                              }`}
                            >
                              {req.status}
                            </span>
                          </div>

                          <p className="mt-2 text-sm leading-relaxed opacity-85">{req.description}</p>

                          {req.status === "approved" && req.fulfilled_document && (
                            <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-lg bg-emerald-500/10 border border-emerald-500/25 px-3 py-2">
                              <span className="text-xs text-emerald-200">
                                Fulfilled with: <strong>{req.fulfilled_document.file_name}</strong>
                              </span>
                              <Button
                                variant="outline"
                                size="sm"
                                onClick={() => handleDownload(req.fulfilled_document!)}
                              >
                                <Download className="mr-1.5 h-3.5 w-3.5" />
                                Download
                              </Button>
                            </div>
                          )}

                          {req.status === "declined" && req.declined_reason && (
                            <p className="mt-2 text-xs text-red-300">
                              Declined reason: {req.declined_reason}
                            </p>
                          )}

                          {req.status === "pending" && (isSeller || isAdmin) && isDealOpen && (
                            <div className="mt-4 flex flex-col gap-3 border-t border-white/10 pt-3">
                              <div className="flex flex-wrap items-center gap-2">
                                <select
                                  value={
                                    fulfillDocType[req.id] ??
                                    (req.requested_doc_type && req.requested_doc_type !== "nda"
                                      ? req.requested_doc_type
                                      : "other")
                                  }
                                  onChange={(e) =>
                                    setFulfillDocType((prev) => ({
                                      ...prev,
                                      [req.id]: e.target.value as Exclude<DealDocType, "nda">,
                                    }))
                                  }
                                  className="rounded-lg bg-secondary px-2.5 py-1.5 text-xs outline-none border border-white/10"
                                >
                                  {SHARE_DOC_TYPES.map((opt) => (
                                    <option key={opt.value} value={opt.value}>
                                      {opt.label}
                                    </option>
                                  ))}
                                </select>
                                <input
                                  ref={(el) => {
                                    fulfillFileRefs.current[req.id] = el
                                  }}
                                  type="file"
                                  accept=".pdf,.doc,.docx,.txt,.png,.jpg,.jpeg"
                                  className="hidden"
                                  onChange={(e) => {
                                    const f = e.target.files?.[0]
                                    e.target.value = ""
                                    void handleUploadAndFulfill(req, f)
                                  }}
                                />
                                <Button
                                  size="sm"
                                  onClick={() => fulfillFileRefs.current[req.id]?.click()}
                                  disabled={isWorking}
                                >
                                  <Upload className="mr-1.5 h-3.5 w-3.5" />
                                  Upload & Fulfill
                                </Button>

                                {nonNdaDocuments.length > 0 && (
                                  <>
                                    <select
                                      value={selectedExistingDoc[req.id] ?? ""}
                                      onChange={(e) =>
                                        setSelectedExistingDoc((prev) => ({
                                          ...prev,
                                          [req.id]: e.target.value,
                                        }))
                                      }
                                      className="rounded-lg bg-secondary px-2.5 py-1.5 text-xs outline-none border border-white/10 max-w-[200px]"
                                    >
                                      <option value="">Or link existing doc…</option>
                                      {nonNdaDocuments.map((d) => (
                                        <option key={d.id} value={String(d.id)}>
                                          #{d.id} {d.file_name}
                                        </option>
                                      ))}
                                    </select>
                                    <Button
                                      variant="outline"
                                      size="sm"
                                      onClick={() => void handleFulfillWithExisting(req)}
                                      disabled={!selectedExistingDoc[req.id] || isWorking}
                                    >
                                      Attach
                                    </Button>
                                  </>
                                )}
                              </div>

                              <div className="flex flex-wrap items-center gap-2">
                                <input
                                  type="text"
                                  value={declineReasons[req.id] ?? ""}
                                  onChange={(e) =>
                                    setDeclineReasons((prev) => ({
                                      ...prev,
                                      [req.id]: e.target.value,
                                    }))
                                  }
                                  placeholder="Optional reason if declining…"
                                  className="flex-1 min-w-[200px] rounded-lg bg-background/60 px-3 py-1.5 text-xs outline-none border border-white/10"
                                />
                                <Button
                                  variant="outline"
                                  size="sm"
                                  onClick={() => void handleDeclineRequest(req)}
                                  disabled={isWorking}
                                  className="border-red-500/30 text-red-400 hover:bg-red-500/10"
                                >
                                  Decline
                                </Button>
                              </div>
                            </div>
                          )}
                        </div>
                      ))
                    )}
                  </div>
                </CardContent>
              </Card>
            )}

            {/* Step 4: Admin-Overseen E-Sign */}
            {deal.nda_complete && (
              <Card className="glass-card border-0">
                <CardContent className="p-6 sm:p-8">
                  <div className="flex items-start justify-between gap-3">
                    <div className="flex items-start gap-3">
                      <PenTool className="mt-0.5 h-5 w-5 shrink-0 text-primary" />
                      <div>
                        <h2 className="font-bold">4. Admin-Overseen E-Sign</h2>
                        <p className="mt-1 text-sm opacity-55">
                          An IPX administrator prepares and initiates final agreement e-signing. Once both parties sign, Admin closes the deal and marks the patent Sold.
                        </p>
                      </div>
                    </div>
                    {isAdmin && (
                      <Button asChild size="sm" variant="outline">
                        <Link href="/admin?tab=deals">Manage in Admin</Link>
                      </Button>
                    )}
                  </div>

                  {esignRequests.length === 0 ? (
                    <div className="mt-5 flex items-center gap-3 rounded-xl bg-secondary/40 p-4 text-sm opacity-65">
                      <Clock className="h-4 w-4 shrink-0" />
                      <span>
                        No e-sign request initiated yet. Share your final assignment or license document above so an admin can initiate e-signing.
                      </span>
                    </div>
                  ) : (
                    <div className="mt-5 flex flex-col gap-4">
                      {esignRequests.map((es) => {
                        const targetDoc = documents.find((d) => d.id === es.document_id)
                        const userAlreadySigned = es.signed_by.includes(user.id)
                        const sellerSig = es.signatures.find((s) => s.signer_id === deal.seller_id)
                        const buyerSig = es.signatures.find((s) => s.signer_id === deal.buyer_id)

                        return (
                          <div
                            key={es.id}
                            className="rounded-xl p-5"
                            style={{
                              background: "hsl(222 16% 12% / 0.8)",
                              border: "1px solid hsl(222 16% 24%)",
                            }}
                          >
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div>
                                <p className="text-sm font-bold">
                                  E-Sign #{es.id}: {es.document_name || `Document #${es.document_id}`}
                                </p>
                                <p className="text-xs opacity-50 capitalize mt-0.5">
                                  {es.document_doc_type.replaceAll("_", " ")}
                                </p>
                              </div>
                              <span
                                className={`rounded-full px-3 py-1 text-xs font-semibold capitalize ${
                                  es.status === "completed"
                                    ? "bg-emerald-500/15 text-emerald-300"
                                    : es.status === "pending_parties"
                                      ? "bg-primary/20 text-primary"
                                      : es.status === "cancelled"
                                        ? "bg-red-500/15 text-red-300"
                                        : "bg-amber-500/15 text-amber-300"
                                }`}
                              >
                                {es.status === "pending_admin"
                                  ? "Preparing by Admin"
                                  : es.status.replaceAll("_", " ")}
                              </span>
                            </div>

                            {es.admin_notes && (
                              <p className="mt-3 rounded-lg bg-primary/10 border border-primary/20 px-3 py-2 text-xs opacity-85">
                                <strong>Admin Witness Note:</strong> {es.admin_notes}
                              </p>
                            )}

                            <div className="mt-3 grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                              {[
                                { label: "Seller", sig: sellerSig },
                                { label: "Buyer", sig: buyerSig },
                              ].map(({ label, sig }) => (
                                <div key={label} className="rounded-lg bg-background/50 p-3 text-xs border border-white/5">
                                  <div className="flex items-center justify-between">
                                    <span className="font-semibold">{label}</span>
                                    <span
                                      className={`capitalize font-semibold ${
                                        sig?.status === "signed"
                                          ? "text-emerald-400"
                                          : sig?.status === "rejected"
                                            ? "text-red-400"
                                            : "opacity-50"
                                      }`}
                                    >
                                      {sig?.status ?? "pending"}
                                    </span>
                                  </div>
                                  {sig?.document_hash && (
                                    <p className="mt-1 font-mono text-[11px] opacity-50 truncate">
                                      SHA-256: {sig.document_hash}
                                    </p>
                                  )}
                                  {sig?.rejection_reason && (
                                    <p className="mt-1 text-red-300">Reason: {sig.rejection_reason}</p>
                                  )}
                                </div>
                              ))}
                            </div>

                            {targetDoc && (
                              <div className="mt-3">
                                <Button variant="outline" size="sm" onClick={() => handleDownload(targetDoc)}>
                                  <Download className="mr-1.5 h-3.5 w-3.5" />
                                  Review Agreement
                                </Button>
                              </div>
                            )}

                            {es.status === "pending_parties" && isParty && !userAlreadySigned && isDealOpen && (
                              <div className="mt-4 border-t border-white/10 pt-4">
                                <label className="flex items-start gap-3 text-sm">
                                  <input
                                    type="checkbox"
                                    checked={Boolean(esignConsent[es.id])}
                                    onChange={(e) =>
                                      setEsignConsent((prev) => ({
                                        ...prev,
                                        [es.id]: e.target.checked,
                                      }))
                                    }
                                    className="mt-1 accent-primary"
                                  />
                                  <span>
                                    I have reviewed the agreement under Admin oversight and consent to apply my binding e-signature (SHA-256 recorded).
                                  </span>
                                </label>
                                <div className="mt-3 flex flex-wrap items-center gap-2">
                                  <Button
                                    size="sm"
                                    onClick={() => void handleSignEsign(es.id)}
                                    disabled={!esignConsent[es.id] || isWorking}
                                  >
                                    {isWorking ? <Loader2 className="mr-1.5 h-4 w-4 animate-spin" /> : <PenTool className="mr-1.5 h-4 w-4" />}
                                    Sign Agreement
                                  </Button>
                                  <Button
                                    variant="outline"
                                    size="sm"
                                    onClick={() =>
                                      setEsignRejectOpen((prev) => ({
                                        ...prev,
                                        [es.id]: !prev[es.id],
                                      }))
                                    }
                                    className="border-red-500/30 text-red-400 hover:bg-red-500/10"
                                  >
                                    Decline Signing
                                  </Button>
                                </div>
                                {esignRejectOpen[es.id] && (
                                  <div className="mt-3 flex flex-wrap items-center gap-2">
                                    <input
                                      type="text"
                                      value={esignRejectReason[es.id] ?? ""}
                                      onChange={(e) =>
                                        setEsignRejectReason((prev) => ({
                                          ...prev,
                                          [es.id]: e.target.value,
                                        }))
                                      }
                                      placeholder="Explain reason for declining…"
                                      className="flex-1 min-w-[220px] rounded-lg bg-background/70 px-3 py-1.5 text-xs outline-none border border-white/10"
                                    />
                                    <Button
                                      size="sm"
                                      variant="outline"
                                      onClick={() => void handleRejectEsign(es.id)}
                                      disabled={isWorking}
                                      className="border-red-500/40 text-red-300"
                                    >
                                      Confirm Decline
                                    </Button>
                                  </div>
                                )}
                              </div>
                            )}
                          </div>
                        )
                      })}
                    </div>
                  )}
                </CardContent>
              </Card>
            )}

            {/* Step 5: Audit Trail */}
            <Card className="glass-card border-0">
              <CardContent className="p-6 sm:p-8">
                <div className="mb-4 flex items-center justify-between gap-3">
                  <div className="flex items-center gap-2.5">
                    <History className="h-5 w-5 text-primary" />
                    <div>
                      <h2 className="font-bold">5. Deal Audit Trail</h2>
                      <p className="text-xs opacity-55">
                        Append-only security record of interest, NDA, uploads, downloads, requests, e-signing, and completion.
                      </p>
                    </div>
                  </div>
                  <span className="inline-flex items-center gap-1 text-xs opacity-50">
                    <Activity className="h-3.5 w-3.5" />
                    {auditLogs.length} events
                  </span>
                </div>
                <AuditTimeline logs={auditLogs} />
              </CardContent>
            </Card>
          </div>
        )}
      </div>
    </main>
  )
}
