import { useEffect } from "react"
import { Outlet } from "react-router-dom"
import Navbar from "@/components/layout/Navbar"
import Footer from "@/components/layout/Footer"
import FloatingContactActions from "@/components/layout/FloatingContactActions"
import { AnnouncementBanner } from "@/components/marketing/AnnouncementBanner"
import { usePublicSettings } from "@/hooks/usePublicSettings"
import { PublicThemeContext } from "@/lib/theme-scope"

export default function PublicLayout() {
  const { settings } = usePublicSettings()

  // index.html's static <title> is only the pre-hydration/no-JS fallback —
  // once settings load, the tab title reflects the live site name.
  useEffect(() => {
    if (settings.site_name) document.title = settings.site_name
  }, [settings.site_name])

  return (
    <PublicThemeContext.Provider value={true}>
      <div className="public-theme flex min-h-screen flex-col bg-background text-foreground">
        <AnnouncementBanner />
        <Navbar />
        <main className="flex-1">
          <Outlet />
        </main>
        <Footer />
        <FloatingContactActions context="public" />
      </div>
    </PublicThemeContext.Provider>
  )
}
