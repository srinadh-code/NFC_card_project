// Shared domain types for the VR's GATEWAY platform.
// This is the single source of truth for shapes used across the public site,
// admin portal and customer portal so a future Django backend can map 1:1.

import type { RepeatRecipient } from "@/lib/checkout-recipients"

export type CustomerStatus = "Active" | "Inactive"
// "Assigned" = admin has linked this card to a customer but they haven't
// tapped "Activate" yet (card is physically with them, not yet live).
export type CardStatus = "Active" | "Assigned" | "Inactive" | "Blocked" | "Lost" | "Unassigned"
// Classic and Premium are retired — deleted from the backend enum and
// purged from existing records, so they're no longer valid values here.
// Review is a physical Google Review card with a separate destination.
export type CardType = "Wooden" | "Custom" | "Review"
export type ProfileStatus = "Active" | "Suspended"

export type OrderStatus =
  | "Pending"
  | "Processing"
  | "Shipped"
  | "Out for Delivery"
  | "Delivered"
  | "Completed"
  | "Cancelled"
export type PurchaseConfiguration =
  | "INDIVIDUAL_PROFILE" | "SHARED_PROFILE" | "EXISTING_PROFILE"
  | "INDIVIDUAL_REVIEW" | "SHARED_REVIEW" | "EXISTING_REVIEW" | "MIXED" | "LEGACY"
export type OrderConfigurationTarget = { id: number; label: string } & (
  | { kind: "order" | "profile" }
  | { kind: "review"; recipient_ids: number[]; inventory_group: string | null; review_group_id?: number | null }
)
export type PaymentStatus = "Paid" | "Refunded" | "Failed" | "Pending"
export type PaymentMethod = "UPI" | "Card" | "Net Banking" | "Razorpay" | "COD" | "Dummy / Test Payment"

export type TicketStatus = "Open" | "In Progress" | "Resolved" | "Closed"
export type TicketPriority = "Low" | "Medium" | "High"

export interface Address {
  line1: string
  city: string
  state: string
  pincode: string
  country: string
}

export interface Customer {
  id: string // CUS001
  name: string
  email: string
  phone: string
  company: string
  designation: string
  address: Address
  profileUrl: string // <site host>/u/username
  username: string
  status: CustomerStatus
  avatar: string
  joinedOn: string // ISO date
  totalOrders: number
  totalSpent: number
  totalTaps: number
}

export interface ReplacementCardDetails {
  card_id: number
  uid: string
  card_type: string
  status: string
  original_order_number?: string
  display_name?: string
  configuration?: "INDIVIDUAL" | "SHARED"
}

export interface CardReplacementProgress {
  order_number: string
  card_id: number | null
  progress: "AWAITING_ASSIGNMENT" | "ASSIGNED" | "AWAITING_ACTIVATION" | "ACTIVE" | "INACTIVE" | "LOST" | "BLOCKED" | "CANCELLED"
}

export interface NfcCard {
  profileId?: string | null
  configuration?: "INDIVIDUAL" | "SHARED" | "EXISTING" | "UNASSIGNED" | "NOT_APPLICABLE" | "LEGACY" | "REVIEW_INDIVIDUAL" | "REVIEW_SHARED"
  groupKey?: string
  orderId?: string | null
  orderNumber?: string | null
  displayName?: string
  reviewGroupId?: string
  purchaseType?: "ORIGINAL" | "ADDITIONAL" | "REPLACEMENT"
  replacesCardId?: number | null
  canOrderReplacement?: boolean
  replacement?: CardReplacementProgress
  programmedAt?: string | null
  id: string // NFC1001
  uid: string // 04AABBCC0001
  serialNumber: string
  cardType: CardType
  color: string
  customerId: string | null
  customerName: string | null
  // Only populated by the admin card endpoints (@/lib/api adminNfcApi) —
  // used to prefill the assign dialog with the currently-assigned customer.
  customerEmail?: string | null
  status: CardStatus
  assignedOn: string | null
  activatedOn: string | null
  purchaseDate: string
  notes?: string
  programmingUrl?: string | null
}

export interface OrderItem {
  repeatSourceId?: number | null
  previousOrder?: string | null
  existingProfileId?: number | null
  purchaseConfiguration?: Exclude<PurchaseConfiguration, "MIXED">
  profileConfiguration?: "INDIVIDUAL" | "SHARED"
  productId: string
  name: string
  cardType: CardType
  color: string
  qty: number
  price: number
}

