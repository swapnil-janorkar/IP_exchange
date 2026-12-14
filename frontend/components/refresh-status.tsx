import { RefreshCw } from "lucide-react"

export function RefreshStatus({ query }: { query: {
  updated?: Date; error?: string; loading: boolean; refresh: () => Promise<void>
} }) {
  return (
    <button type="button" className="ipx-control text-xs" disabled={query.loading}
      onClick={() => void query.refresh()} title="Auto-refreshes every 15 seconds. Click to refresh now.">
      <RefreshCw size={14} className={query.loading ? "animate-spin" : ""} />
      {query.error ? <span className="text-amber-300">Refresh failed · Retry</span> :
        query.updated ? `Updated ${query.updated.toLocaleTimeString()}` : "Refresh"}
    </button>
  )
}
