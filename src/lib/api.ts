// Centralized API client for the Django backend. Every customer-facing
// page reads/writes through this file — no page should hold its own
// fetch() call or mock data.
import type {
  Address,
  CustomerAddress,
  CustomField,
  CustomLink,
  NfcCard,
  Order,
  OrderConfigurationTarget,
  OrderStatus,
  PurchaseConfiguration,
  PaymentMethod,
  PaymentStatus,
  Profile,
  Service,
  SocialLink,
  SocialPlatform,
  SupportTicket,
  TicketPriority,
  TicketStatus,
  Transaction,
  TrackingStep,
  OrderAccount,
} from "@/types"
import type { CheckoutRecipient, CheckoutCardType, RepeatRecipient } from "@/lib/checkout-recipients"

import { DEFAULT_API_BASE_URL } from "./api-origin"

export const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL as string) || DEFAULT_API_BASE_URL

// Admin and Customer are two entirely separate sessions — each portal gets
// its own token pair under its own localStorage keys, so logging into one
// in one browser tab can never silently log out or role-swap the other
// portal open in a different tab of the same browser (the previous single
// shared token pair meant exactly that: an admin mid-session in one tab
// would start sending a customer's token — and get real, correct 403s from
// every admin endpoint — the moment a customer logged in from another tab).
export type SessionArea = "admin" | "customer"

const sessionVersions: Record<SessionArea, number> = { admin: 0, customer: 0 }
const observedIdentities: Partial<Record<SessionArea, string | null>> = {}

// This unverified subject is only a cache/race guard. Server-side JWT
// verification and permissions remain the source of authorization.
export function getTokenUserId(area: SessionArea): string | null {
  try {
    const encoded = getAccessToken(area)?.split(".")[1]
    if (!encoded) return null
    const payload = JSON.parse(atob(encoded.replace(/-/g, "+").replace(/_/g, "/"))) as { user_id?: string | number }
    return payload.user_id == null ? null : String(payload.user_id)
  } catch {
    return null
  }
}

export function getSessionVersion(area: SessionArea): number {
  const identity = getTokenUserId(area) ?? getAccessToken(area)
  // Storage events can arrive after a network response. Detect another
  // tab's account change before accepting that response as well.
  if (Object.hasOwn(observedIdentities, area) && observedIdentities[area] !== identity) sessionVersions[area] += 1
  observedIdentities[area] = identity
  return sessionVersions[area]
}

// Also called for another tab's storage changes. Refreshing the same
// session does not advance this version; signing in or out does.
export function invalidateSession(area: SessionArea) {
  sessionVersions[area] += 1
  delete observedIdentities[area]
}

export class SessionChangedError extends Error {
  constructor() {
    super("Your session changed. Please try again.")
  }
}

function assertSession(area: SessionArea, version: number) {
  if (getSessionVersion(area) !== version) throw new SessionChangedError()
}

function currentArea(): SessionArea {
  return window.location.pathname.startsWith("/admin") ? "admin" : "customer"
}

function tokenKey(area: SessionArea, kind: "access" | "refresh"): string {
  return `nexora_${area}_${kind}_token`
}

export function getAccessToken(area: SessionArea = currentArea()): string | null {
  return localStorage.getItem(tokenKey(area, "access"))
}
export function getRefreshToken(area: SessionArea = currentArea()): string | null {
  return localStorage.getItem(tokenKey(area, "refresh"))
}
export function setTokens(access: string, refresh: string, area: SessionArea = currentArea()) {
  invalidateSession(area)
  writeTokens(access, refresh, area)
}
function writeTokens(access: string, refresh: string, area: SessionArea) {
  localStorage.setItem(tokenKey(area, "access"), access)
  localStorage.setItem(tokenKey(area, "refresh"), refresh)
}
export function clearTokens(area: SessionArea = currentArea()) {
  invalidateSession(area)
  localStorage.removeItem(tokenKey(area, "access"))
  localStorage.removeItem(tokenKey(area, "refresh"))
}

// Lets auth-store.ts react when a request discovers a session is
// unrecoverable (refresh token also expired/invalid) without api.ts having
// to import the store directly (which would create a circular import,
// since auth-store.ts already imports from here). Takes the area the
// failure happened in, so only that portal's session gets cleared.
type UnauthorizedHandler = (area: SessionArea) => void
let unauthorizedHandler: UnauthorizedHandler | null = null
export function setUnauthorizedHandler(handler: UnauthorizedHandler) {
  unauthorizedHandler = handler
}

export class ApiError extends Error {
  status: number
  errors: Record<string, unknown>
  retryAfterSeconds: number | null
  constructor(message: string, status: number, errors: Record<string, unknown> = {}, retryAfterSeconds: number | null = null) {
    super(message)
    this.status = status
    this.errors = errors
    this.retryAfterSeconds = retryAfterSeconds
  }
}

/**
 * Pulls a single field's message(s) out of an ApiError's `errors` (DRF's
 * {"field_name": ["msg1", "msg2"]} shape, from common/response.py's error
 * envelope) — for forms that show a backend validation error inline under
 * the field it belongs to, instead of a generic toast. Returns null when
 * that field has nothing to show, so callers can fall back to a toast for
 * errors that aren't about a specific field (e.g. an expired token, a
 * network failure).
 */
export function fieldErrorMessage(errors: Record<string, unknown> | undefined, field: string): string | null {
  const value = errors?.[field]
  if (value == null) return null
  if (Array.isArray(value)) return value.length ? value.map(String).join(" ") : null
  const text = String(value)
  return text ? text : null
}

export interface Pagination {
  count: number
  page: number
  num_pages: number
  page_size: number
  next: string | null
  previous: string | null
}

interface Envelope<T> {
  success: boolean
  message: string
  data?: T
  errors?: Record<string, unknown>
  pagination?: Pagination
  inventory_summary?: InventorySummary
  groups?: InventoryProfileGroup[]
  matching_card_count?: number
  profile_count?: number
}

// Keyed per area — an admin-tab refresh and a customer-tab refresh must
// never share (or block on) the same in-flight promise.
const refreshInFlight: Partial<Record<SessionArea, { version: number; promise: Promise<boolean> }>> = {}

async function refreshAccessToken(area: SessionArea, version: number): Promise<boolean> {
  assertSession(area, version)
  const pending = refreshInFlight[area]
  if (pending?.version === version) return pending.promise
  const refresh = getRefreshToken(area)
  if (!refresh) return false
  const assertRefreshSession = () => {
    assertSession(area, version)
    if (getRefreshToken(area) !== refresh) {
      invalidateSession(area)
      throw new SessionChangedError()
    }
  }
  const operation = { version, promise: Promise.resolve(false) }
  operation.promise = (async () => {
    try {
      const res = await fetch(`${API_BASE_URL}/auth/token/refresh/`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh }),
      })
      assertRefreshSession()
      if (!res.ok) return false
      const data = (await res.json()) as { access: string; refresh?: string }
      assertRefreshSession()
      writeTokens(data.access, data.refresh ?? refresh, area)
      return true
    } catch {
      if (getSessionVersion(area) === version && getRefreshToken(area) !== refresh) invalidateSession(area)
      return false
    } finally {
      if (refreshInFlight[area] === operation) delete refreshInFlight[area]
    }
  })()
  refreshInFlight[area] = operation
  return operation.promise
}

interface RequestOptions {
  method?: "GET" | "POST" | "PATCH" | "PUT" | "DELETE"
  body?: unknown
  auth?: boolean
  isFormData?: boolean
  // Overrides the path-inferred session area (see currentArea()) — only
  // needed by authApi.me(area), which bootstrap() calls once per portal
  // regardless of which portal's page happens to be currently mounted.
  area?: SessionArea
  signal?: AbortSignal
}

/** Network-level failure (server unreachable, DNS, offline, CORS) — distinct
 *  from ApiError, which means "the server responded, but with an error". */
export class NetworkError extends Error {
  constructor() {
    super("Couldn't reach the server. Check your connection and try again.")
  }
}

async function rawRequest<T>(path: string, options: RequestOptions = {}, retried = false, version?: number): Promise<Envelope<T>> {
  const { method = "GET", body, auth = true, isFormData = false, area = currentArea() } = options
  const requestVersion = version ?? getSessionVersion(area)
  if (auth) assertSession(area, requestVersion)

  const headers: Record<string, string> = {}
  if (!isFormData) headers["Content-Type"] = "application/json"
  if (auth) {
    const token = getAccessToken(area)
    if (token) headers.Authorization = `Bearer ${token}`
  }

  let res: Response
  try {
    res = await fetch(`${API_BASE_URL}${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : isFormData ? (body as FormData) : JSON.stringify(body),
      signal: options.signal,
    })
  } catch {
    if (auth) assertSession(area, requestVersion)
    throw new NetworkError()
  }
  if (auth) assertSession(area, requestVersion)

  if (res.status === 401 && auth) {
    if (!retried && getRefreshToken(area)) {
      const refreshed = await refreshAccessToken(area, requestVersion)
      assertSession(area, requestVersion)
      if (refreshed) return rawRequest<T>(path, { ...options, area }, true, requestVersion)
    }
  }

  let json: Envelope<T> | null = null
  try {
    json = (await res.json()) as Envelope<T>
  } catch {
    json = null
  }
  if (auth) assertSession(area, requestVersion)
  if (res.status === 401 && auth) {
    clearTokens(area)
    unauthorizedHandler?.(area)
  }

  if (!res.ok || !json || json.success === false) {
    const message = json?.message || `Request failed (${res.status})`
    let retryAfterSeconds: number | null = null
    if (res.status === 429) {
      const retryAfter = res.headers.get("Retry-After")
      if (retryAfter) {
        const seconds = Number(retryAfter)
        const delay = Number.isFinite(seconds) ? seconds : (Date.parse(retryAfter) - Date.now()) / 1000
        if (Number.isFinite(delay)) retryAfterSeconds = Math.max(0, Math.ceil(delay))
      }
    }
    throw new ApiError(message, res.status, json?.errors ?? {}, retryAfterSeconds)
  }

  return json
}

// Standard call path used by every existing call-site: unwraps and returns
// only the envelope's `data` payload. Exported (not just used internally)
// because src/lib/contentApi.ts imports it directly for the Website Content
// module's generic CRUD/singleton API helpers.
export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const json = await rawRequest<T>(path, options)
  return json.data as T
}

// Same request/auth/refresh handling as `request`, but resolves with the
// full envelope (including the `pagination` sibling key some paginated
// admin list endpoints return alongside `data`) instead of unwrapping it.
export async function requestRaw<T>(path: string, options: RequestOptions = {}): Promise<Envelope<T>> {
  return rawRequest<T>(path, options)
}

// Multipart POST that reports upload progress (0–100) — fetch() can't, so
// this uses XMLHttpRequest but keeps rawRequest's contract: same base URL,
// bearer token, one refresh-and-retry on 401, NetworkError/ApiError on
// failure, and the envelope's `data` on success. Used for large files (the
// Home page demo video) where a progress bar matters.
export function uploadWithProgress<T>(
  path: string,
  formData: FormData,
  onProgress?: (percent: number) => void,
  retried = false,
  session?: { area: SessionArea; version: number },
): Promise<T> {
  const area = session?.area ?? currentArea()
  const version = session?.version ?? getSessionVersion(area)
  return new Promise<T>((resolve, reject) => {
    assertSession(area, version)
    const xhr = new XMLHttpRequest()
    xhr.open("POST", `${API_BASE_URL}${path}`)
    const token = getAccessToken(area)
    if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`)
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress?.(Math.round((e.loaded / e.total) * 100))
    }
    xhr.onerror = () => reject(new NetworkError())
    xhr.onload = async () => {
      try {
        assertSession(area, version)
        if (xhr.status === 401) {
          if (!retried && getRefreshToken(area) && (await refreshAccessToken(area, version))) {
            assertSession(area, version)
            onProgress?.(0)
            uploadWithProgress<T>(path, formData, onProgress, true, { area, version }).then(resolve, reject)
            return
          }
          assertSession(area, version)
          clearTokens(area)
          unauthorizedHandler?.(area)
        }
        let json: Envelope<T> | null = null
        try {
          json = JSON.parse(xhr.responseText) as Envelope<T>
        } catch {
          json = null
        }
        if (xhr.status < 200 || xhr.status >= 300 || !json || json.success === false) {
          const message =
            json?.message || (xhr.status === 413 ? "The file is too large for the server to accept." : `Request failed (${xhr.status})`)
          reject(new ApiError(message, xhr.status, json?.errors ?? {}))
          return
        }
        resolve(json.data as T)
      } catch (error) {
        reject(error)
      }
    }
    xhr.send(formData)
  })
}

async function requestPaginated<T>(
  path: string,
  options: RequestOptions = {},
): Promise<{ items: T[]; pagination: Pagination | null }> {
  const json = await rawRequest<T[]>(path, options)
  return { items: (json.data as T[] | undefined) ?? [], pagination: json.pagination ?? null }
}

// ---------------------------------------------------------------------
// Auth
// ---------------------------------------------------------------------

export interface ApiUser {
  id: number
  email: string
  full_name: string
  phone: string
  role: "ADMIN" | "CUSTOMER"
  // CUSTOMER sub-roles computed by the backend (accounts/roles.py) from the
  // account's orders and cards. A purchaser-only account has ["PURCHASER"]
  // and no Customer Dashboard; one account may hold both.
  roles?: Array<"PURCHASER" | "RECIPIENT">
  avatar: string
  email_verified: boolean
}

export interface AuthPayload {
  user: ApiUser
  // Server-computed convenience field ("/admin/dashboard" or "/dashboard")
  // — the frontend still derives its own redirect from `user.role` via
  // hasValidSession()/performLogin() in auth-store.ts, so this is
  // informational only, not currently consumed for routing decisions.
  dashboard_url: string
  access: string
  refresh: string
}

export type AccountSetupPurpose = "recipient" | "purchaser"
export type PurchaserSetupStatus = "required" | "recipient" | "active"

export const authApi = {
  // No session is returned — the customer must verify their email (via the
  // emailed link) before they can log in. `verification_email_sent` is
  // false only if Brevo didn't accept the email.
  register: (data: { full_name: string; email: string; phone?: string; password: string }) =>
    request<{ email: string; verification_email_sent: boolean }>("/auth/register/", {
      method: "POST",
      body: data,
      auth: false,
    }),

  // `token` comes from the emailed /verify-email?token=... link.
  verifyEmail: (data: { token: string }) =>
    request<{ email: string; already_verified: boolean }>("/auth/verify-email/", {
      method: "POST",
      body: data,
      auth: false,
    }),

  // Resends the verification link (REGISTER) or a fresh password-reset
  // code (RESET). Always the same generic reply, whether or not the account
  // exists. RESET replies carry the new code's `expires_at` (synthetic for
  // unknown emails) for the popup's countdown.
  resendOtp: (data: { email: string; purpose?: "REGISTER" | "RESET" }) =>
    request<{ expires_at?: string } | null>("/auth/resend-otp/", { method: "POST", body: data, auth: false }),

  // `email` may also be the profile username emailed to customers whose
  // account was created from an order. Such an account answers 403
  // "account_not_activated" until its set-password link has been used.
  login: (data: { email: string; password: string }) =>
    request<AuthPayload>("/auth/login/", { method: "POST", body: data, auth: false }),

  // The emailed /set-password?token=... link for an order-created account
  // (single use, expiring — accounts/views.py AccountActivation*View).
  checkActivation: (token: string, purpose: AccountSetupPurpose = "recipient") =>
    request<{ email: string; username: string; full_name: string; purpose: AccountSetupPurpose }>("/auth/activation/check/", {
      method: "POST",
      body: { token, purpose },
      auth: false,
    }),
  completeActivation: (data: { token: string; new_password: string; confirm_password: string; purpose?: AccountSetupPurpose }) =>
    request<{ email: string; username: string; purpose: AccountSetupPurpose; auth?: AuthPayload }>("/auth/activation/complete/", { method: "POST", body: data, auth: false }),

  requestPurchaserSetup: (email: string) =>
    request<null>("/auth/purchaser-setup/request/", { method: "POST", body: { email: email.trim().toLowerCase() }, auth: false }),

  logout: (refresh: string, area?: SessionArea) =>
    request<null>("/auth/logout/", { method: "POST", body: { refresh }, area }),

  // Emails a 6-digit reset code. `expires_at` is when that code stops
  // being valid (backend-authoritative — see accounts/views.py's
  // ForgotPasswordView) — always present, real or synthetic, whether or not
  // the account exists, so it never reveals account existence.
  forgotPassword: (data: { email: string }) =>
    request<{ expires_at: string }>("/auth/forgot-password/", { method: "POST", body: data, auth: false }),

  // Verifies the emailed OTP and grants the short-lived, single-purpose
  // reset_token that resetPassword below requires — the backend is
  // authoritative here, this is not a "mark verified" flag the frontend
  // can fake its way past.
  verifyResetOtp: (data: { email: string; otp: string }) =>
    request<{ reset_token: string }>("/auth/verify-reset-otp/", { method: "POST", body: data, auth: false }),

  resetPassword: (data: { reset_token: string; new_password: string; confirm_password: string }) =>
    request<null>("/auth/reset-password/", { method: "POST", body: data, auth: false }),

  changePassword: (data: { current_password: string; new_password: string; confirm_password: string }) =>
    request<null>("/auth/change-password/", { method: "POST", body: data }),

  // `area` lets bootstrap() (auth-store.ts) check each portal's own session
  // regardless of which portal's page is currently mounted — see
  // RequestOptions.area.
  me: (area?: SessionArea) => request<ApiUser>("/auth/me/", { area }),

  // `credential` is the raw Google ID token from the frontend's Google
  // Identity Services button (@react-oauth/google's GoogleLogin
  // onSuccess callback) — verified for real on the backend, never trusted
  // client-side. Returns the same shape as login/register.
  google: (data: { credential: string }) =>
    request<AuthPayload>("/auth/google/", { method: "POST", body: data, auth: false }),
}

