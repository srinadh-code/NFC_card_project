import type { CustomerAddress } from "@/types"

export const ADDRESS_VERIFICATION_TTL = 5 * 60_000

export function addressVerificationKey(address: CustomerAddress | null) {
  return ["address-verification", address?.id, ...[
    address?.addressLine1, address?.addressLine2, address?.landmark,
    address?.locality, address?.city, address?.district, address?.state,
    address?.pincode, address?.country,
  ].map(value => (value ?? "").trim().replace(/\s+/g, " ").toLowerCase())]
}
