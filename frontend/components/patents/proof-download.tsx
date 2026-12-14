import { useState } from "react"
import { Download } from "lucide-react"
import { downloadProof, type PatentDocument } from "@/lib/api"

export function ProofDownload({ patentId, doc, token }: { patentId: number; doc: PatentDocument; token: string }) {
  const [failed, setFailed] = useState(false)
  return (
    <button className="ipx-control text-xs" aria-label={`Download ${doc.file_name}`}
      onClick={async () => {
        setFailed(false)
        try { await downloadProof(patentId, doc, token) }
        catch { setFailed(true) }
      }}>
      <Download size={16} />
      {failed && <span role="alert" className="text-amber-300">Retry download</span>}
    </button>
  )
}