// ---------------------------------------------------------------------
// Profile — merges two real backend endpoints that both read/write the
// same underlying Profile row: `/profiles/me/` (social/custom links +
// custom fields, plus the enforced public-visibility flags) and
// `/customer/profile/` (the extended personal/company/address field set +
// image uploads). Adapts both into the frontend's existing `Profile` shape.
// ---------------------------------------------------------------------

interface ApiSocialLink {
  id: number
  platform: SocialLink["platform"]
  url: string
  enabled: boolean
  display_order: number
}
interface ApiCustomLink {
  id: number
  label: string
  url: string
  enabled: boolean
  display_order: number
}
interface ApiCustomField {
  id: number
  label: string
  value: string
  display_order: number
}
interface ApiProfile {
  id: number
  username: string
  full_name: string
  designation: string
  company: string
  email: string
  phone: string
  website: string
  address: string
  bio: string
  avatar: string
  profile_url: string | null
  status: "ACTIVE" | "SUSPENDED"
  profile_public: boolean
  show_in_search: boolean
  show_address: boolean
  show_city: boolean
  show_state: boolean
  show_phone: boolean
  show_email: boolean
  selected_template: string
  luxury_theme: string
  future_theme: string
  impact_theme: string
  glass_theme: string
  plan: string
  available_templates: string[]
  social_links: ApiSocialLink[]
  custom_links: ApiCustomLink[]
  custom_fields: ApiCustomField[]
  created_at: string
}

interface ApiCustomerProfile {
  id: number
  username: string
  full_name: string
  designation: string
  company_name: string
  phone: string
  alternate_phone: string
  email: string
  bio: string
  address: string
  city: string
  state: string
  country: string
  google_maps_url: string
  profile_image: string | null
  cover_image: string | null
  profile_url: string | null
  status: "ACTIVE" | "SUSPENDED"
  created_at: string
  updated_at: string
}

interface ApiCustomerService {
  id: number
  title: string
  description: string
  display_order: number
  is_active: boolean
  created_at: string
  updated_at: string
}

interface ApiPublicProfile {
  username: string
  full_name: string
  designation: string
  company: string
  email: string | null
  phone: string | null
  website: string
  address: string | null
  city: string | null
  state: string | null
  country: string
  google_maps_url: string
  bio: string
  avatar: string
  cover_image: string | null
  selected_template: string
  luxury_theme: string
  future_theme: string
  impact_theme: string
  glass_theme: string
  social_links: ApiSocialLink[]
  custom_links: ApiCustomLink[]
  custom_fields: ApiCustomField[]
  services: ApiCustomerService[]
}

// platform -> backend id, refreshed on every profile fetch.
const socialLinkIdByPlatform = new Map<string, number>()
const customLinkIdCache = new Map<string, number>()

function idKey(id: string): number | null {
  const n = Number(id)
  return Number.isInteger(n) ? n : null
}

function toFrontendProfile(p: ApiProfile): Profile {
  socialLinkIdByPlatform.clear()
  customLinkIdCache.clear()

  for (const link of p.social_links) socialLinkIdByPlatform.set(link.platform, link.id)
  for (const link of p.custom_links) customLinkIdCache.set(String(link.id), link.id)

  return {
    profileUrl: p.profile_url,
    id: String(p.id),
    customerId: String(p.id),
    username: p.username,
    fullName: p.full_name,
    designation: p.designation,
    company: p.company,
    email: p.email,
    phone: p.phone,
    alternatePhone: "",
    website: p.website,
    address: p.address,
    city: "",
    state: "",
    country: "",
    googleMapsUrl: "",
    bio: p.bio,
    avatar: p.avatar,
    coverImage: null,
    status: p.status === "ACTIVE" ? "Active" : "Suspended",
    createdOn: p.created_at,
    selectedTemplate: p.selected_template,
    luxuryTheme: (p.luxury_theme as Profile["luxuryTheme"]) || "black",
    futureTheme: (p.future_theme as Profile["futureTheme"]) || "green",
    impactTheme: (p.impact_theme as Profile["impactTheme"]) || "red",
    glassTheme: (p.glass_theme as Profile["glassTheme"]) || "blue",
    plan: p.plan,
    availableTemplates: p.available_templates,
    socialLinks: p.social_links
      .slice()
      .sort((a, b) => a.display_order - b.display_order)
      .map((l) => ({ platform: l.platform, url: l.url, enabled: l.enabled, order: l.display_order })),
    customLinks: p.custom_links
      .slice()
      .sort((a, b) => a.display_order - b.display_order)
      .map((l) => ({ id: String(l.id), label: l.label, url: l.url, enabled: l.enabled, order: l.display_order })),
    customFields: toFrontendCustomFields(p.custom_fields),
    services: [],
  }
}

function toFrontendCustomFields(fields: ApiCustomField[]): CustomField[] {
  return fields
    .slice()
    .sort((a, b) => a.display_order - b.display_order)
    .map((f) => ({ id: String(f.id), label: f.label, value: f.value, order: f.display_order }))
}

function toFrontendService(s: ApiCustomerService): Service {
  return { id: String(s.id), title: s.title, description: s.description, order: s.display_order, isActive: s.is_active }
}

function mergeExtendedProfile(base: Profile, extended: ApiCustomerProfile): Profile {
  return {
    ...base,
    designation: extended.designation,
    company: extended.company_name,
    phone: extended.phone,
    alternatePhone: extended.alternate_phone,
    bio: extended.bio,
    address: extended.address,
    city: extended.city,
    state: extended.state,
    country: extended.country,
    googleMapsUrl: extended.google_maps_url,
    avatar: extended.profile_image ?? base.avatar,
    coverImage: extended.cover_image,
  }
}

export const profileApi = {
  getMine: async (): Promise<Profile> => {
    const [core, extended, myServices] = await Promise.all([
      request<ApiProfile>("/profiles/me/"),
      request<ApiCustomerProfile>("/customer/profile/"),
      request<ApiCustomerService[]>("/customer/services/"),
    ])
    const merged = mergeExtendedProfile(toFrontendProfile(core), extended)
    merged.services = myServices.slice().sort((a, b) => a.display_order - b.display_order).map(toFrontendService)
    return merged
  },

  updateMine: async (patch: {
    fullName?: string
    designation?: string
    company?: string
    phone?: string
    alternatePhone?: string
    website?: string
    address?: string
    city?: string
    state?: string
    country?: string
    googleMapsUrl?: string
    bio?: string
  }): Promise<Profile> => {
    const body: Record<string, unknown> = {}
    if (patch.fullName !== undefined) body.full_name = patch.fullName
    if (patch.designation !== undefined) body.designation = patch.designation
    if (patch.company !== undefined) body.company_name = patch.company
    if (patch.phone !== undefined) body.phone = patch.phone
    if (patch.alternatePhone !== undefined) body.alternate_phone = patch.alternatePhone
    if (patch.address !== undefined) body.address = patch.address
    if (patch.city !== undefined) body.city = patch.city
    if (patch.state !== undefined) body.state = patch.state
    if (patch.country !== undefined) body.country = patch.country
    if (patch.googleMapsUrl !== undefined) body.google_maps_url = patch.googleMapsUrl
    if (patch.bio !== undefined) body.bio = patch.bio

    await request<ApiCustomerProfile>("/customer/profile/", { method: "PUT", body })

    // `website` isn't part of the customer_profiles field set — it still
    // lives on the original profiles.Profile serializer.
    if (patch.website !== undefined) {
      await request<ApiProfile>("/profiles/me/", { method: "PATCH", body: { website: patch.website } })
    }

    return profileApi.getMine()
  },

  // Selecting a profile template is handled separately from updateMine —
  // it lives on the canonical profiles.Profile serializer (same one
  // `website` already uses), is validated server-side against the
  // customer's actual plan, and only ever needs this one field sent.
  updateSelectedTemplate: async (templateId: string): Promise<Profile> => {
    await request<ApiProfile>("/profiles/me/", { method: "PATCH", body: { selected_template: templateId } })
    return profileApi.getMine()
  },

  // Color variant for Template 1 ("luxury") only — same PATCH target/shape
  // as updateSelectedTemplate, just a different field on the same model.
  updateLuxuryTheme: async (theme: string): Promise<Profile> => {
    await request<ApiProfile>("/profiles/me/", { method: "PATCH", body: { luxury_theme: theme } })
    return profileApi.getMine()
  },

  // Color variant for Template 2 ("future") only — same PATCH pattern as
  // updateLuxuryTheme, just a different field on the same model.
  updateFutureTheme: async (theme: string): Promise<Profile> => {
    await request<ApiProfile>("/profiles/me/", { method: "PATCH", body: { future_theme: theme } })
    return profileApi.getMine()
  },

  // Color variant for "Impact" only — same PATCH pattern as updateFutureTheme.
  updateImpactTheme: async (theme: string): Promise<Profile> => {
    await request<ApiProfile>("/profiles/me/", { method: "PATCH", body: { impact_theme: theme } })
    return profileApi.getMine()
  },

  // Color variant for "Glass" only — same PATCH pattern as updateImpactTheme.
  updateGlassTheme: async (theme: string): Promise<Profile> => {
    await request<ApiProfile>("/profiles/me/", { method: "PATCH", body: { glass_theme: theme } })
    return profileApi.getMine()
  },

  getPrivacySettings: async () => {
    const p = await request<ApiProfile>("/profiles/me/")
    return {
      profilePublic: p.profile_public,
      showInSearch: p.show_in_search,
      showAddress: p.show_address,
      showCity: p.show_city,
      showState: p.show_state,
      showPhone: p.show_phone,
      showEmail: p.show_email,
    }
  },

  // Field-level contact visibility — each toggle is independent (replaces
  // the old single showContactInfo flag). Only whichever keys are actually
  // passed get sent, so toggling one switch never touches the others.
  updatePrivacySettings: (patch: {
    profilePublic?: boolean
    showInSearch?: boolean
    showAddress?: boolean
    showCity?: boolean
    showState?: boolean
    showPhone?: boolean
    showEmail?: boolean
  }) => {
    const body: Record<string, unknown> = {}
    if (patch.profilePublic !== undefined) body.profile_public = patch.profilePublic
    if (patch.showInSearch !== undefined) body.show_in_search = patch.showInSearch
    if (patch.showAddress !== undefined) body.show_address = patch.showAddress
    if (patch.showCity !== undefined) body.show_city = patch.showCity
    if (patch.showState !== undefined) body.show_state = patch.showState
    if (patch.showPhone !== undefined) body.show_phone = patch.showPhone
    if (patch.showEmail !== undefined) body.show_email = patch.showEmail
    return request<ApiProfile>("/profiles/me/", { method: "PATCH", body })
  },

  uploadProfileImage: async (file: File): Promise<Profile> => {
    const formData = new FormData()
    formData.append("image", file)
    await request<ApiCustomerProfile>("/customer/profile/upload-image/", {
      method: "POST",
      body: formData,
      isFormData: true,
    })
    return profileApi.getMine()
  },

  uploadCoverImage: async (file: File): Promise<Profile> => {
    const formData = new FormData()
    formData.append("image", file)
    await request<ApiCustomerProfile>("/customer/profile/upload-cover/", {
      method: "POST",
      body: formData,
      isFormData: true,
    })
    return profileApi.getMine()
  },

  // `src: "qr"` marks this load as a QR-code scan — the backend then also
  // records a QR_SCAN for the profile owner (profiles.views.PublicProfileView).
  getPublic: async (username: string, src?: "qr"): Promise<Profile | null> => {
    try {
      const query = src === "qr" ? "?src=qr" : ""
      const p = await request<ApiPublicProfile>(`/profiles/public/${encodeURIComponent(username)}/${query}`, {
        auth: false,
      })
      return {
        id: p.username,
        customerId: p.username,
        username: p.username,
        fullName: p.full_name,
        designation: p.designation,
        company: p.company,
        email: p.email ?? "",
        phone: p.phone ?? "",
        alternatePhone: "",
        website: p.website,
        address: p.address ?? "",
        city: p.city ?? "",
        state: p.state ?? "",
        country: p.country,
        googleMapsUrl: p.google_maps_url,
        bio: p.bio,
        avatar: p.avatar,
        coverImage: p.cover_image,
        status: "Active",
        createdOn: "",
        selectedTemplate: p.selected_template,
        luxuryTheme: (p.luxury_theme as Profile["luxuryTheme"]) || "black",
        futureTheme: (p.future_theme as Profile["futureTheme"]) || "green",
        impactTheme: (p.impact_theme as Profile["impactTheme"]) || "red",
        glassTheme: (p.glass_theme as Profile["glassTheme"]) || "blue",
        socialLinks: p.social_links
          .slice()
          .sort((a, b) => a.display_order - b.display_order)
          .map((l) => ({ platform: l.platform, url: l.url, enabled: l.enabled, order: l.display_order })),
        customLinks: p.custom_links
          .slice()
          .sort((a, b) => a.display_order - b.display_order)
          .map((l) => ({ id: String(l.id), label: l.label, url: l.url, enabled: l.enabled, order: l.display_order })),
        customFields: toFrontendCustomFields(p.custom_fields),
        services: p.services
          .slice()
          .sort((a, b) => a.display_order - b.display_order)
          .map(toFrontendService),
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) return null
      throw err
    }
  },

  // --- Social links: bulk get/replace against the customer_management
  // endpoint — no id tracking needed, the backend upserts by platform. ---
  saveSocialLinks: (links: SocialLink[]) =>
    request("/customer/social-links/", {
      method: "PUT",
      body: {
        links: links.map((l) => ({
          platform: l.platform,
          url: l.url,
          enabled: l.enabled,
          display_order: l.order,
        })),
      },
    }),

  // --- Custom links: full sync (create/update/delete/reorder) against the
  // desired list, diffing against the id cache built by the last fetch. ---
  saveCustomLinks: async (links: CustomLink[]) => {
    const desiredIds = new Set(links.map((l) => idKey(l.id)).filter((v): v is number => v !== null))
    const toDelete = Array.from(customLinkIdCache.values()).filter((id) => !desiredIds.has(id))
    await Promise.all(toDelete.map((id) => request(`/profiles/custom-links/${id}/`, { method: "DELETE" })))

    const resolvedIds: number[] = []
    for (const link of links) {
      const existingId = idKey(link.id)
      if (existingId !== null && customLinkIdCache.has(link.id)) {
        await request(`/profiles/custom-links/${existingId}/`, {
          method: "PATCH",
          body: { label: link.label, url: link.url, enabled: link.enabled },
        })
        resolvedIds.push(existingId)
      } else {
        const created = await request<ApiCustomLink>("/profiles/custom-links/", {
          method: "POST",
          body: { label: link.label, url: link.url, enabled: link.enabled },
        })
        resolvedIds.push(created.id)
      }
    }
    if (resolvedIds.length) {
      await request("/profiles/custom-links/reorder/", { method: "PATCH", body: { order: resolvedIds } })
    }
  },

  // --- Custom fields: one atomic replace of the whole list (create /
  // update-in-place / delete / reorder) — see profiles CustomFieldViewSet.
  // bulk. Rows added in the editor carry a client-only UUID, sent as no id
  // so the backend creates them; returns the saved rows with real ids so
  // the next save updates them instead of re-creating. A half-filled row
  // rejects the whole save (ApiError.errors.fields[i] — index-aligned). ---
  saveCustomFields: async (fields: CustomField[]): Promise<CustomField[]> =>
    toFrontendCustomFields(
      await request<ApiCustomField[]>("/profiles/custom-fields/bulk/", {
        method: "PUT",
        body: {
          fields: fields.map((f) => ({ id: idKey(f.id), label: f.label, value: f.value })),
        },
      }),
    ),
}

