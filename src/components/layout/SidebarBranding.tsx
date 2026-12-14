import { useId } from "react"
import { BrandMark } from "@/components/layout/BrandMark"
import "./DashboardSidebar.css"

/** Shared decorative header; the official artwork and CMS logo source stay intact. */
export function SidebarBranding() {
  const logoFilterId = `sidebar-logo-${useId().replace(/:/g, "")}`

  return (
    <div className="dashboard-sidebar-branding">
      <svg
        className="dashboard-sidebar-branding-curve"
        viewBox="0 0 250 110"
        preserveAspectRatio="none"
        xmlns="http://www.w3.org/2000/svg"
        aria-hidden="true"
        focusable="false"
      >
        <defs>
          {/* Key out only near-white background pixels, without recolouring the logo. */}
          <filter id={logoFilterId} colorInterpolationFilters="sRGB" x="0" y="0" width="100%" height="100%">
            <feColorMatrix in="SourceGraphic" values="1 0 0 0 0  1 0 0 0 0  1 0 0 0 0  0 0 0 1 0" result="red" />
            <feColorMatrix in="SourceGraphic" values="0 1 0 0 0  0 1 0 0 0  0 1 0 0 0  0 0 0 1 0" result="green" />
            <feColorMatrix in="SourceGraphic" values="0 0 1 0 0  0 0 1 0 0  0 0 1 0 0  0 0 0 1 0" result="blue" />
            <feBlend in="red" in2="green" mode="darken" result="redGreen" />
            <feBlend in="redGreen" in2="blue" mode="darken" />
            <feComponentTransfer>
              <feFuncR type="discrete" tableValues="0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 1" />
            </feComponentTransfer>
            <feColorMatrix values="0 0 0 0 0  0 0 0 0 0  0 0 0 0 0  -1 0 0 0 1" />
            <feComposite in="SourceGraphic" operator="in" />
          </filter>
        </defs>
        <path d="M0 0 H250 V87 Q125 123 0 87 Z" fill="#EAF5FC" />
      </svg>
      <div className="dashboard-sidebar-logo" style={{ filter: `url(#${logoFilterId})` }}>
        <BrandMark fullWidth />
      </div>
    </div>
  )
}
