import assert from 'node:assert/strict'
import { after, before, test } from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { createServer } from 'vite'

let vite, api, purchaserApi, Orders, Purchasers, Details, Profiles
const originalFetch = globalThis.fetch
const previousStorage = Object.getOwnPropertyDescriptor(globalThis, 'localStorage')
const previousWindow = Object.getOwnPropertyDescriptor(globalThis, 'window')
const configurations = [
  ['INDIVIDUAL_PROFILE', 'Individual Profile', 'blue'], ['SHARED_PROFILE', 'Shared Profile', 'green'],
  ['EXISTING_PROFILE', 'Existing Profile', 'purple'], ['INDIVIDUAL_REVIEW', 'Individual Review', 'blue'],
  ['SHARED_REVIEW', 'Shared Review', 'green'], ['MIXED', 'Mixed Order', 'amber'], ['LEGACY', 'Legacy', 'muted'],
]

before(async () => {
  Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: { getItem: () => null, setItem() {}, removeItem() {} } })
  vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  api = await vite.ssrLoadModule('/src/lib/api.ts')
  purchaserApi = (await vite.ssrLoadModule('/src/lib/purchasers-api.ts')).adminPurchaserApi
  Orders = (await vite.ssrLoadModule('/src/pages/admin/Orders.tsx')).default
  Purchasers = (await vite.ssrLoadModule('/src/pages/admin/Purchasers.tsx')).default
  Details = (await vite.ssrLoadModule('/src/pages/admin/PurchaserDetails.tsx')).default
  Profiles = (await vite.ssrLoadModule('/src/pages/admin/Profiles.tsx')).default
  Object.defineProperty(globalThis, 'window', { configurable: true, value: { location: { pathname: '/admin/orders' } } })
})
after(async () => {
  globalThis.fetch = originalFetch
  if (previousStorage) Object.defineProperty(globalThis, 'localStorage', previousStorage)
  else delete globalThis.localStorage
  if (previousWindow) Object.defineProperty(globalThis, 'window', previousWindow)
  else delete globalThis.window
  await vite?.close()
})

function render(Page, path, key, data, pattern = path) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(key, data)
  try {
    return renderToStaticMarkup(createElement(QueryClientProvider, { client },
      createElement(MemoryRouter, { initialEntries: [path] },
        createElement(Routes, null, createElement(Route, { path: pattern, element: createElement(Page) })))))
  } finally { client.clear() }
}

const purchase = (id, configuration) => ({ id, order_number: `VRG-2026-${String(id).padStart(6, '0')}`, customer_id: 84,
  name: 'Purchase Owner', email: 'owner@example.com', phone: '', purchase_configuration: configuration,
  total_cards_purchased: 3, total_amount_paid: '1000', purchase_date: '2026-12-14', total_cards_assigned: 1, total_cards_activated: 1 })
const order = (row, items = [], recipients = []) => ({ ...row, customer_name: row.name, customer_email: row.email, customer_phone: row.phone,
  amount: '1000', shipping: '0', total: '1000', status: 'PENDING', payment_status: 'PAID', payment_method: 'DUMMY',
  address: {}, assigned_card_id: null, tracking: [], placed_at: row.purchase_date, items, recipients })
const item = (configuration, qty, extras = {}) => ({ product_id: 'card', card_type: 'CUSTOM', name: 'NFC Card', color: 'Black',
  price: '500', qty, purchase_configuration: configuration, ...extras })

test('Orders renders all configuration labels and forwards the filter with search, status and page', async () => {
  const rows = configurations.map(([configuration], index) => order(purchase(20 + index, configuration), [item(configuration, 1)]))
  let requested
  globalThis.fetch = async (url) => { requested = new URL(url); return Response.json({ success: true, data: rows }) }
  const result = await api.adminOrderApi.list({ page: 2, search: 'VRG-2026', status: 'Processing', configuration: 'MIXED' })
  assert.deepEqual(Object.fromEntries(requested.searchParams), { page: '2', search: 'VRG-2026', status: 'PROCESSING', configuration: 'MIXED' })
  const html = render(Orders, '/admin/orders', ['admin-orders', 1, '', 'All', 'All'], result)
  assert.match(html, />Product<\/th><th[^>]*>Configuration<\/th><th[^>]*>Cards<\/th>/)
  assert.match(html, /aria-label="Filter by purchase configuration"/)
  assert.match(html, />Additional Cards</)
  for (const [, label, color] of configurations) assert.match(html, new RegExp(`class="[^"]*bg-${color}[^"]*"[^>]*>${label}<`))
})

