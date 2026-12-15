import assert from "node:assert/strict"
import { test } from "node:test"
import { QueryClient } from "@tanstack/react-query"
import { addressVerificationKey, ADDRESS_VERIFICATION_TTL } from "../src/lib/address-verification.ts"

const address = { id: "1", addressLine1: "12 Main Road", addressLine2: "", landmark: "", locality: "Abids", city: "Hyderabad", district: "Hyderabad", state: "Telangana", pincode: "500001", country: "India" }

test("verification identity includes every delivery field and normalizes formatting", () => {
  assert.deepEqual(addressVerificationKey(address), addressVerificationKey({ ...address, city: " HYDERABAD ", addressLine1: "12  Main Road" }))
  for (const field of Object.keys(address)) assert.notDeepEqual(addressVerificationKey(address), addressVerificationKey({ ...address, [field]: "changed" }))
  assert.deepEqual(addressVerificationKey(address), addressVerificationKey({ ...address, phone: "changed", label: "Home" }))
})

test("unchanged verified address is reused, concurrent submits await one request, expiry and edits refetch", async () => {
  const client = new QueryClient()
  let calls = 0, resolve
  const queryFn = () => { calls++; return new Promise(done => { resolve = done }) }
  const options = { queryKey: addressVerificationKey(address), queryFn, staleTime: ADDRESS_VERIFICATION_TTL, retry: false }
  try {
    const first = client.fetchQuery(options), second = client.fetchQuery(options)
    assert.equal(calls, 1)
    resolve({ verified: true })
    await Promise.all([first, second])
    await client.fetchQuery(options)
    assert.equal(calls, 1)
    client.setQueryData(options.queryKey, { verified: true }, { updatedAt: Date.now() - ADDRESS_VERIFICATION_TTL - 1 })
    const expired = client.fetchQuery(options)
    assert.equal(calls, 2)
    resolve({ verified: true }); await expired
    const edited = client.fetchQuery({ ...options, queryKey: addressVerificationKey({ ...address, locality: "Changed" }) })
    assert.equal(calls, 3)
    resolve({ verified: false }); await edited
    assert.equal(client.getQueryData(options.queryKey).verified, true)
  } finally { client.clear() }
})
