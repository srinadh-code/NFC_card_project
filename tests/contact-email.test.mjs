import assert from "node:assert/strict"
import { after, before, test } from "node:test"
import { fileURLToPath } from "node:url"
import { readFile } from "node:fs/promises"
import { createElement } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { MemoryRouter } from "react-router-dom"
import { createServer } from "vite"

let vite, utils, useSingletonSection
const components = {}
const defaults = { id: 1, site_name: "VR's Gateway", support_email: "help@example.com", site_phone: "", support_phone: "", site_address: "India", currency: "INR", timezone: "Asia/Kolkata" }
const apiOrder = {
  id: 1, order_number: "VRG-2026-000001", customer_id: 101,
  customer_name: "Buyer", customer_email: "buyer@example.com", customer_phone: "",
  items: [{ product_id: "custom", name: "Custom Card", card_type: "CUSTOM", color: "Black", qty: 1, price: "100.00" }],
  amount: "100.00", shipping: "0.00", total: "100.00", payment_method: "COD", payment_status: "PENDING", status: "PENDING",
  address: { line1: "Address", city: "City", state: "State", pincode: "500001", country: "India" },
  tracking: [], tracking_token: "test-only", assigned_card_id: null, placed_at: "2026-12-01T09:00:00Z",
}
let order

before(async () => {
  vite = await createServer({
    configFile: false, appType: "custom", server: { middlewareMode: true, hmr: false },
    ssr: { external: true }, optimizeDeps: { noDiscovery: true, include: [] },
    resolve: { alias: { "@": fileURLToPath(new URL("../src", import.meta.url)) } },
    plugins: [{
      name: "contact-email-test-identity", enforce: "pre",
      resolveId(id) {
        const path = id.replaceAll("\\", "/")
        if (/\/store\/auth-store(?:\.ts)?$/.test(path)) return "\0contact-email-auth"
        if (/\/hooks\/use-ensured-profile(?:\.ts)?$/.test(path)) return "\0contact-email-profile"
        if (/\/hooks\/useGoogleReview(?:\.ts)?$/.test(path)) return "\0contact-email-review"
      },
      load(id) {
        if (id === "\0contact-email-auth") return `
          export const useCustomerAuthStore = (selector) => selector({ customer: { id: "101", name: "Buyer", email: "buyer@example.com", phone: "" } });
          export const useIsRecipient = () => false;
        `
        if (id === "\0contact-email-profile") return `export const useEnsuredProfile = () => ({ profile: null });`
        if (id === "\0contact-email-review") return `export const useGoogleReview = () => ({ data: { digital_access: false } });`
      },
    }],
  })
  for (const [name, path, exported] of [
    ["Footer", "components/layout/Footer.tsx"], ["Contact", "pages/public/Contact.tsx"],
    ["Privacy", "pages/public/Privacy.tsx"], ["Orders", "pages/customer/Orders.tsx"],
    ["Settings", "pages/customer/Settings.tsx"], ["Admin", "pages/admin/Settings.tsx"],
    ["Tracking", "components/orders/OrderTrackingView.tsx", "OrderTrackingView"],
  ]) components[name] = (await vite.ssrLoadModule(`/src/${path}`))[exported ?? "default"]
  utils = await vite.ssrLoadModule("/src/lib/utils.ts")
  useSingletonSection = (await vite.ssrLoadModule("/src/components/admin/content/useSingletonSection.ts")).useSingletonSection
  order = (await vite.ssrLoadModule("/src/lib/api.ts")).toFrontendOrder(apiOrder)
})
after(async () => { await vite?.close() })

function seed(client, email) {
  client.setQueryData(["settings", "public"], { ...defaults, support_email: email, site_email: "legacy@example.com" })
  client.setQueryData(["settings", "admin"], { ...defaults, support_email: email })
}
function render(Component, client, path = "/", props = {}) {
  return renderToStaticMarkup(createElement(QueryClientProvider, { client },
    createElement(MemoryRouter, { initialEntries: [path] }, createElement(Component, props))))
}
function client() { return new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } }) }

