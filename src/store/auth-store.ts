import { useCheckoutVerificationStore } from "@/store/checkout-verification-store"
import { useMemo } from "react"
import { create } from "zustand"
import { persist } from "zustand/middleware"
import type { AdminUser, CustomerUser } from "@/types"
import {
  ApiError,
  type ApiUser,
  type AuthPayload,
  type SessionArea,
  authApi,
  clearTokens,
  getAccessToken,
  getRefreshToken,
  getSessionVersion,
  getTokenUserId,
  invalidateSession,
  SessionChangedError,
  setTokens,
  setUnauthorizedHandler,
} from "@/lib/api"
import { useCartStore } from "@/store/cart-store"
import { queryClient } from "@/lib/query-client"

interface SessionState {
  user: ApiUser | null
  hydrated: boolean
  setUser: (user: ApiUser | null) => void
  bootstrap: () => Promise<void>
  refresh: () => Promise<void>
}

/**
 * One independent, persisted session per portal (admin/customer) — each
 * backed by its own localStorage token pair (see api.ts's per-`area`
 * getAccessToken/setTokens/clearTokens) and its own persisted Zustand
 * slice. Two portals used to share a single global token pair, which meant
 * logging into the Customer portal in one browser tab would silently
 * overwrite the Admin portal's session in a different tab of the same
 * browser (and vice versa) — the admin tab kept showing its old cached
 * screen, but the next real action sent the *other* portal's token and got
 * a correct, but very confusing, 403. Fully separate keys/stores means
 * either portal can be open in its own tab without the other ever
 * interfering.
 */
function createSessionStore(area: SessionArea, persistName: string) {
  return create<SessionState>()(
    persist(
      (set, get) => ({
        user: null,
        hydrated: false,
        setUser: (user) => {
          const previous = get().user
          if (previous?.id !== user?.id || previous?.role !== user?.role) {
            queryClient.clear()
            if (area === "customer" && previous) {
              useCartStore.getState().clearCart()
              useCheckoutVerificationStore.getState().clear()
            }
          }
          set({ user })
          if (area === "customer" && user && previous?.id === user.id && isRecipientUser(previous) !== isRecipientUser(user)) {
            void queryClient.invalidateQueries({ queryKey: ["google-review", String(user.id)] })
          }
        },
        refresh: async () => {
          if (!getAccessToken(area)) return
          const version = getSessionVersion(area)
          try {
            const user = await authApi.me(area)
            if (getSessionVersion(area) !== version) return
            get().setUser(user)
          } catch {
            // A background role refresh must not log a user out because
            // the network is temporarily unavailable. Real 401 handling
            // remains with the existing API client.
          }
        },
        bootstrap: async () => {
          const version = getSessionVersion(area)
          const hasToken = Boolean(getAccessToken(area))
          if (!hasToken) {
            // No token — whatever `user` is currently persisted (e.g. left
            // over from a prior session where only the token keys got
            // cleared) is stale and must not be trusted. Clearing it here is
            // what makes every route guard's "is there a real session" check
            // correct instead of trusting cached UI state.
            get().setUser(null)
            set({ hydrated: true })
            return
          }
          try {
            const user = await authApi.me(area)
            if (getSessionVersion(area) !== version) return
            get().setUser(user)
            set({ hydrated: true })
          } catch {
            if (getSessionVersion(area) !== version) return
            clearTokens(area)
            get().setUser(null)
            set({ hydrated: true })
          }
        },
      }),
      { name: persistName, partialize: (s) => ({ user: s.user }) },
    ),
  )
}

export const useAdminSessionStore = createSessionStore("admin", "nexora-admin-auth")
export const useCustomerSessionStore = createSessionStore("customer", "nexora-customer-auth")

/** Accept only a backend-authenticated customer identity, using the existing portal session. */
export function applyCustomerSession(payload: AuthPayload) {
  if (payload.user.role !== "CUSTOMER") throw new Error("Invalid customer session.")
  queryClient.clear()
  setTokens(payload.access, payload.refresh, "customer")
  useCustomerSessionStore.getState().setUser(payload.user)
  useCustomerSessionStore.setState({ hydrated: true })
}


// Any request anywhere in the app that discovers a session is truly
// unrecoverable (401 with an already-expired/invalid refresh token) clears
// the in-memory user for *that* portal only — otherwise a page that made a
// background API call would keep rendering as "logged in" (stale store)
// until a manual logout or full page reload, even though every subsequent
// request would 401.
setUnauthorizedHandler((area) => {
  queryClient.clear()
  const store = area === "admin" ? useAdminSessionStore : useCustomerSessionStore
  store.getState().setUser(null)
  store.setState({ hydrated: true })
  if (area === "customer") {
    useCartStore.getState().clearCart()
    useCheckoutVerificationStore.getState().clear()
  }
})

