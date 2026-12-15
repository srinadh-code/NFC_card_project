import { useEffect, useRef, useState } from "react"
import { ApiError, recipientEmailApi, type RazorpayCheckout } from "@/lib/api"
import { recipientAllocationFamily, type CheckoutRecipient, type CheckoutCardType } from "@/lib/checkout-recipients"

export type RecipientEmailStatus =
  | { email: string; state: "idle" | "checking" | "available" }
  | { email: string; state: "invalid" | "allocated" | "reserved" | "duplicate" | "network-error"; message: string }
  | { email: string; state: "rate-limited"; message: string; retryAt: number }

export function recipientEmailsAreAvailable(statuses: RecipientEmailStatus[]): boolean {
  return statuses.length > 0 && statuses.every((status) => status.state === "available")
}

const EMAIL_PATTERN = /^[^@\s]+@[^@\s]+\.[^@\s]+$/
const DEBOUNCE_MS = 600
const ELIGIBILITY_FRESH_MS = 30_000

type EmailCheck = {
  status: RecipientEmailStatus
  promise: Promise<RecipientEmailStatus>
  expiresAt: number
}

function cacheKey(email: string, buyerEmail: string, cardType: CheckoutCardType, mode = "INDIVIDUAL"): string {
  return JSON.stringify([email, buyerEmail, cardType, mode])
}

function normalizeEmail(email: string): string {
  return email.trim().toLowerCase()
}

function initialStatus(email: string): RecipientEmailStatus {
  if (!email) return { email, state: "idle" }
  if (email.length > 254 || !EMAIL_PATTERN.test(email)) {
    return { email, state: "invalid", message: "Please enter a valid email address." }
  }
  return { email, state: "idle" }
}

