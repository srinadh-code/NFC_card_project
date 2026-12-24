import { Badge } from "@/components/ui/badge"
import { StatusBadge } from "@/components/admin/StatusBadge"
import type { ReplacementCardDetails } from "@/types"

export function OrderReplacementDetails({ replacement, remaining }: { replacement: ReplacementCardDetails; remaining?: number }) {
  const review = replacement.card_type === "REVIEW"
  return <section className="space-y-3 rounded-lg border bg-card p-3 text-sm" aria-label="Replacement card details">
    <Badge variant="warning">Replacement Card</Badge>
    <dl className="grid grid-cols-2 gap-x-3 gap-y-2">
      <dt className="text-muted-foreground">Replacing Card</dt><dd className="text-right">Card #{replacement.card_id}</dd>
      <dt className="text-muted-foreground">Old Card Status</dt><dd className="text-right"><StatusBadge status={replacement.status.charAt(0) + replacement.status.slice(1).toLowerCase()} /></dd>
      {replacement.original_order_number && <><dt className="text-muted-foreground">Original Order</dt><dd className="text-right">{replacement.original_order_number}</dd></>}
      {replacement.display_name && <><dt className="text-muted-foreground">{review ? "Linked Review Group" : "Linked Profile"}</dt><dd className="break-words text-right">{replacement.display_name}</dd></>}
      {replacement.configuration && <><dt className="text-muted-foreground">Configuration</dt><dd className="text-right">{replacement.configuration === "SHARED" ? (review ? "Shared Business Review" : "Shared Profile") : (review ? "Individual Review" : "Individual Profile")}</dd></>}
      {remaining !== undefined && <><dt className="text-muted-foreground">Cards to Assign</dt><dd className="text-right">{remaining}</dd></>}
    </dl>
  </section>
}
