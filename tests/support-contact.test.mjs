import assert from "node:assert/strict"
import { before, after, test } from "node:test"
import { fileURLToPath } from "node:url"
import { readFile } from "node:fs/promises"
import { createElement } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { createServer } from "vite"
import { MemoryRouter } from "react-router-dom"
import { normalizeSupportNumber, supportContactLinks, SUPPORT_MESSAGES } from "../src/lib/support-contact.ts"

const enabled = { site_phone: "+44 (20) 7946-0958", whatsapp_enabled: true, whatsapp_number: "+44 (20) 7946-0958", calling_enabled: true, calling_number: "+1 (202) 555-0147" }

test("international support numbers normalize without guessing a country", () => {
  for (const value of ["+44 (20) 7946-0958", "00442079460958"]) assert.equal(normalizeSupportNumber(value), "+442079460958")
  for (const value of [undefined, "", "123", "+1234567890123456", "02079460958", "javascript:alert(1)", "+44x12345678", "++442079460958", "٤٤٢٠٧٩٤٦٠٩٥٨"]) assert.equal(normalizeSupportNumber(value), "")
})

test("context messages encode safely and both actions share Site Phone", () => {
  for (const context of ["public", "customer", "purchaser"]) {
    const links = supportContactLinks(enabled, context)
    const url = new URL(links.whatsappHref)
    assert.equal(url.origin, "https://wa.me")
    assert.equal(url.pathname, "/442079460958")
    assert.equal(url.searchParams.get("text"), SUPPORT_MESSAGES[context])
    assert.equal(links.callingHref, "tel:+442079460958")
  }
  const custom = "Hello & help? # NFC + support 🙂"
  assert.equal(new URL(supportContactLinks({ ...enabled, whatsapp_customer_message: custom }, "customer").whatsappHref).searchParams.get("text"), custom)
})

test("changing Site Phone replaces both destinations in every portal", () => {
  for (const context of ["public", "customer", "purchaser"]) {
    const links = supportContactLinks({ ...enabled, site_phone: "98765 43210" }, context)
    assert.equal(new URL(links.whatsappHref).pathname, "/919876543210")
    assert.equal(links.callingHref, "tel:+919876543210")
  }
})

test("missing and invalid Site Phone hide both actions, legacy fields are ignored", () => {
  for (const site_phone of ["", "invalid", undefined]) {
    const links = supportContactLinks({ ...enabled, site_phone }, "public")
    assert.equal(links.whatsappHref, null)
    assert.equal(links.callingHref, null)
  }
  assert.ok(supportContactLinks({ ...enabled, whatsapp_enabled: false }, "public").whatsappHref)
  assert.equal(normalizeSupportNumber("98765-43210"), "+919876543210")
})

let vite, FloatingContactActions
before(async () => {
  vite = await createServer({
    configFile: false, appType: "custom", server: { middlewareMode: true, hmr: false },
    ssr: { external: true }, optimizeDeps: { noDiscovery: true, include: [] },
    resolve: { alias: { "@": fileURLToPath(new URL("../src", import.meta.url)) } },
  })
  FloatingContactActions = (await vite.ssrLoadModule("/src/components/layout/FloatingContactActions.tsx")).default
})
after(async () => { await vite?.close() })

function render(settings, context = "public") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  if (settings) client.setQueryData(["settings", "public"], settings)
  try { return renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(FloatingContactActions, { context }))) }
  finally { client.clear() }
}

test("settings-loading and disabled states do not render broken actions", () => {
  assert.equal(render(null), "")
  assert.equal(render({}), "")
  assert.equal(render({ ...enabled, site_phone: "" }), "")
})

test("rendered actions expose accessible labels and safe user-initiated links", () => {
  const html = render(enabled, "purchaser")
  assert.equal((html.match(/class="floating-contact-actions"/g) ?? []).length, 1)
  assert.match(html, /aria-label="Chat on WhatsApp"/)
  assert.match(html, /aria-label="Call Support: \+442079460958"/)
  assert.match(html, /href="tel:\+442079460958"/)
  assert.match(html, /rel="noopener noreferrer"/)
  assert.match(html, /purchase%20or%20order/)
  assert.doesNotMatch(html, /password|jwt|token=|@example/)
})

test("support is integrated once only in the three intended layouts", async () => {
  for (const [layout, context] of [["PublicLayout", "public"], ["CustomerLayout", "customer"], ["PurchaserLayout", "purchaser"]]) {
    const source = await readFile(new URL(`../src/components/layout/${layout}.tsx`, import.meta.url), "utf8")
    assert.equal((source.match(/<FloatingContactActions /g) ?? []).length, 1)
    assert.ok(source.includes(`context="${context}"`))
  }
  for (const path of ["components/layout/AdminLayout.tsx", "components/layout/AuthLayout.tsx", "pages/admin/AdminLogin.tsx", "pages/profile/PublicProfile.tsx", "pages/NfcRedirect.tsx", "App.tsx"]) {
    assert.doesNotMatch(await readFile(new URL(`../src/${path}`, import.meta.url), "utf8"), /FloatingContactActions/)
  }
})

test("actual layout renders include actions only in the intended public/customer/purchaser shells", async () => {
  for (const name of ["PublicLayout", "CustomerLayout", "PurchaserLayout", "AdminLayout", "AuthLayout"]) {
    const Layout = (await vite.ssrLoadModule(`/src/components/layout/${name}.tsx`)).default
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    client.setQueryData(["settings", "public"], { ...enabled, site_name: "VR's Gateway", site_email: "", support_email: "", site_phone: enabled.site_phone, support_phone: "" })
    try {
      const html = renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(MemoryRouter, null, createElement(Layout))))
      const count = (html.match(/class="floating-contact-actions"/g) ?? []).length
      assert.equal(count, ["AdminLayout", "AuthLayout"].includes(name) ? 0 : 1, name)
    } finally { client.clear() }
  }
})