export interface TrackingStep {
  label: string
  date: string | null
  done: boolean
}

// A customer's saved delivery address (the "address book") — entirely
// customer-controlled, purely CUSTOMER → DELIVERY/TO. Never confused with
// the admin-controlled office/dispatch address (see
// lib/order-tracking.ts's OfficeAddress, ADMIN → DISPATCH/FROM). An order
// never holds a live reference to one of these — see Order.address below,
// which is a one-time snapshot copied from whichever CustomerAddress was
// selected at checkout, so editing/deleting this row later never changes
// any existing order's delivery address.
export interface CustomerAddress {
  id: string
  label: string
  fullName: string
  phone: string
  addressLine1: string
  addressLine2: string
  landmark: string
  locality: string
  city: string
  district: string
  state: string
  pincode: string
  country: string
  /** Delivery pin picked on the address form's map; null for a typed address. */
  latitude: number | null
  longitude: number | null
  isDefault: boolean
}

export interface OrderRecipient {
  repeatSourceId?: number | null
  previousOrder?: string | null
  profileConfiguration?: "INDIVIDUAL" | "SHARED"
  id: string | number
  name: string
  email: string
  phone?: string
  cardType?: CardType
  assignedCardId?: string | null
  assignedCardUid?: string | null
  assignedCardSerial?: string | null
  assignedCardStatus?: string | null
  activationStatus?: string
  profileUsername?: string | null
  userId?: number | null
  profileId?: number | null
  onboardingId?: number | null
  invitationStatus?: string
  invitationSentAt?: string | null
  createdAt?: string | null
  accountStatus?: "PENDING_PROCESSING" | "EMAIL_QUEUED" | "EMAIL_SENT" | "EMAIL_FAILED" | "ACTIVATED"
  accountStatusLabel?: string
  emailDeliveryStatus?: "NOT_QUEUED" | "QUEUED" | "ACCEPTED" | "FAILED" | "BOUNCED" | "UNVERIFIED"
  emailDeliveryStatusLabel?: string
  emailDeliveryVerified?: boolean
}

export interface Order {
  id: string // internal numeric id — used for admin/customer API calls (status update, card assignment, detail fetch)
  // The real public order code (e.g. "NXTRK250344") — see Order.generate_order_number
  // on the backend. This is what customers/admin should see and share as
  // "the Order ID"; `id` above stays purely an internal lookup key. Null
  // only in the moment before a fresh order's first save (never null once
  // it comes back from any real API response).
  orderNumber: string | null
  replacement?: ReplacementCardDetails | null
  customerId: string
  customerName: string
  customerEmail: string
  customerPhone: string
  items: OrderItem[]
  recipients?: OrderRecipient[]
  amount: number
  shipping: number
  total: number
  paymentMethod: PaymentMethod
  paymentStatus: PaymentStatus
  status: OrderStatus
  date: string
  address: Address
  tracking: TrackingStep[]
  // Set once admin assigns a physical NFC card to fulfill this order.
  assignedCardId: string | null
  // Admin API only — see admin_api/orders/serializers.py.
  purchaseConfiguration?: PurchaseConfiguration
  configurationTargets?: OrderConfigurationTarget[]
  paymentStatusLabel?: string // e.g. "Paid (Test)" for a dummy payment
  delivery?: OrderDelivery
  account?: OrderAccount
}

// Every delivery field the buyer entered at checkout (admin order details).
export interface OrderDelivery {
  fullName: string
  phone: string
  email: string
  addressLine1: string
  addressLine2: string
  landmark: string
  locality: string
  city: string
  district: string
  state: string
  pincode: string
  country: string
}

// The customer account behind an order (accounts.CustomerOnboarding).
export interface OrderAccount {
  status: "PENDING_PROCESSING" | "EMAIL_QUEUED" | "EMAIL_SENT" | "EMAIL_FAILED" | "ACTIVATED"
  statusLabel: string
  onboardingId: number | null
  createdFromOrder: boolean
  emailAttempts?: number
  emailLastError?: string
  emailSentAt?: string | null
  passwordSetAt?: string | null
  emailDeliveryStatus?: "NOT_QUEUED" | "QUEUED" | "ACCEPTED" | "FAILED" | "BOUNCED" | "UNVERIFIED"
  emailDeliveryStatusLabel?: string
  emailDeliveryVerified?: boolean
}

