"use client"

import React from "react"
import { Activity, CheckCircle2, ShieldAlert } from "lucide-react"
import type { AuditLogEntry } from "@/lib/api"

function formatTimestamp(iso: string) {
  return new Date(iso).toLocaleString("en-US", {
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  })
}

export function AuditTimeline({
  logs,
  emptyText = "No audit events recorded yet.",
}: {
  logs: AuditLogEntry[]
  emptyText?: string
}) {
  if (logs.length === 0) {
    return (
      <div className="flex items-center gap-2 rounded-xl bg-secondary/40 p-4 text-sm opacity-60">
        <Activity className="h-4 w-4 shrink-0" />
        <span>{emptyText}</span>
      </div>
    )
  }

  return (
    <div className="flex flex-col gap-2.5">
      {logs.map((entry) => {
        const isSuccess = entry.outcome === "success"
        return (
          <div
            key={entry.id}
            className="flex items-start gap-3 rounded-xl px-4 py-3 text-sm"
            style={{
              background: "hsl(222 16% 12% / 0.7)",
              border: "1px solid hsl(222 16% 20%)",
            }}
          >
            <div className="mt-0.5 shrink-0">
              {isSuccess ? (
                <CheckCircle2 className="h-4 w-4 text-emerald-400" />
              ) : (
                <ShieldAlert className="h-4 w-4 text-amber-400" />
              )}
            </div>
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2">
                <span
                  className="rounded-md px-2 py-0.5 text-xs font-semibold uppercase tracking-wide"
                  style={{
                    background: "hsl(243 75% 65% / 0.14)",
                    color: "hsl(243 75% 75%)",
                  }}
                >
                  {entry.resource_type.replaceAll("_", " ")} · {entry.action.replaceAll("_", " ")}
                </span>
                {entry.actor_email && (
                  <span className="text-xs opacity-70">
                    {entry.actor_email}
                    {entry.actor_role ? ` (${entry.actor_role})` : ""}
                  </span>
                )}
                {entry.resource_id !== null && (
                  <span className="text-xs font-mono opacity-40">#{entry.resource_id}</span>
                )}
              </div>
              {entry.detail && (
                <p className="mt-1 text-xs leading-relaxed opacity-75 break-words">
                  {entry.detail}
                </p>
              )}
              <div className="mt-1.5 flex flex-wrap items-center gap-3 text-[11px] opacity-40">
                <span>{formatTimestamp(entry.created_at)}</span>
                {entry.ip_address && <span>IP {entry.ip_address}</span>}
              </div>
            </div>
          </div>
        )
      })}
    </div>
  )
}
