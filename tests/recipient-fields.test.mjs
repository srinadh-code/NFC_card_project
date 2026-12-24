import assert from "node:assert/strict"
import { after, before, test } from "node:test"
import { createElement } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { MemoryRouter } from "react-router-dom"
import { createServer } from "vite"

let vite
let RecipientFields
let checkoutStore
let previousSessionStorage
let previousLocalStorage
let previousWindow
let cartStore
let sanitizeCartLines
let recipientEmailApi
let NetworkError
let ApiError
let recipientEmailsAreAvailable
let addressValidation
let Checkout

before(async () => {
  // Load the real TSX component and project aliases without a browser or
  // a listening development server; no extra test dependency is needed.
  previousSessionStorage = Object.getOwnPropertyDescriptor(globalThis, "sessionStorage")
  previousLocalStorage = Object.getOwnPropertyDescriptor(globalThis, "localStorage")
  previousWindow = Object.getOwnPropertyDescriptor(globalThis, "window")
  const values = new Map()
  Object.defineProperty(globalThis, "sessionStorage", { configurable: true, value: {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, String(value)),
    removeItem: (key) => values.delete(key),
  } })
  Object.defineProperty(globalThis, "localStorage", { configurable: true, value: globalThis.sessionStorage })
  Object.defineProperty(globalThis, "window", { configurable: true, value: { location: { pathname: "/checkout" }, localStorage: globalThis.localStorage } })
  vite = await createServer({ server: { middlewareMode: true }, appType: "custom", plugins: [{
    name: "signed-in-checkout-fixture", enforce: "pre",
    transform(code, id) {
      if (!id.replaceAll("\\", "/").endsWith("/pages/public/Checkout.tsx")) return
      return code.replace('import { useCustomerAuthStore } from "@/store/auth-store"',
        'const useCustomerAuthStore = (select) => select({ customer: { id: "repeat-buyer", name: "Existing Owner", email: "owner@example.com", phone: "9876543210" } })')
        .replace('import { useCheckoutCart } from "@/hooks/useCheckoutCart"',
          'const useCheckoutCart = () => ({ lines: globalThis.__repeatCheckoutLines, subtotal: () => 1000, total: () => 1000, isLoading: false, ...globalThis.__replacementCheckoutFixture })')
    },
  }] })
  Checkout = (await vite.ssrLoadModule("/src/pages/public/Checkout.tsx")).default
  RecipientFields = (await vite.ssrLoadModule("/src/components/checkout/BulkRecipientFields.tsx")).BulkRecipientFields
  checkoutStore = (await vite.ssrLoadModule("/src/store/checkout-verification-store.ts")).useCheckoutVerificationStore
  const cart = await vite.ssrLoadModule("/src/store/cart-store.ts")
  cartStore = cart.useCartStore
  sanitizeCartLines = cart.sanitizeCartLines
  const api = await vite.ssrLoadModule("/src/lib/api.ts")
  recipientEmailApi = api.recipientEmailApi
  NetworkError = api.NetworkError
  ApiError = api.ApiError
  recipientEmailsAreAvailable = (await vite.ssrLoadModule("/src/hooks/useRecipientEmailAvailability.ts")).recipientEmailsAreAvailable
  addressValidation = await vite.ssrLoadModule("/src/lib/address-validation.ts")
})
after(async () => {
  await vite?.close()
  if (previousSessionStorage) Object.defineProperty(globalThis, "sessionStorage", previousSessionStorage)
  else delete globalThis.sessionStorage
  if (previousLocalStorage) Object.defineProperty(globalThis, "localStorage", previousLocalStorage)
  else delete globalThis.localStorage
  if (previousWindow) Object.defineProperty(globalThis, "window", previousWindow)
  else delete globalThis.window
})

function render(count, recipients = [], errors = [], emailStatuses = [], onRetryEmailCheck) {
  return renderToStaticMarkup(createElement(RecipientFields, { count, recipients, errors, emailStatuses, onRetryEmailCheck, onChange() {} }))
}

for (const quantity of [1, 2, 3, 5, 10]) {
  test(`${quantity} cards render exactly ${quantity} complete required recipient forms`, () => {
    const html = render(quantity)
    assert.equal((html.match(/<input\b/g) ?? []).length, quantity * 3)
    assert.equal((html.match(/required=""/g) ?? []).length, quantity * 3)
    assert.equal((html.match(/type="email"/g) ?? []).length, quantity)
    assert.equal((html.match(/type="tel"/g) ?? []).length, quantity)
    const ids = [...html.matchAll(/<input[^>]*\bid="([^"]+)"/g)].map((match) => match[1])
    assert.equal(new Set(ids).size, quantity * 3)
    for (let index = 0; index < quantity; index++) {
      for (const field of ["name", "email", "phone"]) assert.ok(ids.includes(`bulk-recipient-${field}-${index}`))
      assert.ok(html.includes(`Recipient ${index + 1}`))
    }
  })
}

