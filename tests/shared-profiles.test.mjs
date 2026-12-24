import test from 'node:test'
import assert from 'node:assert/strict'
import { associateRecipientProducts, validateRecipients } from '../src/lib/checkout-recipients.ts'

for (const qty of [1, 3, 5, 10]) {
  for (const mode of ['INDIVIDUAL', 'SHARED']) {
    test(`${mode} ${qty} cards associate the required number of recipients`, () => {
      const recipients = associateRecipientProducts([], [{ productId: 'CUSTOM', cardType: 'Custom', qty, profileConfiguration: mode }])
      assert.equal(recipients.length, mode === 'SHARED' ? 1 : qty)
      assert.equal(recipients.reduce((sum, r) => sum + r.quantity, 0), qty)
      assert.equal(recipients[0].profile_configuration, mode)
    })
  }
}
test('mixed cart keeps group contacts and product ownership independent', () => {
  const recipients = associateRecipientProducts([], [
    { productId: 'CUSTOM', cardType: 'Custom', qty: 3, profileConfiguration: 'SHARED' },
    { productId: 'CUSTOM', cardType: 'Custom', qty: 2 },
    { productId: 'REVIEW', cardType: 'Review', qty: 1 },
  ]).map((r, i) => ({ ...r, full_name: 'Recipient Name', phone: '9876543210', email: `recipient${i}@example.com` }))
  recipients[3].email = recipients[0].email
  recipients[3].business_name = 'Review Business'
  recipients[3].google_review_url = 'https://www.google.com/maps?cid=10'
  assert.equal(recipients.length, 4)
  assert.equal(validateRecipients(recipients, 4, { indianMobilePhone: true }).valid, true)
  recipients[1].email = recipients[0].email
  assert.equal(validateRecipients(recipients, 4, { indianMobilePhone: true }).valid, false)
})

test('repeat checkout restores its server-owned target and contact independently of edited forms', () => {
  const contacts = [{ full_name: 'Wrong Person', email: 'wrong@example.com', phone: '1111111111' }]
  const recipients = associateRecipientProducts(contacts, [{ productId: 'CUSTOM', cardType: 'Custom', qty: 5,
    profileConfiguration: 'SHARED', repeatSourceId: 42,
    repeatRecipient: { full_name: 'Existing Manager', email: 'manager@example.com', phone: '' } }])
  assert.equal(recipients.length, 1)
  assert.equal(recipients[0].repeat_source_id, 42)
  assert.equal(recipients[0].email, 'manager@example.com')
  assert.equal(validateRecipients(recipients, 1, { indianMobilePhone: true }).valid, true)
})

test('different repeat targets remain separate groups in a mixed checkout', () => {
  const lines = [42, 43].map((id) => ({ productId: 'CUSTOM', cardType: 'Custom', qty: 3,
    profileConfiguration: 'SHARED', repeatSourceId: id,
    repeatRecipient: { full_name: `Owner ${id}`, email: `owner${id}@example.com`, phone: '' } }))
  const recipients = associateRecipientProducts([], lines)
  assert.deepEqual(recipients.map((r) => r.repeat_source_id), [42, 43])
  assert.equal(validateRecipients(recipients, 2).valid, true)
})
