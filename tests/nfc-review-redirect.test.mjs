import assert from "node:assert/strict"
import { after, before, test } from "node:test"
import { createElement } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import { createServer } from "vite"
import { reviewIdentifier, serveReviewRedirect } from "../server/review-redirect.ts"

let vite, NfcRedirect
const originals = new Map()
const effects = []

before(async () => {
  const values = new Map()
  const storage = { getItem: key => values.get(key) ?? null, setItem: (key, value) => values.set(key, String(value)), removeItem: key => values.delete(key) }
  for (const [key, value] of Object.entries({
    localStorage: storage, sessionStorage: storage,
    window: { location: { origin: "https://nfc-card-project-peach.vercel.app", pathname: "/nfc/test-card", replace() {} }, localStorage: storage, atob, btoa },
    fetch: () => { throw new Error("Unexpected real request") }, __nfcRedirectEffects: effects,
  })) {
    originals.set(key, Object.getOwnPropertyDescriptor(globalThis, key))
    Object.defineProperty(globalThis, key, { configurable: true, writable: true, value })
  }
  vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: "custom", plugins: [{
    name: "nfc-redirect-effect-test", enforce: "pre",
    transform(code, id) {
      if (id.replaceAll("\\", "/").endsWith("/pages/NfcRedirect.tsx")) return code.replace("useEffect, useState", "useEffect as actualUseEffect, useState as actualUseState") +
        "\nconst useEffect = (effect, deps) => globalThis.__nfcRedirectEffects ? globalThis.__nfcRedirectEffects.push(effect) : actualUseEffect(effect, deps);\nconst useState = initial => { const [value, setValue] = actualUseState(initial); return [value, next => { globalThis.__nfcRedirectFailure?.(next); setValue(next); }]; };"
    },
  }] })
  NfcRedirect = (await vite.ssrLoadModule("/src/pages/NfcRedirect.tsx")).default
})

after(async () => {
  await vite?.close()
  for (const [key, descriptor] of originals) {
    if (descriptor) Object.defineProperty(globalThis, key, descriptor)
    else delete globalThis[key]
  }
})

test("the existing public route opens the latest Maps destination without sending login credentials", { timeout: 10000 }, async (context) => {
  context.after(() => { delete globalThis.__nfcRedirectFailure })
  const identifier = "REVIEW-CARD." + "A".repeat(43)
  const destinations = ["https://www.google.com/maps/place/First+Business/", "https://maps.google.com/?cid=123456789"]
  const requests = []
  for (const destination of destinations) {
    const opened = new Promise((resolve, reject) => {
      window.location.replace = url => resolve(url)
      globalThis.__nfcRedirectFailure = failure => reject(new Error(failure.message))
    })
    globalThis.fetch = async (url, options) => {
      requests.push({ url: String(url), options })
      return Response.json({ success: true, data: { redirect_url: destination } })
    }
    effects.length = 0
    renderToStaticMarkup(createElement(MemoryRouter, { initialEntries: [`/nfc/${identifier}`] },
      createElement(Routes, null, createElement(Route, { path: "/nfc/:identifier", element: createElement(NfcRedirect) }))))
    assert.equal(effects.length, 1)
    const cleanup = effects[0]()
    try { assert.equal(await opened, destination) }
    finally { cleanup() }
  }
  for (const { url, options } of requests) {
    assert.ok(url.endsWith(`/nfc/cards/${identifier}/`))
    assert.equal(options.headers.Authorization, undefined)
    assert.doesNotMatch(url, /source=qr/)
  }
})

test("the signed public path forwards temporary HTTP redirects and safe unavailable responses", async () => {
  const identifier = `REVIEW-CARD.${"A".repeat(43)}`
  const url = new URL(`http://localhost:5173/nfc/${identifier}?source=qr`)
  assert.equal(reviewIdentifier(url), identifier)
  assert.equal(reviewIdentifier(new URL("http://localhost:5173/nfc/DIGITAL-CARD")), undefined)
  const request = { method: "GET", headers: { "user-agent": "Android", authorization: "unused", cookie: "unused" } }
  const destinations = ["https://www.google.com/maps?cid=12345", "https://www.google.com/maps?cid=67890", null]

  for (const destination of destinations) {
    const response = { headers: new Map(), setHeader(name, value) { this.headers.set(name, value) }, end(value) { this.body = value } }
    globalThis.fetch = async (upstream, options) => {
      const resolver = new URL(upstream)
      assert.equal(resolver.pathname, `/api/nfc/cards/${identifier}/`)
      assert.deepEqual(Object.fromEntries(resolver.searchParams), { redirect: "1", source: "qr" })
      assert.equal(options.redirect, "manual")
      assert.equal(options.headers["User-Agent"], "Android")
      assert.equal(options.headers.Authorization, undefined)
      return destination ? Response.redirect(destination, 302) : Response.json({ message: "This review card has not been configured." }, { status: 404 })
    }

    await serveReviewRedirect(request, response, "https://api.example.com/api", identifier, "qr")
    assert.equal(response.headers.get("Cache-Control"), "no-store")
    assert.equal(response.statusCode, destination ? 302 : 404)
    assert.equal(response.headers.get("Location"), destination ?? undefined)
    if (!destination) assert.equal(response.body, "This review card has not been configured.")
  }
})
