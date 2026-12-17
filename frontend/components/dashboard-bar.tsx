"use client"

import { useCallback, useRef, useState } from "react"
import Link from "next/link"
import { useRouter } from "next/navigation"
import { Bell, CheckCheck, LogOut, X } from "lucide-react"
import { useAuth } from "@/contexts/auth-context"
import { getInbox, readNotification, readAllNotifications } from "@/lib/api"
import { localTime, useLiveQuery } from "@/lib/use-live-query"

function Inbox({ token }: { token: string }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const { data, error, loading, refresh } = useLiveQuery(useCallback(() => getInbox(token), [token]))
  const [failure, setFailure] = useState("")
  const [busy, setBusy] = useState(false)
  const router = useRouter()

  async function markRead(id?: number, path?: string) {
    if (!data?.items.length || busy) return
    setBusy(true)
    setFailure("")
    try {
      if (id) await readNotification(id, token)
      else await readAllNotifications(data.items[0].id, token)
      void refresh()
      if (path) {
        dialog.current?.close()
        router.push(path)
      }
    } catch {
      setFailure("Could not update your inbox. Try again.")
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <button className="ipx-control relative" aria-label={`Notifications, ${data?.unread ?? 0} unread`}
        onClick={() => { dialog.current?.showModal(); void refresh() }}>
        <Bell size={18} />
        {!!data?.unread && <span className="rounded-full bg-violet-600 px-1.5 text-xs text-white">{data.unread}</span>}
        {error && <span className="text-amber-300" title={error}>!</span>}
      </button>
      <dialog ref={dialog} aria-labelledby="inbox-heading" className="ipx-inbox">
        <div className="flex items-center justify-between px-5 pt-4">
          <h2 id="inbox-heading" className="text-lg font-bold">Notifications</h2>
          <button aria-label="Close notifications" className="ipx-control" onClick={() => dialog.current?.close()}><X size={18} /></button>
        </div>
        <div className="flex flex-wrap items-center justify-between px-5 pb-2 text-xs text-slate-300">
          <span>{data ? `${data.unread} unread · Latest ${data.items.length}` : "Inbox"}</span>
          {!!data?.unread && <button disabled={busy} className="ipx-control" onClick={() => void markRead()}>
            <CheckCheck size={16} /> Mark all read
          </button>}
        </div>
        {(error || failure) && <p role="alert" className="p-4 text-sm text-amber-200">{failure || error}</p>}
        {loading && <p className="p-5 text-sm">Loading notifications…</p>}
        {data && !data.items.length && <p className="p-6 text-sm text-slate-300">No updates yet.</p>}
        {data?.items.map(item => (
          <button key={item.id} disabled={busy} onClick={() => void markRead(item.id, item.path)}
            className={`block w-full border-t px-5 py-4 text-left text-sm hover:bg-secondary ${item.read_at ? "text-slate-300" : "bg-violet-400/10"}`}>
            {item.message}
            <span className="mt-1 block text-xs text-slate-400">
              {!item.read_at && <strong className="text-violet-300">Unread · </strong>}
              {localTime(item.created_at)}
            </span>
          </button>
        ))}
      </dialog>
    </>
  )
}

export default function DashboardBar() {
  const { user, signOut } = useAuth()
  const router = useRouter()
  if (!user?.role) return null
  const home = { admin: "/admin", innovator: "/patents", organisation: "/browse" }[user.role]
  return (
    <nav aria-label="Account" className="border-b bg-card">
      <div className="mx-auto flex max-w-5xl flex-wrap items-center gap-1 px-4 py-2 text-sm sm:gap-3">
        <Link href={home} className="mr-auto flex items-center gap-3 py-2">
          <span className="text-gradient text-2xl font-black tracking-tighter">IPX</span>
          <span className="hidden font-medium text-slate-300 capitalize sm:inline">{user.role} dashboard</span>
        </Link>
        {user.role !== "admin" && <Link className="ipx-control" href="/deals">My deals</Link>}
        <Link className="ipx-control" href="/analytics">Insights &amp; activity</Link>
        <Inbox key={user.id} token={user.access_token} />
        <button className="ipx-control" aria-label="Sign out" onClick={() => { signOut(); router.replace("/") }}>
          <LogOut size={17} /><span className="hidden sm:inline">Sign out</span>
        </button>
      </div>
    </nav>
  )
}
