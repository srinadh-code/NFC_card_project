import assert from 'node:assert/strict'
import { after, before, test } from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { createServer } from 'vite'

let vite, adminCustomerApi, Customers
const originalFetch = globalThis.fetch
const previousStorage = Object.getOwnPropertyDescriptor(globalThis, 'localStorage')
const previousWindow = Object.getOwnPropertyDescriptor(globalThis, 'window')

before(async () => {
  Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: { getItem: () => null } })
  vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  adminCustomerApi = (await vite.ssrLoadModule('/src/lib/api.ts')).adminCustomerApi
  Customers = (await vite.ssrLoadModule('/src/pages/admin/Customers.tsx')).default
  Object.defineProperty(globalThis, 'window', { configurable: true, value: { location: { pathname: '/admin/customers' } } })
})

after(async () => {
  globalThis.fetch = originalFetch
  if (previousStorage) Object.defineProperty(globalThis, 'localStorage', previousStorage)
  else delete globalThis.localStorage
  if (previousWindow) Object.defineProperty(globalThis, 'window', previousWindow)
  else delete globalThis.window
  await vite?.close()
})

test('Assigned Cards renders counts, closed disclosure content, and existing navigation', async () => {
  const baseCustomer = {
    phone: '', company: '', designation: '', username: '', avatar: '', joined_on: '2026-12-16',
    status: 'Active', activation_status: 'PENDING', profile_status: null,
  }
  let params
  globalThis.fetch = async (url) => {
    params = new URL(url).searchParams
    return Response.json({ success: true, pagination: { count: 2, num_pages: 1 }, data: [
      { ...baseCustomer, id: 27, name: 'Mixed recipient', email: 'mixed@example.com', card_count: 12,
        activated_card_count: 7, recipient_allocation_count: 11, assigned_card_breakdown: {
          digital_profile: { total: 7, configurations: { INDIVIDUAL: 1, SHARED: 2, EXISTING: 3, LEGACY: 1 }, profile_ids: [31] },
          google_review: { total: 5, configurations: { REVIEW_INDIVIDUAL: 1, REVIEW_SHARED: 3, LEGACY: 1 }, review_group_ids: ['42', 'legacy:27'] },
        } },
      { ...baseCustomer, id: 28, name: 'Awaiting cards', email: 'pending@example.com', card_count: 0,
        activated_card_count: 0, recipient_allocation_count: 3, assigned_card_breakdown: {
          digital_profile: { total: 0, configurations: {}, profile_ids: [] },
          google_review: { total: 0, configurations: {}, review_group_ids: [] },
        } },
    ] })
  }
  const data = await adminCustomerApi.list({ page: 2, search: 'recipient', status: 'Inactive' })
  assert.deepEqual(Object.fromEntries(params), { page: '2', search: 'recipient', status: 'Inactive' })

  const client = new QueryClient()
  client.setQueryData(['admin-customers', 1, '', 'All'], data)
  const html = renderToStaticMarkup(createElement(QueryClientProvider, { client },
    createElement(MemoryRouter, null, createElement(Customers))))
  client.clear()

  assert.deepEqual([...html.matchAll(/<th\b[^>]*>([^<]+)<\/th>/g)].map((match) => match[1]), [
    'ID', 'Name', 'Email', 'Phone', 'Status', 'Allocations', 'Assigned Cards', 'Profile', 'Account Activation', 'Joined On', 'Actions',
  ])
  assert.match(html, /Export<\/button>/)
  const [, mixed, pending] = [...html.matchAll(/<tr\b[^>]*>([\s\S]+?)<\/tr>/g)].map((match) => match[1])
  const disclosure = mixed.match(/aria-expanded="false" aria-controls="([^"]+)"[^>]*>12 Cards/)
  assert.ok(disclosure)
  assert.ok(mixed.includes(`id="${disclosure[1]}" hidden`))
  for (const label of ['Digital Profile: 7', 'Individual Profile: 1', 'Shared Profile: 2', 'Existing Profile / Additional Cards: 3',
    'Legacy Profile: 1', 'Google Review: 5', 'Individual Review: 1', 'Shared Review: 3', 'Legacy Review: 1', '7 active', '5 non-active']) {
    assert.ok(mixed.includes(`>${label}<`), label)
  }
  assert.match(mixed, /text-blue-700[^>]*><p[^>]*>Digital Profile: 7/)
  assert.match(mixed, /text-green-700[^>]*><p[^>]*>Google Review: 5/)
  for (const path of ['/admin/profiles?profile=31', '/admin/profiles?tab=google-review&amp;reviewGroup=42',
    '/admin/profiles?tab=google-review&amp;reviewGroup=legacy%3A27', '/admin/customers/27']) {
    assert.ok(mixed.includes(`href="${path}"`), path)
  }
  assert.match(pending, />3<\/td><td[^>]*><div[^>]*><button[^>]*>0 Cards/)
  assert.match(pending, />0 active</)
  assert.doesNotMatch(pending, /Digital Profile:|Google Review:/)
})
