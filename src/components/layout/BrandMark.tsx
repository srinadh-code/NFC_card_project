import type { CSSProperties } from "react"
import { cn } from "@/lib/utils"
import { usePublicSettings } from "@/hooks/usePublicSettings"

type BrandMarkProps = {
  variant?: "full" | "compact" | "icon"
  width?: number | string
  height?: number | string
  className?: string
  alt?: string
  fullWidth?: boolean
}

/** Official artwork, contained without clipping. Admin-uploaded branding stays supported.
 * Compact uses the complete artwork at a smaller size; no wordmark is recreated.
 * The original light background preserves the black tagline on dark surfaces.
 */
export function BrandMark({ variant = "full", width, height, className, alt = "VR's Gateway - THE FUTURE HUB", fullWidth = false }: BrandMarkProps) {
  const { settings } = usePublicSettings()
  const icon = variant === "icon"
  const src = settings.company_logo_url || `/branding/vr-gateway-${fullWidth ? "sidebar" : icon ? "icon" : "full"}.png`
  const style: CSSProperties = { width, height, objectFit: "contain" }
  return <img src={src} alt={alt} width={fullWidth ? 1663 : icon ? 565 : 1679} height={fullWidth ? 656 : 672}
    style={style} className={cn("block h-auto max-w-full shrink-0 bg-[#fbfbfb]", fullWidth ? "w-full max-w-none" : icon ? "w-8" : variant === "compact" ? "w-40" : "w-[180px]", className)} />
}
