import assert from 'node:assert/strict'
import { after, before, beforeEach, test } from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createServer } from 'vite'
import { associateRecipientProducts, validateRecipients } from '../src/lib/checkout-recipients.ts'

let vite, ProductDetails, store, api
const runtime = { states: [], cursor: 0, controls: [] }
const saved = new Map()
const values = new Map()
const storage = { getItem: key => values.get(key) ?? null, setItem: (key, value) => values.set(key, value), removeItem: key => values.delete(key) }
const product = { slug: 'google-review', name: 'Google Review Card', card_type: 'REVIEW', price: '713',
  offers: [{ min_quantity: 1, unit_price: '713', label: 'Buy 1', is_active: true },
    { min_quantity: 3, unit_price: '677', label: 'Buy 3', is_active: true },
    { min_quantity: 5, unit_price: '641', label: 'Buy 5', is_active: true }],
  feature_items: [], timeline_stages: [], images: [], image_url: '', customisation_instructions: '' }

before(async () => {
  for (const [key, value] of Object.entries({ __reviewPurchase: runtime, localStorage: storage, sessionStorage: storage,
    window: { location: { pathname: '/shop', origin: 'http://localhost:5174' }, localStorage: storage },
    fetch: () => { throw new Error('Unexpected real request') } })) {
    saved.set(key, Object.getOwnPropertyDescriptor(globalThis, key))
    Object.defineProperty(globalThis, key, { configurable: true, writable: true, value })
  }
  vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom', plugins: [{
    name: 'review-product-controls', enforce: 'pre',
    transform(code, id) {
      if (id.replaceAll('\\', '/').endsWith('/components/shop/ProductDetails.tsx')) return code
        .replace('from "react"', 'from "virtual:review-purchase-state"')
        .replace('"@/components/ui/button"', '"virtual:review-purchase-controls"')
        .replace(/<button(?=\s)/g, '<CapturedButton').replaceAll('</button>', '</CapturedButton>')
        .replace(/<input(?=\s)/g, '<CapturedInput') + '\nimport { CapturedButton, CapturedInput } from "virtual:review-purchase-controls";'
    },
    resolveId(id) { if (id.startsWith('virtual:review-purchase-')) return '\0' + id },
    load(id) {
      if (id === '\0virtual:review-purchase-state') return `export function useState(initial) { const r=globalThis.__reviewPurchase; const index=r.cursor++; if (!(index in r.states)) r.states[index]=initial; return [r.states[index], next => { r.states[index]=typeof next==='function'?next(r.states[index]):next; }]; }`
      if (id === '\0virtual:review-purchase-controls') return `import { createElement } from 'react'; const capture=(kind, props) => { globalThis.__reviewPurchase.controls.push(props); const { size, variant, ...rest }=props; return createElement(kind, rest); }; export const Button=props=>capture('button',props); export const CapturedButton=Button; export const CapturedInput=props=>capture('input',props);`
    },
  }] })
  ProductDetails = (await vite.ssrLoadModule('/src/components/shop/ProductDetails.tsx')).ProductDetails
  store = (await vite.ssrLoadModule('/src/store/cart-store.ts')).useCartStore
  api = await vite.ssrLoadModule('/src/lib/api.ts')
})
after(async () => {
  await vite?.close()
  for (const [key, descriptor] of saved) {
    if (descriptor) Object.defineProperty(globalThis, key, descriptor)
    else delete globalThis[key]
  }
})
beforeEach(() => { runtime.states = []; runtime.cursor = 0; runtime.controls = []; store.setState({ lines: [] }) })
function draw(props = {}) {
  runtime.cursor = 0; runtime.controls = []
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const html = renderToStaticMarkup(createElement(QueryClientProvider, { client },
    createElement(ProductDetails, { product, ...props })))
  client.clear()
  return html
}
const text = value => typeof value === 'string' ? value : Array.isArray(value) ? value.map(text).join('') : value?.props ? text(value.props.children) : ''
const click = label => {
  const control = runtime.controls.find(props => props['aria-label'] === label || text(props.children).includes(label))
  assert.ok(control, `Missing ${label}`); control.onClick()
}

