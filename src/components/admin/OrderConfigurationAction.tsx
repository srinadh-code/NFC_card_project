import { ArrowUpRight, ChevronDown } from "lucide-react"
import { Link } from "react-router-dom"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import { PurchaseConfigurationBadge } from "@/components/admin/PurchaseConfigurationBadge"
import { reviewGroupLink } from "@/components/admin/AdminReviewGroups"
import type { Order, OrderConfigurationTarget, PurchaseConfiguration } from "@/types"

const titles: Record<PurchaseConfiguration, string> = {
  INDIVIDUAL_PROFILE: "View connected digital profile",
  SHARED_PROFILE: "View shared business profile",
  EXISTING_PROFILE: "View original order",
  INDIVIDUAL_REVIEW: "View NFC Google Review Card",
  SHARED_REVIEW: "View shared review group",
  EXISTING_REVIEW: "View original review group",
  MIXED: "View order configuration breakdown",
  LEGACY: "Configuration details were not recorded for this order",
}
const actionClass = "cursor-pointer underline-offset-2 hover:underline hover:brightness-95 dark:hover:brightness-125"

function destination(target: OrderConfigurationTarget) {
  if (target.kind === "profile") return `/admin/profiles?profile=${target.id}`
  if (target.kind === "review" && target.review_group_id != null) return reviewGroupLink(target.review_group_id)
  if (target.kind === "review" && target.inventory_group) {
    return `/admin/cards?${new URLSearchParams({ view: "profiles", group: target.inventory_group })}`
  }
}

export function OrderConfigurationAction({ order, onView }: { order: Order; onView: (orderId: string, reviewId?: number) => void }) {
  const configuration = order.purchaseConfiguration ?? "LEGACY"
  const targets = order.configurationTargets ?? []
  const title = titles[configuration]
  function open(target: OrderConfigurationTarget) {
    if (target.kind === "order") onView(String(target.id))
    if (target.kind === "review") onView(order.id, target.id)
  }

  if (configuration === "LEGACY" || (!targets.length && configuration !== "MIXED")) {
    return <PurchaseConfigurationBadge configuration={configuration} title={configuration === "LEGACY" ? title : "No connected record is available for this purchase"} />
  }

  if (targets.length > 1) {
    return (
      <DropdownMenu modal={false}>
        <PurchaseConfigurationBadge configuration={configuration} title={`${title} · choose a record`} renderLabel={(label) => (
          <DropdownMenuTrigger type="button" className={actionClass}>{label}<ChevronDown aria-hidden="true" /></DropdownMenuTrigger>
        )} />
        <DropdownMenuContent align="start">
          {targets.map((target) => {
            const to = destination(target)
            return to ? (
              <DropdownMenuItem key={target.id} asChild><Link to={to}>{target.label}</Link></DropdownMenuItem>
            ) : <DropdownMenuItem key={target.id} onSelect={() => open(target)}>{target.label}</DropdownMenuItem>
          })}
        </DropdownMenuContent>
      </DropdownMenu>
    )
  }

  const target = targets[0]
  const to = target && destination(target)
  return <PurchaseConfigurationBadge configuration={configuration} title={title} renderLabel={(label) => (
    to ? <Link to={to} className={actionClass}>{label}<ArrowUpRight aria-hidden="true" /></Link>
      : <button type="button" className={actionClass} onClick={() => target ? open(target) : onView(order.id)}>{label}<ArrowUpRight aria-hidden="true" /></button>
  )} />
}
