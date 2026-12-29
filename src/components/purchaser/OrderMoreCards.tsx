import { useState } from "react"
import { Link, useNavigate } from "react-router-dom"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { ArrowLeft, ArrowRight, Nfc, ShoppingCart, Star, UserPlus, Users } from "lucide-react"
import { toast } from "sonner"
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from "@/components/ui/dialog"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import { ProductDetails } from "@/components/shop/ProductDetails"
import { ErrorState } from "@/components/customer/ErrorState"
import { publicWebsiteApi } from "@/lib/contentApi"
import { repeatPurchaseApi, type RepeatOrder, type RepeatReviewTarget, type RepeatTarget } from "@/lib/api"
import { formatDate } from "@/lib/mock-api"
import { useCustomerAuthStore } from "@/store/auth-store"

const orderSections = [
  { title: "NFC Digital Business Cards", field: "profiles", quantity: "profile_quantity", icon: Nfc },
  { title: "NFC Google Review Cards", field: "review_groups", quantity: "review_quantity", icon: Star },
] as const

type TargetField = (typeof orderSections)[number]["field"]

function isReviewTarget(target: RepeatTarget): target is RepeatReviewTarget {
  return "review_group_id" in target && typeof target.review_group_id === "number" && target.review_group_id > 0
}

function eligibleTargets(order: RepeatOrder, field: TargetField) {
  return (order[field] ?? []).filter((target) => target.source_id > 0 && target.product_name?.trim() && target.full_name?.trim()
    && (field === "review_groups" ? isReviewTarget(target) : Boolean(target.profile_id) && !isReviewTarget(target)))
}

function configurationLabel(target: RepeatTarget, usePurchase = false) {
  if (usePurchase && target.purchase_configuration === "EXISTING") {
    return isReviewTarget(target) ? "Existing Review Group / Additional Cards" : "Existing Profile / Additional Cards"
  }
  if (isReviewTarget(target)) return target.configuration === "SHARED" ? "Shared Business Review" : "Individual Review"
  return target.configuration === "SHARED" ? "Shared Business Profile" : "Individual Profile"
}

function cardQuantity(quantity: number) {
  return `${quantity} ${quantity === 1 ? "card" : "cards"}`
}

function ReviewGroupDetails({ group }: { group: RepeatReviewTarget }) {
  return (
    <span className="block space-y-1">
      <span className="block font-semibold">{group.business_name || group.profile_name}</span>
      <span className="block break-words text-sm text-muted-foreground">{group.full_name}{group.recipient_email && <> · {group.recipient_email}</>}</span>
      <span className="block text-sm text-muted-foreground">{configurationLabel(group)} · Group #{group.review_group_id} · {cardQuantity(group.existing_cards)} assigned
        {typeof group.purchased_cards === "number" && <> of {group.purchased_cards} purchased</>}
      </span>
      <span className="block break-all text-sm text-muted-foreground">{group.destination || "Google Review destination awaiting setup"}</span>
    </span>
  )
}

