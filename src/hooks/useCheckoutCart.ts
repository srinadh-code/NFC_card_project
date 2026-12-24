import { useState } from "react"
import { useQuery } from "@tanstack/react-query"
import { useLocation } from "react-router-dom"
import { repeatPurchaseApi, type ExistingProfilePurchase } from "@/lib/api"
import { useCustomerAuthStore } from "@/store/auth-store"
import { toFrontendCartLine, useCart } from "@/hooks/useCart"

/** A route-scoped selection, never added to or restored over the normal cart. */
export function useCheckoutCart() {
  const { state, key } = useLocation()
  const customer = useCustomerAuthStore((s) => s.customer)
  const selection = state?.existingProfilePurchase as ExistingProfilePurchase | undefined
  const normal = useCart(!selection)
  const [discount, setDiscount] = useState<{ key: string; promo_code: string; offer_id: number | null }>({ key, promo_code: "", offer_id: null })
  const discounts = discount.key === key ? discount : { key, promo_code: "", offer_id: null }
  const purchase = selection ? { ...selection, promo_code: discounts.promo_code, offer_id: discounts.offer_id } : undefined
  const authorized = Boolean(customer && state?.purchaserId === customer.id)
  const quote = useQuery({
    queryKey: ["existing-profile-quote", customer?.id, purchase],
    queryFn: () => repeatPurchaseApi.quote(purchase!),
    enabled: Boolean(purchase) && authorized,
    retry: false,
  })
  const [applying, setApplying] = useState(false)
  async function apply(promo_code: string, offer_id: number | null) {
    if (!purchase || !authorized) return { success: false, message: "Please select an authorized existing profile." }
    setApplying(true)
    try {
      await repeatPurchaseApi.quote({ ...purchase, promo_code, offer_id })
      setDiscount({ key, promo_code, offer_id })
      return { success: true, message: promo_code ? "Promo code applied." : "Offer applied." }
    } catch (error) {
      return { success: false, message: error instanceof Error ? error.message : "Could not apply this offer." }
    } finally { setApplying(false) }
  }
  // Never fall back to the normal cart on a missing/unauthorized/failed quote.
  const data = authorized && !quote.isError ? quote.data?.cart : undefined
  const lines = (data?.items ?? []).map(toFrontendCartLine)
  return selection ? {
    ...normal,
    existingProfilePurchase: purchase,
    replacement: data ? quote.data?.replacement : undefined,
    availableOffers: quote.data?.offers,
    offersLoading: quote.isFetching,
    lines,
    isLoading: quote.isFetching,
    subtotal: () => data?.subtotal ?? 0,
    promotionalDiscount: data?.promotional_discount ?? 0,
    firstOrderDiscountAmount: data?.first_order_discount_amount ?? 0,
    firstOrderDiscountPercentage: data?.first_order_discount_percentage ?? null,
    isFirstOrder: data?.is_first_order ?? false,
    discount: data?.discount ?? 0,
    total: data?.total ?? 0,
    promoCode: data?.promo_code ?? "",
    promoCodeError: data?.promo_code_error ?? null,
    applyPromoCode: (code: string) => apply(code, null),
    removePromoCode: () => { setDiscount({ key, promo_code: "", offer_id: null }) },
    applyOffer: (id: number) => apply("", id),
    removeOffer: () => { setDiscount({ key, promo_code: "", offer_id: null }) },
    isApplyingPromo: applying,
    isApplyingOffer: applying,
    clearCart: () => {},
  } : { ...normal, existingProfilePurchase: undefined, replacement: undefined, availableOffers: undefined, offersLoading: false }
}
