import type { QueryClient } from "@tanstack/react-query"
import { googleReviewKey } from "@/hooks/useGoogleReview"

export const customerCardsKey = (customerId?: string) => ["nfc-cards-mine", customerId] as const
export const customerDashboardKey = (customerId?: string) => ["customer-dashboard", customerId] as const

export function refreshCustomerCards(client: QueryClient, customerId?: string) {
  return Promise.all([
    client.invalidateQueries({ queryKey: customerCardsKey(customerId) }),
    client.invalidateQueries({ queryKey: customerDashboardKey(customerId) }),
    client.invalidateQueries({ queryKey: googleReviewKey(customerId) }),
  ])
}
