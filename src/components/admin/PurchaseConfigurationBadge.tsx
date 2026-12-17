import { Link } from "react-router-dom"
import type { ReactElement } from "react"
import { Badge } from "@/components/ui/badge"
import { cn } from "@/lib/utils"
import type { OrderItem, PurchaseConfiguration } from "@/types"

const individualColor = "bg-blue-500/10 text-blue-800 dark:text-blue-300"
const sharedColor = "bg-green-500/10 text-green-800 dark:text-green-300"

export const purchaseConfigurations = {
  INDIVIDUAL_PROFILE: { label: "Individual Profile", color: individualColor },
  SHARED_PROFILE: { label: "Shared Profile", color: sharedColor },
  EXISTING_PROFILE: { label: "Existing Profile", color: "bg-purple-500/10 text-purple-800 dark:text-purple-300" },
  INDIVIDUAL_REVIEW: { label: "Individual Review", color: individualColor },
  SHARED_REVIEW: { label: "Shared Review", color: sharedColor },
  EXISTING_REVIEW: { label: "Existing Review Group", color: "bg-purple-500/10 text-purple-800 dark:text-purple-300" },
  MIXED: { label: "Mixed Order", color: "bg-amber-500/10 text-amber-800 dark:text-amber-300" },
  LEGACY: { label: "Legacy", color: "bg-muted text-muted-foreground" },
} satisfies Record<PurchaseConfiguration, { label: string; color: string }>

export function PurchaseConfigurationBadge({ configuration = "LEGACY", to, title, renderLabel }: {
  configuration?: PurchaseConfiguration; to?: string; title?: string; renderLabel?: (label: string) => ReactElement
}) {
  const { label, color } = purchaseConfigurations[configuration]
  return (
    <Badge asChild={Boolean(to || renderLabel)} title={title} variant="outline" className={cn("rounded-md border-transparent px-2", color)}>
      {renderLabel ? renderLabel(label) : to ? <Link className="underline-offset-2 hover:underline" to={to}>{label}</Link> : label}
    </Badge>
  )
}

export function purchaseConfigurationQuantities(items: OrderItem[]) {
  const quantities = new Map<PurchaseConfiguration, number>()
  for (const { purchaseConfiguration = "LEGACY", qty } of items) {
    quantities.set(purchaseConfiguration, (quantities.get(purchaseConfiguration) ?? 0) + qty)
  }
  return quantities
}

export function PurchaseConfigurationBreakdown({ quantities }: { quantities: Map<PurchaseConfiguration, number> }) {
  return (
    <ul className="flex flex-wrap gap-x-4 gap-y-2">
      {[...quantities].map(([kind, count]) => (
        <li key={kind} className="flex items-center gap-2">
          <PurchaseConfigurationBadge configuration={kind} />
          <span className="text-muted-foreground">{count} {count === 1 ? "card" : "cards"}</span>
        </li>
      ))}
    </ul>
  )
}
