import assert from 'node:assert/strict'
import { after, before, test } from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createServer } from 'vite'

let vite, api, Assignment
const originalFetch = globalThis.fetch
let previousStorage

before(async () => {
  previousStorage = Object.getOwnPropertyDescriptor(globalThis, 'localStorage')
  Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: { getItem: () => null, setItem() {}, removeItem() {} } })
  vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  api = (await vite.ssrLoadModule('/src/lib/api.ts')).adminFulfilmentApi
  Assignment = (await vite.ssrLoadModule('/src/components/admin/OrderCardAssignment.tsx')).OrderCardAssignment
})

after(async () => {
  await vite?.close()
  globalThis.fetch = originalFetch
  if (previousStorage) Object.defineProperty(globalThis, 'localStorage', previousStorage)
  else delete globalThis.localStorage
})

function group(mode, qty, offset = 0) {
  return { id: offset + 1, product_name: 'Custom NFC Card', card_type: 'CUSTOM', color: 'Black', configuration: mode,
    purchased: qty, assigned: 0, remaining: qty, programmed: 0, programming_remaining: 0, valid: true,
    digital_profiles: mode === 'INDIVIDUAL' ? qty : 1,
    slots: Array.from({ length: qty }, (_, index) => ({ id: offset + index + 1,
      name: mode === 'INDIVIDUAL' ? `Recipient ${index + 1}` : 'Company Manager',
      email: mode === 'INDIVIDUAL' ? `person${index + 1}@example.com` : 'manager@example.com',
      user_id: mode === 'INDIVIDUAL' ? offset + index + 100 : offset + 100,
      profile_id: mode === 'INDIVIDUAL' ? offset + index + 200 : offset + 200,
      profile_path: '/u/company', profile_url: 'https://cards.example.com/u/company', assignable: true, card: null,
    })),
  }
}

function order(groups, id = 7) {
  return { id, order_number: `ORDER-${id}`, purchaser: 'Purchaser', placed_at: '2026-12-11T00:00:00Z', payment_status: 'PAID', status: 'PROCESSING', eligible: true,
    purchased: groups.reduce((sum, value) => sum + value.purchased, 0), assigned: groups.reduce((sum, value) => sum + value.assigned, 0),
    remaining: groups.reduce((sum, value) => sum + value.remaining, 0), programmed: 0, programming_remaining: 0, groups }
}

function render(data, props = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  const scope = props.reviewGroupId ? [props.reviewGroupId] : []
  client.setQueryData(['admin-assignment-orders', 1, '', props.profileId, ...scope], { data: [data], count: 1, numPages: 1 })
  client.setQueryData(['admin-fulfilment', String(data.id), ...scope], data)
  try {
    return renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(Assignment, { initialOrderId: String(data.id), ...props })))
  } finally { client.clear() }
}

test('shared assignment renders one common owner and all physical card slots', () => {
  const html = render(order([group('SHARED', 5)]))
  assert.equal((html.match(/manager@example.com/g) ?? []).length, 1)
  assert.equal((html.match(/type="checkbox"/g) ?? []).length, 5)
  assert.match(html, /All 5 physical NFC cards will be linked to the same customer account and digital profile/)
  assert.match(html, /Add &amp; Assign 5 Cards/)
  assert.match(html, /website does not generate hardware chip UIDs/)
  assert.doesNotMatch(html, /Assign to Customer/)
})

test('individual and mixed groups retain distinct recipient names and slot quantities', () => {
  const html = render(order([group('SHARED', 3), group('INDIVIDUAL', 2, 10)]))
  assert.equal((html.match(/type="checkbox"/g) ?? []).length, 5)
  assert.match(html, /person1@example.com/)
  assert.match(html, /person2@example.com/)
  assert.match(html, /Shared Business/)
  assert.match(html, /Individual/)
})

test('profile context excludes other recipients and does not expose arbitrary customer selection', () => {
  const html = render(order([group('INDIVIDUAL', 2)]), { profileId: '200', recipientId: '1' })
  assert.equal((html.match(/type="checkbox"/g) ?? []).length, 1)
  assert.match(html, /person1@example.com/)
  assert.doesNotMatch(html, /person2@example.com/)
  assert.match(html, /Add &amp; Assign 1 Card/)
})