test('Orders configuration actions use stored IDs and leave missing relationships inactive', async () => {
  const cases = [
    ['INDIVIDUAL_PROFILE', [{ kind: 'profile', id: 312, label: '@individual' }]],
    ['SHARED_PROFILE', [{ kind: 'profile', id: 974, label: '@shared' }]],
    ['EXISTING_PROFILE', [{ kind: 'order', id: 17, label: 'NXTRK123456' }]],
    ['EXISTING_PROFILE', [{ kind: 'order', id: 17, label: 'NXTRK123456' }, { kind: 'order', id: 8, label: 'NXTRK654321' }]],
    ['INDIVIDUAL_REVIEW', [{ kind: 'review', id: 61, label: 'Individual', recipient_ids: [61], inventory_group: 'review:61' }]],
    ['SHARED_REVIEW', [{ kind: 'review', id: 62, label: 'Shared', recipient_ids: [62, 63], inventory_group: null }]],
    ['SHARED_REVIEW', [{ kind: 'review', id: 64, label: 'Shared', recipient_ids: [64, 65], inventory_group: null, review_group_id: 64 }]],
    ['INDIVIDUAL_REVIEW', [{ kind: 'review', id: 66, label: 'Individual', recipient_ids: [66], inventory_group: 'review:66', review_group_id: 66 }]],
    ['MIXED', []], ['SHARED_PROFILE', []], ['LEGACY', []],
  ]
  const rows = cases.map(([configuration, targets], index) => ({
    ...order(purchase(70 + index, configuration), [item(configuration, 1)]), configuration_targets: targets,
  }))
  globalThis.fetch = async () => Response.json({ success: true, data: rows })
  const html = render(Orders, '/admin/orders', ['admin-orders', 1, '', 'All', 'All'], await api.adminOrderApi.list({}))
  assert.match(html, /href="\/admin\/profiles\?profile=312"/)
  assert.match(html, /href="\/admin\/profiles\?profile=974"/)
  assert.match(html, /href="\/admin\/cards\?view=profiles&amp;group=review%3A61"/)
  assert.match(html, /href="\/admin\/profiles\?tab=google-review&amp;reviewGroup=64"/)
  assert.match(html, /href="\/admin\/profiles\?tab=google-review&amp;reviewGroup=66"/)
  assert.match(html, /<button[^>]*title="View original order"[^>]*>Existing Profile/)
  assert.match(html, /<button[^>]*aria-haspopup="menu"[^>]*title="View original order · choose a record"[^>]*>Existing Profile/)
  assert.match(html, /<button[^>]*title="View shared review group"[^>]*>Shared Review/)
  assert.match(html, /<button[^>]*title="View order configuration breakdown"[^>]*>Mixed Order/)
  assert.match(html, /<span[^>]*title="No connected record is available for this purchase"[^>]*>Shared Profile/)
  assert.match(html, /<span[^>]*title="Configuration details were not recorded for this order"[^>]*>Legacy/)
})

