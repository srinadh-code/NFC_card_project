import { useState, type FormEvent } from "react"
import { Link } from "react-router-dom"
import {
  ThumbsUp,
  Camera,
  AtSign,
  Briefcase,
  PlayCircle,
  Mail,
  Phone,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { toast } from "sonner"
import { usePublicSettings } from "@/hooks/usePublicSettings"
import { buildMailtoHref, buildTelHref } from "@/lib/utils"
import { BrandMark } from "@/components/layout/BrandMark"
import "./Footer.css"

const QUICK_LINKS = [
  { to: "/", label: "Home" },
  { to: "/about", label: "About" },
  { to: "/features", label: "Features" },
  { to: "/shop", label: "Order Card" },
  { to: "/how-it-works", label: "How It Works" },
]

const SHOP_LINKS = [
  { to: "/shop", label: "Order Card" },
  { to: "/track-order", label: "Track Order" },
  { to: "/faq", label: "FAQs" },
  { to: "/contact", label: "Contact Us" },
]

const LEGAL_LINKS = [
  { to: "/terms", label: "Terms & Conditions" },
  { to: "/privacy-policy", label: "Privacy Policy" },
]

const SUPPORT_LINKS = [
  { to: "/contact", label: "Help Center" },
  { to: "/contact", label: "Contact Support" },
]

const SOCIALS = [
  { icon: ThumbsUp, label: "Facebook" },
  { icon: Camera, label: "Instagram" },
  { icon: AtSign, label: "Twitter" },
  { icon: Briefcase, label: "LinkedIn" },
  { icon: PlayCircle, label: "YouTube" },
]

export default function Footer() {
  const [email, setEmail] = useState("")
  const { settings } = usePublicSettings()
  // Admin Dashboard → Settings → General → Support & Website is the source
  // of truth here — falling back to Site Email/Phone (Basic Information)
  // only for a site that hasn't configured Support & Website yet, same as
  // Contact.tsx, so this never regresses to a blank footer row.
  const supportEmail = settings.support_email || settings.site_email
  const supportPhone = settings.support_phone || settings.site_phone
  const mailtoHref = buildMailtoHref(supportEmail)
  const telHref = buildTelHref(supportPhone)

  function handleSubscribe(e: FormEvent) {
    e.preventDefault()
    if (!email.trim()) {
      toast.error("Please enter a valid email address.")
      return
    }
    toast.success("Subscribed! Check your inbox for updates.")
    setEmail("")
  }

  return (
    <footer className="public-footer">
      <div className="container-page py-8 sm:py-10">
        <div className="grid grid-cols-2 gap-6 sm:grid-cols-3 lg:grid-cols-6 lg:gap-6">
          <div className="col-span-2 sm:col-span-3 lg:col-span-2">
            <Link to="/" className="flex items-center gap-2">
              <span className="original-theme contents">
                <BrandMark width={210} className="footer-logo" />
              </span>
            </Link>
            <p className="mt-2.5 max-w-xs text-sm text-[#9CA3AF]">
              Smart NFC digital business cards that help professionals share their contact
              details, social profiles, and portfolios with a single tap.
            </p>
            <div className="mt-3 flex flex-col gap-1.5 text-sm text-slate-400">
              {mailtoHref && (
                <a href={mailtoHref} className="flex items-center gap-2 transition-colors duration-200 hover:text-[var(--public-bright)]">
                  <Mail className="size-3.5 shrink-0" />
                  {supportEmail}
                </a>
              )}
              {telHref && (
                <a href={telHref} className="flex items-center gap-2 transition-colors duration-200 hover:text-[var(--public-bright)]">
                  <Phone className="size-3.5 shrink-0" />
                  {supportPhone}
                </a>
              )}
            </div>
            <div className="mt-3 flex items-center gap-1.5">
              {SOCIALS.map(({ icon: Icon, label }) => (
                <a
                  key={label}
                  href="#"
                  aria-label={label}
                  className="flex size-8 items-center justify-center rounded-full border border-white/15 text-[#9CA3AF] transition-all duration-200 hover:border-[var(--public-bright)]/50 hover:bg-white/10 hover:text-white hover:shadow-[0_0_16px_rgba(var(--public-shadow-rgb),0.35)]"
                >
                  <Icon className="size-3.5" />
                </a>
              ))}
            </div>
          </div>

          <div>
            <h4 className="text-sm font-semibold text-white">Quick Links</h4>
            <ul className="mt-2.5 space-y-1.5">
              {QUICK_LINKS.map((l) => (
                <li key={l.label}>
                  <Link to={l.to} className="text-sm text-[#9CA3AF] transition-colors duration-200 hover:text-[var(--public-bright)]">
                    {l.label}
                  </Link>
                </li>
              ))}
            </ul>
          </div>

          <div>
            <h4 className="text-sm font-semibold text-white">Shop</h4>
            <ul className="mt-2.5 space-y-1.5">
              {SHOP_LINKS.map((l) => (
                <li key={l.label}>
                  <Link to={l.to} className="text-sm text-[#9CA3AF] transition-colors duration-200 hover:text-[var(--public-bright)]">
                    {l.label}
                  </Link>
                </li>
              ))}
            </ul>
          </div>

          <div>
            <h4 className="text-sm font-semibold text-white">Legal</h4>
            <ul className="mt-2.5 space-y-1.5">
              {LEGAL_LINKS.map((l) => (
                <li key={l.label}>
                  <Link to={l.to} className="text-sm text-[#9CA3AF] transition-colors duration-200 hover:text-[var(--public-bright)]">
                    {l.label}
                  </Link>
                </li>
              ))}
            </ul>
            <h4 className="mt-3.5 text-sm font-semibold text-white">Support</h4>
            <ul className="mt-2.5 space-y-1.5">
              {SUPPORT_LINKS.map((l, i) => (
                <li key={l.label + i}>
                  <Link to={l.to} className="text-sm text-[#9CA3AF] transition-colors duration-200 hover:text-[var(--public-bright)]">
                    {l.label}
                  </Link>
                </li>
              ))}
            </ul>
          </div>

          <div className="col-span-2 sm:col-span-3 lg:col-span-1">
            <h4 className="text-sm font-semibold text-white">Newsletter</h4>
            <p className="mt-2.5 text-sm text-[#9CA3AF]">
              Get product updates and offers in your inbox.
            </p>
            <form onSubmit={handleSubscribe} className="mt-2.5 flex flex-col gap-2">
              <Input
                type="email"
                placeholder="you@email.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="h-8 border-white/15 bg-white/5 text-sm text-white placeholder:text-[#9CA3AF] focus-visible:border-[var(--public-bright)]/50 focus-visible:ring-[var(--public-bright)]/30"
              />
              <Button
                type="submit"
                size="sm"
                className="w-full rounded-xl bg-gradient-brand text-white shadow-[0_4px_14px_rgba(var(--public-shadow-rgb),0.4)] transition-all duration-200 hover:shadow-[0_6px_20px_rgba(var(--public-shadow-rgb),0.55)] hover:brightness-110"
              >
                Subscribe
              </Button>
            </form>
          </div>
        </div>
      </div>

      <svg className="footer-waves" viewBox="0 0 1440 40" preserveAspectRatio="none" aria-hidden="true" focusable="false">
        <defs>
          <linearGradient id="footer-wave-blue" x1="0" y1="0" x2="1" y2="0">
            <stop offset="0%" stopColor="#0082c6" />
            <stop offset="100%" stopColor="#087cc1" />
          </linearGradient>
        </defs>
        <path fill="#0082c6" fillOpacity=".2" d="M0 14C240 42 420 0 720 12S1200 40 1440 8V40H0Z" />
        <path fill="#087cc1" fillOpacity=".45" d="M0 25C280 0 480 40 800 22S1200 8 1440 23V40H0Z" />
        <path fill="url(#footer-wave-blue)" d="M0 33C300 17 500 40 780 31S1200 19 1440 32V40H0Z" />
      </svg>
      <div className="footer-bottom">
        <div className="container-page flex flex-col items-center justify-between gap-2 py-3.5 sm:flex-row">
          <p className="text-xs text-[#9CA3AF]">
            © 2026 {settings.site_name}. All rights reserved.
          </p>
          <div className="flex items-center gap-2">
            {["VISA", "Mastercard", "UPI"].map((p) => (
              <span
                key={p}
                className="rounded-md border border-white/15 bg-white/5 px-2.5 py-1 text-[10px] font-semibold tracking-wide text-[#9CA3AF]"
              >
                {p}
              </span>
            ))}
          </div>
        </div>
      </div>
    </footer>
  )
}
