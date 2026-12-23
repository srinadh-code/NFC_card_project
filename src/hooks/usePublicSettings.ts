import { useQuery } from "@tanstack/react-query"
import { publicWebsiteApi } from "@/lib/contentApi"
import type { PublicGeneralSettings } from "@/types/content"
import { DISABLED_SUPPORT } from "@/lib/support-contact"
import { normalizeContactEmail } from "@/lib/utils"

// Shown only while the query is loading or if the public settings API is
// temporarily unreachable — see Navbar/Footer/Contact/public price+date
// displays, all of which call this hook instead of hardcoding these values.
// The database-backed Admin Settings > General row remains the single
// source of truth whenever the request succeeds; this is purely a
// resilience fallback, never a substitute for it.
const FALLBACK_SETTINGS: PublicGeneralSettings = {
  ...DISABLED_SUPPORT,
  site_name: "VR's GATEWAY",
  site_phone: "",
  site_address: "Mulugu, Telangana, India",
  currency: "INR",
  timezone: "Asia/Kolkata",
  office_name: "VR's GATEWAY",
  office_address_line1: "",
  office_address_line2: "",
  office_landmark: "",
  office_locality: "",
  office_city: "Mulugu",
  office_district: "",
  office_state: "Telangana",
  office_pincode: "",
  office_country: "India",
  office_phone: "",
  support_email: "",
  support_phone: "",
  website_url: "https://nfc-card-project-peach.vercel.app",
  company_logo_url: null,
  favicon_url: null,
}

/**
 * Public-site read of Admin Settings > General (site name/support email/phone/
 * address/currency/timezone). Backed by React Query, so Navbar + Footer +
 * Contact (and any other consumer) share one de-duped network call and one
 * cache entry (`queryKey: ["settings", "public"]`) — no per-component
 * fetching. `settings` is always a fully-populated object (fetched data, or
 * the fallback above while loading/on error) so consumers never need to
 * null-check individual fields.
 */
export function usePublicSettings({ refetchInterval = false }: { refetchInterval?: number | false } = {}) {
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["settings", "public"],
    queryFn: publicWebsiteApi.getSettings,
    staleTime: 5 * 60_000,
    refetchInterval,
    refetchOnMount: "always",
    refetchOnWindowFocus: "always",
    refetchOnReconnect: "always",
  })

  return {
    settings: { ...(data ?? FALLBACK_SETTINGS), support_email: normalizeContactEmail(data?.support_email) },
    isLoading,
    isError,
    refetch,
  }
}