// ---------------------------------------------------------------------
// Services — showcased on the public profile page.
// ---------------------------------------------------------------------

export const servicesApi = {
  list: async (): Promise<Service[]> =>
    (await request<ApiCustomerService[]>("/customer/services/"))
      .slice()
      .sort((a, b) => a.display_order - b.display_order)
      .map(toFrontendService),

  create: async (data: { title: string; description: string }): Promise<Service> =>
    toFrontendService(
      await request<ApiCustomerService>("/customer/services/", {
        method: "POST",
        body: { title: data.title, description: data.description },
      }),
    ),

  update: async (id: string, patch: { title?: string; description?: string; isActive?: boolean }): Promise<Service> => {
    const body: Record<string, unknown> = {}
    if (patch.title !== undefined) body.title = patch.title
    if (patch.description !== undefined) body.description = patch.description
    if (patch.isActive !== undefined) body.is_active = patch.isActive
    return toFrontendService(
      await request<ApiCustomerService>(`/customer/services/${id}/`, { method: "PATCH", body }),
    )
  },

  remove: (id: string) => request(`/customer/services/${id}/`, { method: "DELETE" }),

  reorder: (orderedIds: string[]) =>
    request("/customer/services/reorder/", {
      method: "PATCH",
      body: { order: orderedIds.map((id) => Number(id)) },
    }),
}

// ---------------------------------------------------------------------
// Customer delivery addresses (the "address book") — entirely separate
// from the admin-controlled office/dispatch address (see
// website_content's GeneralSettings.office_* fields / settingsApi in
// contentApi.ts). CRUD + set-default; Checkout.tsx selects one of these
// by id when placing an order (see CreateOrderPayload.address_id above) —
// the backend snapshots it into the order at creation time, never a live
// reference.
// ---------------------------------------------------------------------

export interface ApiCustomerAddress {
  id: number
  label: string
  full_name: string
  phone: string
  address_line1: string
  address_line2: string
  landmark: string
  locality: string
  city: string
  district: string
  state: string
  pincode: string
  country: string
  latitude: number | null
  longitude: number | null
  is_default: boolean
  created_at: string
  updated_at: string
}

export interface CustomerAddressInput {
  label?: string
  fullName: string
  phone: string
  addressLine1: string
  addressLine2?: string
  landmark?: string
  locality?: string
  city: string
  district: string
  state: string
  pincode: string
  country?: string
  /** Map pin ("Choose on Map"/current location); null for a typed address.
   * Omitted -> left unchanged on update. */
  latitude?: number | null
  longitude?: number | null
  /** Customer explicitly keeps a district India Post doesn't list for this
   * PIN — only sent after the backend asked for it (not stored). */
  confirmDistrict?: boolean
}

function toFrontendCustomerAddress(a: ApiCustomerAddress): CustomerAddress {
  return {
    id: String(a.id),
    label: a.label,
    fullName: a.full_name,
    phone: a.phone,
    addressLine1: a.address_line1,
    addressLine2: a.address_line2,
    landmark: a.landmark,
    locality: a.locality,
    city: a.city,
    district: a.district,
    state: a.state,
    pincode: a.pincode,
    country: a.country,
    latitude: a.latitude ?? null,
    longitude: a.longitude ?? null,
    isDefault: a.is_default,
  }
}

function toApiAddressPayload(values: CustomerAddressInput): Record<string, unknown> {
  return {
    label: values.label ?? "",
    full_name: values.fullName,
    phone: values.phone,
    address_line1: values.addressLine1,
    address_line2: values.addressLine2 ?? "",
    landmark: values.landmark ?? "",
    locality: values.locality ?? "",
    city: values.city,
    district: values.district,
    state: values.state,
    pincode: values.pincode,
    country: values.country ?? "India",
    ...(values.latitude !== undefined ? { latitude: values.latitude, longitude: values.longitude ?? null } : {}),
    ...(values.confirmDistrict ? { confirm_district: true } : {}),
  }
}

export const customerAddressApi = {
  list: async (): Promise<CustomerAddress[]> =>
    (await request<ApiCustomerAddress[]>("/customer/addresses/")).map(toFrontendCustomerAddress),

  create: async (values: CustomerAddressInput): Promise<CustomerAddress> =>
    toFrontendCustomerAddress(
      await request<ApiCustomerAddress>("/customer/addresses/", {
        method: "POST",
        body: toApiAddressPayload(values),
      }),
    ),

  update: async (id: string, values: CustomerAddressInput): Promise<CustomerAddress> =>
    toFrontendCustomerAddress(
      await request<ApiCustomerAddress>(`/customer/addresses/${id}/`, {
        method: "PATCH",
        body: toApiAddressPayload(values),
      }),
    ),

  remove: (id: string) => request<null>(`/customer/addresses/${id}/`, { method: "DELETE" }),

  setDefault: async (id: string): Promise<CustomerAddress> =>
    toFrontendCustomerAddress(
      await request<ApiCustomerAddress>(`/customer/addresses/${id}/set-default/`, { method: "POST" }),
    ),

  // India Post's state/districts/post offices for a PIN — the address
  // form's auto-fill. Rejects (ApiError 400) for a PIN that doesn't exist,
  // 503 when the PIN directory can't be reached.
  lookupPincode: (pincode: string) =>
    request<PincodeLocation>(`/customer/addresses/pincode/${encodeURIComponent(pincode)}/`),

  // Re-checks a saved address against its PIN code (see customer_addresses
  // CustomerAddressVerifyView) — checkout's only source for "verified".
  verify: (id: string) => request<AddressVerification>(`/customer/addresses/${id}/verify/`, { method: "POST" }),
  verifyPreview: (address: { city: string; district: string; state: string; pincode: string; locality: string; address_line1: string; address_line2: string; landmark: string }) =>
    request<AddressVerification>("/customer/addresses/verify/", { method: "POST", body: address }),

  // Map-based entry (customer_addresses/geocoding.py, OpenStreetMap data).
  // Search: the map's autocomplete box, ranked near `near` (the map view).
  searchPlaces: (query: string, near?: { lat: number; lng: number }) => {
    const params = new URLSearchParams({ q: query })
    if (near) {
      params.set("lat", near.lat.toFixed(4))
      params.set("lng", near.lng.toFixed(4))
    }
    return request<PlaceSearchResult[]>(`/customer/addresses/geocode/search/?${params}`)
  },

  // The address at a map pin — pre-fills the form only; the saved address
  // is still verified against India Post like a typed one. Rejects (400)
  // outside India, 404 when nothing is there, 503 when unavailable.
  reverseGeocode: (lat: number, lng: number) =>
    request<DetectedAddress>(`/customer/addresses/geocode/reverse/?lat=${lat.toFixed(6)}&lng=${lng.toFixed(6)}`),
}

export interface PlaceSearchResult {
  title: string
  subtitle: string
  latitude: number
  longitude: number
}

/** Address-form fields detected at a map pin (any may be blank). */
export interface DetectedAddress {
  latitude: number
  longitude: number
  address_line1: string
  address_line2: string
  landmark: string
  locality: string
  city: string
  district: string
  state: string
  pincode: string
  country: string
  display_name: string
}

export interface PincodeLocation {
  pincode: string
  state: string
  states: string[]
  /** As India Post lists them — may be a pre-reorganisation district. */
  districts: string[]
  /** Present-day districts the PIN may fall in (legacy-district mapping). */
  current_districts: string[]
  post_offices: string[]
  /** Mandals/taluks the PIN serves. */
  blocks: string[]
}

export interface AddressVerification {
  verified: boolean
  /** Field-keyed messages (pincode/state/district/city/locality) when not verified. */
  errors: Partial<Record<"pincode" | "state" | "district" | "city" | "locality", string>>
  /** The PIN's post office/mandal the address was matched to. */
  matched_place: string
  /** Set when the district was accepted via the legacy mapping/confirmation. */
  district_note: string
  location: PincodeLocation | null
}

// ---------------------------------------------------------------------
// Customer cart — always the authenticated customer's own cart (see
// customer_management.customer_cart on the backend: every endpoint looks
// it up via request.user, never a client-supplied cart/customer id). Only
// ever called when a real customer session exists — see hooks/useCart.ts,
// which falls back to a local guest cart store for an unauthenticated
// visitor instead of calling any of these.
// ---------------------------------------------------------------------

export interface ApiCartItem {
  repeat_source_id?: number | null
  repeat_recipient?: RepeatRecipient | null
  id: number
  profile_configuration?: "INDIVIDUAL" | "SHARED"
  product_id: string
  name: string
  card_type: string
  color_name: string
  color_hex: string
  qty: number
  price: string
  // Real, backend-computed pricing (common/discounts.py) — original_price/
  // discount_amount/final_price are only ever null when this card_type has
  // no matching catalog product at all. Never derived on the frontend.
  original_price: number | null
  discount_amount: number | null
  final_price: number
  offer_title: string | null
  pricing_tier: string | null
  updated_at: string
}
export interface ApiCart {
  id: number
  items: ApiCartItem[]
  promo_code: string
  promo_code_error: string | null
  subtotal: number
  // Total combined discount (promotional + first-order) — kept as the one
  // "how much came off" number for any simple display. The breakdown
  // fields below are additive, for a detailed Order Summary.
  discount: number
  promotional_discount: number
  // A second, universal discount layer (see common/discounts.py in the
  // backend) — automatic on a new customer's first successful order, on
  // top of whatever promotional discount already applied. Never null:
  // 0 when not eligible/not enabled.
  first_order_discount_amount: number
  first_order_discount_percentage: number | null
  is_first_order: boolean
  total: number
  updated_at: string
}
export interface AddCartItemInput {
  repeat_source_id?: number
  profile_configuration?: "INDIVIDUAL" | "SHARED"
  product_id: string
  name: string
  card_type: string
  color_name: string
  color_hex?: string
  qty: number
  price: number
}

// The Checkout page's "Offers & Discounts" section — `applied` is exactly
// what's already discounting the cart (same winner common/discounts.py
// picked for Cart/Checkout/Order totals, so this list can never disagree
// with the numbers shown elsewhere); `unavailable` is any other offer that
// targets something in the cart but isn't in effect for this customer
// right now, with the real reason (never a generic error).
export interface ApiAppliedOffer {
  id: number
  title: string
  discount_type: "PERCENTAGE" | "FIXED"
  discount_value: number
  promo_code: string | null
  end_at: string | null
  // Only true for the customer's own explicit selection (typed code, or
  // an "Apply Offer" click) — a plain automatic offer has nothing to
  // remove; it just stops applying if it stops being eligible.
  can_remove: boolean
}
// An offer with no promo code that isn't automatic_apply — needs an
// explicit "Apply Offer" click (see cartApi.applyOffer).
export interface ApiOfferOption {
  id: number
  title: string
  discount_type: "PERCENTAGE" | "FIXED"
  discount_value: number
  end_at: string | null
}
export interface ApiUnavailableOffer {
  id: number
  title: string
  reason: string
}
export interface ApiAvailableOffers {
  applied: ApiAppliedOffer[]
  available: ApiOfferOption[]
  unavailable: ApiUnavailableOffer[]
}

export const cartApi = {
  get: () => request<ApiCart>("/customer/cart/"),
  addItem: (item: AddCartItemInput) => request<ApiCart>("/customer/cart/items/", { method: "POST", body: item }),
  updateQty: (id: number, qty: number) =>
    request<ApiCart>(`/customer/cart/items/${id}/`, { method: "PATCH", body: { qty } }),
  remove: (id: number) => request<ApiCart>(`/customer/cart/items/${id}/`, { method: "DELETE" }),
  // Real backend validation (common/discounts.find_eligible_offer) — never
  // a locally-computed fake discount. Applying IS the validation: a
  // rejected code is never stored (see customer_management.customer_cart.
  // services.apply_promo_code).
  applyPromoCode: (code: string) => request<ApiCart>("/customer/cart/promo-code/", { method: "POST", body: { code } }),
  removePromoCode: () => request<ApiCart>("/customer/cart/promo-code/", { method: "DELETE" }),
  availableOffers: () => request<ApiAvailableOffers>("/customer/cart/offers/"),
  // The "Apply Offer" button — for an offer with no promo code (see
  // ApiOfferOption / customer_cart.services.apply_offer, which re-runs the
  // same eligibility checks the cart/checkout/order totals already use).
  applyOffer: (offerId: number) =>
    request<ApiCart>("/customer/cart/apply-offer/", { method: "POST", body: { offer_id: offerId } }),
  removeOffer: () => request<ApiCart>("/customer/cart/apply-offer/", { method: "DELETE" }),
}

// ---------------------------------------------------------------------
// NFC cards
// ---------------------------------------------------------------------

export interface ApiNfcCard {
  id: number
  uid: string
  serial_number: string
  card_type: string
  color: string
  status: string
  customer_name: string | null
  assigned_on: string | null
  activated_on: string | null
  purchase_date: string | null
  notes: string
  programming_url?: string | null
  order_id?: number | null
  order_number?: string | null
  configuration?: NfcCard["configuration"]
  display_name?: string
  review_group_id?: string
  stats?: ReviewEvents
  purchase_type?: NfcCard["purchaseType"]
  replaces_card_id?: number | null
  can_order_replacement?: boolean
  replacement?: NfcCard["replacement"]
  programmed_at?: string | null
}

// Shared by physical inventory, purchased items and the CMS product catalog.
export const CARD_TYPE_MAP: Record<string, NfcCard["cardType"]> = {
  WOODEN: "Wooden",
  CUSTOM: "Custom",
  REVIEW: "Review",
}
const CARD_STATUS_MAP: Record<string, NfcCard["status"]> = {
  ACTIVE: "Active",
  ASSIGNED: "Assigned",
  INACTIVE: "Inactive",
  BLOCKED: "Blocked",
  LOST: "Lost",
  UNASSIGNED: "Unassigned",
}

export function toFrontendCard(c: ApiNfcCard): NfcCard {
  return {
    id: String(c.id),
    uid: c.uid,
    serialNumber: c.serial_number,
    cardType: CARD_TYPE_MAP[c.card_type] ?? "Custom",
    color: c.color,
    customerId: null,
    customerName: c.customer_name,
    status: CARD_STATUS_MAP[c.status] ?? "Unassigned",
    assignedOn: c.assigned_on,
    activatedOn: c.activated_on,
    purchaseDate: c.purchase_date ?? "",
    notes: c.notes,
    programmingUrl: c.programming_url ?? null,
    orderId: c.order_id == null ? null : String(c.order_id),
    orderNumber: c.order_number,
    configuration: c.configuration,
    displayName: c.display_name,
    reviewGroupId: c.review_group_id,
    purchaseType: c.purchase_type ?? (c.replaces_card_id ? "REPLACEMENT" : undefined),
    replacesCardId: c.replaces_card_id,
    canOrderReplacement: c.can_order_replacement,
    replacement: c.replacement,
    programmedAt: c.programmed_at,
  }
}

