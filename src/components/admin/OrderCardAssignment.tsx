import { useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Building2, Users, LockKeyhole } from "lucide-react"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { TablePagination } from "@/components/admin/TablePagination"
import { AssignedCardsProgramming } from "@/components/admin/AssignedCardsProgramming"
import { OrderReplacementDetails } from "@/components/admin/OrderReplacementDetails"
import { CopyLink } from "@/components/common/CopyLink"
import { adminFulfilmentApi, adminNfcApi, ApiError, fulfilmentConfiguration, CARD_TYPE_MAP, type FulfilmentGroup } from "@/lib/api"

type Draft = { source: "new" | "inventory"; selected: boolean; uid: string; serial: string; cardId: string; color: string; date: string; notes: string }

export function OrderCardAssignment({ initialOrderId = "", profileId, recipientId, reviewGroupId }: {
  initialOrderId?: string; profileId?: string; recipientId?: string; reviewGroupId?: string
}) {
  const client = useQueryClient()
  const [search, setSearch] = useState("")
  const [page, setPage] = useState(1)
  const [orderId, setOrderId] = useState(initialOrderId)
  const [drafts, setDrafts] = useState<Record<number, Draft>>({})
  const [requestId, setRequestId] = useState(() => crypto.randomUUID())
  const scope = reviewGroupId ? [reviewGroupId] : []
  const detailKey = ["admin-fulfilment", orderId, ...scope]
  const orders = useQuery({ queryKey: ["admin-assignment-orders", page, search, profileId, ...scope], queryFn: () => adminFulfilmentApi.orders({ page, search, profileId, reviewGroupId }) })
  const detail = useQuery({ queryKey: detailKey, queryFn: () => adminFulfilmentApi.detail(orderId, reviewGroupId), enabled: Boolean(orderId) })
  const order = detail.data
  const groups = order?.groups.filter((group) => !profileId || group.slots.some((slot) => String(slot.profile_id) === profileId)) ?? []
  const draftFor = (slotId: number, group: FulfilmentGroup): Draft => drafts[slotId] ?? { source: "new", selected: !!reviewGroupId || !recipientId || String(slotId) === recipientId || group.configuration !== "INDIVIDUAL", uid: "", serial: "", cardId: "", color: group.color || "Black", date: "", notes: "" }
  const update = (id: number, group: FulfilmentGroup, patch: Partial<Draft>) => setDrafts((values) => ({ ...values, [id]: { ...draftFor(id, group), ...patch } }))
  const selected = groups.flatMap((group) => group.slots.filter((slot) => slot.assignable && (!profileId || String(slot.profile_id) === profileId) && draftFor(slot.id, group).selected).map((slot) => ({ slot, group, draft: draftFor(slot.id, group) })))
  const mutation = useMutation({
    mutationFn: () => adminFulfilmentApi.assign(orderId, {
      request_id: requestId,
      ...(profileId ? { profile_id: Number(profileId) } : {}),
      ...(reviewGroupId ? { review_group_id: Number(reviewGroupId) } : {}),
      cards: selected.map(({ slot, draft }) => ({ recipient_id: slot.id,
        ...(draft.source === "inventory" ? { card_id: Number(draft.cardId) } : { new_card: {
          uid: draft.uid, serial_number: draft.serial, color: draft.color, purchase_date: draft.date || null, notes: draft.notes,
        } }),
      })),
    }),
    onSuccess: (data) => {
      client.setQueryData(detailKey, { ...data, eligible: true })
      void client.invalidateQueries({ predicate: (query) => String(query.queryKey[0]).startsWith("admin-") || query.queryKey[0] === "customer-picker" })
      setDrafts({})
      setRequestId(crypto.randomUUID())
      toast.success("Cards assigned against the selected order.")
    },
    onError: (err) => toast.error(err instanceof ApiError ? err.message : "Could not assign cards. Refresh the order and retry."),
  })
  const assignedCards = groups.flatMap((group) => group.slots.flatMap((slot) => slot.card ? [slot.card] : []))

  return <div className="space-y-5">
    <div className="space-y-2">
      <Label htmlFor="assignment-search">Find a paid order</Label>
      <Input id="assignment-search" placeholder="Search order, purchaser, product or recipient..." value={search} disabled={mutation.isPending} onChange={(event) => { setSearch(event.target.value); setPage(1) }} />
      {profileId && <p className="text-xs text-muted-foreground">Showing orders for profile #{profileId}.</p>}
      {reviewGroupId && <p className="text-xs text-muted-foreground">Showing orders for Review group #{reviewGroupId}.</p>}
      {orders.isPending ? <p role="status">Loading eligible orders…</p> : orders.isError ? <div role="alert"><p>Could not load orders.</p><Button type="button" variant="outline" onClick={() => orders.refetch()}>Retry</Button></div> : <>
        <Select value={orderId} disabled={mutation.isPending} onValueChange={(value) => { setOrderId(value); setDrafts({}); setRequestId(crypto.randomUUID()) }}>
          <SelectTrigger className="w-full" aria-label="Select order"><SelectValue placeholder="Select an eligible order" /></SelectTrigger>
          <SelectContent>
            {order && !orders.data?.data.some((entry) => String(entry.id) === orderId) && <SelectItem value={orderId}>{order.order_number} · {order.remaining} remaining</SelectItem>}
            {orders.data?.data.map((entry) => <SelectItem key={entry.id} value={String(entry.id)}>{entry.order_number} · {entry.purchaser} · {entry.replacement && "Replacement Card · "}{[...new Set(entry.groups.map((group) => fulfilmentConfiguration(group.configuration, group.card_type)))].join(" + ")} · {entry.purchased} cards · {entry.remaining} remaining</SelectItem>)}
          </SelectContent>
        </Select>
        {!orders.data?.data.length && <p className="text-sm text-muted-foreground">No pending paid orders match this search.</p>}
        {(orders.data?.numPages ?? 1) > 1 && <TablePagination page={page} totalPages={orders.data!.numPages} onPageChange={setPage} totalItems={orders.data!.count} pageSize={10} />}
      </>}
    </div>
    {orderId && (detail.isPending ? <p role="status">Loading order fulfilment…</p> : detail.isError ? <div role="alert"><p>{detail.error instanceof ApiError ? detail.error.message : "Could not load this order."}</p><Button type="button" variant="outline" onClick={() => detail.refetch()}>Retry</Button></div> : order && <>
      <div className="rounded-xl border bg-primary/5 p-4 text-sm">
        <p className="font-semibold">{order.order_number} · {order.purchaser}</p>
        <p className="text-muted-foreground">{new Date(order.placed_at).toLocaleDateString()} · Payment: {order.payment_status} · {order.status.replaceAll("_", " ")}</p>
        <Button type="button" size="sm" variant="ghost" disabled={mutation.isPending} onClick={() => detail.refetch()}>Refresh Order</Button>
        <div className="mt-3 grid grid-cols-3 gap-3 text-center">
          {[["Purchased", order.purchased], ["Assigned", order.assigned], ["Remaining", order.remaining]].map(([label, count]) => <div key={label}><p className="text-xl font-semibold">{count}</p><p className="text-xs text-muted-foreground">{label}</p></div>)}
        </div>
      </div>
      {order.replacement && <OrderReplacementDetails replacement={order.replacement} remaining={order.remaining} />}
      {order.eligible === false && <p role="alert" className="text-sm text-destructive">This order is ineligible for new assignments. Existing assignments are shown for reference.</p>}
      <fieldset disabled={mutation.isPending || order.eligible === false} className="space-y-5">
        {groups.map((group) => <section key={group.id} className="space-y-3 rounded-xl border p-4">
          <div className="flex items-start gap-2"><span className="text-primary">{group.configuration === "INDIVIDUAL" ? <Users className="size-5" /> : <Building2 className="size-5" />}</span><div><h3 className="font-semibold">{fulfilmentConfiguration(group.configuration, group.card_type)}</h3><p className="text-xs text-muted-foreground">{group.product_name} · {CARD_TYPE_MAP[group.card_type] ?? group.card_type} · Digital profiles: {group.digital_profiles}{group.card_type === "REVIEW" && <> / Review destinations: {group.review_destinations}</>}</p></div></div>
          <p className="text-sm">Purchased: {group.purchased} · Assigned: {group.assigned} · Remaining: {group.remaining}</p>
          {group.configuration !== "INDIVIDUAL" && group.slots[0] && <div className="rounded-lg bg-primary/5 p-3 text-sm"><p className="font-medium">{group.slots[0].name}</p><p className="break-all text-muted-foreground">{group.slots[0].email}</p>{group.slots[0].profile_path && <a href={group.slots[0].profile_url ?? group.slots[0].profile_path} target="_blank" rel="noreferrer" className="break-all text-primary hover:underline">{group.slots[0].profile_path}</a>}<p className="mt-2 text-xs">All {group.purchased} physical NFC {group.purchased === 1 ? "card will" : "cards will"} be linked to the same customer account and {group.card_type === "REVIEW" ? "Google Review destination" : "digital profile"}.</p></div>}
          {!group.valid && <p role="alert" className="text-sm text-destructive">The fulfilment records do not match this purchased item. Reconcile the order before assignment.</p>}
          {group.card_type === "REVIEW" && group.slots
            .filter((slot, index) => slot.review_group_id && group.slots.findIndex((other) => other.review_group_id === slot.review_group_id) === index)
            .map((slot) => (
              <div key={slot.id} className="space-y-1 rounded-lg border p-3 text-sm">
                <p className="font-medium">{slot.business_name || `Review group #${slot.review_group_id}`}</p>
                {slot.review_destination
                  ? <CopyLink url={slot.review_destination} label="Google Review destination" copyLabel="Copy destination" openLabel="Open destination to verify" />
                  : <p className="text-muted-foreground">Google Review destination awaiting setup.</p>}
              </div>
            ))}
          {group.slots.filter((slot) => !slot.card && (!profileId || String(slot.profile_id) === profileId)).map((slot, index) => {
            const draft = draftFor(slot.id, group)
            return <div key={slot.id} className="space-y-3 rounded-xl border bg-card p-3">
              <label className="flex items-center gap-2 text-sm font-semibold"><input type="checkbox" checked={draft.selected} disabled={!slot.assignable} onChange={(event) => update(slot.id, group, { selected: event.target.checked })} />Card {index + 1} <LockKeyhole className="ml-auto size-3 text-muted-foreground" /></label>
              {group.configuration === "INDIVIDUAL" && <p className="break-all text-sm">{slot.name} · {slot.email}{slot.profile_path && <a href={slot.profile_url ?? slot.profile_path} target="_blank" rel="noreferrer" className="mt-1 block text-xs text-primary hover:underline">{slot.profile_path}</a>}</p>}
              {!slot.assignable ? <p className="text-xs text-muted-foreground">Waiting for this recipient's account and profile records.</p> : draft.selected && <>
                <Select value={draft.source} onValueChange={(value) => update(slot.id, group, { source: value as Draft["source"], cardId: "" })}><SelectTrigger className="w-full" aria-label={`Card source for slot ${slot.id}`}><SelectValue /></SelectTrigger><SelectContent><SelectItem value="new">Register New Physical Card</SelectItem><SelectItem value="inventory">Use Existing Inventory</SelectItem></SelectContent></Select>
                {draft.source === "inventory" ? <InventoryPicker cardType={group.card_type} value={draft.cardId} excluded={selected.flatMap(({ draft: other }) => other.cardId && other !== draft ? [other.cardId] : [])} onChange={(cardId) => update(slot.id, group, { cardId })} /> : <div className="grid gap-3 sm:grid-cols-2">
                  <label className="space-y-1 text-xs">Card UID<Input maxLength={32} value={draft.uid} placeholder="Auto-generated application identifier" onChange={(event) => update(slot.id, group, { uid: event.target.value })} /></label>
                  <label className="space-y-1 text-xs">Serial Number<Input maxLength={20} value={draft.serial} placeholder="Auto-generated" onChange={(event) => update(slot.id, group, { serial: event.target.value })} /></label>
                  <label className="space-y-1 text-xs">Color<Input maxLength={30} value={draft.color} onChange={(event) => update(slot.id, group, { color: event.target.value })} /></label>
                  <label className="space-y-1 text-xs">Purchase Date<Input type="date" value={draft.date} onChange={(event) => update(slot.id, group, { date: event.target.value })} /></label>
                  <label className="space-y-1 text-xs sm:col-span-2">Notes<Textarea value={draft.notes} onChange={(event) => update(slot.id, group, { notes: event.target.value })} /></label>
                </div>}
              </>}
            </div>
          })}
        </section>)}
        <p className="text-xs text-muted-foreground">Leave identifiers blank for application-generated values. The website does not generate hardware chip UIDs. Uncheck slots to assign fewer cards now.</p>
        <Button type="button" className="w-full" disabled={!selected.length || selected.some(({ draft }) => draft.source === "inventory" && !draft.cardId)} onClick={() => mutation.mutate()}>{mutation.isPending ? "Assigning…" : order.replacement ? "Assign Replacement Card" : `Add & Assign ${selected.length} ${selected.length === 1 ? "Card" : "Cards"}`}</Button>
      </fieldset>
      <AssignedCardsProgramming cards={assignedCards} />
    </>)}
  </div>
}

function InventoryPicker({ cardType, value, excluded, onChange }: { cardType: string; value: string; excluded: string[]; onChange: (value: string) => void }) {
  const [search, setSearch] = useState("")
  const [page, setPage] = useState(1)
  const inventory = useQuery({ queryKey: ["admin-assignment-inventory", cardType, search, page], queryFn: () => adminNfcApi.list({ available: true, cardType, search, page }) })
  return <div className="space-y-2">
    <Input aria-label="Search compatible inventory" placeholder="Search UID or serial number..." value={search} onChange={(event) => { setSearch(event.target.value); setPage(1) }} />
    {inventory.isPending ? <p className="text-xs">Loading inventory…</p> : inventory.isError ? <Button type="button" variant="outline" onClick={() => inventory.refetch()}>Retry inventory</Button> : <>
      <Select value={value} onValueChange={onChange}><SelectTrigger className="w-full" aria-label="Choose compatible inventory card"><SelectValue placeholder="Select an available card" /></SelectTrigger><SelectContent>{inventory.data.data.filter((card) => !excluded.includes(card.id) || card.id === value).map((card) => <SelectItem key={card.id} value={card.id}>{card.uid} · {card.serialNumber}</SelectItem>)}{value && !inventory.data.data.some((card) => card.id === value) && <SelectItem value={value}>Selected card #{value}</SelectItem>}</SelectContent></Select>
      {!inventory.data.data.length && <p className="text-xs text-muted-foreground">No compatible available cards found.</p>}
      {inventory.data.numPages > 1 && <TablePagination page={page} totalPages={inventory.data.numPages} onPageChange={setPage} />}
    </>}
  </div>
}
