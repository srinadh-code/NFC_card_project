export const DIGITAL_CARD_NAME = "NFC Digital Business Card"
export const REVIEW_CARD_NAME = "NFC Google Review Card"

export function cardProductName(cardType: string): string {
  switch (cardType.toUpperCase()) {
    case "CUSTOM": return DIGITAL_CARD_NAME
    case "REVIEW": return REVIEW_CARD_NAME
    default: return cardType
  }
}

const legacyDigitalNames = new Set([
  "custom nfc card", "nfc custom card", "nfc profile card", "digital nfc card", "digital profile card",
  "digital business card", "gateway custom", "nexora custom", "gateway custom nfc card", "vr's gateway custom nfc card",
])

export function savedCartProductName(name: string, cardType: string): string {
  const savedName = name.trim().toLowerCase()
  if (cardType === "Custom" && legacyDigitalNames.has(savedName)) return DIGITAL_CARD_NAME
  if (cardType === "Review" && savedName === "google review card") return REVIEW_CARD_NAME
  return name
}