test("remaining slots keep their input identifiers and values when quantity grows", () => {
  const recipients = [{ full_name: "Priya", email: "priya@example.com", phone: "+447700900123" }]
  const first = render(1, recipients)
  const grown = render(3, recipients)
  for (const value of ["Priya", "priya@example.com", "+447700900123"]) {
    assert.ok(first.includes(`value="${value}"`))
    assert.ok(grown.includes(`value="${value}"`))
  }
  assert.ok(grown.includes('id="bulk-recipient-phone-0"'))
})

test("field validation errors are visible on the correct recipient", () => {
  const html = render(2, [], [{}, { email: "Enter a valid email address.", phone: "Phone Number is required." }])
  assert.ok(html.includes("Enter a valid email address."))
  assert.ok(html.includes("Phone Number is required."))
  assert.equal((html.match(/aria-invalid="true"/g) ?? []).length, 2)
})

test("Review business fields follow individual and shared recipient slots", () => {
  const contact = { full_name: "Owner", email: "owner@example.com", phone: "9876543210", card_type: "REVIEW" }
  const individual = render(3, Array.from({ length: 3 }, () => contact), [{}, {}, { google_review_url: "Enter a valid link." }])
  assert.equal((individual.match(/id="review-business-name-/g) ?? []).length, 3)
  assert.equal((individual.match(/type="url"/g) ?? []).length, 3)
  assert.match(individual, /review-destination-error-2/)
  const shared = render(2, [{ ...contact, profile_configuration: "SHARED", quantity: 5 }, { ...contact, card_type: "CUSTOM" }])
  assert.match(shared, /Shared Business Details.*5.*cards/)
  assert.equal((shared.match(/type="url"/g) ?? []).length, 1)
  assert.match(shared, /Open Google Maps, search for your business, select Share, copy the link and paste it here/)
})

test("existing Review destinations are visible without editable business fields", () => {
  const contact = { full_name: "Owner", email: "owner@example.com", phone: "9876543210", card_type: "REVIEW", repeat_source_id: 9 }
  const configured = render(1, [{ ...contact, business_name: "Saved Business", google_review_url: "https://www.google.com/maps?cid=10" }])
  assert.match(configured, /Saved Business/)
  assert.match(configured, /google\.com\/maps\?cid=10/)
  assert.doesNotMatch(configured, /type="url"/)
  assert.match(render(1, [contact]), /configure a Google Review destination before programming verification/)
})

test("recipient warning and not-checked email state are shown", () => {
  const html = render(1)
  assert.ok(html.includes("<strong>Important:</strong> Verify the recipient&#x27;s name, email and phone number. These details determine card ownership."))
  assert.ok(html.includes("bg-blue-50"))
  assert.ok(html.includes("Email availability not checked yet."))
  assert.ok(!html.includes("Email not verified"))
})

test("email checking, availability, allocation errors, and network retry render inline", () => {
  const checking = render(1, [{ full_name: "Priya", email: "priya@example.com", phone: "1234567890" }], [], [
    { email: "priya@example.com", state: "checking" },
  ])
  assert.ok(checking.includes("Checking email availability..."))
  assert.ok(checking.includes('role="status"'))

  const available = render(1, [], [], [{ email: "priya@example.com", state: "available" }])
  assert.ok(!available.includes("Email Available"))
  assert.ok(!available.includes("text-success"))

  const allocated = render(1, [], [], [{
    email: "priya@example.com",
    state: "allocated",
    message: "This email is already assigned to another NFC card. Please enter a different email.",
  }])
  assert.ok(allocated.includes("Email Already Assigned"))
  assert.ok(allocated.includes("This email is already assigned to another NFC card. Please enter a different email."))
  assert.ok(allocated.includes('aria-invalid="true"'))

  const networkError = render(1, [], [], [{
    email: "priya@example.com",
    state: "network-error",
    message: "We couldn't check email availability. Please try again.",
  }], () => {})
  assert.ok(networkError.includes("Check Failed"))
  assert.ok(networkError.includes("Retry"))

  const invalid = render(1, [], [], [{
    email: "not-an-email",
    state: "invalid",
    message: "Please enter a valid email address.",
  }])
  assert.ok(invalid.includes("Please enter a valid email address."))
  assert.ok(invalid.includes('aria-invalid="true"'))
})

test("availability API surfaces network failures for inline retry handling", async () => {
  const originalFetch = globalThis.fetch
  globalThis.fetch = async () => { throw new Error("offline") }
  try {
    await assert.rejects(recipientEmailApi.check("user@example.com"), NetworkError)
  } finally {
    globalThis.fetch = originalFetch
  }
})

test("an allocated recipient row can recheck eligibility without changing the email", () => {
  const calls = []
  const email = "owner@example.com"
  const tree = RecipientFields({ count: 1, recipients: [{ full_name: "Owner", email, phone: "9876543210" }], errors: [], emailStatuses: [{ email, state: "allocated", message: "Already allocated" }], onRetryEmailCheck: (value) => calls.push(value), onChange() {} })
  function find(node) {
    if (Array.isArray(node)) return node.map(find).find(Boolean)
    if (!node || typeof node !== "object") return undefined
    if (node.type === "button" && node.props.children === "Check again") return node
    return find(node.props?.children)
  }
  const button = find(tree)
  assert.ok(button, "Allocated rows expose Check again")
  button.props.onClick()
  assert.deepEqual(calls, [email])
})

test("rate-limited email checks show a paused check and disabled retry countdown", () => {
  const html = render(1, [], [], [{
    email: "priya@example.com",
    state: "rate-limited",
    message: "Too many email checks. Please wait and retry.",
    retryAt: Date.now() + 60_000,
  }], () => {})
  assert.ok(html.includes("Check Paused"))
  assert.ok(html.includes("Retry in 60s"))
  assert.ok(html.includes('disabled=""'))
  assert.ok(!html.includes("Check Failed"))

  const expired = render(1, [], [], [{
    email: "priya@example.com",
    state: "rate-limited",
    message: "Too many email checks. Please wait and retry.",
    retryAt: Date.now() - 1,
  }], () => {})
  assert.ok(expired.includes(">Retry</button>"))
  assert.ok(!expired.includes('disabled=""'))
})

test("availability API preserves Retry-After seconds, dates and missing headers on HTTP 429", async () => {
  const originalFetch = globalThis.fetch
  try {
    for (const [header, expected] of [["12", 12], ["0", 0], [null, null], ["invalid", null]]) {
      globalThis.fetch = async () => new Response(JSON.stringify({ success: false, message: "Throttled" }), {
        status: 429,
        headers: header === null ? {} : { "Retry-After": header },
      })
      await assert.rejects(recipientEmailApi.check("user@example.com"), (error) => {
        assert.ok(error instanceof ApiError)
        assert.equal(error.status, 429)
        assert.equal(error.retryAfterSeconds, expected)
        return true
      })
    }
    globalThis.fetch = async () => new Response(JSON.stringify({ success: false, message: "Throttled" }), {
      status: 429,
      headers: { "Retry-After": new Date(Date.now() + 120_000).toUTCString() },
    })
    await assert.rejects(recipientEmailApi.check("user@example.com"), (error) => {
      assert.equal(error.status, 429)
      assert.ok(error.retryAfterSeconds >= 119 && error.retryAfterSeconds <= 120)
      return true
    })
  } finally {
    globalThis.fetch = originalFetch
  }
})

test("recipient checkout gate fails closed until every email is confirmed available", () => {
  const status = (state) => ({ email: "user@example.com", state, ...(state === "available" ? {} : { message: "Unavailable" }) })
  assert.equal(recipientEmailsAreAvailable([status("available")]), true)
  for (const blocked of ["idle", "checking", "allocated", "duplicate", "invalid", "network-error", "rate-limited"]) {
    assert.equal(recipientEmailsAreAvailable([status(blocked)]), false, blocked)
  }
  assert.equal(recipientEmailsAreAvailable([]), false)
  assert.equal(recipientEmailsAreAvailable([status("available"), status("allocated")]), false)
})


test("actual persisted checkout store preserves remaining recipient slots through quantity changes", () => {
  checkoutStore.getState().clear()
  checkoutStore.getState().beginBulkCheckout(3)
  const entries = Array.from({ length: 3 }, (_, index) => ({ full_name: `Recipient ${index}`, email: `person${index}@example.com`, phone: "+447700900123" }))
  checkoutStore.getState().setRecipients(entries)
  checkoutStore.getState().confirmRecipients()
  checkoutStore.getState().beginBulkCheckout(5)
  assert.deepEqual(checkoutStore.getState().recipients.slice(0, 3), entries)
  assert.equal(checkoutStore.getState().recipients.length, 5)
  assert.equal(checkoutStore.getState().recipientDetailsConfirmed, false)
  checkoutStore.getState().beginBulkCheckout(2)
  assert.deepEqual(checkoutStore.getState().recipients, entries.slice(0, 2))
  assert.equal(checkoutStore.getState().bulkRecipientCount, 2)
  checkoutStore.getState().clear()
  assert.deepEqual(checkoutStore.getState().recipients, [])
  assert.equal(checkoutStore.getState().contact, null)
})

test("manual address fields still satisfy existing checkout validation without location detection", () => {
  assert.equal(addressValidation.validateAddressLine1("Flat 12, Main Road"), null)
  assert.equal(addressValidation.validateCity("Hyderabad"), null)
  assert.equal(addressValidation.validateDistrict("Hyderabad"), null)
  assert.equal(addressValidation.validateState("Telangana"), null)
  assert.equal(addressValidation.validatePincode("500001"), null)
})

test("actual cart store enforces quantity bounds and the total across lines", () => {
  cartStore.getState().clearCart()
  const card = { productId: "PRD-NEXORA-CUSTOM", name: "Custom", cardType: "Custom", color: { name: "Black", hex: "#000" }, qty: 10, price: 999 }
  cartStore.getState().addLine(card)
  const lineId = cartStore.getState().lines[0].lineId
  cartStore.getState().updateQty(lineId, 11)
  assert.equal(cartStore.getState().lines[0].qty, 10)
  cartStore.getState().updateQty(lineId, 0)
  assert.equal(cartStore.getState().lines[0].qty, 1)
  cartStore.getState().clearCart()
  cartStore.getState().addLine({ ...card, qty: 6 })
  cartStore.getState().addLine({ ...card, color: { name: "White", hex: "#fff" }, qty: 4 })
  assert.throws(() => cartStore.getState().addLine({ ...card, qty: 1 }), /1 to 10/)
  const first = cartStore.getState().lines[0]
  cartStore.getState().updateQty(first.lineId, 7)
  assert.equal(cartStore.getState().lines.reduce((sum, line) => sum + line.qty, 0), 10)
  cartStore.getState().clearCart()
})

test("legacy oversized cart quantities remain visible for correction instead of truncating checkout counts", () => {
  const lines = [{ lineId: "legacy", productId: "PRD-NEXORA-CUSTOM", cardType: "Custom", qty: 11 }]
  assert.equal(sanitizeCartLines(lines)[0].qty, 11)
})

test("signed-in repeat checkout renders one existing recipient and enables Pay Now for two cards", () => {
  const line = { lineId: "repeat", productId: "PRD-NEXORA-CUSTOM", cardType: "Custom", name: "Custom NFC Card", qty: 2, price: 500,
    profileConfiguration: "SHARED", repeatSourceId: 42,
    repeatRecipient: { full_name: "Existing Owner", email: "owner@example.com", phone: "9876543210" } }
  const client = new QueryClient()
  client.setQueryData(["payments-config"], { dummy_enabled: true })
  const renderCheckout = (lines) => {
    globalThis.__repeatCheckoutLines = lines
    return renderToStaticMarkup(createElement(QueryClientProvider, { client },
      createElement(MemoryRouter, null, createElement(Checkout))))
  }
  try {
    const html = renderCheckout([line])
    assert.match(html, /Existing Profile \/ Additional Cards/)
    assert.match(html, /id="bulk-recipient-email-0"[^>]*readonly=""[^>]*value="owner@example.com"/i)
    assert.doesNotMatch(html, /bulk-recipient-email-1/)
    assert.doesNotMatch(html.match(/<button[^>]*>Pay Now<\/button>/)[0], /\bdisabled\b(?==)/)

    for (const lines of [[{ ...line, qty: 11 }], [{ ...line, repeatSourceId: undefined, repeatRecipient: undefined }]]) {
      assert.match(renderCheckout(lines).match(/<button[^>]*>Pay Now<\/button>/)[0], /\bdisabled=""/)
    }
  } finally {
    client.clear()
    delete globalThis.__repeatCheckoutLines
  }
})

test("replacement checkout shows the server-owned card and skips recipient forms and availability checks", () => {
  const client = new QueryClient()
  client.setQueryData(["payments-config"], { dummy_enabled: true })
  globalThis.__repeatCheckoutLines = [{ lineId: "replacement", productId: "PRD-NEXORA-CUSTOM", cardType: "Custom",
    name: "Custom NFC Card", qty: 1, price: 500, profileConfiguration: "SHARED" }]
  globalThis.__replacementCheckoutFixture = {
    existingProfilePurchase: { replacement_card_id: 58 }, replacement: { card_id: 58, display_name: "Existing Owner" },
  }
  try {
    const html = renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(MemoryRouter, null, createElement(Checkout))))
    assert.match(html, /Replacing Card #58 for Existing Owner/)
    assert.match(html, /Replacement Card/)
    assert.doesNotMatch(html, /bulk-recipient-|Check Recipient Details/)
    assert.doesNotMatch(html.match(/<button[^>]*>Pay Now<\/button>/)[0], /\bdisabled=""/)
  } finally {
    client.clear()
    delete globalThis.__repeatCheckoutLines
    delete globalThis.__replacementCheckoutFixture
  }
})
