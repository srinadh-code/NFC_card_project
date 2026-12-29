import { useState } from "react"
import { Navigate, Link, useLocation, useNavigate, useSearchParams } from "react-router-dom"
import { toast } from "sonner"
import { GoogleLogin, type CredentialResponse } from "@react-oauth/google"
import { ArrowLeft, BarChart3, CreditCard, Link2, Nfc, Radio, Star, UserRound } from "lucide-react"
import "./Login.css"
import { Input } from "@/components/ui/input"
import { PasswordInput } from "@/components/ui/password-input"
import { Label } from "@/components/ui/label"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { ForgotPasswordDialog } from "@/components/auth/ForgotPasswordDialog"
import { ResendVerificationButton } from "@/components/auth/ResendVerificationButton"
import { BrandMark } from "@/components/layout/BrandMark"
import { useCustomerAuthStore } from "@/store/auth-store"
import { sanitizeRedirect } from "@/lib/utils"
import { PublicThemeContext } from "@/lib/theme-scope"

const GOOGLE_CLIENT_ID = import.meta.env.VITE_GOOGLE_CLIENT_ID as string | undefined

/**
 * Customer-only login for the public storefront and customer portal. Never
 * looks at the admin session and never authenticates against the admin
 * role — an existing admin session on this browser has no effect here, and
 * a password that only belongs to an admin account is rejected below with
 * the same "invalid credentials" message a wrong password would get. Admin
 * sign-in lives entirely at /admin/login (see pages/admin/AdminLogin.tsx).
 */
