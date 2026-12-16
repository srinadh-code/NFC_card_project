import assert from 'node:assert/strict'
import { before, after, test } from 'node:test'
import { createServer } from 'vite'
import { fileURLToPath } from 'node:url'

let vite, OrderMoreCards
const runtime = { current: null }
before(async () => {
  globalThis.__repeatDialogTest = runtime
  vite = await createServer({ configFile: false, server: { middlewareMode: true, hmr: false }, appType: 'custom',
    cacheDir: 'node_modules/.vite-repeat-dialog-test', optimizeDeps: { noDiscovery: true, include: [] },
    resolve: { alias: { '@': fileURLToPath(new URL('../src', import.meta.url)) } }, plugins: [{
    name: 'repeat-dialog-hooks', enforce: 'pre',
    transform(code, id) {
      if (!id.replaceAll('\\', '/').endsWith('/components/purchaser/OrderMoreCards.tsx')) return
      return code.replace('from "react"', 'from "virtual:repeat-react"')
        .replace('from "react-router-dom"', 'from "virtual:repeat-router"')
        .replace('from "@tanstack/react-query"', 'from "virtual:repeat-query"')
        .replace('from "@/lib/api"', 'from "virtual:repeat-api"')
        .replace('from "@/store/auth-store"', 'from "virtual:repeat-auth"')
    },
    resolveId(id) { if (id.startsWith('virtual:repeat-')) return '\0' + id },
    load(id) {
      const r = 'globalThis.__repeatDialogTest.current'
      if (id === '\0virtual:repeat-react') return `export const useState = (...args) => ${r}.useState(...args)`
      if (id === '\0virtual:repeat-router') return `export const Link = () => null; export const useNavigate = () => (path, options) => { ${r}.navigated.push(path); ${r}.navigationState = options?.state }`
      if (id === '\0virtual:repeat-api') return `export const repeatPurchaseApi = { quote: async (selection) => { ${r}.selected.push(selection); if (${r}.quoteError) throw new Error('Unauthorized profile') }, orders() {} }`
      if (id === '\0virtual:repeat-auth') return `export const useCustomerAuthStore = (select) => select({ customer: { id: "purchaser1" } })`
      if (id === '\0virtual:repeat-query') return `export const useQuery = (options) => ${r}.query(options); export const useMutation = () => ({}); export const useQueryClient = () => ({})`
    },
  }] })
  OrderMoreCards = (await vite.ssrLoadModule('/src/components/purchaser/OrderMoreCards.tsx')).OrderMoreCards
})
after(async () => { await vite?.close(); delete globalThis.__repeatDialogTest })

const target = (id) => ({ source_id: id, profile_id: id, profile_name: `Profile ${id}`, full_name: `Owner ${id}`,
  product_id: 'CUSTOM', product_name: 'Digital NFC', configuration: 'SHARED', existing_cards: 3 })
function harness(profiles = [target(1)]) {
  const values = []; let cursor = 0
  const h = {
    selected: [], navigated: [], queries: [], state: 'ready',
    orders: [{ id: 7, order_number: 'NXTRK123456', date: '2026-12-10', status: 'PAID', quantity: 3, profiles }],
    useState(initial) { const index = cursor++; if (!(index in values)) values[index] = initial; return [values[index], (value) => { values[index] = typeof value === 'function' ? value(values[index]) : value }] },
    query({ queryKey }) {
      h.queries.push(queryKey)
      if (queryKey[0] === 'repeat-orders') return { data: { items: h.orders, pagination: { next: '/next' } }, isLoading: h.state === 'loading', isError: h.state === 'error', error: new Error('Offline'), refetch() {} }
      return { data: { products: [{ product_id: 'CUSTOM', card_type: 'CUSTOM', name: 'Current Digital Card',
        color_name: 'Black', color_hex: '#000', price: '900', offers: [{ min_quantity: 3, unit_price: '850', is_active: true }] }] } }
    },
    render() { runtime.current = h; cursor = 0; return OrderMoreCards() },
  }
  return h
}
function elements(node) {
  if (!node || typeof node !== 'object') return []
  if (Array.isArray(node)) return node.flatMap(elements)
  return [node, ...elements(node.props?.children)]
}
function text(node) {
  if (node == null || typeof node === 'boolean') return ''
  if (typeof node !== 'object') return String(node)
  if (Array.isArray(node)) return node.map(text).join('')
  return text(node.props?.children)
}
function click(h, label) {
  const button = elements(h.render()).find((e) => e.props?.onClick && text(e).startsWith(label))
  assert.ok(button, `Found ${label}`); button.props.onClick()
}
function start(h) { click(h, 'Order More Cards'); click(h, 'Existing Profile') }

