import assert from "node:assert/strict"
import { after, before, test } from "node:test"
import { createElement } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { MemoryRouter } from "react-router-dom"
import { createServer } from "vite"

let vite, CheckoutVerify, cartStore, checkoutStore
const originals = new Map()

before(async () => {
  const storage = { getItem: () => null, setItem() {}, removeItem() {} }
  for (const [key, value] of Object.entries({ localStorage: storage, sessionStorage: storage, window: { location: { pathname: "/checkout/verify" }, localStorage: storage } })) {
    originals.set(key, Object.getOwnPropertyDescriptor(globalThis, key))
    Object.defineProperty(globalThis, key, { configurable: true, writable: true, value })
  }
  vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: "custom", plugins: [{
    name: "capture-verification-availability", enforce: "pre",
    transform(code, id) {
      if (id.replaceAll("\\", "/").endsWith("/pages/public/CheckoutVerify.tsx")) {
        return code.replace('"@/hooks/useRecipientEmailAvailability"', '"virtual:verify-availability"')
      }
    },
    resolveId(id) { if (id === "virtual:verify-availability") return "\0verify-availability" },
    load(id) {
      if (id === "\0verify-availability") return `export function useRecipientEmailAvailability(recipients) { globalThis.__verifyRecipients = recipients; return { statuses: [], retry() {} }; }`
    },
  }] })
  CheckoutVerify = (await vite.ssrLoadModule("/src/pages/public/CheckoutVerify.tsx")).default
  cartStore = (await vite.ssrLoadModule("/src/store/cart-store.ts")).useCartStore
  checkoutStore = (await vite.ssrLoadModule("/src/store/checkout-verification-store.ts")).useCheckoutVerificationStore
})

after(async () => {
  await vite?.close()
  delete globalThis.__verifyRecipients
  for (const [key, descriptor] of originals) {
    if (descriptor) Object.defineProperty(globalThis, key, descriptor)
    else delete globalThis[key]
  }
})

test("guest verification checks each cart product, overriding stale recipient types", () => {
  const recipient = { full_name: "Owner", email: "owner@example.com", phone: "9876543210", card_type: "CUSTOM", product_id: "old" }
  checkoutStore.setState({ recipients: [recipient, recipient], bulkRecipientCount: 2, recipientDetailsConfirmed: false, contact: null })
  cartStore.setState({ lines: [
    { lineId: "1", productId: "PRD-NEXORA-CUSTOM", cardType: "Custom", qty: 1, name: "Custom", color: { name: "Black", hex: "#000" }, price: 500 },
    { lineId: "2", productId: "PRD-NEXORA-GOOGLE-REVIEW", cardType: "Review", qty: 1, name: "Review", color: { name: "White", hex: "#fff" }, price: 500 },
  ] })
  Object.assign(cartStore.getInitialState(), { lines: cartStore.getState().lines })
  Object.assign(checkoutStore.getInitialState(), { recipients: checkoutStore.getState().recipients, bulkRecipientCount: 2, recipientDetailsConfirmed: false, contact: null })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const html = renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(MemoryRouter, null, createElement(CheckoutVerify))))
  assert.deepEqual(globalThis.__verifyRecipients.map(({ product_id, card_type }) => ({ product_id, card_type })), [
    { product_id: "PRD-NEXORA-CUSTOM", card_type: "CUSTOM" },
    { product_id: "PRD-NEXORA-GOOGLE-REVIEW", card_type: "REVIEW" },
  ])
  assert.match(html, /NFC Google Review Card/)
  assert.doesNotMatch(html, /id="review-(?:business-name|destination)-0"/)
  assert.match(html, /id="review-business-name-1"[^>]*required=""/)
  assert.match(html, /id="review-destination-1"[^>]*required=""/)
  assert.ok(html.indexOf('id="review-destination-1"') < html.indexOf("Continue to Verify Your Contact"))
  client.clear()
})

