import { useQuery } from "@tanstack/react-query"
import { googleReviewApi } from "@/lib/api"
import { useCustomerAuthStore } from "@/store/auth-store"

export const googleReviewKey = (customerId?: string, groupId?: string) => groupId ? ["google-review", customerId, groupId] : ["google-review", customerId] as const

export function useGoogleReview(groupId?: string) {
  const customer = useCustomerAuthStore((state) => state.customer)
  return useQuery({
    queryKey: googleReviewKey(customer?.id, groupId),
    queryFn: () => googleReviewApi.get(groupId),
    enabled: Boolean(customer),
    refetchOnWindowFocus: true,
    refetchInterval: 30_000,
  })
}