export const nfcApi = {
  mine: async (): Promise<NfcCard[]> => (await request<ApiNfcCard[]>("/nfc/my-card/")).map(toFrontendCard),

  activate: async (uid: string): Promise<NfcCard> =>
    toFrontendCard(await request<ApiNfcCard>("/nfc/activate/", { method: "POST", body: { uid } })),

  deactivate: async (uid: string): Promise<NfcCard> =>
    toFrontendCard(await request<ApiNfcCard>("/nfc/deactivate/", { method: "POST", body: { uid } })),

  activateAssigned: async (id: string): Promise<NfcCard> =>
    toFrontendCard(await request<ApiNfcCard>(`/nfc/cards/${id}/activate-assigned/`, { method: "POST" })),
  markLost: (id: string) => request<ApiNfcCard>(`/nfc/cards/${id}/mark-lost/`, { method: "POST" }),

  resolve: (identifier: string, source?: "qr", signal?: AbortSignal) =>
    request<{ redirect_url: string }>(`/nfc/cards/${encodeURIComponent(identifier)}/${source === "qr" ? "?source=qr" : ""}`, { auth: false, signal }),
}

interface ReviewEvents {
  taps: number
  qr_scans: number
  total: number
}

interface CardCounts {
  total: number
  active: number
  inactive: number
  lost?: number
  awaiting_activation: number
}

interface ProductCardCounts extends CardCounts {
  purchased: number
  pending_assignment: number
}

export interface GoogleReviewDestination {
  id: string
  configuration: "INDIVIDUAL" | "SHARED"
  order_number: string | null
  total_cards: number
  business_name: string
  google_review_url: string
  cards: ApiNfcCard[]
  counts: CardCounts
  configured: boolean
  stats: ReviewEvents
}

export interface GoogleReviewWorkspace {
  group_id?: string
  configuration?: "INDIVIDUAL" | "SHARED"
  total_cards?: number
  groups?: { id: string; configuration: string; business_name: string; order_number: string | null; total_cards: number }[]
  destinations?: GoogleReviewDestination[]
  card_counts?: CardCounts & { review_destinations: number }
  eligible: boolean
  digital_access: boolean
  business_name: string
  google_review_url: string
  cards: ApiNfcCard[]
  scan_url: string | null
  qr_url: string | null
  configured: boolean
  stats: ReviewEvents
}

export const googleReviewApi = {
  get: (groupId?: string) => request<GoogleReviewWorkspace>(`/customer/google-review/${groupId ? `?group_id=${encodeURIComponent(groupId)}` : ""}`),
  update: (body: { business_name: string; google_review_url: string; group_id?: string }) =>
    request<GoogleReviewWorkspace>("/customer/google-review/", { method: "PATCH", body }),
}

// ---------------------------------------------------------------------
// NFC cards — admin inventory management
// ---------------------------------------------------------------------

interface ApiAdminNfcCard extends ApiNfcCard {
  customer_id: number | null
  customer_email: string | null
  profile_id?: number | null
  configuration?: NfcCard["configuration"]
  group_key?: string
  order_id?: number | null
  order_number?: string | null
}

const CARD_TYPE_REVERSE_MAP: Record<NfcCard["cardType"], string> = {
  Wooden: "WOODEN",
  Custom: "CUSTOM",
  Review: "REVIEW",
}
const CARD_STATUS_REVERSE_MAP: Record<NfcCard["status"], string> = {
  Active: "ACTIVE",
  Assigned: "ASSIGNED",
  Inactive: "INACTIVE",
  Blocked: "BLOCKED",
  Lost: "LOST",
  Unassigned: "UNASSIGNED",
}

function toFrontendAdminCard(c: ApiAdminNfcCard): NfcCard {
  return {
    ...toFrontendCard(c),
    customerId: c.customer_id !== null ? String(c.customer_id) : null,
    customerEmail: c.customer_email,
    profileId: c.profile_id == null ? null : String(c.profile_id),
    configuration: c.configuration,
    groupKey: c.group_key,
    orderId: c.order_id == null ? null : String(c.order_id),
    orderNumber: c.order_number,
  }
}

export interface AdminCardWrite {
  uid?: string
  serialNumber?: string
  cardType?: NfcCard["cardType"]
  color?: string
  status?: NfcCard["status"]
  purchaseDate?: string
  notes?: string
  customerEmail?: string
  recipientId?: string | number
}

function toApiCardPayload(values: AdminCardWrite): Record<string, unknown> {
  const body: Record<string, unknown> = {}
  if (values.uid !== undefined) body.uid = values.uid
  if (values.serialNumber !== undefined) body.serial_number = values.serialNumber
  if (values.cardType !== undefined) body.card_type = CARD_TYPE_REVERSE_MAP[values.cardType]
  if (values.color !== undefined) body.color = values.color
  if (values.status !== undefined) body.status = CARD_STATUS_REVERSE_MAP[values.status]
  if (values.purchaseDate !== undefined) body.purchase_date = values.purchaseDate || null
  if (values.notes !== undefined) body.notes = values.notes
  if (values.customerEmail !== undefined) body.customer_email = values.customerEmail
  if (values.recipientId !== undefined) body.recipient_id = Number(values.recipientId)
  return body
}

export interface AdminCardPage {
  data: NfcCard[]
  count: number
  page: number
  numPages: number
  summary?: InventorySummary
  groups?: InventoryProfileGroup[]
  matchingCardCount?: number
  profileCount?: number
}

export type InventoryConfiguration = NonNullable<NfcCard["configuration"]>
export type InventoryConfigurationFilter = InventoryConfiguration | "REVIEW" | "REPLACEMENT" | "All"
export const INVENTORY_CONFIGURATION_LABELS: Record<InventoryConfiguration, string> = {
  INDIVIDUAL: "Individual Profile", SHARED: "Shared Profile", EXISTING: "Existing Profile / Additional Cards",
  REVIEW_INDIVIDUAL: "Individual Review", REVIEW_SHARED: "Shared Business Review",
  UNASSIGNED: "Unassigned Inventory", NOT_APPLICABLE: "Not Applicable", LEGACY: "Legacy",
}
export interface InventorySummary {
  total: number
  active?: number
  inactive?: number
  lost?: number
  individual: number
  shared: number
  existing: number
  review: number
  unassigned: number
}
export interface InventoryProfileGroup {
  key: string
  profile_id: number | null
  customer_name: string | null
  customer_email: string | null
  profile_url: string | null
  total_cards: number
  matching_cards: number
  status_counts: Record<string, number>
  matching_status_counts: Record<string, number>
  configuration_counts: Partial<Record<InventoryConfiguration, number>>
  matching_configuration_counts: Partial<Record<InventoryConfiguration, number>>
}
export interface InventoryFilters {
  search?: string
  status?: NfcCard["status"] | "All"
  configuration?: InventoryConfigurationFilter
  groupKey?: string
}
export interface AdminInventoryGroupPage {
  data: InventoryProfileGroup[]; count: number; numPages: number
  summary?: InventorySummary; matchingCardCount: number; profileCount: number
}

function inventoryFilterParams(params: InventoryFilters) {
  const qs = new URLSearchParams()
  if (params.search) qs.set("search", params.search)
  if (params.status && params.status !== "All") qs.set("status", CARD_STATUS_REVERSE_MAP[params.status])
  if (params.configuration === "REVIEW") qs.set("card_type", "REVIEW")
  else if (params.configuration === "REPLACEMENT") qs.set("purchase_type", "REPLACEMENT")
  else if (params.configuration && params.configuration !== "All") qs.set("configuration", params.configuration)
  if (params.groupKey) qs.set("group_key", params.groupKey)
  return qs
}

export interface FulfilmentCard {
  replaces_card_id?: number | null
  card_type?: string
  configuration?: string
  review_group?: string | null
  business_name?: string
  review_destination?: string | null
  review_unavailable?: string | null
  can_confirm_programming?: boolean
  requires_readback?: boolean
  id: number
  uid: string
  serial_number: string
  status: string
  programmed_at: string | null
  programming_url: string | null
  recipient_name: string
  profile_id: number | null
  profile_url: string | null
  profile_path: string | null
  order_id: number | null
  order_number: string | null
}

export interface FulfilmentGroup {
  id: number
  product_name: string
  card_type: string
  color: string
  configuration: "INDIVIDUAL" | "SHARED" | "EXISTING"
  purchased: number
  assigned: number
  remaining: number
  programmed: number
  programming_remaining: number
  digital_profiles: number
  review_destinations?: number
  valid: boolean
  slots: {
    id: number; name: string; email: string; user_id: number | null
    profile_id: number | null; profile_url: string | null; profile_path: string | null
    review_group_id?: number | null; business_name?: string; review_destination?: string | null
    assignable: boolean; card: FulfilmentCard | null
  }[]
}

export interface OrderFulfilment {
  id: number
  order_number: string
  purchaser: string
  placed_at: string
  payment_status: string
  status: string
  purchased: number
  assigned: number
  remaining: number
  programmed: number
  programming_remaining: number
  groups: FulfilmentGroup[]
  replacement?: Order["replacement"]
  eligible?: boolean
}

export interface ProfileFulfilment {
  purchased: number; assigned: number; remaining: number; programmed: number
  configurations: string[]
  public_url: string | null
  orders: { id: number; order_number: string; item_id: number; product_name: string; configuration: string
    purchased: number; assigned: number; remaining: number; recipient_id: number | null }[]
  cards: FulfilmentCard[]
}

export type AdminManagedProfile = Profile & { fulfilment?: ProfileFulfilment }

export interface AdminReviewGroup {
  id: string
  customer_name: string
  recipient_name: string
  recipient_email: string
  account_status: "Active" | "Awaiting Activation" | "Disabled"
  business_name: string
  destination: string | null
  configuration: "INDIVIDUAL" | "SHARED" | "LEGACY"
  purchased: number | null
  assigned: number
  remaining: number | null
  programmed: number
  active: number
  orders: { id: number; order_number: string; recipient_id: number | null; assignable: boolean; additional_cards?: boolean; replaces_card_id?: number | null }[]
}

export const adminReviewGroupApi = {
  list: async ({ page, search }: { page: number; search: string }) => {
    const qs = new URLSearchParams({ page: String(page), search })
    const response = await rawRequest<AdminReviewGroup[]>(`/admin/profiles/review-groups/?${qs}`, { area: "admin" })
    return { data: response.data ?? [], count: response.pagination?.count ?? 0, numPages: response.pagination?.num_pages ?? 1 }
  },
  detail: (id: string) => request<AdminReviewGroup & { cards: FulfilmentCard[] }>(`/admin/profiles/review-groups/${encodeURIComponent(id)}/`, { area: "admin" }),
}

export const purchaseConfigurationLabel = (value: string | undefined, cardType?: string, repeatSourceId?: number | null) =>
  cardType?.toUpperCase() === "REVIEW"
    ? repeatSourceId || value === "EXISTING" ? "Existing Review Group / Additional Cards" : value === "SHARED" ? "Shared Business Review" : "Individual Review Cards"
    : repeatSourceId ? "Existing Profile / Additional Cards"
    : value === "SHARED" ? "Shared Business Profile" : "Individual Profiles"

export const fulfilmentConfiguration = (value: string, cardType?: string) => cardType?.toUpperCase() === "REVIEW" ? value === "LEGACY" ? "Legacy Review" : purchaseConfigurationLabel(value, cardType) : ({
  INDIVIDUAL: "Individual", SHARED: "Shared Business", EXISTING: "Existing Profile / Additional Cards",
}[value] ?? value)

export const adminFulfilmentApi = {
  orders: async (params: { page?: number; search?: string; profileId?: string; reviewGroupId?: string }) => {
    const qs = new URLSearchParams()
    if (params.page) qs.set("page", String(params.page))
    if (params.search) qs.set("search", params.search)
    if (params.profileId) qs.set("profile_id", params.profileId)
    if (params.reviewGroupId) qs.set("review_group_id", params.reviewGroupId)
    const response = await rawRequest<OrderFulfilment[]>(`/admin/cards/assignment-orders/?${qs}`, { area: "admin" })
    return { data: response.data ?? [], count: response.pagination?.count ?? 0, numPages: response.pagination?.num_pages ?? 1 }
  },
  detail: (id: string | number, reviewGroupId?: string) => request<OrderFulfilment>(`/admin/orders/${id}/fulfilment/${reviewGroupId ? `?${new URLSearchParams({ review_group_id: reviewGroupId })}` : ""}`, { area: "admin" }),
  assign: (id: string | number, body: { request_id: string; profile_id?: number; review_group_id?: number; cards: {
    recipient_id: number; card_id?: number; new_card?: { uid?: string; serial_number?: string; color?: string; purchase_date?: string | null; notes?: string }
  }[] }) => request<OrderFulfilment>(`/admin/orders/${id}/fulfilment/`, { method: "POST", body, area: "admin" }),
  programming: (id: number, confirmed: boolean, readbackUrl?: string) => request<ApiAdminNfcCard>(`/admin/cards/${id}/programming/`, {
    method: "POST", body: { confirmed, readback_url: readbackUrl }, area: "admin",
  }),
}

export const adminNfcApi = {
  groups: async (params: InventoryFilters & { page?: number }): Promise<AdminInventoryGroupPage> => {
    const qs = inventoryFilterParams(params)
    qs.set("view", "profiles")
    if (params.page) qs.set("page", String(params.page))
    const envelope = await rawRequest<InventoryProfileGroup[]>(`/nfc/admin/cards/?${qs}`)
    return { data: envelope.data ?? [], count: envelope.pagination?.count ?? 0, numPages: envelope.pagination?.num_pages ?? 1,
      summary: envelope.inventory_summary, matchingCardCount: envelope.matching_card_count ?? 0, profileCount: envelope.profile_count ?? 0 }
  },
  assignmentCustomers: async (params: { page?: number; search?: string; cardType?: NfcCard["cardType"] } = {}) => {
    const qs = new URLSearchParams()
    if (params.page) qs.set("page", String(params.page))
    if (params.search) qs.set("search", params.search)
    if (params.cardType) qs.set("card_type", CARD_TYPE_REVERSE_MAP[params.cardType])
    const envelope = await rawRequest<{ id: number; name: string; email: string; recipient_id?: number; order_id?: number; card_type?: string }[]>(
      `/admin/cards/assignment-customers/?${qs}`, { area: "admin" },
    )
    return {
      data: (envelope.data ?? []).map((customer) => ({
        id: String(customer.id), name: customer.name, email: customer.email.trim().toLowerCase(),
        ...(customer.recipient_id == null ? {} : { recipientId: customer.recipient_id }),
        ...(customer.order_id == null ? {} : { orderId: customer.order_id }),
        ...(customer.card_type == null ? {} : { cardType: customer.card_type }),
      })),
      count: envelope.pagination?.count ?? 0,
    }
  },

  list: async (params: InventoryFilters & {
    page?: number
    pageSize?: number
    search?: string
    status?: NfcCard["status"] | "All"
    cardType?: string
    available?: boolean
  }): Promise<AdminCardPage> => {
    const qs = inventoryFilterParams(params)
    if (params.page) qs.set("page", String(params.page))
    if (params.pageSize) qs.set("page_size", String(params.pageSize))
    if (params.cardType) qs.set("card_type", params.cardType)
    if (params.available) qs.set("available", "true")
    const query = qs.toString()
    const envelope = await rawRequest<ApiAdminNfcCard[]>(`/nfc/admin/cards/${query ? `?${query}` : ""}`)
    return {
      data: (envelope.data ?? []).map(toFrontendAdminCard),
      count: envelope.pagination?.count ?? 0,
      page: envelope.pagination?.page ?? 1,
      numPages: envelope.pagination?.num_pages ?? 1,
      summary: envelope.inventory_summary,
      groups: envelope.groups,
      matchingCardCount: envelope.matching_card_count,
      profileCount: envelope.profile_count,
    }
  },

  create: async (values: AdminCardWrite): Promise<NfcCard> =>
    toFrontendAdminCard(
      await request<ApiAdminNfcCard>("/nfc/admin/cards/", { method: "POST", body: toApiCardPayload(values) }),
    ),

  update: async (id: string, values: AdminCardWrite): Promise<NfcCard> =>
    toFrontendAdminCard(
      await request<ApiAdminNfcCard>(`/nfc/admin/cards/${id}/`, {
        method: "PATCH",
        body: toApiCardPayload(values),
      }),
    ),

  remove: (id: string) => request<null>(`/nfc/admin/cards/${id}/`, { method: "DELETE" }),

  assign: async (id: string, email: string, recipientId?: number | string): Promise<NfcCard> =>
    toFrontendAdminCard(
      await request<ApiAdminNfcCard>(`/nfc/admin/cards/${id}/assign/`, { method: "POST", body: { email, ...(recipientId == null ? {} : { recipient_id: Number(recipientId) }) } }),
    ),

  activate: async (id: string, restoreLost = false): Promise<NfcCard> =>
    toFrontendAdminCard(await request<ApiAdminNfcCard>(`/nfc/admin/cards/${id}/activate/`, { method: "POST", ...(restoreLost ? { body: { restore_lost: true } } : {}) })),

  block: async (id: string): Promise<NfcCard> =>
    toFrontendAdminCard(await request<ApiAdminNfcCard>(`/nfc/admin/cards/${id}/block/`, { method: "POST" })),

  markLost: async (id: string): Promise<NfcCard> =>
    toFrontendAdminCard(await request<ApiAdminNfcCard>(`/nfc/admin/cards/${id}/mark-lost/`, { method: "POST" })),
}

