import { useState } from "react"
import { Link, useSearchParams } from "react-router-dom"
import { useQuery } from "@tanstack/react-query"
import { ExternalLink, Search } from "lucide-react"
import { AssignedCardsProgramming } from "@/components/admin/AssignedCardsProgramming"
import { TablePagination } from "@/components/admin/TablePagination"
import { CopyLink } from "@/components/common/CopyLink"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Skeleton } from "@/components/ui/skeleton"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { ApiError, adminReviewGroupApi, fulfilmentConfiguration, type AdminReviewGroup, type FulfilmentCard } from "@/lib/api"

const PAGE_SIZE = 10

export function reviewGroupLink(id: string | number) {
  return `/admin/profiles?${new URLSearchParams({ tab: "google-review", reviewGroup: String(id) })}`
}

function assignmentLink(group: AdminReviewGroup) {
  const pending = group.orders.filter((order) => order.assignable)
  const order = pending.length === 1 ? pending[0] : group.orders.length === 1 ? group.orders[0] : undefined
  if (group.configuration === "LEGACY") return order ? `/admin/orders?order=${order.id}` : undefined

  const params = new URLSearchParams({ assign: "1", reviewGroup: group.id })
  if (order) {
    params.set("order", String(order.id))
    if (order.recipient_id != null) params.set("recipient", String(order.recipient_id))
  }
  return `/admin/cards?${params}`
}

function DestinationStatus({ destination }: { destination: string | null }) {
  return <Badge variant={destination ? "default" : "outline"}>{destination ? "Configured" : "Awaiting Setup"}</Badge>
}

function Retry({ error, onRetry }: { error: unknown; onRetry: () => void }) {
  return <div role="alert" className="flex flex-wrap items-center gap-3 py-4 text-sm text-muted-foreground">
    <p>{error instanceof ApiError ? error.message : "Could not load Review groups."}</p>
    <Button variant="outline" size="sm" onClick={onRetry}>Retry</Button>
  </div>
}

