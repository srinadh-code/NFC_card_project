import { safeNfcDestination } from "./nfc-destination.ts"

/** Shared checkout rules for card quantities and recipient contact snapshots. */
export const MAX_CARD_QTY = 10
export type CheckoutCardType = "CUSTOM" | "WOODEN" | "REVIEW"

export interface CheckoutRecipient {
  repeat_source_id?: number
  profile_name?: string
  profile_configuration?: "INDIVIDUAL" | "SHARED"
  quantity?: number
  full_name: string
  email: string
  phone: string
  card_type?: CheckoutCardType
  product_id?: string
  business_name?: string
  google_review_url?: string
}

export interface RepeatRecipient {
  full_name: string; email: string; phone: string; profile_id?: number; review_group_id?: number;
  profile_name: string; previous_order: string; business_name?: string; google_review_url?: string;
}

export function recipientAllocationFamily(cardType?: string): "DIGITAL" | "REVIEW" {
  return cardType === "REVIEW" ? "REVIEW" : "DIGITAL"
}

type RecipientEmailSlot = Pick<CheckoutRecipient, "email" | "card_type" | "repeat_source_id">

export function hasDuplicateRecipientEmail(recipients: RecipientEmailSlot[], index: number) {
  const recipient = recipients[index]
  const email = recipient.email.trim().toLowerCase()
  const family = recipientAllocationFamily(recipient.card_type)
  const newReview = (slot: RecipientEmailSlot) => slot.card_type === "REVIEW" && !slot.repeat_source_id
  return Boolean(email && recipients.some((other, slot) => slot !== index
    && other.email.trim().toLowerCase() === email && recipientAllocationFamily(other.card_type) === family
    && !(newReview(recipient) && newReview(other))))
}

