import { useEffect } from "react"
import { Navigate, Route, Routes } from "react-router-dom"




import { ScrollToTop } from "@/components/ScrollToTop"
import { useAdminSessionStore, useCustomerSessionStore } from "@/store/auth-store"
import { usePublicSettings } from "@/hooks/usePublicSettings"
import { ProtectedRoute } from "@/components/auth/ProtectedRoute"
import { DigitalProductRoute } from "@/components/auth/DigitalProductRoute"
import GoogleReview from "@/pages/customer/GoogleReview"
import NfcRedirect from "@/pages/NfcRedirect"
import PublicLayout from "@/components/layout/PublicLayout"
import AuthLayout from "@/components/layout/AuthLayout"
import AdminLayout from "@/components/layout/AdminLayout"
import CustomerLayout from "@/components/layout/CustomerLayout"
import PurchaserLayout from "@/components/layout/PurchaserLayout"

import Home from "@/pages/public/Home"
import About from "@/pages/public/About"
import Features from "@/pages/public/Features"
import HowItWorks from "@/pages/public/HowItWorks"
import Shop from "@/pages/public/Shop"
import Cart from "@/pages/public/Cart"
import Checkout from "@/pages/public/Checkout"
import OrderSuccess from "@/pages/public/OrderSuccess"
import TrackOrder from "@/pages/public/TrackOrder"
import Faq from "@/pages/public/Faq"
import Contact from "@/pages/public/Contact"
import Privacy from "@/pages/public/Privacy"
import Terms from "@/pages/public/Terms"





import AdminDashboard from "@/pages/admin/Dashboard"
import AdminCustomers from "@/pages/admin/Customers"
import AdminPurchasers from "@/pages/admin/Purchasers"
import AdminPurchaserDetails from "@/pages/admin/PurchaserDetails"
import AdminAccountActivation from "@/pages/admin/AccountActivation"
import AdminCustomerDetails from "@/pages/admin/CustomerDetails"
import AdminCards from "@/pages/admin/Cards"
import AdminOrders from "@/pages/admin/Orders"
import AdminTransactions from "@/pages/admin/Transactions"
import AdminProfiles from "@/pages/admin/Profiles"
import AdminAnalytics from "@/pages/admin/Analytics"
import AdminReports from "@/pages/admin/Reports"
import AdminSettings from "@/pages/admin/Settings"
import AdminSupport from "@/pages/admin/Support"
import AdminWebsiteContent from "@/pages/admin/content"





import Login from "@/pages/Login"
import VerifyEmail from "@/pages/VerifyEmail"
import SetPassword from "@/pages/SetPassword"
import CheckoutVerify from "@/pages/public/CheckoutVerify"
import AdminLogin from "@/pages/admin/AdminLogin"
import CustomerDashboard from "@/pages/customer/Dashboard"
import CustomerMyCard from "@/pages/customer/MyCard"
import CustomerProfile from "@/pages/customer/Profile"
import CustomerServices from "@/pages/customer/Services"
import CustomerSocialLinks from "@/pages/customer/SocialLinks"
import CustomerQrCode from "@/pages/customer/QrCode"
import CustomerAnalytics from "@/pages/customer/Analytics"
import CustomerEnquiries from "@/pages/customer/Enquiries"
import CustomerActivity from "@/pages/customer/Activity"
import CustomerOrders from "@/pages/customer/Orders"
import CustomerAddresses from "@/pages/customer/Addresses"
import MyTestimonials from "@/pages/customer/MyTestimonials"
import CustomerSettings from "@/pages/customer/Settings"
import PurchaserDashboard from "@/pages/purchaser/PurchaserDashboard"

import PublicProfile from "@/pages/profile/PublicProfile"
import NotFound from "@/pages/NotFound"


// The favicon actually shipped in index.html — restored here the moment
// an Admin-uploaded favicon (Settings → General → Branding) is removed.
// Use the complete artwork until the extracted symbol receives client approval.
const DEFAULT_FAVICON_HREF = "/branding/vr-gateway-full.png"