test('Review product defaults to individual, preserves selection across offers and sends both purchase actions', () => {
  const submitted = []
  const props = { onAddToCart: (...args) => submitted.push(['cart', ...args]), onBuyNow: (...args) => submitted.push(['buy', ...args]) }
  let html = draw(props)
  assert.match(html, /Select Review Configuration/)
  assert.match(html, /1 Card = 1 Review Destination/)
  assert.doesNotMatch(html, /Separate Individual Profiles|Shared Business Profile/)
  assert.equal(runtime.controls.find(props => props.value === 'INDIVIDUAL').checked, true)
  click('Buy 3'); html = draw(props)
  assert.match(html, /3 Cards = 3 Review Destinations/)
  assert.match(html, /Digital Profiles<\/dt><dd>0<\/dd>/)
  assert.match(html, /Recipient Emails Required<\/dt><dd>3<\/dd>/)
  runtime.controls.find(props => props.value === 'SHARED').onChange()
  html = draw(props)
  assert.match(html, /Review Destinations<\/dt><dd>1<\/dd>/)
  assert.match(html, /Recipient Emails Required<\/dt><dd>1<\/dd>/)
  assert.match(html, /2,031/)
  click('Buy 5'); html = draw(props)
  assert.equal(runtime.controls.find(props => props.value === 'SHARED').checked, true)
  assert.match(html, /5 Cards = 1 Review Destination/)
  assert.match(html, /3,205/)
  click('Add To Cart'); click('Buy Now')
  assert.deepEqual(submitted, [['cart', 5, 'SHARED'], ['buy', 5, 'SHARED']])
  click('Buy 1'); html = draw(props)
  assert.match(html, /1 Card = 1 Review Destination/)
})

for (const quantity of [1, 3, 5, 10]) for (const mode of ['INDIVIDUAL', 'SHARED']) {
  test(`${mode} Review ${quantity}: recipient forms retain physical quantity and independent category`, () => {
    const recipients = associateRecipientProducts([], [{ productId: 'REVIEW', cardType: 'Review', qty: quantity, profileConfiguration: mode }])
    assert.equal(recipients.length, mode === 'SHARED' ? 1 : quantity)
    assert.equal(recipients.reduce((sum, row) => sum + row.quantity, 0), quantity)
    assert.ok(recipients.every(row => row.card_type === 'REVIEW' && row.profile_configuration === mode))
  })
}

test('guest cart persists Review configurations separately and mixed recipient categories stay independent', async () => {
  const base = { productId: 'REVIEW', name: 'Review', cardType: 'Review', color: { name: 'White', hex: '#fff' }, price: 677 }
  store.getState().addLine({ ...base, qty: 3, profileConfiguration: 'SHARED' })
  store.getState().addLine({ ...base, qty: 2, profileConfiguration: 'INDIVIDUAL' })
  store.getState().addLine({ ...base, productId: 'CUSTOM', cardType: 'Custom', qty: 2, profileConfiguration: 'SHARED' })
  assert.equal(store.getState().lines.length, 3)
  const shared = store.getState().lines.find(line => line.cardType === 'Review' && line.profileConfiguration === 'SHARED')
  store.getState().updateQty(shared.lineId, 5)
  await store.persist.rehydrate()
  assert.equal(store.getState().lines.find(line => line.lineId === shared.lineId).qty, 5)
  const recipients = associateRecipientProducts([], store.getState().lines).map((row, index) => ({ ...row,
    full_name: 'Owner', email: `owner${index}@example.com`, phone: '9876543210',
    ...(row.card_type === 'REVIEW' ? { business_name: 'Review Business', google_review_url: 'https://www.google.com/maps?cid=10' } : {}),
  }))
  assert.equal(recipients.length, 4)
  recipients[3].email = recipients[0].email
  assert.equal(validateRecipients(recipients, 4, { indianMobilePhone: true }).valid, true)
  assert.equal(api.purchaseConfigurationLabel('SHARED', 'REVIEW'), 'Shared Business Review')
  assert.equal(api.purchaseConfigurationLabel('INDIVIDUAL', 'Review'), 'Individual Review Cards')
  assert.equal(api.fulfilmentConfiguration('SHARED', 'CUSTOM'), 'Shared Business')
})
