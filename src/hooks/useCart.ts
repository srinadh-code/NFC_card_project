import { toast } from "sonner"
import { MAX_CARD_QTY, clampQty, validCardQuantity } from "@/lib/checkout-recipients"
import { useEffect, useRef } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { useCustomerAuthStore } from "@/store/auth-store"
import { useCartStore } from "@/store/cart-store"
import { ApiError, cartApi, CARD_TYPE_MAP, type ApiCartItem } from "@/lib/api"
import type { CardType, CartLine } from "@/types"
import type { PublicOrderCardPayload } from "@/types/content"
import { unitPriceFor } from "@/lib/order-card-pricing"

export function toFrontendCartLine(item: ApiCartItem): CartLine {
  return {
    lineId: String(item.id),
    repeatSourceId: item.repeat_source_id ?? undefined,
    repeatRecipient: item.repeat_recipient,
    productId: item.product_id,
    profileConfiguration: item.profile_configuration ?? "INDIVIDUAL",
    name: item.name,
    cardType: CARD_TYPE_MAP[item.card_type] ?? "Custom",
    color: { name: item.color_name, hex: item.color_hex },
    qty: item.qty,
    // The current per-card price for this quantity (bulk tier), before any
    // promotional offer — falls back to the stored price for a line with no
    // catalog product.
    price: Number(item.original_price ?? item.price),
    finalPrice: item.final_price != null ? Number(item.final_price) : undefined,
    discountAmount: item.discount_amount != null ? Number(item.discount_amount) : undefined,
    offerTitle: item.offer_title,
    pricingTier: item.pricing_tier,
  }
}

function toApiCartItem(line: Omit<CartLine, "lineId">) {
  return {
    repeat_source_id: line.repeatSourceId,
    product_id: line.productId,
    profile_configuration: line.profileConfiguration ?? "INDIVIDUAL",
    name: line.name,
    card_type: (line.cardType as CardType).toUpperCase(),
    color_name: line.color.name,
    color_hex: line.color.hex,
    qty: line.qty,
    price: line.price,
  }
}

// Module-level (not per-component) so the pre-login-guest-cart merge runs
// exactly once per login no matter how many components on the page call
// useCart() simultaneously (e.g. Navbar's badge + the Cart page itself) —
// a per-component useRef would let each mounted instance race to merge
// the same guest lines a second time.
let mergedForCustomerId: string | null = null

/**
 * The single interface every cart-consuming component uses — Navbar's
 * badge, Shop.tsx's "Add to Cart", Cart.tsx, and Checkout.tsx. Not logged
 * in: reads/writes the local guest store (cart-store.ts). Logged in:
 * reads/writes that customer's real backend cart
 * (customer_management.customer_cart, keyed by request.user server-side,
 * and by `["cart", customer.id]` here so React Query never serves one
 * customer's cached cart to another). Same returned shape either way, so
 * callers never need to know which source is active.
 */