export function OrderMoreCards() {
  const customer = useCustomerAuthStore((state) => state.customer)
  const [open, setOpen] = useState(false)
  const [step, setStep] = useState<"type" | "orders" | "targets" | "quantity">("type")
  const [page, setPage] = useState(1)
  const [selection, setSelection] = useState<{ orderId: number; field: TargetField } | null>(null)
  const [sourceId, setSourceId] = useState<number | null>(null)
  const [productId, setProductId] = useState("")
  const [busy, setBusy] = useState(false)
  const navigate = useNavigate()
  const orders = useQuery({ queryKey: ["repeat-orders", customer?.id, page], queryFn: () => repeatPurchaseApi.orders(page), enabled: Boolean(customer) && open && step !== "type" })
  const catalog = useQuery({ queryKey: ["content", "public-order-card"], queryFn: publicWebsiteApi.getOrderCard, enabled: open && step === "quantity" })
  const sections = orderSections.map((section) => ({
    ...section,
    entries: (orders.data?.items ?? []).flatMap((order) => {
      const targets = eligibleTargets(order, section.field)
      return targets.length ? [{ order, targets }] : []
    }),
  })).filter((section) => section.entries.length)
  const selectedOrder = orders.data?.items.find((value) => value.id === selection?.orderId)
  const targets = selectedOrder && selection ? eligibleTargets(selectedOrder, selection.field) : []
  const target = targets.find((value) => value.source_id === sourceId)
  const isReview = selection?.field === "review_groups"
  const products = (catalog.data?.products ?? []).filter((p) => (p.card_type === "REVIEW") === isReview)
  const product = products.find((p) => p.product_id === productId) ?? products.find((p) => p.product_id === target?.product_id) ?? products[0]
  function selectTarget(value: RepeatTarget) { setSourceId(value.source_id); setProductId(""); setStep("quantity") }
  function selectOrder(value: RepeatOrder, field: TargetField) {
    setSelection({ orderId: value.id, field })
    setSourceId(null)
    setStep("targets")
  }
  const noTargets = isReview ? "No eligible review groups are available for this order." : "No eligible profiles are available for this order."
  async function checkout(qty: number) {
    if (!product || !target || !customer) return
    setBusy(true)
    try {
      const purchase = { source_id: target.source_id, product_id: product.product_id, qty }
      await repeatPurchaseApi.quote(purchase)
      setOpen(false); navigate("/checkout", { state: { existingProfilePurchase: purchase, purchaserId: customer.id } })
    } catch (error) { toast.error(error instanceof Error ? error.message : "Could not start checkout.") }
    finally { setBusy(false) }
  }
  return <>
    <Button variant="secondary" className="bg-[#F79633] font-semibold text-[#010101] shadow-[0_2px_6px_#01010126] hover:bg-[#F47935]" onClick={() => { setStep("type"); setOpen(true) }}><ShoppingCart />Order More Cards</Button>
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-5xl">
        <DialogHeader><DialogTitle>{step === "quantity" ? isReview ? "Purchase Additional NFC Google Review Cards" : "Purchase Additional NFC Digital Business Cards" : "Order More Cards"}</DialogTitle>
          <DialogDescription>Choose how you would like to purchase your NFC cards.</DialogDescription></DialogHeader>
        {step !== "type" && <Button variant="ghost" className="w-fit" onClick={() => setStep(step === "orders" ? "type" : step === "targets" ? "orders" : "targets")}><ArrowLeft />Back</Button>}
        {step === "type" && <div className="grid gap-4 sm:grid-cols-2">
          <Link to="/shop" className="rounded-xl border p-6 transition hover:border-primary hover:bg-primary/5"><UserPlus className="mb-3 text-primary" /><h3 className="font-semibold">New Profile</h3><p className="mt-2 text-sm text-muted-foreground">Purchase NFC cards for a new individual or business profile.</p><ArrowRight className="mt-4 size-4" /></Link>
          <button className="rounded-xl border p-6 text-left transition hover:border-primary hover:bg-primary/5" onClick={() => { setPage(1); setStep("orders") }}><Users className="mb-3 text-primary" /><h3 className="font-semibold">Existing Profile or Review Group</h3><p className="mt-2 text-sm text-muted-foreground">Purchase additional or replacement cards from an existing order.</p><ArrowRight className="mt-4 size-4" /></button>
        </div>}
        {step === "orders" && <div className="space-y-3">
          {orders.isLoading ? <p role="status">Loading eligible orders…</p> : orders.isError ? <ErrorState error={orders.error} onRetry={() => orders.refetch()} /> : <>
            {!sections.length && <div className="space-y-3"><p>No eligible existing orders are available.</p><p className="text-sm text-muted-foreground">For another recipient’s profile, ask them to allow additional purchases for your previous order in My Card.</p><Button asChild><Link to="/shop">Shop for a New Profile</Link></Button></div>}
            {sections.map(({ title, field, quantity, icon: Icon, entries }) => (
              <section key={field} aria-labelledby={`repeat-orders-${field}`} className="space-y-2 rounded-xl border bg-muted/20 p-3 sm:p-4">
                <h3 id={`repeat-orders-${field}`} className="flex items-center gap-2 font-semibold">
                  <Icon className="size-4 text-primary" aria-hidden="true" />{title}
                </h3>
                {entries.map(({ order, targets: entriesForOrder }) => (
                  <button key={order.id} type="button" className="flex w-full items-start gap-3 rounded-xl border bg-background p-3 text-left hover:border-primary sm:p-4" onClick={() => selectOrder(order, field)}>
                    <Icon className="mt-0.5 size-4 shrink-0 text-primary" aria-hidden="true" />
                    <span className="min-w-0 flex-1 space-y-1 break-words">
                      <span className="block font-semibold">{order.order_number}</span>
                      <span className="block text-xs text-muted-foreground">{formatDate(order.date)} · {cardQuantity(order[quantity] ?? order.quantity)} · {order.status}</span>
                      {entriesForOrder.map((entry) => (
                        <span key={entry.source_id} className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
                          <span>{entry.product_name}</span>
                          <Badge className="max-w-full whitespace-normal text-left" variant={entry.purchase_configuration === "EXISTING" ? "secondary" : entry.configuration === "SHARED" ? "soft" : "outline"}>{configurationLabel(entry, true)}</Badge>
                          <span className="text-muted-foreground">{entry.full_name}</span>
                        </span>
                      ))}
                    </span>
                    <ArrowRight className="size-4 shrink-0 self-center" aria-hidden="true" />
                  </button>
                ))}
              </section>
            ))}
            <div className="flex justify-between"><Button variant="outline" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</Button><Button variant="outline" disabled={!orders.data?.pagination?.next} onClick={() => setPage(page + 1)}>Next</Button></div>
          </>}
        </div>}
        {step === "targets" && <div className="space-y-3">
          <h3 className="font-semibold">{isReview ? "Select Existing Review Group" : "Select Existing Profile"}</h3>
          {selectedOrder && <p className="text-sm text-muted-foreground">{selectedOrder.order_number}</p>}
          {!targets.length && <p role="status">{noTargets}</p>}
          {targets.map((entry) => (
            <button key={entry.source_id} type="button" className="flex w-full justify-between gap-3 rounded-xl border p-4 text-left hover:border-primary" onClick={() => selectTarget(entry)}>
              <span className="min-w-0 break-words">
                {isReviewTarget(entry) ? <ReviewGroupDetails group={entry} /> : <>{entry.profile_name}<span className="block text-sm text-muted-foreground">{entry.full_name}</span></>}
              </span>
              <ArrowRight className="size-4 shrink-0 self-center" aria-hidden="true" />
            </button>
          ))}
        </div>}
        {step === "quantity" && (!target ? <p role="status">{noTargets}</p> : <div className="space-y-4">
          {isReviewTarget(target) ? (
            <div className="space-y-2 rounded-xl border p-4">
              <p className="text-sm text-muted-foreground">Original order {target.original_order_number || selectedOrder?.order_number}</p>
              <ReviewGroupDetails group={target} />
            </div>
          ) : <p className="font-semibold">{target.profile_name} · {target.existing_cards} existing cards</p>}
          <p className="rounded-xl bg-primary/10 p-3 text-sm">{isReview ? "Additional cards will use the Google Review destination for this group." : "All additional NFC cards will be connected to the selected existing digital profile. No new digital profile or customer account will be created."}</p>
          {catalog.isLoading ? <p role="status">Loading current offers…</p> : catalog.isError ? <ErrorState error={catalog.error} onRetry={() => catalog.refetch()} /> : !product ? <p>{isReview ? "No compatible Google Review products are currently available." : "No compatible digital NFC products are currently available."}</p> : <>
            <label className="block text-sm">{isReview ? "Google Review Product" : "Digital NFC Product"}<select className="mt-1 block w-full rounded-lg border bg-background p-2" value={product.product_id} onChange={(e) => setProductId(e.target.value)}>{products.map((p) => <option key={p.product_id} value={p.product_id}>{p.name}</option>)}</select></label>
            {target?.product_id !== product.product_id && <p className="text-sm text-muted-foreground">Choose a current compatible product for this {isReview ? "review group" : "profile"}.</p>}
            <ProductDetails key={`${target.source_id}-${product.product_id}`} product={product} existingProfileName={target.profile_name || target.full_name} onBuyNow={checkout} pendingAction={busy ? "buy" : null} />
          </>}
        </div>)}
      </DialogContent>
    </Dialog>
  </>
}