// ---------------------------------------------------------------------
// Admin customer directory
// ---------------------------------------------------------------------

interface AssignedCardProduct {
  total: number
  configurations: Partial<Record<InventoryConfiguration, number>>
}

interface AssignedCardBreakdown {
  digital_profile: AssignedCardProduct & { profile_ids: number[] }
  google_review: AssignedCardProduct & { review_group_ids: string[] }
}

interface ApiAdminCustomerListItem {
  profile_url?: string | null
  id: number
  name: string
  email: string
  phone: string
  company: string
  designation: string
  username: string
  status: "Active" | "Inactive"
  avatar: string
  joined_on: string
  card_count: number
  recipient_allocation_count?: number
  activated_card_count?: number
  assigned_card_breakdown?: AssignedCardBreakdown
  activation_status?: "PENDING" | "ACTIVATED"
  profile_status?: "ACTIVE" | "SUSPENDED" | null
}

interface ApiNfcCardMini {
  id: number
  uid: string
  serial_number: string
  card_type: string
  color: string
  status: string
  assigned_on: string | null
  activated_on: string | null
  purchase_date: string | null
}

interface ApiAdminCustomerDetail extends ApiAdminCustomerListItem {
  website: string
  address: string
  bio: string
  social_links: ApiSocialLink[]
  cards: ApiNfcCardMini[]
}

export interface AdminCustomerListItem {
  profileUrl?: string | null
  id: string
  name: string
  email: string
  phone: string
  company: string
  designation: string
  username: string
  status: "Active" | "Inactive"
  avatar: string
  joinedOn: string
  cardCount: number
  recipientAllocationCount: number
  activatedCardCount: number
  assignedCardBreakdown?: AssignedCardBreakdown
  activationStatus: "Pending" | "Activated"
  profileStatus: "Active" | "Suspended" | "Not applicable"
}

export interface AdminCustomerDetail extends AdminCustomerListItem {
  website: string
  address: string
  bio: string
  socialLinks: SocialLink[]
  cards: NfcCard[]
}

function toFrontendCustomerListItem(c: ApiAdminCustomerListItem): AdminCustomerListItem {
  return {
    profileUrl: c.profile_url,
    id: String(c.id),
    name: c.name,
    email: c.email,
    phone: c.phone,
    company: c.company,
    designation: c.designation,
    username: c.username,
    status: c.status,
    avatar: c.avatar,
    joinedOn: c.joined_on,
    cardCount: c.card_count,
    recipientAllocationCount: c.recipient_allocation_count ?? 0,
    activatedCardCount: c.activated_card_count ?? 0,
    assignedCardBreakdown: c.assigned_card_breakdown,
    activationStatus: c.activation_status === "PENDING" ? "Pending" : "Activated",
    profileStatus: c.profile_status === null ? "Not applicable" : c.profile_status === "SUSPENDED" ? "Suspended" : "Active",
  }
}

function toFrontendMiniCard(c: ApiNfcCardMini, customerId: string, customerName: string): NfcCard {
  return {
    id: String(c.id),
    uid: c.uid,
    serialNumber: c.serial_number,
    cardType: CARD_TYPE_MAP[c.card_type] ?? "Custom",
    color: c.color,
    customerId,
    customerName,
    status: CARD_STATUS_MAP[c.status] ?? "Unassigned",
    assignedOn: c.assigned_on,
    activatedOn: c.activated_on,
    purchaseDate: c.purchase_date ?? "",
  }
}

export interface AdminCustomerPage {
  data: AdminCustomerListItem[]
  count: number
  page: number
  numPages: number
}

export const adminCustomerApi = {
  list: async (params: {
    page?: number
    search?: string
    status?: "Active" | "Inactive" | "All"
  }): Promise<AdminCustomerPage> => {
    const qs = new URLSearchParams()
    if (params.page) qs.set("page", String(params.page))
    if (params.search) qs.set("search", params.search)
    if (params.status && params.status !== "All") qs.set("status", params.status)
    const query = qs.toString()
    const envelope = await rawRequest<ApiAdminCustomerListItem[]>(
      `/profiles/admin/customers/${query ? `?${query}` : ""}`,
    )
    return {
      data: (envelope.data ?? []).map(toFrontendCustomerListItem),
      count: envelope.pagination?.count ?? 0,
      page: envelope.pagination?.page ?? 1,
      numPages: envelope.pagination?.num_pages ?? 1,
    }
  },

  get: async (id: string): Promise<AdminCustomerDetail> => {
    const c = await request<ApiAdminCustomerDetail>(`/profiles/admin/customers/${id}/`)
    return {
      ...toFrontendCustomerListItem(c),
      website: c.website,
      address: c.address,
      bio: c.bio,
      socialLinks: c.social_links
        .slice()
        .sort((a, b) => a.display_order - b.display_order)
        .map((l) => ({ platform: l.platform, url: l.url, enabled: l.enabled, order: l.display_order })),
      cards: c.cards.map((card) => toFrontendMiniCard(card, String(c.id), c.name)),
    }
  },
}

// ---------------------------------------------------------------------
// Shared order/payment enum mappings (admin_api + customer_management
// both use these UPPER_CASE backend enums for the same domain concepts).
// ---------------------------------------------------------------------

const ORDER_STATUS_MAP: Record<string, OrderStatus> = {
  PENDING: "Pending",
  PROCESSING: "Processing",
  SHIPPED: "Shipped",
  OUT_FOR_DELIVERY: "Out for Delivery",
  DELIVERED: "Delivered",
  COMPLETED: "Completed",
  CANCELLED: "Cancelled",
}
const ORDER_STATUS_REVERSE_MAP: Record<OrderStatus, string> = {
  Pending: "PENDING",
  Processing: "PROCESSING",
  Shipped: "SHIPPED",
  "Out for Delivery": "OUT_FOR_DELIVERY",
  Delivered: "DELIVERED",
  Completed: "COMPLETED",
  Cancelled: "CANCELLED",
}
const PAYMENT_METHOD_MAP: Record<string, PaymentMethod> = {
  UPI: "UPI",
  CARD: "Card",
  NET_BANKING: "Net Banking",
  RAZORPAY: "Razorpay",
  COD: "COD",
  DUMMY: "Dummy / Test Payment",
}
const PAYMENT_METHOD_REVERSE_MAP: Record<PaymentMethod, string> = {
  UPI: "UPI",
  Card: "CARD",
  "Net Banking": "NET_BANKING",
  Razorpay: "RAZORPAY",
  COD: "COD",
  "Dummy / Test Payment": "DUMMY",
}
const PAYMENT_STATUS_MAP: Record<string, PaymentStatus> = {
  PAID: "Paid",
  REFUNDED: "Refunded",
  FAILED: "Failed",
  PENDING: "Pending",
}
const PAYMENT_STATUS_REVERSE_MAP: Record<PaymentStatus, string> = {
  Paid: "PAID",
  Refunded: "REFUNDED",
  Failed: "FAILED",
  Pending: "PENDING",
}
const TICKET_STATUS_MAP: Record<string, TicketStatus> = {
  OPEN: "Open",
  IN_PROGRESS: "In Progress",
  RESOLVED: "Resolved",
  CLOSED: "Closed",
}
const TICKET_STATUS_REVERSE_MAP: Record<TicketStatus, string> = {
  Open: "OPEN",
  "In Progress": "IN_PROGRESS",
  Resolved: "RESOLVED",
  Closed: "CLOSED",
}
const TICKET_PRIORITY_MAP: Record<string, TicketPriority> = {
  LOW: "Low",
  MEDIUM: "Medium",
  HIGH: "High",
}
const TICKET_PRIORITY_REVERSE_MAP: Record<TicketPriority, string> = {
  Low: "LOW",
  Medium: "MEDIUM",
  High: "HIGH",
}

// ---------------------------------------------------------------------
// Admin dashboard
// ---------------------------------------------------------------------

interface ApiAdminDashboard {
  total_customers: number
  active_customers: number
  total_cards: number
  activated_cards: number
  total_orders: number
  pending_orders: number
  total_revenue: number
  todays_revenue: number
  customer_trend: number
  order_trend: number
  revenue_trend: number
  card_trend: number
  recent_orders: { order_number?: string; id: number; customer_name: string; total: number; status: string; date: string }[]
}

export interface AdminDashboardStats {
  totalCustomers: number
  activeCustomers: number
  totalCards: number
  activatedCards: number
  totalOrders: number
  pendingOrders: number
  totalRevenue: number
  todaysRevenue: number
  customerTrend: number
  orderTrend: number
  revenueTrend: number
  cardTrend: number
  recentOrders: { orderNumber?: string; id: string; customerName: string; total: number; status: OrderStatus; date: string }[]
}

export const adminDashboardApi = {
  get: async (): Promise<AdminDashboardStats> => {
    const d = await request<ApiAdminDashboard>("/admin/dashboard/")
    return {
      totalCustomers: d.total_customers,
      activeCustomers: d.active_customers,
      totalCards: d.total_cards,
      activatedCards: d.activated_cards,
      totalOrders: d.total_orders,
      pendingOrders: d.pending_orders,
      totalRevenue: d.total_revenue,
      todaysRevenue: d.todays_revenue,
      customerTrend: d.customer_trend,
      orderTrend: d.order_trend,
      revenueTrend: d.revenue_trend,
      cardTrend: d.card_trend,
      recentOrders: d.recent_orders.map((o) => ({
        orderNumber: o.order_number,
        id: String(o.id),
        customerName: o.customer_name,
        total: o.total,
        status: ORDER_STATUS_MAP[o.status] ?? "Pending",
        date: o.date,
      })),
    }
  },
}

// ---------------------------------------------------------------------
// Admin orders
// ---------------------------------------------------------------------

interface ApiAdminOrderItem {
  repeat_source_id?: number | null
  previous_order?: string | null
  existing_profile_id?: number | null
  purchase_configuration?: Order["items"][number]["purchaseConfiguration"]
  profile_configuration?: "INDIVIDUAL" | "SHARED"
  product_id: string
  name: string
  card_type: string
  color: string
  qty: number
  price: string
}
interface ApiOrderRecipient {
  repeat_source_id?: number | null
  previous_order?: string | null
  profile_configuration?: "INDIVIDUAL" | "SHARED"
  id: number
  name: string
  email: string
  phone?: string | null
  card_type?: string
  assigned_card_id?: number | null
  assigned_card_uid?: string | null
  assigned_card_serial?: string | null
  assigned_card_status?: string | null
  activation_status?: string
  profile_username?: string | null
  user_id?: number | null
  profile_id?: number | null
  onboarding_id?: number | null
  invitation_status?: string
  invitation_sent_at?: string | null
  created_at?: string | null
  account_status?: AccountStatus
  account_status_display?: string
  email_delivery_status?: EmailDeliveryStatus
  email_delivery_status_display?: string
  email_delivery_verified?: boolean
}

export interface ApiAdminOrder {
  replacement?: Order["replacement"]
  id: number
  order_number: string | null
  customer_id: number
  customer_name: string
  customer_email: string
  customer_phone: string
  purchase_configuration?: PurchaseConfiguration
  configuration_targets?: OrderConfigurationTarget[]
  items: ApiAdminOrderItem[]
  recipients?: ApiOrderRecipient[]
  amount: string
  shipping: string
  total: string
  payment_method: string
  payment_status: string
  status: string
  address: Address
  tracking: { label: string; date: string | null; done: boolean }[]
  assigned_card_id: number | null
  placed_at: string
  // Admin order API only.
  payment_status_display?: string
  delivery?: {
    full_name: string
    phone: string
    email: string
    address_line1: string
    address_line2: string
    landmark: string
    locality: string
    city: string
    district: string
    state: string
    pincode: string
    country: string
  }
  account?: {
    status: OrderAccount["status"]
    status_display: string
    onboarding_id: number | null
    created_from_order: boolean
    email_attempts?: number
    email_last_error?: string
    email_sent_at?: string | null
    password_set_at?: string | null
    email_delivery_status?: EmailDeliveryStatus
    email_delivery_status_display?: string
    email_delivery_verified?: boolean
  }
}

const RECIPIENT_INVITATION_STATUS_LABELS: Record<string, string> = {
  PENDING: "Pending",
  SENT: "Sent",
  ACCEPTED: "Accepted",
  EXPIRED: "Expired",
  FAILED: "Failed",
}

