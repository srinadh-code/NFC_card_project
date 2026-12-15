import assert from 'node:assert/strict'
import { before, after, test } from 'node:test'
import { fileURLToPath } from 'node:url'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createServer } from 'vite'
let vite, auth, api, GuestCheckout, SetPassword, OrderSuccess
const runtime = { nav: [], buttons: {}, submit: null, finish: null }
const originalFetch = globalThis.fetch, saved = new Map(), key = '__postPaymentActivationTest'
const user = roles => ({ id: 17, email: 'buyer@example.com', full_name: 'Buyer', phone: '', avatar: '', role: 'CUSTOMER', roles, email_verified: true })
const session = (roles, suffix) => ({ user: user(roles), access: `access-${suffix}`, refresh: `refresh-${suffix}`, dashboard_url: roles.includes('RECIPIENT') ? '/dashboard' : '/purchaser' })
before(async () => {
  globalThis[key] = runtime
  const values = new Map(), storage = { getItem: k => values.get(k) ?? null, setItem: (k,v) => values.set(k,String(v)), removeItem: k => values.delete(k) }
  for (const [name, value] of Object.entries({ localStorage: storage, sessionStorage: storage, window: { location: { pathname: '/checkout' }, localStorage: storage } })) {
    saved.set(name, Object.getOwnPropertyDescriptor(globalThis, name)); Object.defineProperty(globalThis, name, { configurable: true, value })
  }
  vite = await createServer({
    configFile: false, server: { middlewareMode: true, hmr: false }, appType: 'custom', ssr: { external: true },
    optimizeDeps: { noDiscovery: true, include: [] }, resolve: { alias: { '@': fileURLToPath(new URL('../src', import.meta.url)) } },
    plugins: [{ name: 'capture-existing-checkout-and-activation-handlers', enforce: 'pre',
      transform(code, id) {
        code = code.replace("const navigate = useNavigate()", `const navigate = (path, options) => globalThis.${key}.nav.push({ path, options })`)
        const path = id.replaceAll('\\', '/')
        if (path.endsWith('/OrderSuccess.tsx')) return code
          .replace('onClick={() => navigate("/purchaser/orders")}', `onClick={globalThis.${key}.buttons["My Orders"] = () => navigate("/purchaser/orders")}`)
          .replace('onClick={() => navigate("/shop")}', `onClick={globalThis.${key}.buttons["Continue Shopping"] = () => navigate("/shop")}`)
        if (path.endsWith('/GuestCheckout.tsx')) return code.replace('  const navigate = (path, options) => globalThis.' + key + '.nav.push({ path, options })', `  globalThis.${key}.finish = finishOrder;\n  const navigate = (path, options) => globalThis.${key}.nav.push({ path, options })`)
        if (path.endsWith('/SetPassword.tsx')) return code.replace('  const navigate = (path, options) => globalThis.' + key + '.nav.push({ path, options })', `  globalThis.${key}.submit = handleSubmit;\n  const navigate = (path, options) => globalThis.${key}.nav.push({ path, options })`)
          .replace('const [next, setNext] = useState("")', 'const [next, setNext] = useState("Valid@123")')
          .replace('const [confirm, setConfirm] = useState("")', 'const [confirm, setConfirm] = useState("Valid@123")')
      },
    }],
  })
  auth = await vite.ssrLoadModule('/src/store/auth-store.ts'); api = await vite.ssrLoadModule('/src/lib/api.ts')
  GuestCheckout = (await vite.ssrLoadModule('/src/components/checkout/GuestCheckout.tsx')).GuestCheckout
  SetPassword = (await vite.ssrLoadModule('/src/pages/SetPassword.tsx')).default
  OrderSuccess = (await vite.ssrLoadModule('/src/pages/public/OrderSuccess.tsx')).default
})
after(async () => {
  await vite?.close(); globalThis.fetch = originalFetch; delete globalThis[key]
  for (const [name, descriptor] of saved) { if (descriptor) Object.defineProperty(globalThis, name, descriptor); else delete globalThis[name] }
})
function render(Component, path, data, state) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  if (data) client.setQueryData(['activation-check', data.purpose, 'secure-link'], data)
  try { return renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(MemoryRouter, { initialEntries: [{ pathname: path.split('?')[0], search: path.includes('?') ? '?' + path.split('?')[1] : '', state }] }, createElement(Component)))) }
  finally { client.clear() }
}
test('guest payment establishes purchaser session and My Orders opens directly; shopping is unchanged', () => {
  render(GuestCheckout, '/checkout')
  const purchaser = session(['PURCHASER'], 'payment')
  runtime.finish({ order_id: 42, order_number: 'VRG-2026-000001', tracking_token: 'opaque-token', email: purchaser.user.email, account_created: true, purchaser_setup: 'recipient', payment_method: 'DUMMY', purchaser_auth: purchaser })
  assert.equal(api.getAccessToken('customer'), purchaser.access)
  assert.deepEqual(auth.useCustomerSessionStore.getState().user.roles, ['PURCHASER'])
  assert.equal(runtime.nav.at(-1).path, '/order-success')
  assert.equal(auth.isRecipientUser(auth.useCustomerSessionStore.getState().user), false)
  const html = render(OrderSuccess, '/order-success', null, runtime.nav.at(-1).options.state)
  assert.ok(html.includes('Continue Shopping')); assert.ok(html.includes('My Orders'))
  assert.ok(!html.includes('Create your password to sign in and view this purchase'))
  runtime.buttons['My Orders'](); assert.equal(runtime.nav.at(-1).path, '/purchaser/orders')
  runtime.buttons['Continue Shopping'](); assert.equal(runtime.nav.at(-1).path, '/shop')
})
for (const purpose of ['recipient', 'purchaser']) {
  test(`${purpose} setup opens Customer Dashboard when the same account is activated`, async () => {
    const activated = session(['PURCHASER', 'RECIPIENT'], 'activation'); let request
    globalThis.fetch = async (url, options) => {
      request = { url: String(url), ...options, body: JSON.parse(options.body) }
      return Response.json({ success: true, data: { email: activated.user.email, username: 'buyer', purpose, auth: activated } })
    }
    const html = render(SetPassword, `/set-password?token=secure-link&purpose=${purpose}`, { email: activated.user.email, username: 'buyer', full_name: 'Buyer', purpose })
    assert.ok(html.includes('value="Valid@123"'), html)
    await runtime.submit({ preventDefault() {} })
    assert.ok(request.url.endsWith('/auth/activation/complete/')); assert.equal(request.headers.Authorization, undefined)
    assert.equal(request.body.token, 'secure-link'); assert.equal(request.body.purpose, purpose); assert.equal(request.body.new_password, 'Valid@123')
    assert.equal(runtime.nav.at(-1).path, '/dashboard'); assert.equal(api.getAccessToken('customer'), activated.access)
    assert.equal(api.getRefreshToken('customer'), activated.refresh); assert.equal(auth.useCustomerSessionStore.getState().user.id, 17)
    assert.deepEqual(auth.useCustomerSessionStore.getState().user.roles, ['PURCHASER', 'RECIPIENT'])
  })
}
test('guest payment transports forward verified email proof and browser checkout ref without stale JWTs', async () => {
  const calls = []
  globalThis.fetch = async (url, options) => { calls.push({ url: String(url), ...options, body: JSON.parse(options.body) }); return Response.json({ success: true, data: {} }) }
  const proof = { email_verification_token: 'verified-email-proof', session_ref: 'browser-ref' }
  await api.paymentsApi.confirmDummyPayment('checkout-id', 99900, proof)
  await api.paymentsApi.verifyPayment({ razorpay_order_id: 'order-id', razorpay_payment_id: 'pay-id', razorpay_signature: 'signed', ...proof })
  for (const call of calls) { assert.equal(call.body.email_verification_token, proof.email_verification_token); assert.equal(call.body.session_ref, proof.session_ref); assert.equal(call.headers.Authorization, undefined) }
})
