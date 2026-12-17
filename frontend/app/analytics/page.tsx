"use client"

import React, { useCallback, useState } from "react"
import Link from "next/link"
import {
  Activity,
  AlertCircle,
  ArrowLeft,
  Bot,
  Loader2,
  Send,
  Shield,
  Sparkles,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { AuditTimeline } from "@/components/deals/audit-timeline"
import { useAuth } from "@/contexts/auth-context"
import {
  askAnalyticsPrompt,
  getAnalyticsOverview,
  getMyActivity,
  getMySessions,
  logoutAllSessions,
  type AnalyticsAskResponse,
} from "@/lib/api"
import { localTime, useLiveQuery } from "@/lib/use-live-query"

export default function AnalyticsAndActivityPage() {
  const { user, isAuthenticated, signOut } = useAuth()
  const token = user?.access_token ?? ""

  const [prompt, setPrompt] = useState("")
  const [askLoading, setAskLoading] = useState(false)
  const [askError, setAskError] = useState<string | null>(null)
  const [askResult, setAskResult] = useState<AnalyticsAskResponse | null>(null)

  const [activityFilter, setActivityFilter] = useState("")
  const [activityQuery, setActivityQuery] = useState("")
  const [revokingAll, setRevokingAll] = useState(false)

  const overview = useLiveQuery(
    useCallback(() => getAnalyticsOverview(token), [token]),
    Boolean(token),
  )
  const activity = useLiveQuery(
    useCallback(
      () =>
        getMyActivity(token, {
          resource_type: activityFilter || undefined,
          q: activityQuery.trim() || undefined,
          limit: 60,
        }),
      [activityFilter, activityQuery, token],
    ),
    Boolean(token),
  )
  const sessions = useLiveQuery(
    useCallback(() => getMySessions(token), [token]),
    Boolean(token),
  )

  const runPrompt = async (text: string) => {
    const clean = text.trim()
    if (!token || clean.length < 3) return
    setPrompt(clean)
    setAskLoading(true)
    setAskError(null)
    try {
      const res = await askAnalyticsPrompt(clean, token)
      setAskResult(res)
    } catch (err) {
      setAskError(err instanceof Error ? err.message : "Failed to run analytics prompt.")
    } finally {
      setAskLoading(false)
    }
  }

  const handleRevokeAll = async () => {
    if (!token) return
    if (!window.confirm("Sign out all active sessions for your account?")) return
    setRevokingAll(true)
    try {
      await logoutAllSessions(token)
      signOut()
    } finally {
      setRevokingAll(false)
    }
  }

  if (!isAuthenticated || !user) {
    return (
      <main className="min-h-screen violet-gradient-bg flex items-center justify-center p-4">
        <Card className="glass-card border-0 max-w-md w-full">
          <CardContent className="p-10 text-center">
            <p className="text-sm opacity-60">Sign in to view analytics and activity.</p>
            <Button asChild className="mt-4">
              <Link href="/">Go to sign in</Link>
            </Button>
          </CardContent>
        </Card>
      </main>
    )
  }

  const homeHref =
    user.role === "admin" ? "/admin" : user.role === "innovator" ? "/patents" : "/browse"
  const metrics = askResult?.metrics ?? overview.data

  return (
    <main className="min-h-screen violet-gradient-bg">
      <div className="mx-auto max-w-5xl px-4 py-8 sm:px-6 flex flex-col gap-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <Link href={homeHref} className="inline-flex items-center gap-2 text-sm opacity-65 hover:opacity-100">
            <ArrowLeft className="h-4 w-4" />
            Back to dashboard
          </Link>
          <span className="rounded-full bg-primary/15 px-3 py-1 text-xs font-semibold capitalize text-primary">
            {user.role} workspace
          </span>
        </div>

        {/* Metrics Summary */}
        {metrics && (
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
            <div className="rounded-2xl border bg-card p-4">
              <span className="text-xs opacity-60">Active Patents</span>
              <strong className="mt-1 block text-2xl text-violet-300">
                {metrics.patents.total_active}
              </strong>
              <span className="text-[11px] opacity-45">
                {metrics.patents.with_ai_summary} AI summarized
              </span>
            </div>
            <div className="rounded-2xl border bg-card p-4">
              <span className="text-xs opacity-60">Deals</span>
              <strong className="mt-1 block text-2xl text-emerald-300">
                {metrics.deals.total}
              </strong>
              <span className="text-[11px] opacity-45">
                {metrics.deals.pending_doc_requests} pending doc reqs
              </span>
            </div>
            <div className="rounded-2xl border bg-card p-4">
              <span className="text-xs opacity-60">Searches Recorded</span>
              <strong className="mt-1 block text-2xl text-sky-300">
                {metrics.search.total_recorded}
              </strong>
              <span className="text-[11px] opacity-45">
                {metrics.deals.expired_documents} expired docs
              </span>
            </div>
            <div className="rounded-2xl border bg-card p-4">
              <span className="text-xs opacity-60">Activity (24h)</span>
              <strong className="mt-1 block text-2xl text-amber-300">
                {metrics.security_and_activity.events_24h}
              </strong>
              <span className="text-[11px] opacity-45">
                {metrics.security_and_activity.failures_24h} failures / blocks
              </span>
            </div>
          </div>
        )}

        {/* AI Analytics Prompt Workbench */}
        <Card className="glass-card border-0">
          <CardContent className="p-6 flex flex-col gap-4">
            <div className="flex items-center gap-2.5">
              <Sparkles className="h-5 w-5 text-primary" />
              <div>
                <h1 className="text-lg font-bold">Analytics Prompts</h1>
                <p className="text-xs opacity-55">
                  Ask questions grounded on live patent, search, deal, and security telemetry.
                </p>
              </div>
            </div>

            {metrics?.suggested_prompts && (
              <div className="flex flex-wrap gap-2">
                {metrics.suggested_prompts.map((item) => (
                  <button
                    key={item}
                    type="button"
                    onClick={() => void runPrompt(item)}
                    className="rounded-full border border-primary/25 bg-primary/10 px-3 py-1.5 text-xs text-primary hover:bg-primary/20 transition text-left"
                  >
                    {item}
                  </button>
                ))}
              </div>
            )}

            <form
              onSubmit={(e) => {
                e.preventDefault()
                void runPrompt(prompt)
              }}
              className="flex flex-col sm:flex-row gap-2.5"
            >
              <input
                type="text"
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
                placeholder="Ask an analytics question (e.g., Where are my deal or NDA bottlenecks?)…"
                className="flex-1 rounded-xl bg-background/60 px-4 py-2.5 text-sm outline-none border border-white/10 focus:border-primary/60"
              />
              <Button type="submit" disabled={askLoading || prompt.trim().length < 3}>
                {askLoading ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Send className="mr-2 h-4 w-4" />}
                Analyze
              </Button>
            </form>

            {askError && (
              <div className="flex items-center gap-2 rounded-xl bg-red-500/10 border border-red-500/30 p-3 text-xs text-red-300">
                <AlertCircle className="h-4 w-4 shrink-0" />
                {askError}
              </div>
            )}

            {askResult && (
              <div className="rounded-xl bg-secondary/45 border border-primary/25 p-4 flex flex-col gap-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-primary">
                    <Bot className="h-4 w-4" />
                    {askResult.engine === "openai" ? "GPT-4o-mini Analyst" : "Live SQL Analyst"}
                  </span>
                </div>
                <p className="text-sm leading-relaxed">{askResult.answer}</p>
                {askResult.highlights.length > 0 && (
                  <ul className="list-disc pl-5 text-xs opacity-75 flex flex-col gap-1">
                    {askResult.highlights.map((h) => (
                      <li key={h}>{h}</li>
                    ))}
                  </ul>
                )}
              </div>
            )}
          </CardContent>
        </Card>

        {/* Active Sessions (Security Hardening) */}
        <Card className="glass-card border-0">
          <CardContent className="p-6 flex flex-col gap-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-2.5">
                <Shield className="h-5 w-5 text-primary" />
                <div>
                  <h2 className="font-bold text-base">Active Sessions</h2>
                  <p className="text-xs opacity-55">
                    Rotated JWT refresh token sessions currently valid for your account.
                  </p>
                </div>
              </div>
              <Button
                variant="outline"
                size="sm"
                onClick={handleRevokeAll}
                disabled={revokingAll}
                className="border-red-500/30 text-red-300 hover:bg-red-500/10"
              >
                {revokingAll ? "Revoking…" : "Sign out all sessions"}
              </Button>
            </div>
            {sessions.data?.length ? (
              <div className="flex flex-col gap-2">
                {sessions.data.map((sess) => (
                  <div
                    key={sess.id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-secondary/40 px-4 py-2.5 text-xs"
                  >
                    <span className="truncate max-w-md opacity-80">
                      {sess.user_agent || "Unknown client"} · IP {sess.ip_address || "n/a"}
                    </span>
                    <span className="opacity-50">
                      Issued {localTime(sess.created_at)} · Expires {localTime(sess.expires_at)}
                    </span>
                  </div>
                ))}
              </div>
            ) : (
              <p className="text-xs opacity-50">No active refresh sessions recorded.</p>
            )}
          </CardContent>
        </Card>

        {/* Cross-Cutting Activity Log */}
        <Card className="glass-card border-0">
          <CardContent className="p-6 flex flex-col gap-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-2.5">
                <Activity className="h-5 w-5 text-primary" />
                <div>
                  <h2 className="font-bold text-base">My Activity Log</h2>
                  <p className="text-xs opacity-55">
                    Cross-cutting record across your patents, deals, document downloads, and logins.
                  </p>
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <select
                  aria-label="Filter activity by resource"
                  value={activityFilter}
                  onChange={(e) => setActivityFilter(e.target.value)}
                  className="rounded-lg bg-secondary px-3 py-1.5 text-xs font-semibold outline-none border border-white/10"
                >
                  <option value="">All Resources</option>
                  <option value="patent">Patent</option>
                  <option value="deal">Deal</option>
                  <option value="document">Document</option>
                  <option value="document_request">Document Request</option>
                  <option value="esign_request">E-Sign Request</option>
                  <option value="user">Auth / Security</option>
                  <option value="analytics">Analytics</option>
                </select>
                <input
                  type="search"
                  value={activityQuery}
                  onChange={(e) => setActivityQuery(e.target.value)}
                  placeholder="Search detail…"
                  className="rounded-lg bg-background/60 px-3 py-1.5 text-xs outline-none border border-white/10"
                />
              </div>
            </div>
            {activity.loading ? (
              <div className="flex items-center gap-2 text-xs opacity-55 py-6">
                <Loader2 className="h-4 w-4 animate-spin" /> Loading activity…
              </div>
            ) : (
              <AuditTimeline logs={activity.data ?? []} emptyText="No matching activity entries." />
            )}
          </CardContent>
        </Card>
      </div>
    </main>
  )
}