// Exported so customer-facing code (pages/customer/Orders.tsx) can reuse
// this exact same adapter on its own ApiOrder objects — that interface is
// field-for-field identical to ApiAdminOrder (both come from the same
// backend OrderSerializer/AdminOrderSerializer shape), so this one function
// already works for both without needing a second, duplicate adapter.
export function toFrontendOrder(o: ApiAdminOrder): Order {
  return {
    id: String(o.id),
    orderNumber: o.order_number,
    replacement: o.replacement,
    customerId: String(o.customer_id),
    customerName: o.customer_name,
    customerEmail: o.customer_email,
    customerPhone: o.customer_phone,
    purchaseConfiguration: o.purchase_configuration,
    configurationTargets: o.configuration_targets,
    items: o.items.map((it) => ({
      productId: it.product_id,
      repeatSourceId: it.repeat_source_id, previousOrder: it.previous_order,
      existingProfileId: it.existing_profile_id,
      purchaseConfiguration: it.purchase_configuration,
      profileConfiguration: it.profile_configuration ?? "INDIVIDUAL",
      name: it.name,
      cardType: CARD_TYPE_MAP[it.card_type] ?? "Custom",
      color: it.color,
      qty: it.qty,
      price: Number(it.price),
    })),
    recipients: (o.recipients ?? []).map((recipient) => ({
      id: String(recipient.id),
      name: recipient.name,
      repeatSourceId: recipient.repeat_source_id, previousOrder: recipient.previous_order,
      profileConfiguration: recipient.profile_configuration ?? "INDIVIDUAL",
      email: recipient.email,
      phone: recipient.phone ?? "",
      cardType: recipient.card_type ? CARD_TYPE_MAP[recipient.card_type] : undefined,
      assignedCardId: recipient.assigned_card_id == null ? null : String(recipient.assigned_card_id),
      assignedCardUid: recipient.assigned_card_uid ?? null,
      assignedCardSerial: recipient.assigned_card_serial ?? null,
      assignedCardStatus: recipient.assigned_card_status ?? null,
      activationStatus: recipient.activation_status ?? "UNASSIGNED",
      profileUsername: recipient.profile_username ?? null,
      userId: recipient.user_id ?? null,
      profileId: recipient.profile_id ?? null,
      onboardingId: recipient.onboarding_id ?? null,
      invitationStatus:
        RECIPIENT_INVITATION_STATUS_LABELS[recipient.invitation_status ?? "PENDING"] ??
        recipient.invitation_status ??
        "Pending",
      invitationSentAt: recipient.invitation_sent_at ?? null,
      createdAt: recipient.created_at ?? null,
      accountStatus: recipient.account_status ?? undefined,
      accountStatusLabel: recipient.account_status_display ?? undefined,
      emailDeliveryStatus: recipient.email_delivery_status,
      emailDeliveryStatusLabel: recipient.email_delivery_status_display,
      emailDeliveryVerified: recipient.email_delivery_verified,
    })),
    amount: Number(o.amount),
    shipping: Number(o.shipping),
    total: Number(o.total),
    paymentMethod: PAYMENT_METHOD_MAP[o.payment_method] ?? "UPI",
    paymentStatus: PAYMENT_STATUS_MAP[o.payment_status] ?? "Pending",
    status: ORDER_STATUS_MAP[o.status] ?? "Pending",
    date: o.placed_at,
    address: o.address,
    tracking: o.tracking as TrackingStep[],
    assignedCardId: o.assigned_card_id !== null ? String(o.assigned_card_id) : null,
    paymentStatusLabel: o.payment_status_display,
    delivery: o.delivery && {
      fullName: o.delivery.full_name,
      phone: o.delivery.phone,
      email: o.delivery.email,
      addressLine1: o.delivery.address_line1,
      addressLine2: o.delivery.address_line2,
      landmark: o.delivery.landmark,
      locality: o.delivery.locality,
      city: o.delivery.city,
      district: o.delivery.district,
      state: o.delivery.state,
      pincode: o.delivery.pincode,
      country: o.delivery.country,
    },
    account: o.account && {
      status: o.account.status,
      statusLabel: o.account.status_display,
      onboardingId: o.account.onboarding_id,
      createdFromOrder: o.account.created_from_order,
      emailAttempts: o.account.email_attempts,
      emailLastError: o.account.email_last_error,
      emailSentAt: o.account.email_sent_at ?? null,
      emailDeliveryStatus: o.account.email_delivery_status,
      emailDeliveryStatusLabel: o.account.email_delivery_status_display,
      emailDeliveryVerified: o.account.email_delivery_verified,
      passwordSetAt: o.account.password_set_at ?? null,
    },
  }
}

export interface AdminOrderPage {
  data: Order[]
  count: number
  page: number
  numPages: number
}

export const adminOrderApi = {
  list: async (params: { page?: number; search?: string; status?: OrderStatus | "All"; configuration?: PurchaseConfiguration | "All" }): Promise<AdminOrderPage> => {
    const qs = new URLSearchParams()
    if (params.page) qs.set("page", String(params.page))
    if (params.search) qs.set("search", params.search)
    if (params.status && params.status !== "All") qs.set("status", ORDER_STATUS_REVERSE_MAP[params.status])
    if (params.configuration && params.configuration !== "All") qs.set("configuration", params.configuration)
    const envelope = await rawRequest<ApiAdminOrder[]>(`/admin/orders/?${qs.toString()}`)
    return {
      data: (envelope.data ?? []).map(toFrontendOrder),
      count: envelope.pagination?.count ?? 0,
      page: envelope.pagination?.page ?? 1,
      numPages: envelope.pagination?.num_pages ?? 1,
    }
  },

  get: async (id: string): Promise<Order> => toFrontendOrder(await request<ApiAdminOrder>(`/admin/orders/${id}/`)),

  // Resolves with the server's message too — moving a paid order to
  // Processing reports whether the customer's activation email was sent.
  updateStatus: async (id: string, status: OrderStatus): Promise<{ order: Order; message: string }> => {
    const envelope = await requestRaw<ApiAdminOrder>(`/admin/orders/${id}/status/`, {
      method: "POST",
      body: { status: ORDER_STATUS_REVERSE_MAP[status] },
    })
    return { order: toFrontendOrder(envelope.data as ApiAdminOrder), message: envelope.message ?? "" }
  },

  assignCard: async (id: string, cardId: string, recipientId?: string | number): Promise<Order> =>
    toFrontendOrder(
      await request<ApiAdminOrder>(`/admin/orders/${id}/assign-card/`, {
        method: "POST",
        body: { card_id: Number(cardId), ...(recipientId == null ? {} : { recipient_id: Number(recipientId) }) },
      }),
    ),
}

// ---------------------------------------------------------------------
// Admin support tickets
// ---------------------------------------------------------------------

interface ApiAdminTicketMessage {
  id: number
  sender: "CUSTOMER" | "SUPPORT"
  text: string
  created_at: string
}
interface ApiAdminTicket {
  id: number
  customer_id: number
  customer_name: string
  customer_email: string
  subject: string
  description: string
  priority: string
  status: string
  messages: ApiAdminTicketMessage[]
  created_at: string
  updated_at: string
}

function toFrontendTicket(t: ApiAdminTicket): SupportTicket {
  return {
    id: String(t.id),
    customerId: String(t.customer_id),
    customerName: t.customer_name,
    subject: t.subject,
    description: t.description,
    priority: TICKET_PRIORITY_MAP[t.priority] ?? "Medium",
    status: TICKET_STATUS_MAP[t.status] ?? "Open",
    createdOn: t.created_at,
    updatedOn: t.updated_at,
    messages: t.messages.map((m) => ({
      from: m.sender === "SUPPORT" ? "support" : "customer",
      text: m.text,
      date: m.created_at,
    })),
  }
}

export interface AdminTicketPage {
  data: SupportTicket[]
  count: number
  page: number
  numPages: number
}

export const adminSupportApi = {
  list: async (params: {
    page?: number
    search?: string
    status?: TicketStatus | "All"
    priority?: TicketPriority | "All"
  }): Promise<AdminTicketPage> => {
    const qs = new URLSearchParams()
    if (params.page) qs.set("page", String(params.page))
    if (params.search) qs.set("search", params.search)
    if (params.status && params.status !== "All") qs.set("status", TICKET_STATUS_REVERSE_MAP[params.status])
    if (params.priority && params.priority !== "All") qs.set("priority", TICKET_PRIORITY_REVERSE_MAP[params.priority])
    const envelope = await rawRequest<ApiAdminTicket[]>(`/admin/support/?${qs.toString()}`)
    return {
      data: (envelope.data ?? []).map(toFrontendTicket),
      count: envelope.pagination?.count ?? 0,
      page: envelope.pagination?.page ?? 1,
      numPages: envelope.pagination?.num_pages ?? 1,
    }
  },

  create: async (values: { customerEmail: string; subject: string; description: string; priority?: TicketPriority }) =>
    toFrontendTicket(
      await request<ApiAdminTicket>("/admin/support/", {
        method: "POST",
        body: {
          customer_email: values.customerEmail,
          subject: values.subject,
          description: values.description,
          priority: values.priority ? TICKET_PRIORITY_REVERSE_MAP[values.priority] : undefined,
        },
      }),
    ),

  updateStatus: async (id: string, status: TicketStatus): Promise<SupportTicket> =>
    toFrontendTicket(
      await request<ApiAdminTicket>(`/admin/support/${id}/status/`, {
        method: "POST",
        body: { status: TICKET_STATUS_REVERSE_MAP[status] },
      }),
    ),

  addMessage: async (id: string, text: string): Promise<SupportTicket> =>
    toFrontendTicket(
      await request<ApiAdminTicket>(`/admin/support/${id}/messages/`, { method: "POST", body: { text } }),
    ),
}

// ---------------------------------------------------------------------
// Admin transactions
// ---------------------------------------------------------------------

interface ApiAdminTransaction {
  order_number?: string
  id: number
  order_id: number
  customer_id: number
  customer_name: string
  amount: string
  method: string
  status: string
  created_at: string
}

function toFrontendTransaction(t: ApiAdminTransaction): Transaction {
  return {
    id: String(t.id),
    orderId: String(t.order_id),
    orderNumber: t.order_number,
    customerId: String(t.customer_id),
    customerName: t.customer_name,
    amount: Number(t.amount),
    method: PAYMENT_METHOD_MAP[t.method] ?? "UPI",
    status: PAYMENT_STATUS_MAP[t.status] ?? "Pending",
    date: t.created_at,
  }
}

export interface AdminTransactionPage {
  data: Transaction[]
  count: number
  page: number
  numPages: number
}

export interface AdminTransactionSummary {
  totalRevenue: number
  totalRefunded: number
  successfulCount: number
  failedCount: number
}

interface ApiAdminTransactionSummary {
  total_revenue: number
  total_refunded: number
  successful_count: number
  failed_count: number
}

function transactionListParams(params: {
  search?: string
  method?: PaymentMethod | "All"
  status?: PaymentStatus | "All"
}): URLSearchParams {
  const qs = new URLSearchParams()
  if (params.search) qs.set("search", params.search)
  if (params.method && params.method !== "All") qs.set("method", PAYMENT_METHOD_REVERSE_MAP[params.method])
  if (params.status && params.status !== "All") qs.set("status", PAYMENT_STATUS_REVERSE_MAP[params.status])
  return qs
}

export const adminTransactionApi = {
  list: async (params: {
    page?: number
    search?: string
    method?: PaymentMethod | "All"
    status?: PaymentStatus | "All"
  }): Promise<AdminTransactionPage> => {
    const qs = transactionListParams(params)
    if (params.page) qs.set("page", String(params.page))
    const envelope = await rawRequest<ApiAdminTransaction[]>(`/admin/transactions/?${qs.toString()}`)
    return {
      data: (envelope.data ?? []).map(toFrontendTransaction),
      count: envelope.pagination?.count ?? 0,
      page: envelope.pagination?.page ?? 1,
      numPages: envelope.pagination?.num_pages ?? 1,
    }
  },

  // True platform-wide (or filtered) aggregate — unlike `list`, which only
  // ever returns one page of rows, this reflects every matching transaction
  // in the database, computed server-side.
  summary: async (params: {
    search?: string
    method?: PaymentMethod | "All"
    status?: PaymentStatus | "All"
  }): Promise<AdminTransactionSummary> => {
    const qs = transactionListParams(params)
    const query = qs.toString()
    const d = await request<ApiAdminTransactionSummary>(`/admin/transactions/summary/${query ? `?${query}` : ""}`)
    return {
      totalRevenue: Number(d.total_revenue),
      totalRefunded: Number(d.total_refunded),
      successfulCount: d.successful_count,
      failedCount: d.failed_count,
    }
  },
}

// ---------------------------------------------------------------------
// Admin reports (unpaginated, plain arrays)
// ---------------------------------------------------------------------

export interface SalesReportRow {
  orderId: string
  customer: string
  amount: number
  shipping: number
  total: number
  paymentStatus: PaymentStatus
  orderStatus: OrderStatus
  date: string
}
export interface TapAnalyticsReportRow {
  customerId: string
  customerName: string
  taps: number
  qrScans: number
  profileViews: number
}
export interface CustomerReportRow {
  id: string
  name: string
  email: string
  phone: string
  status: "Active" | "Inactive"
  totalOrders: number
  totalSpent: number
  totalTaps: number
  joinedOn: string
}
export interface OrderReportRow {
  orderId: string
  customer: string
  items: number
  total: number
  status: OrderStatus
  paymentMethod: PaymentMethod
  date: string
}

export const adminReportApi = {
  sales: async (): Promise<SalesReportRow[]> => {
    const rows = await request<
      { order_id: number; order_number?: string; customer: string; amount: string; shipping: string; total: string; payment_status: string; order_status: string; date: string }[]
    >("/admin/reports/sales/")
    return rows.map((r) => ({
      orderId: r.order_number ?? String(r.order_id),
      customer: r.customer,
      amount: Number(r.amount),
      shipping: Number(r.shipping),
      total: Number(r.total),
      paymentStatus: PAYMENT_STATUS_MAP[r.payment_status] ?? "Pending",
      orderStatus: ORDER_STATUS_MAP[r.order_status] ?? "Pending",
      date: r.date,
    }))
  },

  tapAnalytics: async (): Promise<TapAnalyticsReportRow[]> => {
    const rows = await request<
      { customer_id: number; customer_name: string; taps: number; qr_scans: number; profile_views: number }[]
    >("/admin/reports/tap-analytics/")
    return rows.map((r) => ({
      customerId: String(r.customer_id),
      customerName: r.customer_name,
      taps: r.taps,
      qrScans: r.qr_scans,
      profileViews: r.profile_views,
    }))
  },

  customers: async (): Promise<CustomerReportRow[]> => {
    const rows = await request<
      { id: number; name: string; email: string; phone: string; status: "Active" | "Inactive"; total_orders: number; total_spent: number; total_taps: number; joined_on: string }[]
    >("/admin/reports/customers/")
    return rows.map((r) => ({
      id: String(r.id),
      name: r.name,
      email: r.email,
      phone: r.phone,
      status: r.status,
      totalOrders: r.total_orders,
      totalSpent: r.total_spent,
      totalTaps: r.total_taps,
      joinedOn: r.joined_on,
    }))
  },

  orders: async (): Promise<OrderReportRow[]> => {
    const rows = await request<
      { order_id: number; order_number?: string; customer: string; items: number; total: string; status: string; payment_method: string; date: string }[]
    >("/admin/reports/orders/")
    return rows.map((r) => ({
      orderId: r.order_number ?? String(r.order_id),
      customer: r.customer,
      items: r.items,
      total: Number(r.total),
      status: ORDER_STATUS_MAP[r.status] ?? "Pending",
      paymentMethod: PAYMENT_METHOD_MAP[r.payment_method] ?? "UPI",
      date: r.date,
    }))
  },
}

// ---------------------------------------------------------------------
// Report generation history — real, persisted "Recent Reports" list.
// ---------------------------------------------------------------------

export type ReportType = "Sales Report" | "Tap Analytics" | "Customer Report" | "Order Report"

const REPORT_TYPE_REVERSE_MAP: Record<ReportType, string> = {
  "Sales Report": "SALES",
  "Tap Analytics": "TAP_ANALYTICS",
  "Customer Report": "CUSTOMERS",
  "Order Report": "ORDERS",
}
const REPORT_TYPE_MAP: Record<string, ReportType> = {
  SALES: "Sales Report",
  TAP_ANALYTICS: "Tap Analytics",
  CUSTOMERS: "Customer Report",
  ORDERS: "Order Report",
}

export interface GeneratedReportEntry {
  id: string
  type: ReportType
  generatedByName: string
  rowCount: number
  generatedOn: string
}

interface ApiGeneratedReport {
  id: number
  report_type: string
  generated_by_name: string
  row_count: number
  created_at: string
}

function toFrontendGeneratedReport(r: ApiGeneratedReport): GeneratedReportEntry {
  return {
    id: String(r.id),
    type: REPORT_TYPE_MAP[r.report_type] ?? "Sales Report",
    generatedByName: r.generated_by_name,
    rowCount: r.row_count,
    generatedOn: r.created_at,
  }
}

export const adminReportHistoryApi = {
  list: async (): Promise<GeneratedReportEntry[]> => {
    const envelope = await rawRequest<ApiGeneratedReport[]>("/admin/reports/history/?page_size=20")
    return (envelope.data ?? []).map(toFrontendGeneratedReport)
  },

  record: async (type: ReportType, rowCount: number): Promise<GeneratedReportEntry> =>
    toFrontendGeneratedReport(
      await request<ApiGeneratedReport>("/admin/reports/history/", {
        method: "POST",
        body: { report_type: REPORT_TYPE_REVERSE_MAP[type], row_count: rowCount },
      }),
    ),
}

// ---------------------------------------------------------------------
// Admin analytics summary
// ---------------------------------------------------------------------

export interface AdminAnalyticsSummary {
  rangeDays: number
  totalTaps: number
  qrScans: number
  profileViews: number
  contactSaves: number
  shares: number
  uniqueVisitors: number
  byDay: { date: string; count: number }[]
  byDevice: { device: string; count: number }[]
  topLocations: { location: string; count: number }[]
}