for (const configuration of ["INDIVIDUAL", "SHARED"]) {
  test(`guest ${configuration} Review verification collects business details even in an older confirmed draft`, () => {
    const shared = configuration === "SHARED"
    const qty = shared ? 5 : 3
    const slots = shared ? 1 : qty
    const contactOnly = { full_name: "Business Owner", email: "owner@example.com", phone: "9876543210" }
    Object.assign(cartStore.getInitialState(), { lines: [
      { lineId: "review", productId: "PRD-NEXORA-GOOGLE-REVIEW", cardType: "Review", qty,
        profileConfiguration: configuration, name: "Review", color: { name: "Black", hex: "#000" }, price: 500 },
    ] })
    Object.assign(checkoutStore.getInitialState(), { recipients: Array.from({ length: slots }, () => contactOnly),
      bulkRecipientCount: qty, recipientDetailsConfirmed: true, contact: null })
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const html = renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(MemoryRouter, null, createElement(CheckoutVerify))))
    assert.equal((html.match(/id="review-business-name-/g) ?? []).length, slots)
    assert.equal((html.match(/id="review-destination-\d+"/g) ?? []).length, slots)
    assert.match(html, /Continue to Verify Your Contact/)
    client.clear()
  })
}

test("guest shared Buy Now verification renders one manager form for five cards", () => {
  const recipient = { full_name: "Company Manager", email: "manager@example.com", phone: "9876543210" }
  const line = { lineId: "shared", productId: "PRD-NEXORA-CUSTOM", cardType: "Custom", qty: 5,
    profileConfiguration: "SHARED", name: "Custom", color: { name: "Black", hex: "#000" }, price: 500 }
  Object.assign(cartStore.getInitialState(), { lines: [line] })
  Object.assign(checkoutStore.getInitialState(), { recipients: [recipient], bulkRecipientCount: 5,
    recipientDetailsConfirmed: false, contact: null })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const html = renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(MemoryRouter, null, createElement(CheckoutVerify))))
  assert.equal(globalThis.__verifyRecipients.length, 1)
  assert.equal(globalThis.__verifyRecipients[0].quantity, 5)
  assert.match(html, /Profile Owner \/ Manager/)
  assert.equal((html.match(/id="bulk-recipient-name-/g) ?? []).length, 1)
  client.clear()
})

test("purchaser overview has one Order More Cards entry in its welcome banner", async () => {
  const Dashboard = (await vite.ssrLoadModule("/src/pages/purchaser/PurchaserDashboard.tsx")).default
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const html = renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(MemoryRouter, null, createElement(Dashboard))))
  assert.equal((html.match(/Order More Cards/g) ?? []).length, 1)
  assert.match(html, /Welcome/)
  assert.match(html, /Recent Orders/)
  client.clear()
})

test("existing profile product selector offers checkout without a new-profile configuration", async () => {
  const { ProductDetails } = await vite.ssrLoadModule("/src/components/shop/ProductDetails.tsx")
  const product = { slug: 'custom', name: 'Digital NFC', card_type: 'CUSTOM', price: '900',
    offers: [{ min_quantity: 1, unit_price: '900', label: 'Buy 1', is_active: true },
      { min_quantity: 3, unit_price: '850', label: 'Buy 3', is_active: true },
      { min_quantity: 5, unit_price: '800', label: 'Buy 5', is_active: true }],
    feature_items: [], timeline_stages: [], images: [], image_url: '', customisation_instructions: '' }
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const html = renderToStaticMarkup(createElement(QueryClientProvider, { client },
    createElement(ProductDetails, { product, existingProfileName: 'Company Profile' })))
  assert.match(html, /Continue to Checkout/)
  assert.match(html, /New Digital Profiles/)
  assert.match(html, /New Customer Accounts/)
  assert.match(html, /Buy 3/)
  assert.match(html, /Buy 5/)
  assert.doesNotMatch(html, /Select Profile Configuration/)
  assert.doesNotMatch(html, /Add To Cart/)
  client.clear()
})