test("all contact surfaces follow Support Email cache updates, including purchaser routes", async () => {
  const { customerOrderKeys } = await import("../src/lib/customer-order-queries.ts")
  const cache = client()
  try {
    for (const email of ["first@example.com", "updated@example.com"]) {
      seed(cache, email)
      cache.setQueryData(customerOrderKeys.page("101", 1), { items: [apiOrder], pagination: { count: 1, page: 1, num_pages: 1 } })
      for (const [name, path] of [["Footer", "/"], ["Contact", "/contact"], ["Privacy", "/privacy"],
        ["Tracking", "/track-order"], ["Orders", "/orders"], ["Orders", "/purchaser/orders"],
        ["Settings", "/settings"], ["Settings", "/purchaser/settings"]]) {
        const html = render(components[name], cache, path, name === "Tracking" ? { order } : {})
        assert.ok(html.includes(`href="mailto:${email}"`), `${name} ${path}`)
        assert.doesNotMatch(html, /legacy@example.com|vrsgateway@gmail.com/)
      }
    }
  } finally { cache.clear() }
})

test("empty or malformed support config never falls back to legacy email or renders a broken company mail link", async () => {
  const { customerOrderKeys } = await import("../src/lib/customer-order-queries.ts")
  for (const email of ["", "invalid", "a@b@c.com", "help@example.com?bcc=other@example.com", undefined]) {
    const cache = client()
    try {
      seed(cache, email)
      cache.setQueryData(customerOrderKeys.page("101", 1), { items: [apiOrder], pagination: { count: 1, page: 1, num_pages: 1 } })
      for (const name of ["Footer", "Contact", "Privacy", "Tracking", "Orders", "Settings"]) {
        const html = render(components[name], cache, "/", name === "Tracking" ? { order } : {})
        assert.doesNotMatch(html, /href="mailto:|legacy@example.com|vrsgateway@gmail.com/, name)
      }
    } finally { cache.clear() }
  }
  assert.equal(utils.buildMailtoHref(" help@example.com "), "mailto:help@example.com")
  assert.equal(utils.buildMailtoHref("\r\n"), undefined)
})

test("admin shows one configurable contact email and the requested explanation", () => {
  const cache = client()
  try {
    seed(cache, "current@example.com")
    const html = render(components.Admin, cache)
    assert.doesNotMatch(html, />Site Email</)
    assert.match(html, />Support Email</)
    assert.ok(html.includes("This email is used for all public website contact information, customer support and purchaser support."))
  } finally { cache.clear() }
})

test("successful settings saves refetch the shared public cache", async () => {
  const cache = client()
  let serverEmail = "before@example.com", fetches = 0, section
  try {
    await cache.fetchQuery({ queryKey: ["settings", "public"], queryFn: async () => {
      fetches++
      return { ...defaults, support_email: serverEmail }
    } })
    function Harness() {
      section = useSingletonSection({ queryKey: ["settings", "admin"], get: async () => defaults,
        update: async () => { serverEmail = "after@example.com"; return { ...defaults, support_email: serverEmail } }, label: "General Settings" })
      return null
    }
    render(Harness, cache)
    section.save()
    for (let attempt = 0; attempt < 100 && cache.getQueryData(["settings", "public"])?.support_email !== "after@example.com"; attempt++) {
      await new Promise((resolve) => setTimeout(resolve, 10))
    }
    assert.equal(cache.getQueryData(["settings", "public"]).support_email, "after@example.com")
    assert.equal(cache.getQueryData(["settings", "admin"]).support_email, "after@example.com")
    assert.equal(fetches, 2)
  } finally { cache.clear() }
})

test("purchaser routes reuse the migrated customer pages", async () => {
  const app = await readFile(new URL("../src/App.tsx", import.meta.url), "utf8")
  assert.match(app, /path="\/purchaser"[\s\S]*?path="orders" element=\{<CustomerOrders \/>\}/)
  assert.match(app, /path="\/purchaser"[\s\S]*?path="settings" element=\{<CustomerSettings \/>\}/)
})