// localStorage is shared by tabs; cached React Query results are not.
// A same-account background refresh keeps the current checkout intact.
if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
  window.addEventListener("storage", (event) => {
    const areas: SessionArea[] = ["admin", "customer"]
    for (const area of areas) {
      if (event.key !== null && event.key !== `nexora_${area}_access_token`) continue
      const store = area === "admin" ? useAdminSessionStore : useCustomerSessionStore
      const tokenUserId = getTokenUserId(area)
      if (tokenUserId !== null && tokenUserId === String(store.getState().user?.id)) continue
      invalidateSession(area)
      queryClient.clear()
      store.getState().setUser(null)
      store.setState({ hydrated: false })
      void store.getState().bootstrap()
    }
  })
}

/**
 * The single source of truth for "is this browser really authenticated as
 * `role`" for a given portal's store. Checking `user?.role` alone isn't
 * enough — the persisted Zustand `user` blob can outlive the actual JWTs
 * (tokens cleared/expired independently of the store, e.g. via devtools or
 * an untouched-since-login localStorage). Every route guard and facade
 * must go through this so cached UI state can never stand in for a real,
 * currently-present token.
 */
export function hasValidSession(user: ApiUser | null, role: "ADMIN" | "CUSTOMER"): boolean {
  const area: SessionArea = role === "ADMIN" ? "admin" : "customer"
  return Boolean(user) && user!.role === role && Boolean(getAccessToken(area))
}

/**
 * Card recipients get the Customer Dashboard and digital profile; a
 * purchaser-only account (bought cards for other people) gets My Orders,
 * Addresses, Testimonials and Settings only. The backend enforces the same
 * rule on every recipient API (common.permissions.IsRecipientCustomer) —
 * this only decides what the UI routes to.
 */
export function isRecipientUser(user: ApiUser | null): boolean {
  return Boolean(user && user.role === "CUSTOMER" && user.roles?.includes("RECIPIENT"))
}

export function useIsRecipient(): boolean {
  return useCustomerSessionStore((s) => isRecipientUser(s.user))
}

/** Owns at least one order — shows the Purchaser Dashboard switch. */
export function useIsPurchaser(): boolean {
  return useCustomerSessionStore((s) => Boolean(s.user?.roles?.includes("PURCHASER")))
}

/** Where a signed-in customer lands by default. */
export function customerHomePath(user: ApiUser | null): string {
  return isRecipientUser(user) ? "/dashboard" : "/purchaser"
}

// Customer-portal pages that also exist in the Purchaser Dashboard.
const PURCHASER_EQUIVALENTS: Record<string, string> = {
  "/orders": "/purchaser/orders",
  "/addresses": "/purchaser/addresses",
  "/testimonials": "/purchaser/testimonials",
  "/reviews": "/purchaser/testimonials",
  "/settings": "/purchaser/settings",
}

/** Where a purchaser-only account goes instead of a Customer Dashboard
 *  page: the same page in the Purchaser Dashboard, else its overview. */
export function purchaserPathFor(pathname: string): string {
  return PURCHASER_EQUIVALENTS[pathname.replace(/\/+$/, "")] ?? "/purchaser"
}

function toCustomerUser(u: ApiUser): CustomerUser {
  return { id: String(u.id), name: u.full_name, email: u.email, phone: u.phone ?? "", avatar: u.avatar }
}

function toAdminUser(u: ApiUser): AdminUser {
  return { name: u.full_name || "Admin", email: u.email, role: "Super Admin", avatar: u.avatar }
}

function doLogout(area: SessionArea) {
  const store = area === "admin" ? useAdminSessionStore : useCustomerSessionStore
  const refresh = getRefreshToken(area)
  if (refresh) authApi.logout(refresh, area).catch(() => {})
  clearTokens(area)
  queryClient.clear()
  store.getState().setUser(null)
  store.setState({ hydrated: true })
  if (area === "customer") {
    // The database cart (customer_management.customer_cart) — including
    // any applied promo code/offer, which lives on that same Cart row — is
    // untouched; only this browser's local guest-cart state is cleared, so
    // the next visitor on this browser (a guest, or a *different* customer
    // logging in) never sees this customer's items. That customer's own
    // cart is exactly as they left it next time they log in.
    useCartStore.getState().clearCart()
    useCheckoutVerificationStore.getState().clear()
  }
}

type LoginResult =
  | { success: true }
  | {
      success: false
      error: string
      unverifiedEmail?: string
      // Backend error code, e.g. "account_not_activated".
      code?: string
    }

