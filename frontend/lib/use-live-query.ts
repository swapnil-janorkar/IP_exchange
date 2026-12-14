"use client"

import { useCallback, useEffect, useRef, useState } from "react"

/** Keep the last good snapshot during background updates. Callers memoize load. */
export function useLiveQuery<T>(load: () => Promise<T>, enabled = true) {
  const [snapshot, setSnapshot] = useState<{ source: typeof load; data?: T; error?: string; time?: Date }>()
  const pending = useRef<symbol | null>(null)
  const refresh = useCallback(async () => {
    const id = Symbol()
    pending.current = id
    try {
      const data = await load()
      if (id === pending.current) setSnapshot({ source: load, data, time: new Date() })
    } catch (err) {
      if (id !== pending.current) return
      const error = err instanceof Error ? err.message : "Could not refresh. Try again."
      setSnapshot(old => ({ ...(old?.source === load ? old : {}), source: load, error }))
    } finally {
      if (id === pending.current) pending.current = null
    }
  }, [load])

  useEffect(() => {
    if (!enabled) return
    let active = true
    function poll() {
      if (active && !document.hidden && !pending.current) void refresh()
    }
    queueMicrotask(poll)
    const timer = window.setInterval(poll, 15000)
    document.addEventListener("visibilitychange", poll)
    window.addEventListener("online", poll)
    return () => {
      active = false
      pending.current = null
      window.clearInterval(timer)
      document.removeEventListener("visibilitychange", poll)
      window.removeEventListener("online", poll)
    }
  }, [enabled, refresh])

  const current = snapshot?.source === load ? snapshot : undefined
  return { data: current?.data, error: current?.error, updated: current?.time, loading: enabled && !current, refresh }
}

export function localTime(timestamp: string) {
  // SQLite returns UTC without an offset. Postgres supplies one.
  return new Date(/Z|[+-]\d\d:\d\d$/.test(timestamp) ? timestamp : timestamp + "Z").toLocaleString(
    undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" },
  )
}