test('entry opens purchase choices and New Profile links to the existing shop', () => {
  const h = harness(); click(h, 'Order More Cards')
  const tree = h.render()
  assert.ok(elements(tree).some((e) => e.props?.open === true))
  assert.ok(elements(tree).some((e) => e.props?.to === '/shop' && text(e).includes('New Profile')))
  assert.match(text(tree), /Existing Profile/)
})
test('single unique profile automatically reaches quantity selection and checkout retains target', async () => {
  const h = harness(); start(h); click(h, 'NXTRK123456')
  const details = elements(h.render()).find((e) => e.props?.existingProfileName)
  assert.equal(details.props.existingProfileName, 'Profile 1')
  await details.props.onBuyNow(5, 'SHARED')
  assert.deepEqual(h.selected, [{ source_id: 1, product_id: 'CUSTOM', qty: 5 }])
  assert.deepEqual(h.navigationState, { existingProfilePurchase: h.selected[0], purchaserId: 'purchaser1' })
  assert.deepEqual(h.navigated, ['/checkout'])
})

test('changing profiles replaces the isolated selection and never appends shopping cart items', async () => {
  const h = harness([target(1), target(2)]); start(h); click(h, 'NXTRK123456')
  click(h, 'Profile 1')
  await elements(h.render()).find((e) => e.props?.existingProfileName).props.onBuyNow(1)
  click(h, 'Order More Cards'); click(h, 'Existing Profile'); click(h, 'NXTRK123456'); click(h, 'Profile 2')
  await elements(h.render()).find((e) => e.props?.existingProfileName).props.onBuyNow(2)
  assert.equal(h.navigationState.existingProfilePurchase.source_id, 2)
  assert.equal(h.navigationState.existingProfilePurchase.qty, 2)
  assert.equal(h.selected.length, 2)
  assert.equal('items' in h.navigationState, false)
})

test('a rejected authorized-profile quote cannot navigate into checkout', async () => {
  const h = harness(); start(h); click(h, 'NXTRK123456'); h.quoteError = true
  await elements(h.render()).find((e) => e.props?.existingProfileName).props.onBuyNow(1)
  assert.deepEqual(h.navigated, [])
})
test('multiple individual profiles require a selection and preserve the selected source ID', () => {
  const h = harness([target(1), target(2)]); start(h); click(h, 'NXTRK123456')
  assert.match(text(h.render()), /Select Existing Profile/)
  click(h, 'Profile 2')
  assert.ok(elements(h.render()).some((e) => e.props?.existingProfileName === 'Profile 2'))
  click(h, 'Back')
  assert.match(text(h.render()), /Select Existing Profile/)
})
test('orders support pagination, loading, errors, empty results, back and close', () => {
  const h = harness(); start(h)
  click(h, 'Next'); h.render()
  assert.ok(h.queries.some((key) => key[0] === 'repeat-orders' && key[1] === 'purchaser1' && key[2] === 2))
  h.state = 'loading'; assert.match(text(h.render()), /Loading eligible orders/)
  h.state = 'error'; assert.ok(elements(h.render()).some((e) => e.props?.error?.message === 'Offline'))
  h.state = 'ready'; h.orders = []; assert.match(text(h.render()), /No eligible existing profiles are available/)
  click(h, 'Back'); assert.match(text(h.render()), /New Profile/)
  const dialog = elements(h.render()).find((e) => e.props?.onOpenChange)
  dialog.props.onOpenChange(false)
  assert.ok(elements(h.render()).some((e) => e.props?.open === false))
})
