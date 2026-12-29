import assert from 'node:assert/strict'
import { after, before, test } from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { createServer } from 'vite'

let vite, Section, QrPage, api, ThemedPreview, templates
const saved = new Map()
const runtime = { profile: null, mutations: [] }

before(async () => {
  for (const [key, value] of Object.entries({
    __templateEntitlements: runtime,
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    window: { location: { origin: 'http://localhost:5174', pathname: '/qr-code' }, atob, btoa },
    fetch: () => { throw new Error('Unexpected real request') },
  })) {
    saved.set(key, Object.getOwnPropertyDescriptor(globalThis, key))
    Object.defineProperty(globalThis, key, { configurable: true, writable: true, value })
  }
  vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom', plugins: [{
    name: 'template-entitlement-boundaries', enforce: 'pre',
    transform(code, id) {
      const path = id.replaceAll('\\', '/')
      if (path.endsWith('/pages/customer/QrCode.tsx')) return code
        .replace('"@/hooks/use-ensured-profile"', '"virtual:template-profile"')
        .replace('"@/hooks/useGoogleReview"', '"virtual:template-review"')
      if (path.endsWith('/components/customer/ProfileTemplatesSection.tsx')) return code
        .replace('useMutation, useQuery', 'useMutation as actualUseMutation, useQuery') +
        '\nconst useMutation = options => { globalThis.__templateEntitlements.mutations.push(options); return actualUseMutation(options); };'
    },
    resolveId(id) { if (id.startsWith('virtual:template-')) return '\0' + id },
    load(id) {
      if (id === '\0virtual:template-profile') return 'export const useEnsuredProfile = () => ({ customer: { id: "7" }, profile: globalThis.__templateEntitlements.profile, stuck: false, retry() {} })'
      if (id === '\0virtual:template-review') return 'export const useGoogleReview = () => ({ data: { eligible: false, digital_access: true } })'
    },
  }] })
  Section = (await vite.ssrLoadModule('/src/components/customer/ProfileTemplatesSection.tsx')).ProfileTemplatesSection
  QrPage = (await vite.ssrLoadModule('/src/pages/customer/QrCode.tsx')).default
  api = await vite.ssrLoadModule('/src/lib/api.ts')
  ;({ ThemedDigitalCardPreview: ThemedPreview, PROFILE_TEMPLATE_COMPONENTS: templates } = await vite.ssrLoadModule('/src/components/customer/profile-templates/index.tsx'))
})

after(async () => {
  await vite?.close()
  for (const [key, descriptor] of saved) {
    if (descriptor) Object.defineProperty(globalThis, key, descriptor)
    else delete globalThis[key]
  }
})

function profile(patch = {}) {
  return { id: '7', customerId: '7', username: 'recipient', fullName: 'Recipient', designation: 'Manager', company: 'Business', email: 'recipient@example.com', phone: '', alternatePhone: '', website: '', address: '', city: '', state: '', country: '', googleMapsUrl: '', bio: '', avatar: '', coverImage: null,
    selectedTemplate: 'classic', luxuryTheme: 'black', futureTheme: 'green', impactTheme: 'red', glassTheme: 'blue',
    socialLinks: [], customLinks: [], customFields: [], services: [], availableTemplates: ['luxury', 'future', 'nature', 'glass', 'impact'], ...patch }
}

function client() {
  const result = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  result.setQueryData(['content', 'public-order-card'], { profile_templates: [] })
  result.setQueryData(['customer-qr'], { target_url: 'http://localhost:5174/u/recipient?src=qr', image: 'data:image/png;base64,test' })
  return result
}

function render(Component, props, cache) {
  runtime.mutations = []
  return renderToStaticMarkup(createElement(QueryClientProvider, { client: cache }, createElement(MemoryRouter, null, createElement(Component, props))))
}

test('QR page unlocks recipient templates with no personal order history', () => {
  const cache = client()
  runtime.profile = profile()
  try {
    const html = render(QrPage, {}, cache)
    assert.doesNotMatch(html, /Purchase the NFC Digital Business Card to unlock/)
    assert.match(html, /Luxury/); assert.match(html, /Future/); assert.match(html, /Nature/)
    assert.equal((html.match(/aria-disabled="false"/g) ?? []).length, 5)
    assert.equal(cache.getQueryCache().getAll().some((query) => JSON.stringify(query.queryKey).includes('orders')), false)
  } finally { cache.clear() }
})

test('server entitlements remain authoritative over stale purchaser order data', () => {
  const cache = client()
  runtime.profile = profile({ availableTemplates: ['classic'] })
  cache.setQueryData(['customer-orders', '7'], { items: [{ status: 'PAID', items: [{ card_type: 'CUSTOM' }] }] })
  try {
    const html = render(QrPage, {}, cache)
    assert.match(html, /Purchase the NFC Digital Business Card to unlock/)
    assert.equal((html.match(/aria-disabled="true"/g) ?? []).length, 5)
  } finally { cache.clear() }
})

test('picker checks each permitted template and fails closed when entitlement data is absent', () => {
  const cache = client()
  try {
    const html = render(Section, { profile: profile({ availableTemplates: ['future'] }) }, cache)
    assert.equal((html.match(/aria-disabled="false"/g) ?? []).length, 1)
    assert.equal((html.match(/aria-disabled="true"/g) ?? []).length, 4)
    const missing = render(Section, { profile: profile({ availableTemplates: undefined }) }, cache)
    assert.equal((missing.match(/aria-disabled="true"/g) ?? []).length, 5)
  } finally { cache.clear() }
})

test('selection uses the existing save API and updates the profile cache from its response', async () => {
  const cache = client()
  const original = profile()
  const calls = []
  const core = { id: 7, username: 'recipient', full_name: 'Recipient', designation: 'Manager', company: 'Business', email: original.email, phone: '', website: '', address: '', bio: '', avatar: '', profile_url: 'http://localhost:5174/u/recipient', status: 'ACTIVE', selected_template: 'future', luxury_theme: 'black', future_theme: 'green', impact_theme: 'red', glass_theme: 'blue', plan: 'custom', available_templates: original.availableTemplates, social_links: [], custom_links: [], custom_fields: [], created_at: '' }
  globalThis.fetch = async (url, options = {}) => {
    calls.push({ url: String(url), options })
    return Response.json({ success: true, data: String(url).includes('/customer/services/') ? [] : core })
  }
  try {
    render(Section, { profile: original }, cache)
    const mutation = runtime.mutations[0]
    const updated = await mutation.mutationFn('future')
    mutation.onSuccess(updated)
    assert.deepEqual(JSON.parse(calls[0].options.body), { selected_template: 'future' })
    assert.match(calls[0].url, /\/profiles\/me\/$/)
    assert.equal(calls[0].options.method, 'PATCH')
    assert.equal(cache.getQueryData(['profile-me']).selectedTemplate, 'future')
    assert.deepEqual(cache.getQueryData(['profile-me']).availableTemplates, original.availableTemplates)
    assert.equal(api.profileApi.updateSelectedTemplate instanceof Function, true)
  } finally { cache.clear() }
})

test('saved Luxury, Future and Nature IDs select their existing public renderers', () => {
  for (const selectedTemplate of ['luxury', 'future', 'nature']) {
    const element = ThemedPreview({ profile: profile({ selectedTemplate }), onShare() {} })
    assert.equal(element.type, templates[selectedTemplate])
    assert.equal(element.props.profile.selectedTemplate, selectedTemplate)
  }
})
