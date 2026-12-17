import { useEffect, useRef, useState } from "react"
import { Phone } from "lucide-react"
import { toast } from "sonner"
import { useSupportContact } from "@/hooks/useSupportContact"
import type { SupportContext } from "@/lib/support-contact"
import "./FloatingContactActions.css"

export default function FloatingContactActions({ context }: { context: SupportContext }) {
  const { whatsappHref, callingHref, callingNumber, refreshLinks } = useSupportContact(context)
  const ref = useRef<HTMLElement>(null)
  const [lift, setLift] = useState(0)

  async function openSupport(event: React.MouseEvent<HTMLAnchorElement>, kind: "whatsapp" | "calling") {
    event.preventDefault()
    // Reserve the tab during the user gesture so async refresh does not trigger popup blockers.
    const tab = kind === "whatsapp" ? window.open("about:blank", "_blank") : null
    if (tab) tab.opener = null
    const links = await refreshLinks()
    const href = kind === "whatsapp" ? links.whatsappHref : links.callingHref
    if (!href) { tab?.close(); return }
    if (tab) tab.location.replace(href)
    else window.location.assign(href)
  }

  async function copyNumber() {
    try {
      await navigator.clipboard.writeText(callingNumber)
      toast.success("Support number copied.")
    } catch {
      toast.error("Select and copy the displayed support number.")
    }
  }

  useEffect(() => {
    if (!whatsappHref && !callingHref) return
    if (context === "public") {
      const rail = ref.current
      const viewport = window.visualViewport
      if (!rail || !viewport) return

      // Fixed positioning uses the layout viewport, which can be larger than the visible area.
      const updateInsets = () => {
        const { clientHeight, clientWidth } = document.documentElement
        rail.style.setProperty("--support-viewport-bottom", `${clientHeight - viewport.offsetTop - viewport.height}px`)
        rail.style.setProperty("--support-viewport-right", `${clientWidth - viewport.offsetLeft - viewport.width}px`)
      }
      updateInsets()
      viewport.addEventListener("resize", updateInsets)
      viewport.addEventListener("scroll", updateInsets)
      return () => {
        viewport.removeEventListener("resize", updateInsets)
        viewport.removeEventListener("scroll", updateInsets)
        rail.style.removeProperty("--support-viewport-bottom")
        rail.style.removeProperty("--support-viewport-right")
      }
    }

    let frame = 0
    const measure = () => {
      frame = 0
      const rail = ref.current
      if (!rail || rail.contains(document.activeElement)) return
      const box = rail.getBoundingClientRect()
      const viewport = window.visualViewport
      const height = viewport?.height ?? window.innerHeight
      const offset = viewport?.offsetTop ?? 0
      const computed = getComputedStyle(rail)
      const base = (Number.parseFloat(computed.getPropertyValue("--support-inset")) || 20)
        + (Number.parseFloat(computed.getPropertyValue("--support-safe-bottom")) || 0)
      const obstacles = [...document.querySelectorAll<HTMLElement>(
        "a[href], button, input, textarea, select, [role=button], footer p, footer h4, footer img, [data-support-obstacle]",
      )].filter(el => !rail.contains(el) && !el.closest("[inert]")).map(el => el.getBoundingClientRect())
        .filter(r => r.width && r.height && r.right > box.left - 8 && r.left < box.right + 8 && r.bottom > offset && r.top < offset + height)
      // Prefer the bottom-right, lifting above actionable content when needed.
      // Never change page widths, checkout controls, or the footer to make room.
      let best = 0
      let bestScore = Infinity
      for (let shift = 0; shift <= Math.max(0, height - box.height - base - 88); shift += 12) {
        const bottom = offset + height - base - shift
        const top = bottom - box.height
        const score = obstacles.reduce((sum, r) => sum + Math.max(0, Math.min(bottom + 8, r.bottom) - Math.max(top - 8, r.top)), 0)
        if (score < bestScore) { best = shift; bestScore = score }
        if (score === 0) break
      }
      setLift(best)
    }
    const schedule = () => { if (!frame) frame = requestAnimationFrame(measure) }
    const observer = new ResizeObserver(schedule)
    observer.observe(document.body)
    window.addEventListener("scroll", schedule, { passive: true })
    window.addEventListener("resize", schedule)
    window.visualViewport?.addEventListener("resize", schedule)
    window.visualViewport?.addEventListener("scroll", schedule)
    schedule()
    return () => {
      cancelAnimationFrame(frame)
      observer.disconnect()
      window.removeEventListener("scroll", schedule)
      window.removeEventListener("resize", schedule)
      window.visualViewport?.removeEventListener("resize", schedule)
      window.visualViewport?.removeEventListener("scroll", schedule)
    }
  }, [context, whatsappHref, callingHref])

  if (!whatsappHref && !callingHref) return null

  return (
    <aside
      ref={ref}
      className="floating-contact-actions"
      aria-label="Contact support"
      style={context === "public" ? undefined : { bottom: `calc(var(--support-inset) + var(--support-safe-bottom) + ${lift}px)` }}
    >
      {whatsappHref && (
        <div className="support-action-group">
          <a className="support-action support-whatsapp" href={whatsappHref} onClick={event => void openSupport(event, "whatsapp")} target="_blank" rel="noopener noreferrer" aria-label="Chat on WhatsApp" title="Chat on WhatsApp">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
              <path d="M21 11.5a9 9 0 0 1-13.3 7.9L3 21l1.6-4.7A9 9 0 1 1 21 11.5Z" strokeLinejoin="round" />
              <path d="m8 7 2 3-1.2 1.2a8 8 0 0 0 4 4L14 14l3 2c-.5 1.6-1.6 2-3 1.5-4-1.3-6.2-3.5-7.5-7C6 9 6.5 7.7 8 7Z" fill="currentColor" strokeWidth=".5" strokeLinejoin="round" />
            </svg>
          </a>
          <span className="support-action-tip">Chat on WhatsApp</span>
        </div>
      )}
      {callingHref && (
        <div className="support-action-group">
          <a className="support-action support-call" href={callingHref} onClick={event => void openSupport(event, "calling")} aria-label={`Call Support: ${callingNumber}`} title={`Call Support: ${callingNumber}`}>
            <Phone aria-hidden="true" />
          </a>
          <span className="support-action-tip">Call Support<br /><span className="select-text">{callingNumber}</span>
            <button type="button" className="support-copy-number" onClick={copyNumber} aria-label="Copy support phone number">Copy number</button>
          </span>
        </div>
      )}
    </aside>
  )
}
