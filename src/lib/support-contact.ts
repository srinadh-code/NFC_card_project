import type { SupportContactSettings } from "@/types/content"

export type SupportContext = "public" | "customer" | "purchaser"

export const SUPPORT_MESSAGES = {
  public: "Hello VR's Gateway Team! I would like to know more about your NFC cards and digital identity services. Please assist me.",
  customer: "Hello VR's Gateway Support Team! I need assistance with my NFC card or digital profile.",
  purchaser: "Hello VR's Gateway Support Team! I need assistance with my NFC card purchase or order.",
}

export const DISABLED_SUPPORT: SupportContactSettings = {
  whatsapp_enabled: false,
  whatsapp_number: "",
  calling_enabled: false,
  calling_number: "",
  whatsapp_public_message: SUPPORT_MESSAGES.public,
  whatsapp_customer_message: SUPPORT_MESSAGES.customer,
  whatsapp_purchaser_message: SUPPORT_MESSAGES.purchaser,
}

export function normalizeSupportNumber(value: unknown): string {
  if (typeof value !== "string" || !/^\+?[0-9 ()-]+$/.test(value.trim())) return ""
  const digits = value.trim().replace(/[ ()-]/g, "").replace(/^\+/, "").replace(/^00/, "")
  if (!value.trim().startsWith("+") && !value.trim().startsWith("00")) {
    return /^[6-9][0-9]{9}$/.test(digits) ? `+91${digits}` : ""
  }
  if (digits.startsWith("91") && !/^91[6-9][0-9]{9}$/.test(digits)) return ""
  return /^[1-9][0-9]{7,14}$/.test(digits) ? `+${digits}` : ""
}

export function supportContactLinks(settings: Partial<SupportContactSettings> & { site_phone?: string }, context: SupportContext) {
  const whatsapp = normalizeSupportNumber(settings.site_phone)
  const calling = whatsapp
  const message = settings[`whatsapp_${context}_message`]?.trim() || SUPPORT_MESSAGES[context]
  return {
    whatsappHref: whatsapp
      ? `https://wa.me/${whatsapp.slice(1)}?text=${encodeURIComponent(message)}` : null,
    callingHref: calling ? `tel:${calling}` : null,
    callingNumber: calling,
  }
}