export interface Transaction {
  orderNumber?: string
  id: string // TRX001
  orderId: string
  customerId: string
  customerName: string
  amount: number
  method: PaymentMethod
  status: PaymentStatus
  date: string
}

export type SocialPlatform =
  | "LinkedIn"
  | "Instagram"
  | "Facebook"
  | "WhatsApp"
  | "YouTube"
  | "Twitter"
  | "GitHub"
  | "Telegram"
  | "Website"

export interface SocialLink {
  platform: SocialPlatform
  url: string
  enabled: boolean
  order: number
}

export interface CustomLink {
  id: string // CLK001
  label: string
  url: string
  enabled: boolean
  order: number
}

export interface CustomField {
  id: string // FLD001
  label: string
  value: string
  order: number
}

export interface Service {
  id: string
  title: string
  description: string
  order: number
  isActive: boolean
}

export interface Profile {
  profileUrl?: string | null
  id: string // PRO001
  customerId: string
  username: string
  fullName: string
  designation: string
  company: string
  email: string
  phone: string
  alternatePhone: string
  website: string
  address: string
  city: string
  state: string
  country: string
  googleMapsUrl: string
  bio: string
  avatar: string
  coverImage: string | null
  status: ProfileStatus
  createdOn: string
  // Which profile-card visual template this customer has chosen, the plan
  // that entitlement is derived from, and the full set of template ids
  // their plan allows picking from. Not present on a public-profile fetch
  // except `selectedTemplate` (plan/entitlement are owner-only concerns).
  selectedTemplate: string
  // Color variant for Template 1 ("luxury") only — ignored by every other
  // template. Same component, same data; only styling changes per variant.
  luxuryTheme: "green" | "blue" | "black"
  // Color variant for Template 2 ("future") only — same idea as
  // luxuryTheme above, independent of it.
  futureTheme: "green" | "blue" | "black"
  // Color variant for "Impact" only — same idea as luxuryTheme/futureTheme.
  impactTheme: "red" | "blue" | "black" | "white"
  // Color variant for "Glass" only — same idea as the other *Theme fields.
  glassTheme: "white" | "blue" | "green"
  plan?: string
  availableTemplates?: string[]
  socialLinks: SocialLink[]
  customLinks: CustomLink[]
  customFields: CustomField[]
  services: Service[]
}

export interface ActivityRecord {
  id: string
  customerId: string
  date: string // ISO datetime
  location: string
  device: "Android" | "iOS" | "Windows" | "MacOS"
  action: "Card Tapped" | "QR Code Scanned" | "Profile Viewed" | "Contact Saved"
}

export type TrafficSource = "Direct Tap" | "Social Media" | "QR Scan" | "Search" | "Referral"

export interface AnalyticsRecord {
  id: string
  customerId: string
  date: string // ISO date, day granularity
  taps: number
  qrScans: number
  profileViews: number
  uniqueVisitors: number
  shares: number
  leads: number
  device: "Android" | "iOS" | "Other"
  location: string
  source: TrafficSource
}

export interface SupportTicket {
  id: string // TKT001
  customerId: string
  customerName: string
  subject: string
  description: string
  priority: TicketPriority
  status: TicketStatus
  createdOn: string
  updatedOn: string
  messages: { from: "customer" | "support"; text: string; date: string }[]
}

export interface Product {
  id: string
  name: string
  cardType: CardType
  description: string
  price: number
  colors: { name: string; hex: string }[]
  image: string
  popular?: boolean
}

export interface CartLine {
  repeatSourceId?: number
  repeatRecipient?: RepeatRecipient | null
  profileConfiguration?: "INDIVIDUAL" | "SHARED"
  lineId: string
  productId: string
  name: string
  cardType: CardType
  color: { name: string; hex: string }
  qty: number
  price: number
  // Real, backend-computed discount (see ApiCartItem) — always undefined
  // for a guest (pre-login) line, since there's no server cart to price it
  // against yet; never a client-side guess.
  finalPrice?: number
  discountAmount?: number
  offerTitle?: string | null
  // Bulk pricing tier applied to this line ("Buy 3"), from the backend cart.
  pricingTier?: string | null
}

export interface AdminUser {
  name: string
  email: string
  role: "Super Admin"
  avatar: string
}

export interface CustomerUser {
  id: string
  name: string
  email: string
  phone: string
  avatar: string
}

export type ThemeMode = "light" | "dark" | "system"