export function useRecipientEmailAvailability(recipients: CheckoutRecipient[], buyerEmail = "", checkout?: Pick<RazorpayCheckout, "checkout_id" | "checkout_token"> | null) {
  const normalizedEmails = recipients.map((recipient) => normalizeEmail(recipient.email))
  const modes = recipients.map((r) => r.profile_configuration ?? "INDIVIDUAL")
  const cardTypes = recipients.map((recipient) => recipient.card_type ?? "CUSTOM")
  const emailKey = JSON.stringify(normalizedEmails.map((email, index) => ({ email, cardType: cardTypes[index], mode: modes[index], repeatSource: recipients[index].repeat_source_id })))
  const buyerEmailValue = normalizeEmail(buyerEmail)
  const normalizedBuyerEmail = buyerEmailValue.length <= 254 && EMAIL_PATTERN.test(buyerEmailValue)
    ? buyerEmailValue
    : ""
  // Share requests across unchanged rows, but recheck eligibility after a
  // short interval because allocations and reservations can be released.
  const checks = useRef(new Map<string, EmailCheck>())
  const checkoutKey = checkout?.checkout_token ? `${checkout.checkout_id}:${checkout.checkout_token}` : ""
  const previousCheckout = useRef(checkoutKey)
  // A reservation capability changes the meaning of the same email's result.
  // Keep owned/unowned responses in separate identities, including on cancel.
  const scopedBuyer = `${normalizedBuyerEmail}|${checkoutKey}`
  const rateLimitUntil = useRef(0)
  const [results, setResults] = useState<Record<string, RecipientEmailStatus>>({})
  const [retryKey, setRetryKey] = useState(0)

  useEffect(() => {
    let cancelled = false
    if (previousCheckout.current !== checkoutKey) {
      checks.current.clear()
      setResults({})
      previousCheckout.current = checkoutKey
    }
    const slots = JSON.parse(emailKey) as { email: string; cardType: CheckoutCardType; mode: "INDIVIDUAL" | "SHARED"; repeatSource?: number }[]
    const identityKeys = slots.map(({ email, cardType }) => JSON.stringify([email, recipientAllocationFamily(cardType)]))
    const duplicates = new Set(identityKeys.filter((key, index) => identityKeys.indexOf(key) !== index))
    const timers: ReturnType<typeof setTimeout>[] = []
    function publish(key: string, status: RecipientEmailStatus) {
      if (cancelled) return
      setResults((current) => current[key] === status ? current : { ...current, [key]: status })
    }

    function subscribe(key: string, check: EmailCheck) {
      publish(key, check.status)
      void check.promise.then((status) => {
        if (cancelled) return
        publish(key, status)
        if (!Number.isFinite(check.expiresAt)) return
        timers.push(setTimeout(() => {
          if (cancelled || checks.current.get(key) !== check) return
          checks.current.delete(key)
          setResults((current) => Object.fromEntries(Object.entries(current).filter(([entry]) => entry !== key)))
          setRetryKey((value) => value + 1)
        }, Math.max(0, check.expiresAt - Date.now())))
      })
    }

    slots.forEach(({ email, cardType, mode, repeatSource }, index) => {
      if (repeatSource) return
      if (!email || duplicates.has(identityKeys[index]) || initialStatus(email).state === "invalid") return
      const key = cacheKey(email, scopedBuyer, cardType, mode)
      const previous = checks.current.get(key)
      if (previous && previous.expiresAt > Date.now()) {
        subscribe(key, previous)
        return
      }
      if (previous) {
        checks.current.delete(key)
        setResults((current) => Object.fromEntries(Object.entries(current).filter(([entry]) => entry !== key)))
      }

      const timer = setTimeout(() => {
        if (Date.now() < rateLimitUntil.current) {
          publish(key, { email, state: "rate-limited", message: "Too many email checks. Please wait and retry.", retryAt: rateLimitUntil.current })
          return
        }

        const check: EmailCheck = {
          status: { email, state: "checking" },
          expiresAt: Infinity,
          promise: (checkout?.checkout_token ? recipientEmailApi.check(email, normalizedBuyerEmail, cardType, mode, checkout) : mode === "SHARED" ? recipientEmailApi.check(email, normalizedBuyerEmail, cardType, mode) : recipientEmailApi.check(email, normalizedBuyerEmail, cardType)).then(
            (result): RecipientEmailStatus => result.available
              ? { email, state: "available" }
              : { email, state: result.reason === "reserved" ? "reserved" : "allocated", message: result.message },
            (error: unknown): RecipientEmailStatus => {
              if (error instanceof ApiError && error.status === 429) {
                const retryAt = Date.now() + (error.retryAfterSeconds ?? 60) * 1000
                rateLimitUntil.current = Math.max(rateLimitUntil.current, retryAt)
                return { email, state: "rate-limited", message: "Too many email checks. Please wait and retry.", retryAt: rateLimitUntil.current }
              }
              return error instanceof ApiError && error.message === "Please enter a valid email address."
                ? { email, state: "invalid", message: error.message }
                : { email, state: "network-error", message: "We couldn't check email availability. Please try again." }
            },
          ),
        }
        checks.current.set(key, check)
        // Complete the cache even if this effect was cleaned up while the
        // request was pending; the current effect can share the same promise.
        void check.promise.then((status) => {
          check.status = status
          check.expiresAt = ["available", "allocated", "reserved"].includes(status.state) ? Date.now() + ELIGIBILITY_FRESH_MS : Infinity
        })
        subscribe(key, check)
      }, DEBOUNCE_MS)
      timers.push(timer)
    })

    return () => {
      cancelled = true
      timers.forEach(clearTimeout)
    }
  }, [emailKey, normalizedBuyerEmail, checkoutKey, retryKey])

  const statuses = normalizedEmails.map((email, index) => {
    if (recipients[index].repeat_source_id) return { email, state: "available" as const }
    const family = recipientAllocationFamily(cardTypes[index])
    const duplicate = email && normalizedEmails.some((other, slot) => slot !== index && other === email && recipientAllocationFamily(cardTypes[slot]) === family)
    if (duplicate) {
      return { email, state: "duplicate" as const, message: "Use a different email address for each NFC card." }
    }
    const initial = initialStatus(email)
    const key = cacheKey(email, scopedBuyer, cardTypes[index], modes[index])
    const result = previousCheckout.current === checkoutKey ? results[key] : undefined
    return result?.email === email ? result : initial
  })
  const allAvailable = recipientEmailsAreAvailable(statuses)

  return {
    statuses,
    allAvailable,
    retry: (email?: string) => {
      // Checkout errors must invalidate stale eligibility even during a
      // cooldown. Row retries wait; the effect also enforces the IP cooldown.
      if (email !== undefined && Date.now() < rateLimitUntil.current) return
      const keys = normalizedEmails
        .map((value, index) => ({ email: value, cardType: cardTypes[index], mode: modes[index], repeatSource: recipients[index].repeat_source_id }))
        .filter((value) => email === undefined || value.email === normalizeEmail(email))
        .map((value) => cacheKey(value.email, scopedBuyer, value.cardType, value.mode))
        .filter((key) => checks.current.get(key)?.status.state !== "checking")
      if (!keys.length) return
      keys.forEach((key) => checks.current.delete(key))
      setResults((current) => Object.fromEntries(Object.entries(current).filter(([key]) => !keys.includes(key))))
      setRetryKey((value) => value + 1)
    },
  }
}