function validReviewUrl(value: string) {
  if (value.length > 2048 || /[\x00-\x20\x7f\\#]/.test(value)) return false
  if (!/^https:\/\/(?:maps\.app\.goo\.gl|g\.page|maps\.google\.com|www\.google\.com|search\.google\.com)\//i.test(value)) return false
  const url = new URL(value)
  if (url.hostname === "maps.app.goo.gl" || url.hostname === "g.page") {
    return /^\/(?:r\/)?[A-Za-z0-9_-]+(?:\/review)?\/?$/.test(url.pathname)
  }
  if (url.hostname === "search.google.com" && url.pathname === "/local/writereview/") url.pathname = "/local/writereview"
  return Boolean(safeNfcDestination(url.href, "https://checkout.invalid"))
}

/** Match each contact slot to a real cart unit; the server verifies this association. */
export function associateRecipientProducts(
  recipients: CheckoutRecipient[],
  lines: { productId: string; cardType: string; qty: number; repeatSourceId?: number; repeatRecipient?: Pick<RepeatRecipient, "full_name" | "email" | "phone" | "business_name" | "google_review_url"> | null; profileConfiguration?: "INDIVIDUAL" | "SHARED" }[],
): CheckoutRecipient[] {
  const slots = lines.flatMap((line) => Array.from({ length: Math.max(0, Math.min(MAX_CARD_QTY, line.profileConfiguration === "SHARED" ? 1 : line.qty)) }, () => ({
    ...(line.repeatRecipient ?? {}), repeat_source_id: line.repeatSourceId,
    ...(line.repeatSourceId && line.cardType.toUpperCase() === "REVIEW" ? {
      business_name: line.repeatRecipient?.business_name ?? "", google_review_url: line.repeatRecipient?.google_review_url ?? "",
    } : {}),
    profile_configuration: line.profileConfiguration ?? "INDIVIDUAL", quantity: line.profileConfiguration === "SHARED" ? line.qty : 1,
    product_id: line.productId, card_type: line.cardType.toUpperCase() as CheckoutCardType,
  })))
  return resizeRecipients(recipients, slots.length).map((recipient, index) => ({ ...recipient, ...slots[index] }))
}

export type RecipientErrors = Partial<Record<keyof CheckoutRecipient, string>>

export function reviewBusinessErrors(errors: unknown, count: number): RecipientErrors[] | null {
  if (!errors || typeof errors !== "object" || Array.isArray(errors)) return null
  const entries = Array.from({ length: count }, (_, index) => {
    const row = (errors as Record<string, unknown>)[index]
    const fields: RecipientErrors = {}
    if (!row || typeof row !== "object") return fields
    for (const key of ["business_name", "google_review_url"] as const) {
      const value = (row as Record<string, unknown>)[key]
      if (Array.isArray(value) && typeof value[0] === "string") fields[key] = value[0]
    }
    return fields
  })
  return entries.some((entry) => entry.business_name || entry.google_review_url) ? entries : null
}

export function clampQty(qty: number): number {
  if (!Number.isFinite(qty)) return 1
  return Math.min(MAX_CARD_QTY, Math.max(1, Math.round(qty)))
}

export function validCardQuantity(qty: number): boolean {
  return Number.isInteger(qty) && qty >= 1 && qty <= MAX_CARD_QTY
}

export const emptyRecipient = (): CheckoutRecipient => ({ full_name: "", email: "", phone: "" })

/** Slot positions are stable: changing quantity keeps every remaining entry. */
export function resizeRecipients(recipients: CheckoutRecipient[], count: number): CheckoutRecipient[] {
  return Array.from({ length: Math.max(0, Math.min(MAX_CARD_QTY, Math.trunc(count))) }, (_, index) => ({
    ...emptyRecipient(), ...recipients[index],
  }))
}

/**
 * Recipient mobile numbers: an Indian mobile number written as 9876543210,
 * 919876543210 or +919876543210. The 10-digit number must start with 6-9;
 * spaces, letters and other symbols are rejected. Mirrors
 * RECIPIENT_MOBILE_RE in backend/payments/services.py — keep the two in sync.
 */
export const RECIPIENT_PHONE_ERROR = "Enter a valid Indian mobile number with or without +91."
const INDIAN_MOBILE_RE = /^(?:\+91|91)?[6-9][0-9]{9}$/

export function isValidIndianMobile(value: string): boolean {
  return INDIAN_MOBILE_RE.test(value.trim())
}

/** Inline error while typing: blank is left to the Continue check ("required"). */
export function recipientPhoneLiveError(value: string): string | undefined {
  return value.trim() && !isValidIndianMobile(value) ? RECIPIENT_PHONE_ERROR : undefined
}

/**
 * Next recipient error list after one field changes: the edited field's error
 * is cleared, except the phone field, which is re-validated as the customer
 * types. Slots the list doesn't cover yet are filled with empty entries.
 */
export function recipientErrorsAfterChange(
  previous: RecipientErrors[],
  index: number,
  field: keyof CheckoutRecipient,
  value: string,
): RecipientErrors[] {
  const next = Array.from({ length: Math.max(previous.length, index + 1) }, (_, slot) => previous[slot] ?? {})
  next[index] = { ...next[index], [field]: field === "phone" ? recipientPhoneLiveError(value) : undefined }
  return next
}

/**
 * `indianMobilePhone` applies the recipient mobile rule above. Without it the
 * phone keeps the original 7-15 digit rule (the purchaser contact on the
 * signed-in checkout reuses this function and must stay unchanged).
 */
export function validateRecipients(
  recipients: CheckoutRecipient[],
  count: number,
  options: { indianMobilePhone?: boolean } = {},
) {
  const errors: RecipientErrors[] = []
  const cleaned = resizeRecipients(recipients, count).map((recipient, index) => {
    if (recipient.repeat_source_id) { errors[index] = {}; return { ...recipient } }
    const full_name = recipient.full_name.trim().replace(/\s+/g, " ")
    const email = recipient.email.trim().toLowerCase()
    const rawPhone = recipient.phone.trim()
    // The recipient rule keeps the customer's value as typed (only trimmed).
    const phone = options.indianMobilePhone ? rawPhone : rawPhone.replace(/[\s().-]/g, "")
    const entry: RecipientErrors = {}
    if (!full_name) entry.full_name = "Full Name is required."
    else if (full_name.length > 150 || /[\u0000-\u001f\u007f]/.test(recipient.full_name) || !/\p{L}/u.test(full_name)) entry.full_name = "Enter a valid full name."
    if (!email) entry.email = "Email Address is required."
    else if (email.length > 254 || !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) entry.email = "Please enter a valid email address."
    if (!phone) entry.phone = "Phone Number is required."
    else if (options.indianMobilePhone) {
      if (!INDIAN_MOBILE_RE.test(phone)) entry.phone = RECIPIENT_PHONE_ERROR
    }
    else if (!/^\+?[0-9]{7,15}$/.test(phone)) entry.phone = "Enter a valid phone number with 7 to 15 digits, including country code if needed."
    const { business_name, google_review_url, ...contact } = recipient
    const businessName = business_name?.trim() ?? ""
    const destination = google_review_url?.trim() ?? ""
    if (recipient.card_type === "REVIEW") {
      if (!businessName || businessName.length > 150 || /[\x00-\x1f\x7f]/.test(business_name ?? "")) entry.business_name = "Enter a business name of at most 150 characters."
      if (!destination || !validReviewUrl(destination)) entry.google_review_url = "Enter a valid Google Maps or Google Review link."
    }
    errors[index] = entry
    return { ...contact, full_name, email, phone, ...(recipient.card_type === "REVIEW" ? { business_name: businessName, google_review_url: destination } : {}) }
  })
  cleaned.forEach((_, index) => {
    if (hasDuplicateRecipientEmail(cleaned, index)) errors[index].email = "Use a different email address for each NFC card."
  })
  return {
    recipients: cleaned,
    errors,
    valid: validCardQuantity(count) && cleaned.length === count && errors.every((entry) => Object.keys(entry).length === 0),
  }
}
