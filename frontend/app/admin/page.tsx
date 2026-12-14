"use client"

import { useSearchParams } from "next/navigation"
import React, { Suspense } from "react"
import Link from "next/link"
import { Handshake, History, Shield } from "lucide-react"
import { useAuth } from "@/contexts/auth-context"
import { Button } from "@/components/ui/button"
import AdminVerificationQueue from "@/components/patents/admin-verification-queue"
import {
  AdminDealsOversight,
  AdminPlatformAuditTrail,
} from "@/components/patents/admin-deals-oversight"

type AdminTab = "patents" | "deals" | "audit"

export default function AdminPage() {
  return <Suspense fallback={<p role="status">Loading dashboard…</p>}><AdminDashboard /></Suspense>
}

function AdminDashboard() {
  const { user, isAuthenticated } = useAuth()
  const tab = useSearchParams().get("tab") || "patents"

  if (!isAuthenticated || !user) {
    return (
      <div className="min-h-screen violet-gradient-bg flex items-center justify-center p-4">
        <div className="text-center">
          <p className="text-lg font-bold opacity-60">Please sign in to access this page.</p>
          <Button asChild className="mt-4">
            <Link href="/">Go to sign in</Link>
          </Button>
        </div>
      </div>
    )
  }

  if (user.role !== "admin") {
    return (
      <div className="min-h-screen violet-gradient-bg flex items-center justify-center p-4">
        <div
          className="rounded-2xl p-8 text-center max-w-sm"
          style={{ background: "hsl(222 18% 10%)", border: "1px solid hsl(0 84% 60%/0.3)" }}
        >
          <div
            className="h-16 w-16 rounded-2xl flex items-center justify-center mx-auto mb-4"
            style={{ background: "hsl(0 84% 60%/0.1)", color: "hsl(0 84% 60%)" }}
          >
            <svg className="h-8 w-8" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z" />
            </svg>
          </div>
          <p className="text-base font-bold mb-2" style={{ color: "hsl(210 40% 98%)" }}>Access Restricted</p>
          <p className="text-sm opacity-50">This page is only accessible to administrators.</p>
        </div>
      </div>
    )
  }

  const tabs: { key: AdminTab; label: string; icon: React.ReactNode }[] = [
    { key: "patents", label: "Verification", icon: <Shield className="h-4 w-4" /> },
    { key: "deals", label: "Signing", icon: <Handshake className="h-4 w-4" /> },
    { key: "audit", label: "Audit trail", icon: <History className="h-4 w-4" /> },
  ]

  return (
    <div className="min-h-screen violet-gradient-bg">
      <div className="mx-auto max-w-4xl px-4 pt-5">
        <div className="grid grid-cols-3 gap-2 sm:flex">
          {tabs.map((item) => {
            const active = item.key === tab || (item.key === "patents" && !["deals", "audit"].includes(tab))
            return (
              <Link
                key={item.key}
                aria-current={active ? "page" : undefined}
                href={item.key === "patents" ? "/admin" : `/admin?tab=${item.key}`}
                className="inline-flex flex-col items-center justify-center gap-1.5 rounded-xl px-1 py-2.5 sm:flex-row sm:px-4 text-xs font-semibold transition-all"
                style={{
                  background: active ? "hsl(243 75% 65% / 0.18)" : "hsl(222 18% 10%)",
                  color: active ? "hsl(243 75% 78%)" : "hsl(215 20% 60%)",
                  border: `1px solid ${active ? "hsl(243 75% 65% / 0.45)" : "hsl(222 16% 18%)"}`,
                }}
              >
                {item.icon}
                {item.label}
              </Link>
            )
          })}
        </div>
      </div>

      {tab !== "deals" && tab !== "audit" && <AdminVerificationQueue token={user.access_token} />}
      {tab === "deals" && <AdminDealsOversight token={user.access_token} />}
      {tab === "audit" && <AdminPlatformAuditTrail token={user.access_token} />}
    </div>
  )
}
