"use client"

import React, { useState } from "react"
import Link from "next/link"
import { Handshake, History, Shield, LogOut } from "lucide-react"
import { useAuth } from "@/contexts/auth-context"
import { Button } from "@/components/ui/button"
import AdminVerificationQueue from "@/components/patents/admin-verification-queue"
import {
  AdminDealsOversight,
  AdminPlatformAuditTrail,
} from "@/components/patents/admin-deals-oversight"

type AdminTab = "patents" | "deals" | "audit"

export default function AdminPage() {
  const { user, isAuthenticated, signOut } = useAuth()
  const [tab, setTab] = useState<AdminTab>("patents")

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
    { key: "patents", label: "Patent Verification", icon: <Shield className="h-4 w-4" /> },
    { key: "deals", label: "Deals & E-Sign Oversight", icon: <Handshake className="h-4 w-4" /> },
    { key: "audit", label: "Audit Trail", icon: <History className="h-4 w-4" /> },
  ]

  return (
    <div className="min-h-screen violet-gradient-bg">
      <div className="mx-auto max-w-4xl px-4 pt-6 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap gap-2">
          {tabs.map((item) => {
            const active = tab === item.key
            return (
              <button
                key={item.key}
                onClick={() => setTab(item.key)}
                className="inline-flex items-center gap-2 rounded-xl px-4 py-2 text-xs font-semibold transition-all"
                style={{
                  background: active ? "hsl(243 75% 65% / 0.18)" : "hsl(222 18% 10%)",
                  color: active ? "hsl(243 75% 78%)" : "hsl(215 20% 60%)",
                  border: `1px solid ${active ? "hsl(243 75% 65% / 0.45)" : "hsl(222 16% 18%)"}`,
                }}
              >
                {item.icon}
                {item.label}
              </button>
            )
          })}
        </div>
        <div className="flex items-center gap-2">
          <Button asChild variant="outline" size="sm">
            <Link href="/browse">Browse</Link>
          </Button>
          <Button variant="ghost" size="sm" onClick={() => void signOut()}>
            <LogOut className="mr-1.5 h-3.5 w-3.5" />
            Sign out
          </Button>
        </div>
      </div>

      {tab === "patents" && <AdminVerificationQueue token={user.access_token} />}
      {tab === "deals" && <AdminDealsOversight token={user.access_token} />}
      {tab === "audit" && <AdminPlatformAuditTrail token={user.access_token} />}
    </div>
  )
}
