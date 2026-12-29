import assert from 'node:assert/strict'
import { after, before, test } from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { createServer } from 'vite'

let vite, Cards, api
const saved = new Map()
const runtime = { values: new Map(), cursor: 0, buttons: [], selects: [], actions: [], mutation: null }

before(async () => {
  for (const [key, value] of Object.entries({
    __inventoryTest: runtime,
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    window: { location: { pathname: '/admin/cards' } },
    fetch: () => { throw new Error('Unexpected real request') },
  })) {
    saved.set(key, Object.getOwnPropertyDescriptor(globalThis, key))
    Object.defineProperty(globalThis, key, { configurable: true, writable: true, value })
  }
  vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom', plugins: [{
    name: 'inventory-interactions', enforce: 'pre',
    transform(code, id) {
      const path = id.replaceAll('\\', '/')
      if (path.endsWith('/pages/admin/Cards.tsx')) return code
        .replace('from "react"', 'from "virtual:inventory-state"')
        .replace('useQuery, useMutation, useQueryClient', 'useQuery, useMutation as actualUseMutation, useQueryClient')
        .replace('"@/components/ui/button"', '"virtual:inventory-ui"')
        .replace('"@/components/ui/select"', '"virtual:inventory-ui"')
        .replace('"@/components/ui/dropdown-menu"', '"virtual:inventory-ui"')
        .replace('"@/components/admin/CardFormDialog"', '"virtual:inventory-form"')
        .replaceAll('<button ', '<TestButton ').replaceAll('</button>', '</TestButton>') +
        '\nconst TestButton = props => { globalThis.__inventoryTest.buttons.push(props); return <button {...props} />; };\nconst useMutation = options => ({ isPending: false, mutate: value => { globalThis.__inventoryTest.mutation = Promise.resolve().then(() => options.mutationFn(value)).then(result => options.onSuccess?.(result)); } });'
      if (path.endsWith('/components/admin/CardInventoryViews.tsx')) return code
        .replaceAll('<button ', '<TestButton ').replaceAll('</button>', '</TestButton>') +
        '\nconst TestButton = props => { globalThis.__inventoryTest.buttons.push(props); return <button {...props} />; };'
    },
    resolveId(id) { if (id.startsWith('virtual:inventory-')) return '\0' + id },
    load(id) {
      const r = 'globalThis.__inventoryTest'
      if (id === '\0virtual:inventory-state') return `export { useEffect } from 'react'; export const useState = initial => { const i = ${r}.cursor++; if (!${r}.values.has(i)) ${r}.values.set(i, typeof initial === 'function' ? initial() : initial); return [${r}.values.get(i), next => ${r}.values.set(i, typeof next === 'function' ? next(${r}.values.get(i)) : next)]; };`
      if (id === '\0virtual:inventory-form') return 'export const CardFormDialog = () => null;'
      if (id === '\0virtual:inventory-ui') return `import { createElement } from 'react';
        export const Button = ({ asChild, ...props }) => { ${r}.buttons.push(props); return createElement('button', props); };
        export const Select = props => { ${r}.selects.push(props); return createElement('div', null, props.children); };
        export const DropdownMenuItem = ({ variant, ...props }) => { ${r}.actions.push(props); return createElement('button', props); };
        ${['SelectContent','SelectItem','SelectTrigger','SelectValue','DropdownMenu','DropdownMenuContent','DropdownMenuSeparator','DropdownMenuTrigger'].map(name => `export const ${name} = ({children}) => createElement('div', null, children);`).join('\n')}`
    },
  }] })
  Cards = (await vite.ssrLoadModule('/src/pages/admin/Cards.tsx')).default
  api = (await vite.ssrLoadModule('/src/lib/api.ts')).adminNfcApi
})

after(async () => {
  await vite?.close()
  for (const [key, descriptor] of saved) {
    if (descriptor) Object.defineProperty(globalThis, key, descriptor)
    else delete globalThis[key]
  }
})