test('Profiles keeps Digital Profiles as default and renders Review counts and scoped assignment links', () => {
  const group = { id: '42', recipient_name: 'Restaurant Owner', recipient_email: 'owner@example.com', business_name: 'Water Restaurant', destination: 'https://maps.google.com/?cid=12345', configuration: 'SHARED', purchased: 3, assigned: 1, remaining: 2,
    orders: [{ id: 9, recipient_id: 43, order_number: 'ORDER-9', assignable: true }] }
  const profile = { id: '17', fullName: 'Profile Owner', email: 'profile@example.com', username: 'profile-owner', status: 'Active', createdOn: '2026-12-14',
    fulfilment: { configurations: ['SHARED'], purchased: 3, assigned: 1, remaining: 2, orders: [{ id: 21, recipient_id: 32, remaining: 2 }] } }
  const digital = render(Profiles, '/admin/profiles', ['admin-profiles', '', 1], { data: [profile], count: 12, numPages: 2 })
  assert.match(digital, /<h1[^>]*>Profiles<\/h1><p[^>]*>12 digital profiles<\/p><\/div><button[^>]*>.*Add Profile<\/button><\/div><div[^>]*role="tablist"/)
  assert.deepEqual([...digital.matchAll(/<th\b[^>]*>([^<]+)<\/th>/g)].map((match) => match[1]), [
    'Profile ID', 'Customer', 'Profile Link', 'Configuration', 'Purchased', 'Assigned', 'Remaining', 'Status', 'Created On', 'Actions',
  ])
  assert.match(digital, /role="tab" aria-selected="true"[^>]*>Digital Profiles<\/button>/)
  assert.match(digital, /placeholder="Search by name, username, or ID\.\.\."/)
  assert.match(digital, /href="\/u\/profile-owner"/)
  assert.match(digital, /href="\/admin\/cards\?assign=1&amp;profile=17&amp;order=21&amp;recipient=32"/)
  for (const action of ['View', 'Edit', 'Suspend']) assert.match(digital, new RegExp(`title="${action}"`))
  assert.match(digital, /Showing 1-10 of 12/)
  assert.doesNotMatch(digital, /Review Group ID|Google Review groups/)
  const review = render(Profiles, '/admin/profiles?tab=google-review', ['admin-review-groups', '', 1], { data: [group, { ...group, id: '45', business_name: '', configuration: 'INDIVIDUAL', destination: null, orders: [] }], count: 2, numPages: 1 }, '/admin/profiles')
  assert.match(review, /2 Google Review groups/)
  assert.match(review, /Water Restaurant/)
  assert.match(review, /Shared Business Review/)
  assert.match(review, /Awaiting Setup/)
  assert.match(review, /href="\/admin\/cards\?assign=1&amp;reviewGroup=42&amp;order=9&amp;recipient=43"/)
  assert.doesNotMatch(review, /Add Profile|12 digital profiles|Profile ID/)
})

test('Purchasers links each compact label to its purchase ID alongside the card count', async () => {
  globalThis.fetch = async () => Response.json({ success: true, data: configurations.map(([kind], index) => purchase(index + 20, kind)) })
  const result = await purchaserApi.list()
  const html = render(Purchasers, '/admin/purchasers', ['admin-purchasers', 1, ''], result)
  assert.doesNotMatch(html, />Configuration<\/th>/)
  configurations.forEach(([, label, color], index) => {
    const path = `/admin/purchasers/${20 + index}`
    assert.match(html, new RegExp(`href="${path}"[^>]*>3 cards</a><div[^>]*><a[^>]*bg-${color}[^>]*href="${path}"[^>]*>${label}</a>`))
  })
})

test('purchase details show configuration quantities, repeat references and existing assignment controls', async () => {
  const row = purchase(41, 'MIXED')
  const items = [item('EXISTING_PROFILE', 2, { repeat_source_id: 7, previous_order: 'NXTRK123456', existing_profile_id: 17 }),
    item('SHARED_PROFILE', 3), item('SHARED_REVIEW', 4, { card_type: 'REVIEW' })]
  const recipients = [{ id: 55, name: 'Recipient', email: 'recipient@example.com', card_type: 'CUSTOM',
    assigned_card_id: 53, assigned_card_uid: 'NFC-53', assigned_card_status: 'ACTIVE', activation_status: 'ACTIVE' }]
  globalThis.fetch = async () => Response.json({ success: true, data: { ...row, order: order(row, items, recipients) } })
  const result = await purchaserApi.get('41')
  const html = render(Details, '/admin/purchasers/41', ['admin-purchaser', '41'], result, '/admin/purchasers/:id')
  assert.match(html, /Mixed Order/)
  for (const [label, qty] of [['Existing Profile', 2], ['Shared Profile', 3], ['Shared Review', 4]]) {
    assert.match(html, new RegExp(`${label}</span><span[^>]*>${qty} cards</span>`))
  }
  assert.match(html, /Previous order <span[^>]*>NXTRK123456/)
  assert.match(html, /Existing Profile ID <span[^>]*>17/)
  assert.match(html, /one digital profile/)
  assert.match(html, /one common review destination/)
  assert.match(html, /NFC-53/)
  assert.match(html, /Card Activation/)
  assert.match(html, /href="\/admin\/orders\?order=41"[^>]*>.*Manage Card Assignments/)
})
