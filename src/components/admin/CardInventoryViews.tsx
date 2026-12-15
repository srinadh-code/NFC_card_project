import { Fragment, useState, type ReactNode } from "react"
import { useQuery } from "@tanstack/react-query"
import { Link } from "react-router-dom"
import { ChevronDown, ChevronRight, Users, UserRound, Package, Star } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { TablePagination } from "@/components/admin/TablePagination"
import { reviewGroupLink } from "@/components/admin/AdminReviewGroups"
import { adminNfcApi, INVENTORY_CONFIGURATION_LABELS, type InventoryFilters, type InventoryProfileGroup } from "@/lib/api"
import type { NfcCard } from "@/types"

type RowRenderer = (card: NfcCard, className?: string) => ReactNode

function groupTone(profileId: string | number) {
  return Number(profileId) % 2 === 0
    ? "bg-slate-50/80 hover:bg-slate-100/60 dark:bg-slate-500/10 dark:hover:bg-slate-500/15"
    : "bg-blue-50/80 hover:bg-blue-100/60 dark:bg-blue-500/10 dark:hover:bg-blue-500/15"
}

export function InventoryCardTable({ cards, groups = [], renderRow, highlightShared = false, fetching = false }: {
  cards: NfcCard[]; groups?: InventoryProfileGroup[]; renderRow: RowRenderer; highlightShared?: boolean; fetching?: boolean
}) {
  const summaries = new Map(groups.map((group) => [group.key, group]))
  const shared = new Map<string, NfcCard[]>()
  if (highlightShared) for (const card of cards) {
    if ((card.configuration === "SHARED" && card.profileId || card.configuration === "REVIEW_SHARED") && card.groupKey) {
      shared.set(card.groupKey, [...(shared.get(card.groupKey) ?? []), card])
    }
  }
  const rendered = new Set<string>()
  return <div className="overflow-x-auto"><Table>
    <TableHeader><TableRow>{["Card ID", "Card UID", "Type", "Customer", "Customer Email", "Configuration", "Profile ID", "Status", "Activated On", "Actions"].map((heading) => <TableHead key={heading} className={heading === "Actions" ? "text-right" : undefined}>{heading}</TableHead>)}</TableRow></TableHeader>
    <TableBody className={fetching ? "opacity-60" : undefined}>
      {cards.map((card) => {
        const members = card.groupKey && shared.get(card.groupKey)
        if (!members) return renderRow(card)
        if (rendered.has(card.groupKey!)) return null
        rendered.add(card.groupKey!)
        const group = summaries.get(card.groupKey!)
        const fullShared = group?.configuration_counts[card.configuration === "REVIEW_SHARED" ? "REVIEW_SHARED" : "SHARED"]
        const matchingShared = group?.matching_configuration_counts[card.configuration === "REVIEW_SHARED" ? "REVIEW_SHARED" : "SHARED"]
        const complete = fullShared === members.length && matchingShared === fullShared && group?.total_cards === fullShared
        return <Fragment key={card.groupKey}>
          <TableRow className={groupTone(card.profileId ?? card.groupKey!.split(":")[1])}><TableCell colSpan={10} className="p-4">
            <div className="flex flex-wrap items-center justify-between gap-2 text-primary">
              <span className="inline-flex items-center gap-2 font-semibold"><Users className="size-4" />{group?.customer_name || card.customerName || "Profile owner"}</span>
              <span className="text-xs sm:text-sm">{complete ? `${fullShared} ${fullShared === 1 ? "Card" : "Cards"}` : `${members.length} shown · ${matchingShared ?? "—"} matching of ${fullShared ?? "—"} shared cards · ${group?.total_cards ?? "—"} linked total`} · {card.configuration === "REVIEW_SHARED" ? `Review group #${card.groupKey!.split(":")[1]}` : `Profile #${card.profileId}`}</span>
            </div>
          </TableCell></TableRow>
          {members.map((member) => renderRow(member, groupTone(card.profileId ?? card.groupKey!.split(":")[1])))}
        </Fragment>
      })}
      {!cards.length && <TableRow><TableCell colSpan={10} className="py-10 text-center text-muted-foreground">No cards found.</TableCell></TableRow>}
    </TableBody>
  </Table></div>
}