async function performLogin(email: string, password: string, expectedRole: "ADMIN" | "CUSTOMER"): Promise<LoginResult> {
  const area: SessionArea = expectedRole === "ADMIN" ? "admin" : "customer"
  const version = getSessionVersion(area)
  try {
    const payload = await authApi.login({ email: email.trim().toLowerCase(), password })
    if (getSessionVersion(area) !== version) throw new SessionChangedError()
    if (payload.user.role !== expectedRole) {
      // Deliberately generic: naming the actual account type here would let
      // an attacker use this form to probe which role a given email/password
      // pair belongs to. Keep this identical to a genuine wrong-password
      // error (see the catch block below and Login.tsx's top-of-file note).
      return {
        success: false,
        error: "Invalid email or password.",
      }
    }
    queryClient.clear()
    setTokens(payload.access, payload.refresh, area)
    const store = area === "admin" ? useAdminSessionStore : useCustomerSessionStore
    store.getState().setUser(payload.user)
    store.setState({ hydrated: true })
    return { success: true }
  } catch (err) {
    if (err instanceof ApiError) {
      const code = typeof err.errors?.code === "string" ? err.errors.code : undefined
      const unverifiedEmail =
        err.status === 403 && code === "email_not_verified" ? (err.errors?.email as string | undefined) : undefined
      return { success: false, error: err.message, unverifiedEmail, code }
    }
    return { success: false, error: "Something went wrong. Please try again." }
  }
}

// Same role-gated shape as performLogin above, but for the Google Sign-In
// flow: `credential` is the ID token the frontend's Google Identity
// Services button already got directly from Google (@react-oauth/google's
// GoogleLogin component) — this just hands it to the backend for real
// verification and applies the exact same session-setup/role-check the
// password login path uses, so every downstream consumer of LoginResult
// keeps working unchanged.
async function performGoogleLogin(credential: string, expectedRole: "ADMIN" | "CUSTOMER"): Promise<LoginResult> {
  const area: SessionArea = expectedRole === "ADMIN" ? "admin" : "customer"
  const version = getSessionVersion(area)
  try {
    const payload = await authApi.google({ credential })
    if (getSessionVersion(area) !== version) throw new SessionChangedError()
    if (payload.user.role !== expectedRole) {
      return {
        success: false,
        error: "This Google account isn't registered as a customer.",
      }
    }
    queryClient.clear()
    setTokens(payload.access, payload.refresh, area)
    const store = area === "admin" ? useAdminSessionStore : useCustomerSessionStore
    store.getState().setUser(payload.user)
    store.setState({ hydrated: true })
    return { success: true }
  } catch (err) {
    if (err instanceof ApiError) {
      const code = typeof err.errors?.code === "string" ? err.errors.code : undefined
      return { success: false, error: err.message, code }
    }
    return { success: false, error: "Something went wrong. Please try again." }
  }
}

interface CustomerAuthFacade {
  customer: CustomerUser | null
  login: (email: string, password: string) => Promise<LoginResult>
  googleLogin: (credential: string) => Promise<LoginResult>
  logout: () => void
}

export function useCustomerAuthStore<T>(selector: (state: CustomerAuthFacade) => T): T {
  const user = useCustomerSessionStore((s) => s.user)
  const hydrated = useCustomerSessionStore((s) => s.hydrated)
  // Memoized so the facade object is referentially stable across renders
  // when `user` hasn't changed — otherwise every selector call returns a
  // brand-new object and any consumer keying off the whole facade
  // (dependency arrays, etc.) would re-run every render.
  const facade = useMemo<CustomerAuthFacade>(() => {
    const isCustomer = hydrated && hasValidSession(user, "CUSTOMER")
    return {
      customer: isCustomer ? toCustomerUser(user!) : null,
      login: (email, password) => performLogin(email, password, "CUSTOMER"),
      googleLogin: (credential) => performGoogleLogin(credential, "CUSTOMER"),
      logout: () => doLogout("customer"),
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user, hydrated])
  return selector(facade)
}

interface AdminAuthFacade {
  admin: AdminUser | null
  login: (email: string, password: string) => Promise<LoginResult>
  logout: () => void
}

export function useAdminAuthStore<T>(selector: (state: AdminAuthFacade) => T): T {
  const user = useAdminSessionStore((s) => s.user)
  const hydrated = useAdminSessionStore((s) => s.hydrated)
  const facade = useMemo<AdminAuthFacade>(() => {
    const isAdmin = hydrated && hasValidSession(user, "ADMIN")
    return {
      admin: isAdmin ? toAdminUser(user!) : null,
      login: (email, password) => performLogin(email, password, "ADMIN"),
      logout: () => doLogout("admin"),
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user, hydrated])
  return selector(facade)
}
