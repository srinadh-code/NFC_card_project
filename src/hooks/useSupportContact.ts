import { usePublicSettings } from "@/hooks/usePublicSettings"
import { supportContactLinks, type SupportContext } from "@/lib/support-contact"

/** Shares the public settings cache across navigation and dashboard switches. */
export function useSupportContact(context: SupportContext) {
  const { settings, isLoading, isError, refetch } = usePublicSettings({ refetchInterval: 60_000 })
  const links = supportContactLinks(settings, context)
  async function refreshLinks() {
    const result = await refetch()
    return supportContactLinks(result.data ?? settings, context)
  }
  return { ...links, isLoading, isError, refreshLinks }
}