const card = (id, profileId, configuration = 'SHARED', patch = {}) => ({ id: String(id), uid: `UID-${id}`, serialNumber: `SN-${id}`, cardType: 'Custom', color: 'Black', customerId: String(profileId), customerName: 'Same Name', customerEmail: `owner-${profileId}@example.com`, profileId: String(profileId), configuration, groupKey: `profile:${profileId}`, status: 'Active', assignedOn: null, activatedOn: null, purchaseDate: '', ...patch })
const group = (id, total, patch = {}) => ({ key: `profile:${id}`, profile_id: id, customer_name: 'Same Name', customer_email: `owner-${id}@example.com`, profile_url: `https://cards.example.com/u/owner-${id}`, total_cards: total, matching_cards: total, status_counts: { ACTIVE: total }, matching_status_counts: { ACTIVE: total }, configuration_counts: { SHARED: total }, matching_configuration_counts: { SHARED: total }, ...patch })
const groups = [group(18, 3), group(17, 3)]
const cards = [card(1, 18), card(2, 18), card(3, 18), card(4, 17), card(5, 17), card(6, 17), card(7, 19, 'INDIVIDUAL')]
const inventorySummary = { total: 7, shared: 6, individual: 1, existing: 0, review: 0, unassigned: 0 }

function cache() {
  runtime.values.clear()
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  client.setQueryData(['admin-cards', 1, '', 'All', 'All'], { data: cards, groups, summary: inventorySummary, count: 7, numPages: 1, profileCount: 3 })
  client.setQueryData(['admin-card-profiles', 1, '', 'All', 'All', undefined], { data: groups, count: 2, numPages: 1, matchingCardCount: 6, profileCount: 2, summary: inventorySummary })
  for (const value of groups) client.setQueryData(['admin-cards-group', value.key, undefined, 'All', 'All', 1], { data: cards.filter(item => item.groupKey === value.key), count: 3, numPages: 1 })
  return client
}

function render(client) {
  runtime.cursor = 0; runtime.buttons = []; runtime.selects = []; runtime.actions = []
  return renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(MemoryRouter, null, createElement(Cards))))
}

function textOf(value) {
  if (typeof value === 'string' || typeof value === 'number') return String(value)
  if (Array.isArray(value)) return value.map(textOf).join('')
  return value?.props ? textOf(value.props.children) : ''
}