export function AdminReviewGroups() {
  const [params, setParams] = useSearchParams()
  const groupId = params.get("reviewGroup")
  const [search, setSearch] = useState("")
  const [page, setPage] = useState(1)
  const list = useQuery({ queryKey: ["admin-review-groups", search, page], queryFn: () => adminReviewGroupApi.list({ page, search }) })
  const detail = useQuery({ queryKey: ["admin-review-group", groupId], queryFn: () => adminReviewGroupApi.detail(groupId!), enabled: !!groupId })

  function showGroup(id: string | null) {
    const next = new URLSearchParams(params)
    if (id) next.set("reviewGroup", id)
    else next.delete("reviewGroup")
    setParams(next, { replace: !id })
  }

  return <div className="space-y-4">
    <p className="text-sm text-muted-foreground">{list.data?.count ?? 0} Google Review groups</p>
    <Card>
      <CardContent className="space-y-4">
        <div className="relative">
          <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input aria-label="Search Google Review groups" placeholder="Search customer, business, email, order ID, or Review group ID..." className="pl-9" value={search} onChange={(event) => { setSearch(event.target.value); setPage(1) }} />
        </div>
        {list.isPending ? <Skeleton className="h-40 w-full" /> : list.isError ? <Retry error={list.error} onRetry={() => list.refetch()} /> : <>
          <Table>
            <TableHeader><TableRow>{["Review Group ID", "Customer / Recipient", "Business Name", "Review Destination", "Configuration", "Purchased", "Assigned", "Remaining", "Destination Status", "Actions"].map((label) => <TableHead key={label}>{label}</TableHead>)}</TableRow></TableHeader>
            <TableBody>
              {list.data.data.map((group) => {
                const manage = assignmentLink(group)
                return <TableRow key={group.id}>
                  <TableCell className="font-mono">{group.id}</TableCell>
                  <TableCell><p className="font-medium">{group.recipient_name}</p><p className="text-xs text-muted-foreground">{group.recipient_email}</p></TableCell>
                  <TableCell>{group.business_name || "—"}</TableCell>
                  <TableCell>{group.destination ? <a href={group.destination} title={group.destination} aria-label={`Open destination for Review group ${group.id}`} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-primary hover:underline"><span className="max-w-48 truncate">{group.destination}</span><ExternalLink className="size-3 shrink-0" /></a> : "—"}</TableCell>
                  <TableCell>{fulfilmentConfiguration(group.configuration, "REVIEW")}</TableCell>
                  <TableCell>{group.purchased ?? "—"}</TableCell>
                  <TableCell>{group.assigned}</TableCell>
                  <TableCell>{group.remaining ?? "—"}</TableCell>
                  <TableCell><DestinationStatus destination={group.destination} /></TableCell>
                  <TableCell><div className="flex gap-1">
                    <Button variant="ghost" size="sm" onClick={() => showGroup(group.id)}>View Details</Button>
                    {manage && <Button asChild variant="outline" size="sm"><Link to={manage}>Manage NFC Cards</Link></Button>}
                  </div></TableCell>
                </TableRow>
              })}
              {!list.data.data.length && <TableRow><TableCell colSpan={10} className="py-10 text-center text-muted-foreground">No Google Review groups found.</TableCell></TableRow>}
            </TableBody>
          </Table>
          <TablePagination page={page} totalPages={list.data.numPages} onPageChange={setPage} totalItems={list.data.count} pageSize={PAGE_SIZE} />
        </>}
      </CardContent>
    </Card>

    <Dialog open={!!groupId} onOpenChange={(open) => !open && showGroup(null)}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{detail.data?.business_name || "Google Review Group"}</DialogTitle>
          <DialogDescription>Review group #{groupId}</DialogDescription>
        </DialogHeader>
        {detail.isPending ? <Skeleton className="h-40 w-full" /> : detail.isError ? <Retry error={detail.error} onRetry={() => detail.refetch()} /> : <ReviewGroupDetails group={detail.data} />}
      </DialogContent>
    </Dialog>
  </div>
}

function ReviewGroupDetails({ group }: { group: AdminReviewGroup & { cards: FulfilmentCard[] } }) {
  const manage = assignmentLink(group)
  const summary = [["Purchased", group.purchased], ["Assigned", group.assigned], ["Remaining", group.remaining], ["Programmed and Tested", group.programmed], ["Active Cards", group.active]]
  const information = [["Business Name", group.business_name || "—"], ["Recipient", group.recipient_name], ["Recipient Email", group.recipient_email], ["Customer Account", group.account_status], ["Configuration", fulfilmentConfiguration(group.configuration, "REVIEW")]]
  return <div className="space-y-4">
    <dl className="grid gap-3 text-sm sm:grid-cols-2">
      {information.map(([label, value]) => <div key={label}><dt className="text-muted-foreground">{label}</dt><dd className="break-words font-medium">{value}</dd></div>)}
      <div><dt className="text-muted-foreground">Destination Status</dt><dd><DestinationStatus destination={group.destination} /></dd></div>
    </dl>
    {group.destination && <CopyLink url={group.destination} label="Saved Google Maps / Google Review Destination" copyLabel="Copy Destination" openLabel="Open Destination" />}
    <div className="grid grid-cols-2 gap-3 rounded-xl bg-primary/5 p-4 text-center sm:grid-cols-5">
      {summary.map(([label, count]) => <div key={label}><p className="text-xl font-semibold">{count ?? "—"}</p><p className="text-xs text-muted-foreground">{label}</p></div>)}
    </div>
    {manage && <Button asChild><Link to={manage}>Manage NFC Cards</Link></Button>}
    <details open className="rounded-lg border p-3">
      <summary className="cursor-pointer text-sm font-medium text-primary">View Associated Orders</summary>
      <div className="mt-3 space-y-2 text-sm">
        {group.orders.map((order) => <p key={order.id}><Link to={`/admin/orders?order=${order.id}`} className="text-primary hover:underline">{order.order_number}</Link>{order.additional_cards && <span className="text-muted-foreground"> · Additional cards</span>}{order.replaces_card_id && <span className="text-muted-foreground"> · Replacement for Card #{order.replaces_card_id}</span>}</p>)}
        {!group.orders.length && <p className="text-muted-foreground">No verified order recorded.</p>}
      </div>
    </details>
    <details className="rounded-lg border p-3">
      <summary className="cursor-pointer text-sm font-medium text-primary">View Assigned Cards &amp; Programming</summary>
      <div className="mt-3"><AssignedCardsProgramming cards={group.cards} /></div>
    </details>
  </div>
}
