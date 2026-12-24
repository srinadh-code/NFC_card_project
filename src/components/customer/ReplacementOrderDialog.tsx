import { useQuery } from "@tanstack/react-query"
import { ArrowRight, CheckCircle2 } from "lucide-react"
import { useNavigate } from "react-router-dom"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { usePublicSettings } from "@/hooks/usePublicSettings"
import { repeatPurchaseApi } from "@/lib/api"
import { formatCurrency } from "@/lib/mock-api"

export function ReplacementOrderDialog({ cardId, customerId, onClose }: {
  cardId: string | null
  customerId: string
  onClose: () => void
}) {
  const navigate = useNavigate()
  const { settings } = usePublicSettings()
  const selection = { replacement_card_id: Number(cardId) }
  const quote = useQuery({
    queryKey: ["existing-profile-quote", customerId, selection],
    queryFn: () => repeatPurchaseApi.quote(selection),
    enabled: Boolean(cardId),
    retry: false,
  })
  const replacement = quote.data?.replacement
  const cart = quote.data?.cart
  const review = replacement?.card_type === "REVIEW"
  const configuration = replacement?.configuration === "SHARED"
    ? (review ? "Shared Business Review" : "Shared Profile")
    : (review ? "Individual Review" : "Individual Profile")
  const money = (amount: number) => formatCurrency(amount, settings.currency)

  return <Dialog open={Boolean(cardId)} onOpenChange={(open) => { if (!open) onClose() }}>
    <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-lg">
      <DialogHeader>
        <DialogTitle>Order Replacement Card</DialogTitle>
        <DialogDescription>Replace one physical NFC card for your existing {review ? "Review group" : "profile"}.</DialogDescription>
      </DialogHeader>
      {quote.isPending ? <p role="status" className="text-sm text-muted-foreground">Loading replacement details…</p>
        : quote.isError || !replacement || !cart ? <p role="alert" className="text-sm text-destructive">
          {quote.error?.message || "This card is no longer available for replacement."}
        </p> : <>
          <div className="space-y-1 rounded-xl border bg-muted/40 p-3 text-sm">
            <p className="text-muted-foreground">Replacing lost card</p>
            <p className="font-semibold">Card ID: {replacement.card_id}</p>
            <p>Original Order: {replacement.original_order_number}</p>
            <Badge variant="destructive">Lost</Badge>
          </div>
          <div className="space-y-2 rounded-xl border p-3 text-sm">
            <p className="text-muted-foreground">{review ? "Existing Review Group" : "Existing Profile"}</p>
            <p className="font-semibold">{replacement.display_name}</p>
            <Badge variant="soft">{configuration}</Badge>
            <p className="flex items-start gap-2"><CheckCircle2 className="mt-0.5 size-4 shrink-0 text-success" /> Your existing profile and data will be retained.</p>
          </div>
          <div className="space-y-2 text-sm">
            <h3 className="font-semibold">Order Summary</h3>
            <dl className="space-y-2">
              <div className="flex justify-between gap-3"><dt>Replacement NFC Card</dt><dd>1</dd></div>
              <div className="flex justify-between gap-3"><dt>New Digital Profiles</dt><dd>0</dd></div>
              {review && <div className="flex justify-between gap-3"><dt>New Review Destinations</dt><dd>0</dd></div>}
              <div className="flex justify-between gap-3"><dt>Card Price</dt><dd>{money(cart.subtotal)}</dd></div>
              {cart.discount > 0 && <div className="flex justify-between gap-3 text-success"><dt>Discounts</dt><dd>−{money(cart.discount)}</dd></div>}
              <div className="flex justify-between gap-3 border-t pt-2 font-semibold"><dt>Total</dt><dd>{money(cart.total)}</dd></div>
            </dl>
          </div>
          <Button className="w-full" onClick={() => navigate("/checkout", { state: { existingProfilePurchase: selection, purchaserId: customerId } })}>
            Continue to Checkout <ArrowRight />
          </Button>
        </>}
    </DialogContent>
  </Dialog>
}
