import assert from 'node:assert/strict'
import { before, after, test } from 'node:test'
import { createServer } from 'vite'
import { fileURLToPath } from 'node:url'

let vite, useCheckoutCart
const runtime = { current: null }
before(async () => {
  globalThis.__isolatedRepeat = runtime
  vite = await createServer({ configFile: false, server: { middlewareMode: true, hmr: false }, appType: 'custom',
    cacheDir: 'node_modules/.vite-isolated-repeat-test', optimizeDeps: { noDiscovery: true, include: [] },
    resolve: { alias: { '@': fileURLToPath(new URL('../src', import.meta.url)) } }, plugins: [{
    name: 'isolated-repeat-hooks', enforce: 'pre',
    transform(code, id) {
      if (!id.replaceAll('\\', '/').endsWith('/hooks/useCheckoutCart.ts')) return
      for (const [source, name] of [['react', 'react'], ['react-router-dom', 'router'], ['@tanstack/react-query', 'query'], ['@/lib/api', 'api'], ['@/store/auth-store', 'auth'], ['@/hooks/useCart', 'cart']])
        code = code.replace(`from "${source}"`, `from "virtual:isolated-${name}"`)
      return code
    },
    resolveId(id) { if (id.startsWith('virtual:isolated-')) return '\0' + id },
    load(id) {
      const r = 'globalThis.__isolatedRepeat.current'
      if (id === '\0virtual:isolated-react') return `export const useState = (initial) => ${r}.useState(initial)`
      if (id === '\0virtual:isolated-router') return `export const useLocation = () => ${r}.location`
      if (id === '\0virtual:isolated-auth') return `export const useCustomerAuthStore = (select) => select({ customer: ${r}.customer })`
      if (id === '\0virtual:isolated-cart') return `export const useCart = (enabled) => { ${r}.normalEnabled = enabled; return ${r}.normal }; export const toFrontendCartLine = (item) => item`
      if (id === '\0virtual:isolated-api') return `export const repeatPurchaseApi = { quote: async (value) => { ${r}.requests.push(value); return ${r}.quote.data } }`
      if (id === '\0virtual:isolated-query') return `export const useQuery = (options) => { ${r}.options = options; return ${r}.quote }`
    },
  }] })
  useCheckoutCart = (await vite.ssrLoadModule('/src/hooks/useCheckoutCart.ts')).useCheckoutCart
})
after(async () => { await vite?.close(); delete globalThis.__isolatedRepeat })

function harness() {
  const values = []; let cursor = 0
  const h = {
    customer: { id: 'buyer1' }, location: { key: 'repeat1', state: { purchaserId: 'buyer1', existingProfilePurchase: { source_id: 3, product_id: 'CUSTOM', qty: 1 } } },
    requests: [], cleared: 0,
    quote: { data: { cart: { items: [{ repeat_source_id: 3, qty: 1 }], subtotal: 500, total: 450, promotional_discount: 50 }, offers: { applied: [], available: [], unavailable: [] } }, isFetching: false },
    useState(initial) { const index = cursor++; if (!(index in values)) values[index] = initial; return [values[index], value => { values[index] = value }] },
    render() { runtime.current = h; cursor = 0; return useCheckoutCart() },
  }
  h.normal = { lines: [{ productId: 'normal1', qty: 1 }, { productId: 'normal2', qty: 1 }], total: 1500, clearCart() { h.cleared++ } }
  return h
}

test('two normal cart items stay separate from the one-card selection, totals and payment payload', async () => {
  const h = harness(), original = structuredClone(h.normal.lines)
  const result = h.render()
  assert.equal(h.normalEnabled, false)
  assert.deepEqual(result.lines, [{ repeat_source_id: 3, qty: 1 }])
  assert.equal(result.total, 450)
  assert.equal(result.subtotal(), 500)
  assert.deepEqual(result.existingProfilePurchase, { source_id: 3, product_id: 'CUSTOM', qty: 1, promo_code: '', offer_id: null })
  result.clearCart()
  assert.equal(h.cleared, 0)
  h.location = { key: 'normal', state: null }
  const normal = h.render()
  assert.equal(h.normalEnabled, true)
  assert.deepEqual(normal.lines, original)
  assert.equal(normal.total, 1500)
})

test('unauthorized, failed and loading quotes never fall back to the normal cart', () => {
  const h = harness()
  h.customer = { id: 'another-buyer' }
  assert.deepEqual(h.render().lines, [])
  assert.equal(h.options.enabled, false)
  h.customer = { id: 'buyer1' }; h.quote.isError = true
  assert.deepEqual(h.render().lines, [])
  h.quote = { data: undefined, isFetching: true }
  const loading = h.render()
  assert.deepEqual(loading.lines, [])
  assert.equal(loading.isLoading, true)
})

test('profile switching scopes the query and discounts to the selected route', async () => {
  const h = harness()
  await h.render().applyPromoCode('SELECTED')
  assert.equal(h.render().existingProfilePurchase.promo_code, 'SELECTED')
  const firstKey = h.options.queryKey
  h.location = { key: 'repeat2', state: { purchaserId: 'buyer1', existingProfilePurchase: { source_id: 8, product_id: 'CUSTOM', qty: 2 } } }
  h.quote = { data: undefined, isFetching: true }
  const second = h.render()
  assert.deepEqual(second.lines, [])
  assert.equal(second.existingProfilePurchase.source_id, 8)
  assert.equal(second.existingProfilePurchase.promo_code, '')
  assert.notDeepEqual(h.options.queryKey, firstKey)
  assert.equal(h.requests.length, 1)
  assert.equal(h.cleared, 0)
})