function App() {
  const bootstrapAdmin = useAdminSessionStore((s) => s.bootstrap)
  const bootstrapCustomer = useCustomerSessionStore((s) => s.bootstrap)
  const refreshCustomer = useCustomerSessionStore((s) => s.refresh)
  const checkoutCustomerId = useCustomerSessionStore((s) => s.user?.id)
  const checkoutHydrated = useCustomerSessionStore((s) => s.hydrated)
  const { settings } = usePublicSettings()

  // Re-validates both portals' persisted sessions against the server once
  // on load, so a revoked/expired token gets cleared instead of leaving a
  // stale "logged in" UI state around — independently, since each portal
  // now has its own token pair (see auth-store.ts).
  useEffect(() => {
    bootstrapAdmin()
    bootstrapCustomer()
    const refreshOnFocus = () => { void refreshCustomer() }
    window.addEventListener("focus", refreshOnFocus)
    return () => window.removeEventListener("focus", refreshOnFocus)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // Applies the Admin-uploaded Favicon live — updates the browser tab icon
  // immediately, no reload needed — and restores the app's real default
  // the moment it's removed. Reuses the existing <link rel="icon"> element
  // from index.html rather than injecting a second one.
  useEffect(() => {
    const link = document.querySelector<HTMLLinkElement>("link[rel~='icon']")
    if (link) link.href = settings.favicon_url ?? DEFAULT_FAVICON_HREF
  }, [settings.favicon_url])

  return (
    <>
      <ScrollToTop />
      <Routes>
        {/* Public marketing site */}
        <Route element={<PublicLayout />}>
          <Route path="/" element={<Home />} />
          <Route path="/about" element={<About />} />
          <Route path="/features" element={<Features />} />
          <Route path="/how-it-works" element={<HowItWorks />} />
          <Route path="/shop" element={<Shop />} />
          <Route path="/cart" element={<Cart />} />
          {/* Open to guests: without a customer session Checkout shows the
              OTP-verified guest checkout (the account is created after a
              verified payment); signed-in customers get their usual one. */}
          <Route path="/checkout" element={checkoutHydrated ? <Checkout key={checkoutCustomerId ?? "guest"} /> : null} />
          {/* Mandatory guest OTP verification before checkout (no registration). */}
          <Route path="/checkout/verify" element={<CheckoutVerify />} />
          <Route path="/order-success" element={<OrderSuccess />} />
          <Route path="/track-order" element={<TrackOrder />} />
          <Route path="/faq" element={<Faq />} />
          <Route path="/contact" element={<Contact />} />
          <Route path="/privacy-policy" element={<Privacy />} />
          <Route path="/terms" element={<Terms />} />
        </Route>

        {/* Authentication — no public navbar/footer. /login and /register are
            customer-only; /admin/login is a fully separate admin-only page.
            Neither page ever authenticates or redirects into the other
            role's portal. Any future auth page (verify-email, OTP,
            standalone reset-password, etc.) belongs in this route group so
            it automatically gets AuthLayout. */}
        <Route element={<AuthLayout />}>
          <Route path="/login" element={<Login />} />
          {/* No public sign-up: accounts are created from a paid order. */}
          <Route path="/register" element={<Navigate to="/shop" replace />} />
          <Route path="/verify-email" element={<VerifyEmail />} />
          {/* Account activation for order-created accounts (emailed link). */}
          <Route path="/set-password" element={<SetPassword />} />
          <Route path="/first-login" element={<Navigate to="/login" replace />} />
          <Route path="/admin/login" element={<AdminLogin />} />
        </Route>

        {/* Admin portal — gated by ProtectedRoute(role="ADMIN") before
            AdminLayout ever mounts, so the chrome/sidebar never has to
            reason about auth itself. */}
        <Route element={<ProtectedRoute role="ADMIN" />}>
          <Route path="/admin" element={<AdminLayout />}>
            <Route path="dashboard" element={<AdminDashboard />} />
            <Route path="customers" element={<AdminCustomers />} />
            <Route path="purchasers" element={<AdminPurchasers />} />
            <Route path="purchasers/:id" element={<AdminPurchaserDetails />} />
            <Route path="account-activation" element={<AdminAccountActivation />} />
            <Route path="customers/:id" element={<AdminCustomerDetails />} />
            <Route path="cards" element={<AdminCards />} />
            <Route path="orders" element={<AdminOrders />} />
            <Route path="transactions" element={<AdminTransactions />} />
            <Route path="profiles" element={<AdminProfiles />} />
            <Route path="analytics" element={<AdminAnalytics />} />
            <Route path="reports" element={<AdminReports />} />
            <Route path="settings" element={<AdminSettings />} />
            <Route path="support" element={<AdminSupport />} />
            <Route path="content" element={<AdminWebsiteContent />} />
            {/* Moderation moved to Website Content → Testimonials. */}
            <Route path="reviews" element={<Navigate to="/admin/content?tab=testimonials" replace />} />
          </Route>
        </Route>

        {/* Customer portal — gated by ProtectedRoute(role="CUSTOMER") before
            CustomerLayout ever mounts. */}
        <Route element={<ProtectedRoute role="CUSTOMER" />}>
          {/* Purchaser Dashboard — orders, payments and delivery for cards
              bought. Its own layout, never the Customer Dashboard chrome. Any
              signed-in customer may open it (one account can hold both roles). */}
          <Route path="/purchaser" element={<PurchaserLayout />}>
            <Route index element={<PurchaserDashboard />} />
            <Route path="orders" element={<CustomerOrders />} />
            <Route path="addresses" element={<CustomerAddresses />} />
            <Route path="testimonials" element={<MyTestimonials />} />
            <Route path="settings" element={<CustomerSettings />} />
          </Route>

          {/* Customer Dashboard and digital profile — card recipients only. A
              purchaser-only account is redirected to the matching Purchaser
              Dashboard page instead (ProtectedRoute's requireRecipient). */}
          <Route element={<CustomerLayout />}>
            <Route path="/google-review" element={<GoogleReview />} />
            <Route element={<ProtectedRoute role="CUSTOMER" requireRecipient />}>
              <Route element={<DigitalProductRoute />}>
              <Route path="/dashboard" element={<CustomerDashboard />} />
              <Route path="/my-card" element={<CustomerMyCard />} />
              <Route path="/profile" element={<CustomerProfile />} />
              <Route path="/services" element={<CustomerServices />} />
              <Route path="/social-links" element={<CustomerSocialLinks />} />
              <Route path="/qr-code" element={<CustomerQrCode />} />
              <Route path="/analytics" element={<CustomerAnalytics />} />
              <Route path="/enquiries" element={<CustomerEnquiries />} />
              <Route path="/activity" element={<CustomerActivity />} />
              </Route>
              <Route path="/orders" element={<CustomerOrders />} />
              <Route path="/addresses" element={<CustomerAddresses />} />
              <Route path="/testimonials" element={<MyTestimonials />} />
              <Route path="/reviews" element={<Navigate to="/testimonials" replace />} />
              <Route path="/settings" element={<CustomerSettings />} />
            </Route>
          </Route>
        </Route>

        {/* Public digital business card profile */}
        <Route path="/u/:username" element={<PublicProfile />} />
        <Route path="/nfc/:identifier" element={<NfcRedirect />} />

        <Route path="*" element={<NotFound />} />
      </Routes>
    </>
  )
}

export default App