export function RepeatPurchasePermissions() {
  const customer = useCustomerAuthStore((state) => state.customer)
  const client = useQueryClient()
  const query = useQuery({ queryKey: ["repeat-consents", customer?.id], queryFn: repeatPurchaseApi.consents, enabled: Boolean(customer) })
  const mutation = useMutation({ mutationFn: ({ sourceId, approved }: { sourceId: number; approved: boolean }) => repeatPurchaseApi.setConsent(sourceId, approved),
    onSuccess: () => { client.invalidateQueries({ queryKey: ["repeat-consents"] }); toast.success("Purchase permission updated.") },
    onError: (error) => toast.error(error instanceof Error ? error.message : "Could not update permission.") })
  if (query.isLoading) return <p role="status">Loading purchase permissions…</p>
  if (query.isError) return <ErrorState error={query.error} onRetry={() => query.refetch()} />
  if (!query.data?.length) return null
  return <section className="space-y-3 rounded-xl border bg-card p-4"><h2 className="font-semibold">Additional Card Purchase Permissions</h2>
    <p className="text-sm text-muted-foreground">Allow a previous purchaser to buy additional cards for your profile. This does not give them profile editing or card management access. Revoking permission also stops unfulfilled additional purchases.</p>
    {query.data.map((row) => <div key={row.source_id} className="flex flex-wrap items-center justify-between gap-3 rounded-lg border p-3"><span>{row.purchaser_name}<span className="block text-xs text-muted-foreground">{row.order_number}</span></span><Button variant="outline" disabled={mutation.isPending} onClick={() => mutation.mutate({ sourceId: row.source_id, approved: !row.approved })}>{row.approved ? "Revoke Permission" : "Allow Additional Purchases"}</Button></div>)}
  </section>
}