export default function Login() {
  const navigate = useNavigate()
  const location = useLocation()
  const [searchParams] = useSearchParams()

  const customer = useCustomerAuthStore((s) => s.customer)
  const customerLogin = useCustomerAuthStore((s) => s.login)
  const customerGoogleLogin = useCustomerAuthStore((s) => s.googleLogin)

  // Arriving via "?redirect=/checkout" (see Checkout.tsx / CustomerLayout.tsx)
  // sends the visitor back to whatever they were trying to reach instead of
  // dropping them on the generic dashboard.
  const redirectTo = sanitizeRedirect(searchParams.get("redirect"), "/dashboard")

  // Activation may pass a profile username in navigation state; only prefill
  // the field when the value is an email address.
  const [email, setEmail] = useState(() => {
    const value = (location.state as { email?: string } | null)?.email ?? ""
    return value.includes("@") ? value : ""
  })
  const [password, setPassword] = useState("")
  const [remember, setRemember] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [forgotOpen, setForgotOpen] = useState(false)
  // Set when the password was right but the email isn't verified yet — the
  // backend refuses to log in until the emailed link has been opened.
  const [unverifiedEmail, setUnverifiedEmail] = useState<string | null>(null)
  // An order-created account whose set-password link hasn't been used yet.
  const [notActivated, setNotActivated] = useState(false)

  if (customer) return <Navigate to={redirectTo} replace />

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    setSubmitting(true)
    setError(null)
    setUnverifiedEmail(null)
    setNotActivated(false)
    try {
      const result = await customerLogin(email, password)
      if (result.success) {
        toast.success("Logged in successfully. Welcome back!")
        navigate(redirectTo)
        return
      }
      const message = result.error ?? "Invalid credentials."
      setError(message)
      setUnverifiedEmail(result.unverifiedEmail ?? null)
      setNotActivated(result.code === "account_not_activated")
      toast.error(message)
    } finally {
      setSubmitting(false)
    }
  }

  async function handleGoogleSuccess(credentialResponse: CredentialResponse) {
    if (!credentialResponse.credential) {
      toast.error("Google didn't return a credential. Please try again.")
      return
    }
    setSubmitting(true)
    setError(null)
    try {
      const result = await customerGoogleLogin(credentialResponse.credential)
      if (result.success) {
        toast.success("Logged in successfully. Welcome back!")
        navigate(redirectTo)
        return
      }
      setError(result.error)
      toast.error(result.error)
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <PublicThemeContext.Provider value={true}>
    <div className="login-page public-theme bg-background">
      {/* Decorative product branding; no customer data or scannable codes. */}
      <section className="login-branding bg-gradient-brand-br text-white" aria-labelledby="login-branding-heading">
        <div className="login-branding-glow login-branding-glow-top" aria-hidden="true" />
        <div className="login-branding-glow login-branding-glow-bottom" aria-hidden="true" />
        <div className="login-branding-content">
          <div>
            <p className="login-eyebrow"><span aria-hidden="true" />NEXT-GEN NFC TECHNOLOGY</p>
            <h1 id="login-branding-heading" className="login-branding-heading">One Tap.<br />Endless Connections.</h1>
            <p className="login-branding-description">Transform the way you connect, share and grow your business with smart NFC cards.</p>
          </div>

          <div className="login-products" role="img" aria-label="Decorative NFC Digital Business Card and NFC Google Review Card illustrations">
            <div className="login-product-orbit" />
            <div className="login-product-card login-profile-card">
              <div className="login-card-topline"><div className="login-card-branding"><BrandMark fullWidth className="login-card-logo" /><span className="login-card-label">DIGITAL IDENTITY</span></div><Nfc aria-hidden="true" /></div>
              <div className="login-card-profile"><span className="login-card-avatar"><UserRound aria-hidden="true" /></span><div className="login-card-placeholder"><span /><span /></div></div>
              <div className="login-card-bottomline"><span>NFC Digital Business Card</span><Link2 aria-hidden="true" /></div>
            </div>
            <div className="login-product-card login-review-card">
              <div className="login-card-topline"><div className="login-card-branding"><BrandMark fullWidth className="login-card-logo" /><span className="login-card-label">A TAP MAKES A DIFFERENCE</span></div><Nfc aria-hidden="true" /></div>
              <div className="login-review-stars" aria-hidden="true">{Array.from({ length: 5 }, (_, index) => <Star key={index} />)}</div>
              <p className="login-review-message">Great connections.<br />Lasting impressions.</p>
              <div className="login-card-bottomline"><span>NFC Google Review Card</span><span className="login-card-tap"><Radio aria-hidden="true" /></span></div>
            </div>
            <span className="login-tap-label"><Radio aria-hidden="true" />Built for a single tap</span>
          </div>

          <div className="login-feature-grid">
            {[
              { icon: CreditCard, title: "Instant Profile Sharing", description: "Share your digital identity with a single tap." },
              { icon: Star, title: "NFC Google Review Cards", description: "Make customer feedback easier." },
              { icon: BarChart3, title: "Smart Analytics", description: "Track your digital card engagement." },
              { icon: Nfc, title: "Contactless Experience", description: "Connect seamlessly using NFC technology." },
            ].map(({ icon: Icon, title, description }) => (
              <div key={title} className="login-feature">
                <span className="login-feature-icon"><Icon aria-hidden="true" /></span>
                <div><h2>{title}</h2><p>{description}</p></div>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* Existing authentication controls and handlers are preserved. */}
      <section className="login-form-panel bg-background text-foreground" aria-labelledby="login-form-heading">
        <div className="login-form-stack">
          <div className="login-official-logo"><BrandMark fullWidth className="login-logo" /></div>
          <div className="space-y-1 text-center">
            <h2 id="login-form-heading" className="text-2xl font-bold tracking-tight">Login to Your Account</h2>
            <p className="text-sm text-muted-foreground">Enter your credentials to access your dashboard.</p>
          </div>

          <form onSubmit={handleSubmit} className="space-y-4">
            <div className="space-y-1.5">
              <Label htmlFor="email">Email Address</Label>
              <Input
                id="email"
                type="email"
                autoComplete="email"
                placeholder="you@example.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="password">Password</Label>
              <PasswordInput
                id="password"
                autoComplete="current-password"
                placeholder="••••••••"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
              />
            </div>

            {error && <p className="text-sm text-destructive">{error}</p>}
            {unverifiedEmail && (
              <div className="space-y-2 rounded-lg border border-border bg-muted/40 p-3 text-sm">
                <p className="text-muted-foreground">
                  Didn&apos;t get the email or the link expired? We can send a new verification link to{" "}
                  <span className="font-medium text-foreground break-all">{unverifiedEmail}</span>.
                </p>
                <ResendVerificationButton email={unverifiedEmail} className="w-full" />
              </div>
            )}
            {notActivated && (
              <div className="rounded-lg border border-border bg-muted/40 p-3 text-sm text-muted-foreground">
                Use the latest setup link sent to your email. Buyers who order only for others receive a setup link after payment. Card recipients receive their account-ready email when the order is
                processed. Need help with recipient setup?{" "}
                <Link to="/contact" className="font-medium text-primary hover:underline">
                  Contact us
                </Link>.
              </div>
            )}

            <div className="flex items-center justify-between text-sm">
              <label className="flex items-center gap-2 text-muted-foreground">
                <Checkbox checked={remember} onCheckedChange={(v) => setRemember(v === true)} />
                Remember me
              </label>
              <button
                type="button"
                onClick={() => setForgotOpen(true)}
                className="font-medium text-primary hover:underline"
              >
                Forgot Password?
              </button>
            </div>

            <Button type="submit" variant="gradient" className="w-full" size="lg" disabled={submitting}>
              {submitting ? "Signing in..." : "Login"}
            </Button>
          </form>

          <p className="text-center text-sm text-muted-foreground">
            Bought cards but haven&apos;t set a password?{" "}
            <Link to="/set-password?purpose=purchaser" className="font-medium text-primary hover:underline">Request your account setup link</Link>
          </p>

          <div className="flex items-center gap-3">
            <div className="h-px flex-1 bg-border" />
            <span className="text-xs text-muted-foreground">OR</span>
            <div className="h-px flex-1 bg-border" />
          </div>

          {GOOGLE_CLIENT_ID ? (
            <div className="flex justify-center">
              <GoogleLogin
                onSuccess={handleGoogleSuccess}
                onError={() => toast.error("Google sign-in failed. Please try again.")}
                text="signin_with"
                shape="rectangular"
                width="320"
              />
            </div>
          ) : (
            // Mirrors GoogleLoginView's own 501 "not configured" response —
            // no dead/broken button rendered when the client ID is unset.
            <p className="text-center text-xs text-muted-foreground">
              Google sign-in isn't configured on this deployment yet.
            </p>
          )}

          {redirectTo.startsWith("/checkout") ? (
            // Ordering without an account goes through OTP verification —
            // the account is created automatically after payment.
            <p className="text-center text-sm text-muted-foreground">
              New customer?{" "}
              <Link to="/checkout/verify?redirect=%2Fcheckout" className="font-medium text-primary hover:underline">
                Continue with OTP verification
              </Link>
            </p>
          ) : (
            // Accounts are created from a paid order (no public sign-up).
            <p className="text-center text-sm text-muted-foreground">
              Don&apos;t have an account?{" "}
              <Link to="/shop" className="font-medium text-primary hover:underline">
                Order your card
              </Link>{" "}
              — your account is created with your order.
            </p>
          )}

          <p className="text-center text-xs text-muted-foreground">
            <Link to="/admin/login" className="hover:underline">
              Admin? Sign in here
            </Link>
          </p>

          {/* "/" is the public Home route (PublicLayout in App.tsx) — unguarded,
              so it works whether or not a customer session exists. */}
          <div className="flex justify-center pt-2">
            <Link
              to="/"
              className="group inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-sm font-medium text-muted-foreground transition-colors hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background"
            >
              <ArrowLeft className="size-4 transition-transform group-hover:-translate-x-0.5" aria-hidden="true" />
              Back to Website
            </Link>
          </div>
        </div>
      </section>

      <ForgotPasswordDialog open={forgotOpen} onOpenChange={setForgotOpen} />
    </div>
    </PublicThemeContext.Provider>
  )
}
