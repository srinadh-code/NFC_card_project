import "./DashboardSidebar.css"
﻿import { NavLink, useNavigate } from "react-router-dom"
import {
  Activity,
  BarChart3,
  Briefcase,
  CreditCard,
  Inbox,
  LayoutDashboard,
  Link2,
  LogOut,
  MapPin,
  MessageSquareQuote,
  QrCode,
  Settings,
  Star,
  ShoppingBag,
  UserCircle,
} from "lucide-react"
import { cn } from "@/lib/utils"
import { useCustomerAuthStore, useIsPurchaser, useIsRecipient } from "@/store/auth-store"
import { useGoogleReview } from "@/hooks/useGoogleReview"
import { SidebarBranding } from "@/components/layout/SidebarBranding"

// recipientOnly: Customer Dashboard / digital-profile pages, hidden for a
// purchaser-only account (the routes themselves are guarded in App.tsx).
const NAV_ITEMS = [
  { to: "/dashboard", label: "Dashboard", icon: LayoutDashboard, recipientOnly: true },
  { to: "/my-card", label: "My Cards", icon: CreditCard, recipientOnly: true },
  { to: "/profile", label: "My Profile", icon: UserCircle, recipientOnly: true },
  { to: "/services", label: "Services", icon: Briefcase, recipientOnly: true },
  { to: "/social-links", label: "Social Links", icon: Link2, recipientOnly: true },
  { to: "/qr-code", label: "QR Code", icon: QrCode, recipientOnly: true },
  { to: "/analytics", label: "Analytics", icon: BarChart3, recipientOnly: true },
  { to: "/enquiries", label: "Enquiries", icon: Inbox, recipientOnly: true },
  { to: "/activity", label: "Activity", icon: Activity, recipientOnly: true },
  { to: "/orders", label: "Orders", icon: ShoppingBag },
  { to: "/addresses", label: "Addresses", icon: MapPin },
  { to: "/testimonials", label: "My Testimonials", icon: MessageSquareQuote },
  { to: "/settings", label: "Settings", icon: Settings },
]

interface CustomerSidebarProps {
  onNavigate?: () => void
}

export function CustomerSidebar({ onNavigate }: CustomerSidebarProps) {
  const navigate = useNavigate()
  const logout = useCustomerAuthStore((s) => s.logout)
  const access = useGoogleReview()
  // Same login, second dashboard — for accounts that also bought cards.
  const isPurchaser = useIsPurchaser()
  const isRecipient = useIsRecipient()
  const navItems = NAV_ITEMS.filter((item) => {
    if (item.to === "/dashboard" || item.to === "/my-card") return isRecipient
    return access.data?.digital_access || !("recipientOnly" in item && item.recipientOnly)
  })

  return (
    <div className="dashboard-sidebar flex h-full flex-col text-sidebar-foreground">
      <SidebarBranding />

      <nav className="flex-1 space-y-1 overflow-y-auto px-3 py-2">
        {access.data?.eligible && <NavLink to="/google-review" onClick={onNavigate} className={({ isActive }) => cn("flex items-center gap-3 rounded-xl px-3 py-2.5 text-sm font-medium", isActive ? "bg-gradient-brand text-white" : "text-sidebar-foreground hover:bg-sidebar-accent/50")}><Star className="size-4.5" />Google Review</NavLink>}
        {navItems.map((item) => (
          <NavLink
            key={item.to}
            to={item.to}
            onClick={onNavigate}
            className={({ isActive }) =>
              cn(
                "flex items-center gap-3 rounded-xl px-3 py-2.5 text-sm font-medium transition-colors",
                isActive
                  ? "bg-gradient-brand text-white shadow-glow-primary"
                  : "text-sidebar-foreground hover:bg-sidebar-accent/50 hover:text-white",
              )
            }
          >
            <item.icon className="size-4.5" />
            {item.label}
          </NavLink>
        ))}
      </nav>

      <div className="space-y-1 border-t border-white/10 p-3">
        {isPurchaser && (
          <NavLink
            to="/purchaser"
            onClick={onNavigate}
            className="flex w-full items-center gap-3 rounded-lg bg-[#EAF5FC] px-3 py-2.5 text-sm font-semibold text-[#0C5E9E] shadow-[inset_3px_0_0_#F79633] transition-colors hover:bg-[#EAF5FC]/90"
          >
            <ShoppingBag className="size-4.5" />
            Switch to Purchaser Dashboard
          </NavLink>
        )}
        <button
          onClick={() => {
            logout()
            navigate("/login")
          }}
          className="flex w-full items-center gap-3 rounded-lg px-3 py-2.5 text-sm font-medium text-sidebar-foreground transition-colors hover:bg-sidebar-accent/50 hover:text-red-400"
        >
          <LogOut className="size-4.5" />
          Logout
        </button>
      </div>
    </div>
  )
}
