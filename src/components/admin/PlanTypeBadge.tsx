import { Badge } from "@/components/ui/badge"
import { cn } from "@/lib/utils"
import { NEXORA_CARD_TYPES } from "@/data/constants"
import type { CardType } from "@/types"

// The NFC inventory's `card_type` (Wooden/Custom — Classic and Premium were
// retired and deleted) is a backend-fixed enum used across orders/products
// too. This is a display-layer mapping onto the public site's NEXORA plans
// (see NEXORA_CARD_TYPES in data/constants.ts, the source of truth), which
// now only lists Custom. "Wooden" has no NEXORA-plan equivalent (no plan
// maps to it), so it's shown as its own neutral label rather than force-fit
// into one — inventing that mapping isn't something the public site
// defines.
export const PLAN_BY_CARD_TYPE: Partial<Record<CardType, (typeof NEXORA_CARD_TYPES)[number]>> = Object.fromEntries(
  NEXORA_CARD_TYPES.map((plan) => [plan.cardType, plan]),
)

// One accent color per plan, shared by the badge below and by
// CardFormDialog's plan-type selector — a single source so the two never
// drift out of sync with each other.
export const PLAN_ACCENT: Record<string, string> = {
  custom: "var(--primary)",
  "google-review": "var(--primary)",
}

const PLAN_BADGE_CLASS: Record<string, string> = {
  custom: "border-primary/25 bg-primary/10 text-primary",
  "google-review": "border-primary/25 bg-primary/10 text-primary",
}

export function PlanTypeBadge({ cardType, className }: { cardType: CardType; className?: string }) {
  const plan = PLAN_BY_CARD_TYPE[cardType]
  if (!plan) {
    // Wooden — no NEXORA-plan mapping.
    return (
      <Badge variant="secondary" className={className}>
        {cardType}
      </Badge>
    )
  }
  return (
    <Badge variant="outline" className={cn(PLAN_BADGE_CLASS[plan.id], className)}>
      {plan.name.replace(/^(NEXORA|GATEWAY) /, "")}
    </Badge>
  )
}