test('refreshing partial fulfilment shows only pending rows and persisted programming data', () => {
  const shared = group('SHARED', 3)
  shared.assigned = 1; shared.remaining = 2
  shared.slots[0].assignable = false
  shared.slots[0].card = { id: 50, uid: 'NFC-50', serial_number: 'SN50', status: 'INACTIVE', programmed_at: '2026-12-11T00:00:00Z', programming_url: 'https://cards.example.com/nfc/NFC-50', recipient_name: 'Company Manager', profile_path: '/u/company', order_number: 'ORDER-7' }
  const html = render(order([shared]))
  assert.equal((html.match(/type="checkbox"/g) ?? []).length, 2)
  assert.match(html, /Add &amp; Assign 2 Cards/)
  assert.match(html, /Clear Confirmation/)
  assert.match(html, /Copy NFC Programming URL/)
  assert.match(html, /INACTIVE|Inactive/)
})

test('assignment APIs preserve order, profile, inventory source and retry identity', async () => {
  const calls = []
  globalThis.fetch = async (url, options = {}) => { calls.push({ url: String(url), options }); return Response.json({ success: true, data: {} }) }
  const body = { request_id: 'ed25e2e8-efde-450a-b539-5f54e0e943a1', profile_id: 200, cards: [
    { recipient_id: 1, card_id: 50 }, { recipient_id: 2, new_card: { uid: '', serial_number: '', color: 'Black', notes: 'Batch A' } },
  ] }
  await api.assign(7, body)
  await api.assign(7, body)
  assert.match(calls[0].url, /\/admin\/orders\/7\/fulfilment\/$/)
  assert.deepEqual(JSON.parse(calls[0].options.body), body)
  assert.equal(calls[0].options.body, calls[1].options.body)
  await api.programming(50, true)
  assert.match(calls[2].url, /\/admin\/cards\/50\/programming\/$/)
  assert.deepEqual(JSON.parse(calls[2].options.body), { confirmed: true })
})

test('order selector uses searchable paginated paid-order endpoint with target profile context', async () => {
  let called
  globalThis.fetch = async (url) => { called = String(url); return Response.json({ success: true, data: [], pagination: { count: 0, num_pages: 1 } }) }
  const result = await api.orders({ page: 2, search: 'ABC Technologies', profileId: '200' })
  const parsed = new URL(called)
  assert.match(parsed.pathname, /\/admin\/cards\/assignment-orders\/$/)
  assert.equal(parsed.searchParams.get('page'), '2')
  assert.equal(parsed.searchParams.get('search'), 'ABC Technologies')
  assert.equal(parsed.searchParams.get('profile_id'), '200')
  assert.deepEqual(result.data, [])
})

test('Review context displays the destination and requests a physical card read before activation', async () => {
  const review = { ...group('SHARED', 3), card_type: 'REVIEW', digital_profiles: 0, review_destinations: 1, assigned: 1, remaining: 2 }
  review.slots[0].assignable = false
  const programmingUrl = 'https://cards.example.com/nfc/SIGNED'
  const destination = 'https://www.google.com/maps?cid=10'
  review.slots[0].card = { id: 50, uid: 'REVIEW-50', serial_number: 'REVIEW-SN50', status: 'ASSIGNED', card_type: 'REVIEW', configuration: 'SHARED', business_name: 'Restaurant', review_group: '1', order_id: 7, order_number: 'ORDER-7', recipient_name: 'Company Manager', review_unavailable: 'This review card is not active.', can_confirm_programming: true, requires_readback: true, programming_url: programmingUrl, review_destination: destination }
  const html = render(order([review]), { reviewGroupId: '1', recipientId: '1' })
  assert.match(html, /Showing orders for Review group #1/)
  assert.match(html, /Review group #1/)
  assert.match(html, /Restaurant/)
  assert.match(html, /Add &amp; Assign 2 Cards/)
  assert.match(html, /Open Programming URL/)
  assert.ok(html.includes(`href="${destination}"`))
  assert.ok(html.includes(`href="${programmingUrl}"`))
  assert.match(html, /URL read from this physical card/)
  assert.match(html, /<button[^>]*disabled[^>]*>Mark Programmed and Tested/)
  const calls = []
  globalThis.fetch = async (url, options) => { calls.push([new URL(url), options]); return Response.json({ success: true, data: [] }) }
  await api.orders({ reviewGroupId: '1' })
  await api.detail(7, '1')
  await api.assign(7, { request_id: 'ed25e2e8-efde-450a-b539-5f54e0e943a1', review_group_id: 1, cards: [{ recipient_id: 2, card_id: 50 }] })
  await api.programming(50, true, programmingUrl)
  assert.equal(calls[0][0].searchParams.get('review_group_id'), '1')
  assert.equal(calls[1][0].searchParams.get('review_group_id'), '1')
  assert.equal(JSON.parse(calls[2][1].body).review_group_id, 1)
  assert.deepEqual(JSON.parse(calls[3][1].body), { confirmed: true, readback_url: programmingUrl })
})
