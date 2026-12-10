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
  assert.match(html, /Google Review Card/)
  client.clear()
})