test('All Cards retains every physical row and highlights distinct shared profiles once', () => {
  const client = cache()
  try {
    const html = render(client)
    for (const item of cards) assert.equal((html.match(new RegExp(`>${item.uid}<`, 'g')) ?? []).length, 1)
    assert.equal((html.match(/<td[^>]*colSpan="10"/g) ?? []).length, 2)
    assert.match(html, /Profile #18 · 3 Linked Cards/)
    assert.match(html, /Profile #17 · 3 Linked Cards/)
    assert.match(html, /bg-slate-50/); assert.match(html, /bg-blue-50/)
    assert.match(html, /dark:bg-slate-500/)
    assert.match(html, /Individual Profile/)
    assert.match(html, /Customer Email/); assert.match(html, /Activated On/)
  } finally { client.clear() }
})

test('All Cards renders the shared original, its additional card and the individual Review card exactly once', () => {
  const client = cache()
  const original = card(43, 34)
  const review = card(44, null, 'REVIEW_INDIVIDUAL', { cardType: 'Review', profileId: null, groupKey: 'review:44' })
  const additional = card(45, 34, 'EXISTING')
  const profile = group(34, 2, { customer_name: 'Srinadh', configuration_counts: { SHARED: 1, EXISTING: 1 }, matching_configuration_counts: { SHARED: 1, EXISTING: 1 } })
  try {
    for (const data of [[additional, review, original], [original, review, additional]]) {
      client.setQueryData(['admin-cards', 1, '', 'All', 'All'], { data, groups: [profile], count: 3, numPages: 1 })
      const html = render(client)
      for (const item of data) assert.equal((html.match(new RegExp(`>${item.uid}<`, 'g')) ?? []).length, 1, item.uid)
      assert.match(html, /Srinadh · Profile #34 · 2 Linked Cards/)
      assert.match(html, /Existing Profile \/ Additional Cards/)
      assert.match(html, /Individual Review/)
      assert.match(html, /Showing 3 results/)
    }
    client.setQueryData(['admin-card-profiles', 1, '', 'All', 'All', undefined], { data: [profile], count: 1, numPages: 1 })
    client.setQueryData(['admin-cards-group', profile.key, undefined, 'All', 'All', 1], { data: [original, additional], count: 2, numPages: 1 })
    runtime.buttons.find(button => button.children === 'Group by Profile').onClick()
    render(client)
    runtime.buttons.find(button => button['aria-controls'] === 'inventory-profile:34').onClick()
    const grouped = render(client)
    assert.match(grouped, /Srinadh · Profile #34 · 2 Linked Cards/)
    for (const item of [original, additional]) assert.equal((grouped.match(new RegExp(`>${item.uid}<`, 'g')) ?? []).length, 1)
  } finally { client.clear() }
})

test('both filtered views show the matching count separately from total linked cards', () => {
  const client = cache()
  const additional = card(45, 18, 'EXISTING')
  const profile = group(18, 5, { matching_cards: 1, configuration_counts: { SHARED: 3, EXISTING: 2 }, matching_configuration_counts: { EXISTING: 1 } })
  client.setQueryData(['admin-cards', 1, '', 'All', 'EXISTING'], { data: [additional], groups: [profile], count: 1, numPages: 1 })
  client.setQueryData(['admin-card-profiles', 1, '', 'All', 'EXISTING', undefined], { data: [profile], count: 1, numPages: 1 })
  try {
    render(client)
    runtime.buttons.find(button => textOf(button.children).startsWith('Existing Profile / Additional Cards')).onClick()
    assert.match(render(client), /Profile #18 · 5 Linked Cards.*1 matching/)
    runtime.buttons.find(button => button.children === 'Group by Profile').onClick()
    assert.match(render(client), /Profile #18 · 5 Linked Cards.*1 matching/)
  } finally { client.clear() }
})

test('shared Review cards highlight the verified Review group without a digital profile ID', () => {
  const client = cache()
  const reviewGroup = group(42, 3, { key: 'review:42', profile_id: null, customer_name: 'Restaurant',
    configuration_counts: { REVIEW_SHARED: 3 }, matching_configuration_counts: { REVIEW_SHARED: 3 } })
  const reviewCards = [1, 2, 3].map(id => card(id, null, 'REVIEW_SHARED', { cardType: 'Review', profileId: null, groupKey: 'review:42' }))
  client.setQueryData(['admin-cards', 1, '', 'All', 'All'], { data: reviewCards, groups: [reviewGroup], count: 3, numPages: 1 })
  try {
    const html = render(client)
    assert.equal((html.match(/Restaurant/g) ?? []).length, 1)
    assert.match(html, /Review group #42 · 3 Linked Cards/)
    assert.doesNotMatch(html, /Profile #42/)
    assert.match(html, /Shared Business Review/)
    for (const item of reviewCards) assert.equal((html.match(new RegExp(`>${item.uid}<`, 'g')) ?? []).length, 1)
  } finally { client.clear() }
})

test('view switching preserves filters and profile groups expand independently with the same actions', () => {
  const client = cache()
  try {
    render(client)
    runtime.buttons.find(button => button.children === 'Group by Profile').onClick()
    let html = render(client)
    assert.equal((html.match(/aria-expanded="false"/g) ?? []).length, 2)
    runtime.buttons.find(button => button['aria-controls'] === 'inventory-profile:18').onClick()
    render(client)
    runtime.buttons.find(button => button['aria-controls'] === 'inventory-profile:17').onClick()
    html = render(client)
    assert.equal((html.match(/aria-expanded="true"/g) ?? []).length, 2)
    assert.equal(runtime.actions.filter(action => textOf(action.children).includes('View / Edit')).length, 6)
    runtime.buttons.find(button => button['aria-controls'] === 'inventory-profile:18').onClick()
    html = render(client)
    assert.equal((html.match(/aria-expanded="true"/g) ?? []).length, 1)
    assert.equal((html.match(/aria-expanded="false"/g) ?? []).length, 1)
    runtime.buttons.find(button => button.children === 'All Cards').onClick()
    assert.match(render(client), /UID-7/)
  } finally { client.clear() }
})

test('all six inventory summary counts are displayed and their filters retain the active status filter', () => {
  const client = cache()
  const summary = { total: 20, individual: 2, shared: 5, existing: 3, review: 6, unassigned: 4 }
  client.setQueryData(['admin-cards', 1, '', 'All', 'All'], { data: cards, groups, summary, count: 7, numPages: 1 })
  try {
    render(client)
    const shortcuts = [
      ['Total NFC Cards', 'All', 20], ['Individual Profile Cards', 'INDIVIDUAL', 2],
      ['Shared Profile Cards', 'SHARED', 5], ['Existing Profile / Additional Cards', 'EXISTING', 3],
      ['NFC Google Review Cards', 'REVIEW', 6], ['Unassigned Cards', 'UNASSIGNED', 4],
    ].map(([label, filter, count]) => {
      const button = runtime.buttons.find(item => textOf(item.children) === `${label}${count}`)
      assert.ok(button, label)
      return { filter, onClick: button.onClick }
    })
    runtime.selects.find(select => select.value === 'All' && textOf(select.children).includes('All Status')).onValueChange('Active')
    for (const { filter, onClick } of shortcuts) {
      onClick()
      render(client)
      assert.ok(runtime.selects.some(select => select.value === filter), filter)
      assert.ok(runtime.selects.some(select => select.value === 'Active'))
    }
  } finally { client.clear() }
})

test('unassigned, Review and profile-less legacy inventory have separate sections and mixed statuses stay distinct', () => {
  const client = cache()
  const special = (key, configuration) => group(0, 1, { key, profile_id: null, customer_name: null, customer_email: null, configuration_counts: { [configuration]: 1 }, matching_configuration_counts: { [configuration]: 1 } })
  client.setQueryData(['admin-card-profiles', 1, '', 'All', 'All', undefined], { data: [
    group(18, 3, { matching_status_counts: { ACTIVE: 2, ASSIGNED: 1 } }),
    special('unassigned', 'UNASSIGNED'), special('review', 'NOT_APPLICABLE'), special('legacy', 'LEGACY'),
  ], count: 4, numPages: 1, matchingCardCount: 6, profileCount: 1 })
  try {
    render(client)
    runtime.buttons.find(button => button.children === 'Group by Profile').onClick()
    const html = render(client)
    assert.match(html, /Unassigned Inventory/); assert.match(html, /NFC Google Review Cards/); assert.match(html, /No Linked Profile \/ Legacy/)
    assert.match(html, /2 Active.*1 Assigned/)
    assert.equal((html.match(/aria-expanded="false"/g) ?? []).length, 4)
  } finally { client.clear() }
})

test('existing block action invalidates flat, grouped, nested and summary query data', async () => {
  const client = cache()
  const calls = []
  globalThis.fetch = async (url, options) => { calls.push({ url: String(url), options }); return Response.json({ success: true, data: { id: 1, uid: 'UID-1', serial_number: 'SN-1', card_type: 'CUSTOM', status: 'BLOCKED', customer_id: 18, customer_name: 'Same Name', customer_email: 'owner-18@example.com' } }) }
  try {
    render(client)
    runtime.actions.find(action => textOf(action.children) === ' Block').onClick()
    await runtime.mutation
    assert.match(calls[0].url, /\/1\/block\/$/)
    for (const query of client.getQueryCache().getAll()) assert.equal(query.state.isInvalidated, true)
  } finally { client.clear() }
})

test('inventory API mapping preserves metadata and reuses its endpoint for group pagination', async () => {
  const calls = []
  globalThis.fetch = async (url) => {
    calls.push(String(url))
    const grouped = new URL(String(url)).searchParams.get('view') === 'profiles'
    return Response.json({ success: true, data: grouped ? groups : [{ id: 1, uid: 'UID-1', serial_number: 'SN-1', card_type: 'CUSTOM', status: 'ACTIVE', customer_id: 18, profile_id: 18, configuration: 'SHARED', group_key: 'profile:18', order_id: 42, order_number: 'ORDER-42' }], inventory_summary: inventorySummary, groups, matching_card_count: 1, profile_count: 1, pagination: { count: 1, num_pages: 1, page: 1 } })
  }
  const result = await api.list({ search: 'Same Name', status: 'Active', configuration: 'SHARED', groupKey: 'profile:18', page: 2 })
  assert.equal(result.data[0].profileId, '18'); assert.equal(result.data[0].orderId, '42')
  assert.equal(result.data[0].configuration, 'SHARED'); assert.deepEqual(result.summary, inventorySummary)
  await api.groups({ status: 'Active', configuration: 'REVIEW', page: 2 })
  const first = new URL(calls[0]), second = new URL(calls[1])
  assert.equal(first.pathname, second.pathname)
  assert.equal(first.searchParams.get('group_key'), 'profile:18')
  assert.equal(first.searchParams.get('configuration'), 'SHARED')
  assert.equal(first.searchParams.get('status'), 'ACTIVE')
  assert.equal(first.searchParams.get('search'), 'Same Name')
  assert.equal(second.searchParams.get('view'), 'profiles')
  assert.equal(second.searchParams.get('page'), '2')
  assert.equal(second.searchParams.get('card_type'), 'REVIEW')
  assert.equal(second.searchParams.get('configuration'), null)
})