export function useCart(enabled = true) {
  const customer = useCustomerAuthStore((s) => s.customer)
  const queryClient = useQueryClient()

  const guestLines = useCartStore((s) => s.lines)
  const guestAddLine = useCartStore((s) => s.addLine)
  const guestUpdateQty = useCartStore((s) => s.updateQty)
  const guestRemoveLine = useCartStore((s) => s.removeLine)
  const guestClearCart = useCartStore((s) => s.clearCart)

  const cartQuery = useQuery({
    queryKey: ["cart", customer?.id],
    queryFn: cartApi.get,
    enabled: enabled && Boolean(customer),
  })

  const mergedGuestLinesRef = useRef(guestLines)
  mergedGuestLinesRef.current = guestLines

  useEffect(() => {
    if (!enabled || !customer) return
    if (mergedForCustomerId === customer.id) return
    mergedForCustomerId = customer.id
    const lines = mergedGuestLinesRef.current
    if (lines.length === 0) return
    ;(async () => {
      for (const line of lines) {
        await cartApi.addItem(toApiCartItem(line))
        // Remove only committed lines, so a later rejected line cannot
        // replay already merged quantities at the next login.
        useCartStore.getState().removeLine(line.lineId)
      }
    })().catch((error) => {
      toast.error(error instanceof Error ? error.message : "Some cart items could not be added. Please check your cart.")
    }).finally(() => {
      queryClient.invalidateQueries({ queryKey: ["cart", customer.id] })
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [customer?.id, enabled])

  const addMutation = useMutation({
    mutationFn: (line: Omit<CartLine, "lineId">) => cartApi.addItem(toApiCartItem(line)),
    onSuccess: (cart) => queryClient.setQueryData(["cart", customer?.id], cart),
  })
  const updateMutation = useMutation({
    mutationFn: ({ lineId, qty }: { lineId: string; qty: number }) => cartApi.updateQty(Number(lineId), qty),
    onSuccess: (cart) => queryClient.setQueryData(["cart", customer?.id], cart),
    onError: (error) => toast.error(error instanceof Error ? error.message : "Couldn't update this quantity."),
  })
  const removeMutation = useMutation({
    mutationFn: (lineId: string) => cartApi.remove(Number(lineId)),
    onSuccess: (cart) => queryClient.setQueryData(["cart", customer?.id], cart),
  })

  // Real, backend-validated promo code — see common/discounts.py. Applying
  // IS the validation (no separate "check" step): a rejected code is
  // never stored, so there's no window where the UI shows a code that
  // isn't actually in effect.
  const applyPromoMutation = useMutation({
    mutationFn: (code: string) => cartApi.applyPromoCode(code),
    onSuccess: (cart) => {
      queryClient.setQueryData(["cart", customer?.id], cart)
      queryClient.invalidateQueries({ queryKey: ["cart-offers"] })
    },
  })
  const removePromoMutation = useMutation({
    mutationFn: () => cartApi.removePromoCode(),
    onSuccess: (cart) => {
      queryClient.setQueryData(["cart", customer?.id], cart)
      queryClient.invalidateQueries({ queryKey: ["cart-offers"] })
    },
  })

  // The "Apply Offer" button — for an offer with no promo code (see
  // ApiOfferOption). Also invalidates the offers list itself: applying one
  // moves it from `available` into `applied` there.
  const applyOfferMutation = useMutation({
    mutationFn: (offerId: number) => cartApi.applyOffer(offerId),
    onSuccess: (cart) => {
      queryClient.setQueryData(["cart", customer?.id], cart)
      queryClient.invalidateQueries({ queryKey: ["cart-offers"] })
    },
  })
  const removeOfferMutation = useMutation({
    mutationFn: () => cartApi.removeOffer(),
    onSuccess: (cart) => {
      queryClient.setQueryData(["cart", customer?.id], cart)
      queryClient.invalidateQueries({ queryKey: ["cart-offers"] })
    },
  })

  const backendLines = (cartQuery.data?.items ?? []).map(toFrontendCartLine)
  // A guest line keeps the price it was added at; re-price it by its
  // current quantity with the same bulk-tier rule the backend charges, when
  // the catalog is already loaded. The backend re-prices everything anyway
  // once the guest logs in and their lines move to the server cart.
  const catalog = queryClient.getQueryData<PublicOrderCardPayload>(["content", "public-order-card"])
  const pricedGuestLines = guestLines.map((line) => {
    const product = catalog?.products.find((p) => p.product_id === line.productId)
    return product ? { ...line, name: product.name, price: unitPriceFor(product, line.qty) } : line
  })
  const lines = customer ? backendLines : pricedGuestLines
  const subtotal = () =>
    customer && cartQuery.data ? cartQuery.data.subtotal : lines.reduce((sum, l) => sum + l.price * l.qty, 0)
  // A guest (pre-login) cart has no server row to price a promo code (or
  // the first-order discount) against — real discounts only exist once
  // there's a real backend cart, so these are all 0/false rather than
  // ever guessing client-side.
  const discount = customer && cartQuery.data ? cartQuery.data.discount : 0
  const promotionalDiscount = customer && cartQuery.data ? cartQuery.data.promotional_discount : 0
  const firstOrderDiscountAmount = customer && cartQuery.data ? cartQuery.data.first_order_discount_amount : 0
  const firstOrderDiscountPercentage = customer && cartQuery.data ? cartQuery.data.first_order_discount_percentage : null
  const isFirstOrder = customer && cartQuery.data ? cartQuery.data.is_first_order : false
  const total = customer && cartQuery.data ? cartQuery.data.total : subtotal()

  return {
    lines,
    isLoading: customer ? cartQuery.isLoading : false,
    subtotal,
    discount,
    promotionalDiscount,
    firstOrderDiscountAmount,
    firstOrderDiscountPercentage,
    isFirstOrder,
    total,
    promoCode: customer ? (cartQuery.data?.promo_code ?? "") : "",
    promoCodeError: customer ? (cartQuery.data?.promo_code_error ?? null) : null,
    applyPromoCode: async (code: string) => {
      if (!customer) return { success: false, message: "Log in to apply a promo code." }
      try {
        await applyPromoMutation.mutateAsync(code)
        return { success: true, message: "Promo code applied." }
      } catch (err) {
        return { success: false, message: err instanceof ApiError ? err.message : "Couldn't apply that code." }
      }
    },
    removePromoCode: () => customer && removePromoMutation.mutate(),
    isApplyingPromo: applyPromoMutation.isPending,
    applyOffer: async (offerId: number) => {
      if (!customer) return { success: false, message: "Log in to apply this offer." }
      try {
        await applyOfferMutation.mutateAsync(offerId)
        return { success: true, message: "Offer applied." }
      } catch (err) {
        return { success: false, message: err instanceof ApiError ? err.message : "Couldn't apply that offer." }
      }
    },
    removeOffer: () => customer && removeOfferMutation.mutate(),
    isApplyingOffer: applyOfferMutation.isPending,
    addLine: (line: Omit<CartLine, "lineId">) => {
      if (!validCardQuantity(line.qty) || lines.reduce((count, item) => count + item.qty, 0) + line.qty > MAX_CARD_QTY) {
        toast.error("Your cart can contain a maximum of 10 cards.")
        return
      }
      if (customer) addMutation.mutate(line)
      else guestAddLine(line)
    },
    // Same as addLine, but resolves only once the line is really in the
    // cart (rejects with the backend's ApiError otherwise).
    addLineAsync: async (line: Omit<CartLine, "lineId">) => {
      if (!validCardQuantity(line.qty) || (customer ? backendLines : useCartStore.getState().lines).reduce((count, item) => count + item.qty, 0) + line.qty > MAX_CARD_QTY) {
        throw new Error("Your cart can contain a maximum of 10 cards. Update your cart before adding more.")
      }
      if (customer) await addMutation.mutateAsync(line)
      else guestAddLine(line)
    },
    isAdding: addMutation.isPending,
    updateQty: (lineId: string, qty: number) => {
      const otherQty = lines.reduce((count, line) => count + (line.lineId === lineId ? 0 : line.qty), 0)
      const nextQty = Math.min(clampQty(qty), Math.max(1, MAX_CARD_QTY - otherQty))
      if (customer) updateMutation.mutate({ lineId, qty: nextQty })
      else guestUpdateQty(lineId, nextQty)
    },
    removeLine: (lineId: string) => {
      if (customer) removeMutation.mutate(lineId)
      else guestRemoveLine(lineId)
    },
    // The real clearing already happens server-side the moment an order
    // is created from this customer's cart (see orders/views.py) — this
    // just makes the frontend re-fetch so the UI reflects that.
    clearCart: () => {
      if (customer) queryClient.invalidateQueries({ queryKey: ["cart", customer.id] })
      else guestClearCart()
    },
  }
}