export function ProfileInventoryGroup({ group, filters, expanded, onToggle, renderRow }: {
  group: InventoryProfileGroup; filters: InventoryFilters; expanded: boolean; onToggle: () => void; renderRow: RowRenderer
}) {
  const [page, setPage] = useState(1)
  const currentPage = Math.min(page, Math.max(1, Math.ceil(group.matching_cards / 10)))
  const cards = useQuery({
    queryKey: ["admin-cards-group", group.key, filters.search, filters.status, filters.configuration, currentPage],
    queryFn: () => adminNfcApi.list({ ...filters, groupKey: group.key, page: currentPage }),
    enabled: expanded,
  })
  const configurations = Object.keys(INVENTORY_CONFIGURATION_LABELS).filter((key) => group.configuration_counts[key as keyof typeof INVENTORY_CONFIGURATION_LABELS]).map((key) => INVENTORY_CONFIGURATION_LABELS[key as keyof typeof INVENTORY_CONFIGURATION_LABELS]).join(" + ")
  const title = group.key.startsWith("review:") ? group.customer_name || "Google Review Cards" : group.profile_id != null ? group.customer_name || "Profile owner" : group.key === "unassigned" ? "Unassigned Inventory" : group.key === "review" ? "Google Review Cards" : "No Linked Profile / Legacy"
  const Icon = group.key === "unassigned" ? Package : group.key.startsWith("review") ? Star : group.configuration_counts.SHARED ? Users : UserRound
  return <section className="overflow-hidden rounded-2xl border">
    <button type="button" aria-expanded={expanded} aria-controls={`inventory-${group.key}`} onClick={onToggle} className={`grid w-full grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-3 p-4 text-left transition-colors sm:grid-cols-[auto_minmax(0,1fr)_auto_auto] ${(group.profile_id != null && group.configuration_counts.SHARED || group.configuration_counts.REVIEW_SHARED) ? groupTone(group.profile_id ?? group.key.split(":")[1]) : "bg-muted/30 hover:bg-muted/50"}`}>
      <span className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-primary/10 text-primary"><Icon className="size-5" /></span>
      <span className="min-w-0 flex-1"><span className="block font-semibold">{title}</span><span className="block text-xs text-muted-foreground">{group.profile_id != null ? `Profile #${group.profile_id} · ` : ""}{configurations}</span>{group.customer_email && <span className="block break-all text-xs text-muted-foreground">{group.customer_email}</span>}</span>
      <span className="col-start-2 row-start-2 text-left sm:col-start-3 sm:row-start-1 sm:text-right"><span className="block text-sm font-semibold">{group.matching_cards === group.total_cards ? `${group.total_cards} ${group.total_cards === 1 ? "Card" : "Cards"}` : `${group.matching_cards} matching of ${group.total_cards} linked cards`}</span><span className="mt-1 block text-xs text-muted-foreground">{Object.entries(group.matching_status_counts).map(([status, count]) => `${count} ${status.toLowerCase().replace(/^./, (value) => value.toUpperCase())}`).join(" · ")}</span></span>
      {expanded ? <ChevronDown className="col-start-3 row-start-1 size-4 sm:col-start-4" /> : <ChevronRight className="col-start-3 row-start-1 size-4 sm:col-start-4" />}
    </button>
    {expanded && <div id={`inventory-${group.key}`} className="space-y-3 border-t p-3">
      {group.key.startsWith("review:") && <Button asChild variant="outline" size="sm"><Link to={reviewGroupLink(group.key.slice("review:".length))}>View Review Group</Link></Button>}
      {cards.isPending ? <p role="status" className="p-3 text-sm text-muted-foreground">Loading cards…</p> : cards.isError ? <div role="alert" className="space-y-2 p-3"><p>Could not load this group's cards.</p><Button variant="outline" size="sm" onClick={() => cards.refetch()}>Retry</Button></div> : <>
        <InventoryCardTable cards={cards.data.data} renderRow={renderRow} fetching={cards.isFetching} />
        <TablePagination page={currentPage} totalPages={cards.data.numPages} onPageChange={setPage} totalItems={cards.data.count} pageSize={10} />
      </>}
    </div>}
  </section>
}
