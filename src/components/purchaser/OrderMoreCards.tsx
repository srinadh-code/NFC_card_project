import { useState } from "react"
import { Link, useNavigate } from "react-router-dom"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { ArrowLeft, ArrowRight, ShoppingCart, UserPlus, Users } from "lucide-react"
import { toast } from "sonner"
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from "@/components/ui/dialog"
import { Button } from "@/components/ui/button"
import { ProductDetails } from "@/components/shop/ProductDetails"
import { ErrorState } from "@/components/customer/ErrorState"
import { publicWebsiteApi } from "@/lib/contentApi"
import { repeatPurchaseApi, CARD_TYPE_MAP, type RepeatOrder, type RepeatTarget } from "@/lib/api"
import { useCart } from "@/hooks/useCart"
import { unitPriceFor } from "@/lib/order-card-pricing"
import { formatDate } from "@/lib/mock-api"
import { useCustomerAuthStore } from "@/store/auth-store"

export function OrderMoreCards() {
  const customer = useCustomerAuthStore((state) => state.customer)
  const [open, setOpen] = useState(false)
  const [step, setStep] = useState<"type" | "orders" | "profiles" | "quantity">("type")
  const [page, setPage] = useState(1)
  const [order, setOrder] = useState<RepeatOrder | null>(null)
  const [target, setTarget] = useState<RepeatTarget | null>(null)
  const [productId, setProductId] = useState("")
  const [busy, setBusy] = useState(false)
  const navigate = useNavigate()
  const { addLineAsync } = useCart()
  const orders = useQuery({ queryKey: ["repeat-orders", customer?.id, page], queryFn: () => repeatPurchaseApi.orders(page), enabled: Boolean(customer) && open && step !== "type" })
  const catalog = useQuery({ queryKey: ["content", "public-order-card"], queryFn: publicWebsiteApi.getOrderCard, enabled: open && step === "quantity" })
  const products = (catalog.data?.products ?? []).filter((p) => p.card_type !== "REVIEW")
  const product = products.find((p) => p.product_id === productId) ?? products.find((p) => p.product_id === target?.product_id) ?? products[0]
  function selectTarget(value: RepeatTarget) { setTarget(value); setProductId(""); setStep("quantity") }
  async function checkout(qty: number) {
    if (!product || !target) return
    setBusy(true)
    try {
      await addLineAsync({ productId: product.product_id, name: product.name, qty,
        cardType: CARD_TYPE_MAP[product.card_type] ?? "Custom", profileConfiguration: "SHARED",
        repeatSourceId: target.source_id, color: { name: product.color_name || "Standard", hex: product.color_hex }, price: unitPriceFor(product, qty) })
      setOpen(false); navigate("/checkout")
    } catch (error) { toast.error(error instanceof Error ? error.message : "Could not start checkout.") }
    finally { setBusy(false) }
  }
  return <>
    <Button variant="secondary" className="bg-[#F79633] font-semibold text-[#010101] shadow-[0_2px_6px_#01010126] hover:bg-[#F47935]" onClick={() => { setStep("type"); setOpen(true) }}><ShoppingCart />Order More Cards</Button>
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-5xl">
        <DialogHeader><DialogTitle>{step === "quantity" ? "Purchase Additional NFC Cards" : "Order More Cards"}</DialogTitle>
          <DialogDescription>Choose how you would like to purchase your NFC cards.</DialogDescription></DialogHeader>
        {step !== "type" && <Button variant="ghost" className="w-fit" onClick={() => setStep(step === "orders" ? "type" : step === "profiles" ? "orders" : (order?.profiles.length ?? 0) > 1 ? "profiles" : "orders")}><ArrowLeft />Back</Button>}
        {step === "type" && <div className="grid gap-4 sm:grid-cols-2">
          <Link to="/shop" className="rounded-xl border p-6 transition hover:border-primary hover:bg-primary/5"><UserPlus className="mb-3 text-primary" /><h3 className="font-semibold">New Profile</h3><p className="mt-2 text-sm text-muted-foreground">Purchase NFC cards for a new individual or business profile.</p><ArrowRight className="mt-4 size-4" /></Link>
          <button className="rounded-xl border p-6 text-left transition hover:border-primary hover:bg-primary/5" onClick={() => { setPage(1); setStep("orders") }}><Users className="mb-3 text-primary" /><h3 className="font-semibold">Existing Profile</h3><p className="mt-2 text-sm text-muted-foreground">Purchase additional or replacement cards for a previously created profile.</p><ArrowRight className="mt-4 size-4" /></button>
        </div>}
        {step === "orders" && <div className="space-y-3">
          {orders.isLoading ? <p role="status">Loading eligible orders…</p> : orders.isError ? <ErrorState error={orders.error} onRetry={() => orders.refetch()} /> : <>
            {!orders.data?.items.length && <div className="space-y-3"><p>No eligible existing profiles are available. You can purchase cards for a new profile instead.</p><p className="text-sm text-muted-foreground">For another recipient’s profile, ask them to allow additional purchases for your previous order in My Card.</p><Button asChild><Link to="/shop">Shop for a New Profile</Link></Button></div>}
            {orders.data?.items.map((value) => <button key={value.id} className="flex w-full items-center justify-between gap-3 rounded-xl border p-4 text-left hover:border-primary" onClick={() => { setOrder(value); value.profiles.length === 1 ? selectTarget(value.profiles[0]) : setStep("profiles") }}>
              <span><span className="block font-semibold">{value.order_number}</span><span className="text-xs text-muted-foreground">{formatDate(value.date)} · {value.quantity} cards · {value.status}</span>
                {value.profiles.map((p) => <span key={p.profile_id} className="block text-sm">{p.product_name} · {p.configuration === "SHARED" ? "Shared Business Profile" : "Individual Profiles"} · {p.profile_name}</span>)}</span><ArrowRight className="size-4 shrink-0" />
            </button>)}
            <div className="flex justify-between"><Button variant="outline" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</Button><Button variant="outline" disabled={!orders.data?.pagination?.next} onClick={() => setPage(page + 1)}>Next</Button></div>
          </>}
        </div>}
        {step === "profiles" && <div className="space-y-3"><h3 className="font-semibold">Select Existing Profile</h3>{order?.profiles.map((p) => <button key={p.profile_id} className="flex w-full justify-between rounded-xl border p-4 text-left hover:border-primary" onClick={() => selectTarget(p)}><span>{p.profile_name}<span className="block text-sm text-muted-foreground">{p.full_name}</span></span><ArrowRight className="size-4" /></button>)}</div>}
        {step === "quantity" && <div className="space-y-4">
          <p className="font-semibold">{target?.profile_name} · {target?.existing_cards} existing cards</p>
          <p className="rounded-xl bg-primary/10 p-3 text-sm">All additional NFC cards will be connected to the selected existing digital profile. No new digital profile or customer account will be created.</p>
          {catalog.isLoading ? <p role="status">Loading current offers…</p> : catalog.isError ? <ErrorState error={catalog.error} onRetry={() => catalog.refetch()} /> : !product ? <p>No compatible digital NFC products are currently available.</p> : <>
            <label className="block text-sm">Digital NFC Product<select className="mt-1 block w-full rounded-lg border bg-background p-2" value={product.product_id} onChange={(e) => setProductId(e.target.value)}>{products.map((p) => <option key={p.product_id} value={p.product_id}>{p.name}</option>)}</select></label>
            {target?.product_id !== product.product_id && <p className="text-sm text-muted-foreground">Choose a current compatible product for this profile.</p>}
            <ProductDetails key={`${target?.source_id}-${product.product_id}`} product={product} existingProfileName={target?.profile_name} onBuyNow={checkout} pendingAction={busy ? "buy" : null} />
          </>}
        </div>}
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