// ---------------------------------------------------------------------
// Admin announcements — System Messages (Customer Dashboard) and
// promotional offers/banners (Public Website), unified into one model.
// Publishing one fans out to every targeted customer's notification bell
// on the backend (still gated per-customer by their own
// notify_system_messages preference) and/or the public marketing site —
// see admin_api/announcements and
// customer_management.customer_notifications.services.
// ---------------------------------------------------------------------

export type AnnouncementType =
  | "GENERAL"
  | "FESTIVAL"
  | "OFFER"
  | "PRODUCT"
  | "IMPORTANT"
  | "MAINTENANCE"
  | "FEATURE"

export type AnnouncementDisplayLocation = "CUSTOMER" | "PUBLIC" | "BOTH"

export type AnnouncementEffectiveStatus = "draft" | "scheduled" | "active" | "expired" | "disabled"

export type AnnouncementDiscountType = "PERCENTAGE" | "FIXED"

export interface ApiAnnouncement {
  id: number
  title: string
  message: string
  announcement_type: AnnouncementType
  display_location: AnnouncementDisplayLocation
  is_published: boolean
  status: AnnouncementEffectiveStatus
  start_at: string | null
  end_at: string | null
  offer_title: string
  discount_type: AnnouncementDiscountType
  discount_percentage: number | null
  discount_amount: string | null
  promo_code: string
  automatic_apply: boolean
  applies_to_all_products: boolean
  applicable_card_types: string
  first_order_only: boolean
  cta_text: string
  cta_link: string
  created_by_name: string | null
  recipient_count: number
  created_at: string
  updated_at: string
}

export interface AnnouncementFormPayload {
  title: string
  message: string
  announcement_type: AnnouncementType
  display_location: AnnouncementDisplayLocation
  is_published?: boolean
  start_at?: string | null
  end_at?: string | null
  offer_title?: string
  discount_type?: AnnouncementDiscountType
  discount_percentage?: number | null
  discount_amount?: number | string | null
  promo_code?: string
  automatic_apply?: boolean
  applies_to_all_products?: boolean
  applicable_card_types?: string
  first_order_only?: boolean
  cta_text?: string
  cta_link?: string
}

export const adminAnnouncementApi = {
  list: (params: { page?: number; type?: AnnouncementType; displayLocation?: AnnouncementDisplayLocation } = {}) => {
    const qs = new URLSearchParams()
    qs.set("page", String(params.page ?? 1))
    if (params.type) qs.set("type", params.type)
    if (params.displayLocation) qs.set("display_location", params.displayLocation)
    return requestPaginated<ApiAnnouncement>(`/admin/announcements/?${qs.toString()}`)
  },
  create: (payload: AnnouncementFormPayload) =>
    request<ApiAnnouncement>("/admin/announcements/", { method: "POST", body: payload }),
  update: (id: number, payload: Partial<AnnouncementFormPayload>) =>
    request<ApiAnnouncement>(`/admin/announcements/${id}/`, { method: "PATCH", body: payload }),
  remove: (id: number) => request<null>(`/admin/announcements/${id}/`, { method: "DELETE" }),
  publish: (id: number) =>
    request<ApiAnnouncement>(`/admin/announcements/${id}/publish/`, { method: "POST" }),
  unpublish: (id: number) =>
    request<ApiAnnouncement>(`/admin/announcements/${id}/unpublish/`, { method: "POST" }),
}

// Public, unauthenticated — the marketing site's offer/announcement
// banners. Already scoped server-side to published + currently within its
// start/end window + targeted at Public/Both (see PublicAnnouncementSerializer).
export interface ApiPublicAnnouncement {
  id: number
  title: string
  message: string
  announcement_type: AnnouncementType
  offer_title: string
  discount_type: AnnouncementDiscountType
  discount_percentage: number | null
  discount_amount: string | null
  promo_code: string
  cta_text: string
  cta_link: string
  start_at: string | null
  end_at: string | null
}

export const publicAnnouncementsApi = {
  list: () => request<ApiPublicAnnouncement[]>("/announcements/public/", { auth: false }),
}

export const adminAnalyticsApi = {
  summary: async (params: { range?: number; customerId?: string } = {}): Promise<AdminAnalyticsSummary> => {
    const qs = new URLSearchParams()
    if (params.range) qs.set("range", String(params.range))
    if (params.customerId) qs.set("customer_id", params.customerId)
    const query = qs.toString()
    const d = await request<{
      range_days: number
      total_taps: number
      qr_scans: number
      profile_views: number
      contact_saves: number
      shares: number
      unique_visitors: number
      by_day: { date: string; count: number }[]
      by_device: { device: string; count: number }[]
      top_locations: { location: string; count: number }[]
    }>(`/admin/analytics/summary/${query ? `?${query}` : ""}`)
    return {
      rangeDays: d.range_days,
      totalTaps: d.total_taps,
      qrScans: d.qr_scans,
      profileViews: d.profile_views,
      contactSaves: d.contact_saves,
      shares: d.shares,
      uniqueVisitors: d.unique_visitors,
      byDay: d.by_day,
      byDevice: d.by_device,
      topLocations: d.top_locations,
    }
  },
}

// ---------------------------------------------------------------------
// Admin digital profiles (admin_api.profiles — distinct from
// adminCustomerApi, which lists the User/Customer directory)
// ---------------------------------------------------------------------

interface ApiAdminProfile {
  id: number
  full_name: string
  username: string
  designation: string
  company: string
  email: string
  phone: string
  bio: string
  avatar: string
  profile_link: string
  status: "ACTIVE" | "SUSPENDED"
  social_links: ApiSocialLink[]
  created_at: string
  fulfilment?: ProfileFulfilment
}

function toFrontendAdminProfile(p: ApiAdminProfile): AdminManagedProfile {
  return {
    profileUrl: p.fulfilment?.public_url,
    fulfilment: p.fulfilment,
    id: String(p.id),
    customerId: String(p.id),
    username: p.username,
    fullName: p.full_name,
    designation: p.designation,
    company: p.company,
    email: p.email,
    phone: p.phone,
    alternatePhone: "",
    website: "",
    address: "",
    city: "",
    state: "",
    country: "",
    googleMapsUrl: "",
    bio: p.bio,
    avatar: p.avatar,
    coverImage: null,
    status: p.status === "ACTIVE" ? "Active" : "Suspended",
    createdOn: p.created_at,
    // Admin's profile surface doesn't expose template selection (this
    // feature is customer-facing only, in /qr-code) — default is safe here.
    selectedTemplate: "classic",
    luxuryTheme: "black",
    futureTheme: "green",
    impactTheme: "red",
    glassTheme: "blue",
    socialLinks: p.social_links
      .slice()
      .sort((a, b) => a.display_order - b.display_order)
      .map((l) => ({ platform: l.platform, url: l.url, enabled: l.enabled, order: l.display_order })),
    customLinks: [],
    customFields: [],
    services: [],
  }
}

export interface AdminProfilePage {
  data: AdminManagedProfile[]
  count: number
  page: number
  numPages: number
}

export const adminProfileApi = {
  detail: async (id: string): Promise<AdminManagedProfile> =>
    toFrontendAdminProfile(await request<ApiAdminProfile>(`/admin/profiles/${id}/`, { area: "admin" })),
  list: async (params: { page?: number; search?: string }): Promise<AdminProfilePage> => {
    const qs = new URLSearchParams()
    if (params.page) qs.set("page", String(params.page))
    if (params.search) qs.set("search", params.search)
    qs.set("page_size", "10")
    const envelope = await rawRequest<ApiAdminProfile[]>(`/admin/profiles/?${qs.toString()}`)
    return {
      data: (envelope.data ?? []).map(toFrontendAdminProfile),
      count: envelope.pagination?.count ?? 0,
      page: envelope.pagination?.page ?? 1,
      numPages: envelope.pagination?.num_pages ?? 1,
    }
  },

  create: async (userId: string): Promise<Profile> =>
    toFrontendAdminProfile(await request<ApiAdminProfile>("/admin/profiles/", { method: "POST", body: { user_id: Number(userId) } })),

  update: async (
    id: string,
    patch: { fullName?: string; email?: string; designation?: string; company?: string; phone?: string; bio?: string },
  ): Promise<Profile> => {
    const body: Record<string, unknown> = {}
    if (patch.fullName !== undefined) body.full_name = patch.fullName
    if (patch.email !== undefined) body.email = patch.email
    if (patch.designation !== undefined) body.designation = patch.designation
    if (patch.company !== undefined) body.company = patch.company
    if (patch.phone !== undefined) body.phone = patch.phone
    if (patch.bio !== undefined) body.bio = patch.bio
    return toFrontendAdminProfile(await request<ApiAdminProfile>(`/admin/profiles/${id}/`, { method: "PATCH", body }))
  },

  activate: async (id: string): Promise<Profile> =>
    toFrontendAdminProfile(await request<ApiAdminProfile>(`/admin/profiles/${id}/activate/`, { method: "POST" })),

  suspend: async (id: string): Promise<Profile> =>
    toFrontendAdminProfile(await request<ApiAdminProfile>(`/admin/profiles/${id}/suspend/`, { method: "POST" })),
}

// ---------------------------------------------------------------------
// QR code
// ---------------------------------------------------------------------

export interface ApiQrCode {
  id: number
  image: string
  target_url: string
  created_at: string
  updated_at: string
}

export const qrApi = {
  get: async (): Promise<ApiQrCode | null> => {
    try {
      return await request<ApiQrCode>("/customer/qr/")
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) return null
      throw err
    }
  },
  generate: () => request<ApiQrCode>("/customer/qr/generate/", { method: "POST" }),
  regenerate: () => request<ApiQrCode>("/customer/qr/regenerate/", { method: "POST" }),
  /** Fetches the existing QR, generating one on first use. */
  getOrCreate: async (): Promise<ApiQrCode> => (await qrApi.get()) ?? qrApi.generate(),
}

// ---------------------------------------------------------------------
// Analytics
// ---------------------------------------------------------------------

export interface ApiAnalyticsEvent {
  id: number
  event_type: "PROFILE_VIEW" | "NFC_TAP" | "QR_SCAN" | "SOCIAL_CLICK"
  device: string
  ip_address: string | null
  source: string
  metadata: string
  created_at: string
}

interface PeriodBreakdown {
  today: number
  week: number
  month: number
  year: number
}

export interface ApiAnalyticsSummary {
  profile_views: PeriodBreakdown
  nfc_taps: PeriodBreakdown
  qr_scans: PeriodBreakdown
  social_clicks: PeriodBreakdown
  totals: { profile_views: number; nfc_taps: number; qr_scans: number; social_clicks: number }
}

export interface ApiAnalyticsOverview {
  totals: ApiAnalyticsSummary["totals"]
  recent: ApiAnalyticsEvent[]
}

export const analyticsApi = {
  getOverview: () => request<ApiAnalyticsOverview>("/customer/analytics/"),
  getSummary: () => request<ApiAnalyticsSummary>("/customer/analytics/summary/"),
  getViews: (page = 1, pageSize = 100) =>
    requestPaginated<ApiAnalyticsEvent>(`/customer/analytics/views/?page=${page}&page_size=${pageSize}`),
  getTaps: (page = 1, pageSize = 100) =>
    requestPaginated<ApiAnalyticsEvent>(`/customer/analytics/taps/?page=${page}&page_size=${pageSize}`),
  getScans: (page = 1, pageSize = 100) =>
    requestPaginated<ApiAnalyticsEvent>(`/customer/analytics/scans/?page=${page}&page_size=${pageSize}`),

  /** Fire-and-forget: records a visitor's click on a social link of
   * `username`'s public profile. Sent as a beacon (form-encoded, so no CORS
   * preflight) so it survives the page navigating away and never delays
   * opening the link. Failures are ignored — analytics must never break
   * the profile. */
  trackSocialClick: (username: string, platform: SocialPlatform) => {
    const url = `${API_BASE_URL}/customer/analytics/track/social-click/`
    const body = new URLSearchParams({ username, platform })
    try {
      if (navigator.sendBeacon?.(url, body)) return
    } catch {
      // fall through to fetch
    }
    fetch(url, { method: "POST", body, keepalive: true }).catch(() => {})
  },
}

// ---------------------------------------------------------------------
// Orders — reads/writes the same `orders.Order` model admin_api.orders/
// .dashboard/.transactions/.reports already use (backend orders/views.py
// CustomerOrderListCreateView), so an order placed here is immediately
// visible to admin. Shape matches backend/orders/serializers.py's
// OrderSerializer directly (no adapter layer) — there is no order_number
// field on this model, `id` is the only identifier, and no discount field
// either (a cart coupon still reduces what Checkout.tsx *displays*, but
// isn't sent to or recorded by the backend — see Checkout.tsx).
// ---------------------------------------------------------------------

export interface ApiOrderItem {
  repeat_source_id?: number | null
  previous_order?: string | null
  profile_configuration?: "INDIVIDUAL" | "SHARED"
  product_id: string
  name: string
  card_type: string
  color: string
  qty: number
  price: string
}
export interface ApiOrderTrackingStep {
  label: string
  date: string | null
  done: boolean
}
export interface ApiOrderAddress {
  line1: string
  city: string
  state: string
  pincode: string
  country: string
}
export interface ApiOrder {
  replacement?: Order["replacement"]
  id: number
  order_number: string | null
  customer_id: number
  customer_name: string
  customer_email: string
  customer_phone: string
  items: ApiOrderItem[]
  recipients?: ApiOrderRecipient[]
  amount: string
  shipping: string
  total: string
  payment_method: string
  payment_status: string
  status: string
  address: ApiOrderAddress
  tracking: ApiOrderTrackingStep[]
  // Opaque per-order credential for the anonymous Track Order page — see
  // orders/models.py's Order.tracking_token and PublicOrderTrackingView.
  // Only ever visible here, to the order's own authenticated owner.
  tracking_token: string
  assigned_card_id: number | null
  placed_at: string
}

// Matches backend/orders/serializers.py's CustomerOrderCreateSerializer.
// `address_id` selects one of the customer's own saved CustomerAddress rows
// (see customerAddressApi below) — the backend copies its fields into the
// new order's shipping_* snapshot columns exactly once at creation time.
export interface CreateOrderPayload {
  existing_profile_purchase?: ExistingProfilePurchase
  purchaser_contact?: { full_name: string; phone: string }
  idempotency_key?: string
  items: { product_id: string; name: string; card_type: string; color: string; qty: number; price: number }[]
  recipients?: CheckoutRecipient[]
  shipping?: number
  payment_method: "UPI" | "CARD" | "NET_BANKING" | "RAZORPAY" | "COD"
  address_id: number
}

// Anonymous, public-website Track Order lookup — a deliberately trimmed
// view of the same real Order row ApiOrder above represents (no customer
// name/email/phone/items/address; see orders/serializers.py's
// PublicOrderTrackingSerializer for exactly what's excluded and why).
export interface ApiPublicOrderTracking {
  order_number: string
  status: string
  tracking: ApiOrderTrackingStep[]
  placed_at: string
  updated_at: string
}

export const ordersApi = {
  list: (page = 1) => requestPaginated<ApiOrder>(`/customer/orders/?page=${page}&page_size=100`),
  create: (payload: CreateOrderPayload) => request<ApiOrder>("/customer/orders/", { method: "POST", body: payload }),
  getById: (id: number | string) => request<ApiOrder>(`/customer/orders/${id}/`),

  // `orderQuery` accepts either a bare id ("13") or the "ORD000013" format
  // shown on the payment-success page — the backend strips non-digits
  // either way, so both resolve to the same real order. `token` is the
  // order's own tracking_token (see ApiOrder) — required: the order id
  // alone is a guessable sequential number, not a credential, so the
  // backend 404s without a matching token even if the id is real.
  trackPublic: (orderQuery: string, token: string) =>
    request<ApiPublicOrderTracking>(
      `/customer/orders/track/?order=${encodeURIComponent(orderQuery)}&token=${encodeURIComponent(token)}`,
      { auth: false },
    ),
}

// ---------------------------------------------------------------------
// Public order tracking — GET /api/orders/track/<id>/, unauthenticated.
// Backed by orders.serializers.PublicOrderTrackingSerializer, a
// deliberately narrower response than ApiOrder above: no customer_id,
// email, phone, exact street address line, or assigned_card_id. Used only
// by the public /track-order page, where the visitor hasn't signed in and
// may not even be the order's owner — just someone with the real Order ID.
// ---------------------------------------------------------------------

export interface ApiPublicOrderAddress {
  city: string
  state: string
  pincode: string
  country: string
}
export interface ApiPublicOrder {
  order_number: string
  customer_name: string
  items: ApiOrderItem[]
  amount: string
  shipping: string
  total: string
  payment_status: string
  status: string
  address: ApiPublicOrderAddress
  tracking: ApiOrderTrackingStep[]
  placed_at: string
}

// Adapts the narrower public payload into the same frontend `Order` shape
// OrderTrackingView already renders end to end. The public endpoint has no
// internal numeric id at all (see PublicOrderTrackingSerializer) — its
// order_number *is* the only identifier, so it fills both `id` (the public
// page's own lookup/refresh key) and `orderNumber` (what's displayed).
// payment_method isn't returned publicly either — OrderTrackingView reads
// paymentStatus for its summary card, which every surface does have, so no
// value is guessed here. customerId/email/phone and the exact street
// address line are filled with harmless empty defaults since
// OrderTrackingView never displays any of them.
export function toFrontendPublicOrder(o: ApiPublicOrder): Order {
  return {
    id: o.order_number,
    orderNumber: o.order_number,
    customerId: "",
    customerName: o.customer_name,
    customerEmail: "",
    customerPhone: "",
    items: o.items.map((it) => ({
      productId: it.product_id,
      repeatSourceId: it.repeat_source_id, previousOrder: it.previous_order,
      profileConfiguration: it.profile_configuration ?? "INDIVIDUAL",
      name: it.name,
      cardType: CARD_TYPE_MAP[it.card_type] ?? "Custom",
      color: it.color,
      qty: it.qty,
      price: Number(it.price),
    })),
    amount: Number(o.amount),
    shipping: Number(o.shipping),
    total: Number(o.total),
    paymentMethod: "UPI",
    paymentStatus: PAYMENT_STATUS_MAP[o.payment_status] ?? "Pending",
    status: ORDER_STATUS_MAP[o.status] ?? "Pending",
    date: o.placed_at,
    address: {
      line1: "",
      city: o.address.city,
      state: o.address.state,
      pincode: o.address.pincode,
      country: o.address.country,
    },
    tracking: o.tracking as TrackingStep[],
    assignedCardId: null,
  }
}

export const publicOrderTrackingApi = {
  track: (orderNumber: string, token: string) =>
    request<ApiPublicOrder>(`/orders/track/${encodeURIComponent(orderNumber)}/?token=${encodeURIComponent(token.trim())}`, { auth: false }),
}

// ---------------------------------------------------------------------
// Leads
// ---------------------------------------------------------------------

export interface ApiLead {
  id: number
  name: string
  email: string
  phone: string
  company: string
  message: string
  status: LeadStatus
  created_at: string
}

export type LeadStatus = "NEW" | "CONTACTED" | "CONVERTED"

export interface EnquiryInput {
  username: string
  name: string
  email: string
  phone: string
  message: string
}

export const leadsApi = {
  list: (page = 1, search = "", { pageSize = 10, status = "" }: { pageSize?: number; status?: LeadStatus | "" } = {}) => {
    const qs = new URLSearchParams({ page: String(page), page_size: String(pageSize) })
    if (search) qs.set("search", search)
    if (status) qs.set("status", status)
    return requestPaginated<ApiLead>(`/customer/leads/?${qs.toString()}`)
  },
  // Public — a visitor on someone's profile page, no account.
  submitEnquiry: (body: EnquiryInput) =>
    request<ApiLead>(`/customer/leads/`, { method: "POST", body, auth: false }),
  updateStatus: (id: number, status: LeadStatus) =>
    request<ApiLead>(`/customer/leads/${id}/`, { method: "PATCH", body: { status } }),
}

// ---------------------------------------------------------------------
// Notifications
// ---------------------------------------------------------------------

export interface ApiNotification {
  id: number
  title: string
  message: string
  type: "ORDER_UPDATE" | "NFC_UPDATE" | "PROFILE_VIEW" | "SYSTEM_MESSAGE"
  is_read: boolean
  created_at: string
  // Only non-null when this notification came from a published Announcement
  // (see AdminAnnouncementApi below) — lets the bell render a CTA button
  // for an offer/promo without a second customer-facing endpoint.
  announcement_type: AnnouncementType | null
  cta_text: string
  cta_link: string
}

export const notificationsApi = {
  list: (page = 1, unreadOnly = false) =>
    requestPaginated<ApiNotification>(`/customer/notifications/?page=${page}${unreadOnly ? "&unread_only=true" : ""}`),
  markRead: (payload: { ids?: number[]; all?: boolean }) =>
    request<{ updated: number }>("/customer/notifications/read/", { method: "POST", body: payload }),
  // Deletion is a separate action from read/unread state — never touches
  // the Order/NfcCard/Announcement/etc. the notification was created from,
  // only this row. Backend enforces ownership (customer-notification-detail
  // is scoped to request.user); this just calls it.
  delete: (id: number) => request<null>(`/customer/notifications/${id}/`, { method: "DELETE" }),
  deleteAllRead: () =>
    request<{ deleted: number }>("/customer/notifications/delete-read/", { method: "DELETE" }),
}

// ---------------------------------------------------------------------
// Customer settings — notification/language/timezone preferences. (The
// *enforced* public-profile privacy toggles are still `profileApi.get/
// updatePrivacySettings` above — these are a separate preference set.)
// ---------------------------------------------------------------------

export interface ApiCustomerSettings {
  id: number
  show_email: boolean
  show_phone: boolean
  show_company: boolean
  show_social_links: boolean
  language: string
  timezone: string
  notify_order_updates: boolean
  notify_nfc_updates: boolean
  notify_profile_views: boolean
  notify_system_messages: boolean
  updated_at: string
}

export const customerSettingsApi = {
  getMine: () => request<ApiCustomerSettings>("/customer/settings/"),
  updateMine: (patch: Partial<Omit<ApiCustomerSettings, "id" | "updated_at">>) =>
    request<ApiCustomerSettings>("/customer/settings/", { method: "PUT", body: patch }),
}

// ---------------------------------------------------------------------
// Dashboard — one aggregated call for the overview page.
// ---------------------------------------------------------------------

export interface ApiDashboard {
  totals: {
    profile_views: number
    nfc_taps: number
    qr_scans: number
    review_taps: number
    review_qr_scans: number
    leads: number
    orders: number
  }
  nfc_cards: ApiNfcCard[]
  card_counts: CardCounts & { digital: ProductCardCounts; review: ProductCardCounts; review_destinations: number }
  recent_notifications: ApiNotification[]
  recent_activity: ApiAnalyticsEvent[]
}

export const dashboardApi = {
  get: () => request<ApiDashboard>("/customer/dashboard/"),
}

// ---------------------------------------------------------------------
// Online payment (payments app): Razorpay checkout for guests and signed-in
// customers, and the OTP verification a guest completes first. Prices are
// always computed server-side; the browser only sends product ids and
// quantities (guest) or nothing but an address (signed-in, server cart).
// ---------------------------------------------------------------------

export type VerificationChannel = "EMAIL" | "SMS"

export interface PaymentConfig {
  enabled: boolean
  key_id: string
  currency: string
  sms_otp_enabled: boolean
  // Temporary test payments until Razorpay is live — never on by default
  // on the live site (backend settings.DUMMY_PAYMENTS_ENABLED).
  dummy_enabled: boolean
}

export type PaymentProvider = "razorpay" | "dummy"

export interface GuestCheckoutInput {
  contact: { full_name: string; email: string; phone: string }
  address: {
    phone: string
    address_line1: string
    address_line2?: string
    landmark?: string
    locality?: string
    city: string
    district: string
    state: string
    pincode: string
    country?: string
    latitude?: number | null
    longitude?: number | null
  }
  items: { product_id: string; qty: number; profile_configuration?: "INDIVIDUAL" | "SHARED" }[]
  recipients?: CheckoutRecipient[]
  email_verification_token: string
  phone_verification_token?: string
  session_ref: string
  provider?: PaymentProvider
  preview?: boolean
}

export interface RazorpayCheckout {
  checkout_id: string
  checkout_token?: string
  // null for a dummy (test) payment
  razorpay_order_id: string | null
  key_id: string
  amount: number
  currency: string
  summary: { subtotal: string; first_order_discount_amount: string; shipping: string; total: string }
  prefill: { name: string; email: string; contact: string }
  provider: "RAZORPAY" | "DUMMY"
  // Server-priced lines, for the payment confirmation screen.
  lines: { name: string; qty: number; unit_price: string; pricing_tier: string }[]
}

export interface CheckoutSessionProof {
  email_verification_token: string
  session_ref: string
}

export interface VerifiedPayment {
  purchaser_auth?: AuthPayload | null
  order_id: number
  order_number: string
  tracking_token: string
  email: string
  account_created: boolean
  purchaser_setup: PurchaserSetupStatus
  // Set by the dummy (test) payment confirmation.
  payment_method?: string
}

export const paymentsApi = {
  config: () => request<PaymentConfig>("/payments/razorpay/config/", { auth: false }),

  // `sessionRef` binds the code and its token to this browser checkout.
  sendOtp: (channel: VerificationChannel, destination: string, sessionRef: string) =>
    request<{ resend_after: number }>("/payments/verification/send/", {
      method: "POST",
      body: { channel, destination, session_ref: sessionRef },
      auth: false,
    }),

  verifyOtp: (channel: VerificationChannel, destination: string, code: string, sessionRef: string) =>
    request<{ verification_token: string }>("/payments/verification/verify/", {
      method: "POST",
      body: { channel, destination, code, session_ref: sessionRef },
      auth: false,
    }),

  // Guest: full details + tokens. Signed-in customer: their saved address.
  createGuestCheckout: (data: GuestCheckoutInput) =>
    request<RazorpayCheckout>("/payments/razorpay/checkout/", { method: "POST", body: data, auth: false }),
  createCustomerCheckout: (
    addressId: number,
    provider: PaymentProvider = "razorpay",
    recipients?: CheckoutRecipient[],
    purchaserContact?: { full_name: string; phone: string },
    existingProfilePurchase?: ExistingProfilePurchase,
  ) =>
    request<RazorpayCheckout>("/payments/razorpay/checkout/", {
      method: "POST",
      body: { address_id: addressId, provider, ...(existingProfilePurchase ? { existing_profile_purchase: existingProfilePurchase } : {}), ...(provider === "dummy" ? { preview: true } : {}), ...(purchaserContact ? { purchaser_contact: purchaserContact } : {}), ...(recipients && recipients.length > 0 ? { recipients } : {}) },
    }),

  // Completes a temporary test payment started with provider "dummy".
  // Idempotent — confirming again returns the same order.
  confirmDummyPayment: (checkoutId: string, amount: number, proof?: CheckoutSessionProof) =>
    request<VerifiedPayment>("/payments/dummy/confirm/", { method: "POST", body: { checkout_id: checkoutId, amount, ...proof }, auth: !proof }),

  cancelCheckout: (checkoutId: string, checkoutToken?: string) =>
    request<{ released: boolean; status: string }>("/payments/checkout/cancel/", { method: "POST", body: { checkout_id: checkoutId, checkout_token: checkoutToken }, auth: false }),

  verifyPayment: (data: { razorpay_order_id: string; razorpay_payment_id: string; razorpay_signature: string } & Partial<CheckoutSessionProof>) =>
    request<VerifiedPayment>("/payments/razorpay/verify/", { method: "POST", body: data, auth: false }),
}

export const recipientEmailApi = {
  check: (email: string, buyerEmail = "", cardType: CheckoutCardType = "CUSTOM", profileConfiguration: "INDIVIDUAL" | "SHARED" = "INDIVIDUAL", checkout?: Pick<RazorpayCheckout, "checkout_id" | "checkout_token">) =>
    request<{ available: boolean; message: string; reason?: "available" | "reserved" | "allocated" }>("/payments/recipient-email-availability/", {
      method: "POST",
      body: {
        email: email.trim().toLowerCase(),
        card_type: cardType, profile_configuration: profileConfiguration,
        ...(checkout?.checkout_token ? { checkout_id: checkout.checkout_id, checkout_token: checkout.checkout_token } : {}),
        ...(buyerEmail.trim() ? { buyer_email: buyerEmail.trim().toLowerCase() } : {}),
      },
    }),
}

export type AccountStatus = "PENDING_PROCESSING" | "EMAIL_QUEUED" | "EMAIL_SENT" | "EMAIL_FAILED" | "ACTIVATED"
export type EmailDeliveryStatus = "NOT_QUEUED" | "QUEUED" | "ACCEPTED" | "FAILED" | "BOUNCED" | "UNVERIFIED"

// Admin → Account Activation: accounts created automatically from paid
// orders (accounts.CustomerOnboarding). Never carries password data.
export interface ApiCustomerOnboarding {
  id: number
  customer_id: number
  customer_name: string
  customer_email: string
  customer_phone: string
  email_verified_by_otp: boolean
  phone_verified_by_otp: boolean
  order_id: number | null
  order_number: string | null
  order_status: string | null
  account_created_at: string
  account_status: AccountStatus
  account_status_display: string
  password_set_at: string | null
  email_status: "PENDING" | "SENT" | "FAILED"
  email_attempts: number
  email_last_error: string
  email_sent_at: string | null
  credentials_issued_at: string | null
  email_delivery_status?: EmailDeliveryStatus
  email_delivery_status_display?: string
  email_delivery_verified?: boolean
}

export const adminOnboardingApi = {
  list: (params: { page?: number; search?: string; emailStatus?: string; activation?: string } = {}) => {
    const qs = new URLSearchParams({ page: String(params.page ?? 1) })
    if (params.search) qs.set("search", params.search)
    if (params.emailStatus) qs.set("email_status", params.emailStatus)
    if (params.activation) qs.set("activation", params.activation)
    return requestPaginated<ApiCustomerOnboarding>(`/admin/customer-onboarding/?${qs.toString()}`)
  },
  resend: (id: number) =>
    request<ApiCustomerOnboarding>(`/admin/customer-onboarding/${id}/resend/`, { method: "POST" }),
}


export interface RepeatTarget {
  source_id: number; profile_id?: number; profile_name: string; full_name: string;
  configuration: string; purchase_configuration?: string; product_id: string; product_name: string; existing_cards: number;
}
export interface RepeatReviewTarget extends RepeatTarget {
  review_group_id: number; business_name: string; recipient_email: string; destination: string | null;
  original_order_number: string; purchased_cards: number;
}
export type ExistingProfilePurchase = ({ source_id: number; product_id: string; qty: number }
  | { replacement_card_id: number }) & { promo_code?: string; offer_id?: number | null }
export interface RepeatOrder {
  id: number; order_number: string; date: string; status: string; quantity: number;
  profile_quantity?: number; review_quantity?: number; profiles: RepeatTarget[]; review_groups: RepeatReviewTarget[];
}
export interface RepeatConsent { source_id: number; order_number: string; purchaser_name: string; approved: boolean }
export const repeatPurchaseApi = {
  quote: (selection: ExistingProfilePurchase) => request<{ cart: ApiCart; offers: ApiAvailableOffers; replacement?: Order["replacement"] }>("/payments/existing-profile/quote/", { method: "POST", body: selection }),
  orders: (page = 1) => requestPaginated<RepeatOrder>(`/customer/orders/repeat-eligible/?page=${page}`),
  consents: () => request<RepeatConsent[]>("/customer/orders/repeat-consents/"),
  setConsent: (sourceId: number, approved: boolean) => request<null>("/customer/orders/repeat-consents/", { method: "POST", body: { source_id: sourceId, approved } }),
}
