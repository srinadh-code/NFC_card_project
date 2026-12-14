import { Globe, Lock, Nfc } from "lucide-react"
import { cn } from "@/lib/utils"
import { BrandMark } from "@/components/layout/BrandMark"

export type NfcCardTone = "front" | "back" | "gold" | "custom"

const TONE_TRIM: Record<NfcCardTone, string> = {
  front: "bg-gradient-brand shadow-[0_25px_60px_rgba(var(--public-shadow-rgb,45,112,179),0.45)]",
  back: "bg-gradient-to-br from-[var(--public-navy,#0C5E9E)]/70 to-[var(--public-accent,#0082C6)]/70",
  gold: "bg-gradient-to-br from-[#F59E0B] via-[#FBBF24] to-[#F59E0B] shadow-[0_25px_60px_rgba(245,158,11,0.4)]",
  // Shifting multi-hue trim signals "customizable" (color/logo/design all
  // configurable), distinct from the fixed brand-gradient/gold finishes.
  custom: "bg-gradient-to-br from-[var(--public-navy,#0C5E9E)] via-[var(--public-navy-mid,#087CC1)] to-[var(--public-accent,#0082C6)] shadow-[0_25px_60px_rgba(var(--public-shadow-rgb,0,130,198),0.4)]",
}

const TONE_BADGE: Record<NfcCardTone, string> = {
  front: "bg-gradient-brand shadow-glow-primary",
  back: "bg-gradient-brand shadow-glow-primary",
  gold: "bg-gradient-to-br from-[#F59E0B] to-[#FBBF24] shadow-[0_4px_14px_rgba(245,158,11,0.4)]",
  custom: "bg-gradient-to-br from-[var(--public-navy,#0C5E9E)] via-[var(--public-navy-mid,#087CC1)] to-[var(--public-accent,#0082C6)] shadow-[0_4px_14px_rgba(var(--public-shadow-rgb,0,130,198),0.4)]",
}

export function NfcCardFace({ tone }: { tone: NfcCardTone }) {
  return (
    <div className={cn("relative h-full w-full overflow-hidden rounded-[22px] p-[1.5px]", TONE_TRIM[tone])}>
      <div className="relative h-full w-full overflow-hidden rounded-[20.5px] bg-gradient-to-br from-[var(--public-navy,#010101)] via-[var(--public-navy-mid,#0C5E9E)] to-[var(--public-navy,#087CC1)] p-5 text-white">
        {/* brushed-metal texture */}
        <div
          className="pointer-events-none absolute inset-0 opacity-[0.05]"
          style={{ backgroundImage: "repeating-linear-gradient(115deg, #fff 0px, #fff 1px, transparent 1px, transparent 3px)" }}
        />
        {/* neon reflection sweep */}
        <div className="pointer-events-none absolute -inset-x-1/2 -top-1/2 h-[200%] w-[80%] rotate-12 bg-gradient-to-r from-transparent via-white/10 to-transparent" />

        <div className="relative flex items-start justify-end">
          <BrandMark variant="compact" className="absolute left-0 top-0 w-20" />
          <div className="flex items-center gap-1 text-white/70">
            <span className="text-[10px] font-semibold tracking-wider">NFC</span>
            <Nfc className="size-4 -rotate-90" />
          </div>
        </div>

        <div className="relative mt-4 flex flex-col items-center text-center sm:mt-6">
          <span className={cn("flex size-9 items-center justify-center rounded-xl", TONE_BADGE[tone])}>
            <Nfc className="size-5" />
          </span>
          <p className="mt-2 text-base font-bold tracking-tight sm:text-lg">VR's GATEWAY</p>
          <p className="text-[9px] font-medium uppercase tracking-[0.25em] text-white/50">Digital Identity</p>
        </div>

        <div className="relative mt-4 flex items-center justify-between text-white/60 sm:mt-6">
          <div className="flex items-center gap-1.5">
            <Globe className="size-3.5" />
            <span className="text-[8px] font-semibold tracking-[0.15em] sm:text-[9px]">TAP · CONNECT · SHARE</span>
          </div>
          <Lock className="size-3.5" />
        </div>
      </div>
    </div>
  )
}

/**
 * Code-built stand-in for the brand's physical NFC card renders. There's no
 * way to pull an image that only exists inline in a chat message onto disk,
 * so this uses the same visual language (dark metal card, chip, NFC mark,
 * brand-gradient trim) instead of a real photo. Swap in real product photography
 * later by dropping files into src/assets and replacing <CardFace/> with <img/>.
 */
export default function NfcCardShowcase() {
  return (
    <div className="relative overflow-hidden rounded-[32px] bg-gradient-to-br from-[var(--public-navy)] via-[var(--public-navy-mid)] to-[var(--public-navy)] p-10 shadow-2xl sm:p-14">
      <div className="pointer-events-none absolute left-1/4 top-1/5 size-72 rounded-full bg-[var(--public-accent)]/30 blur-[100px]" />
      <div className="pointer-events-none absolute bottom-1/5 right-1/4 size-72 rounded-full bg-[var(--public-bright)]/30 blur-[100px]" />

      <div className="relative mx-auto h-[220px] w-full max-w-sm sm:h-[260px]">
        {/* Back card — depth */}
        <div className="absolute inset-0 translate-x-6 translate-y-6 animate-float-slower">
          <div className="h-full w-full rotate-6 opacity-60">
            <NfcCardFace tone="back" />
          </div>
        </div>

        {/* Front card — hero, hover tilt */}
        <div className="absolute inset-0 animate-float-slow">
          <div className="h-full w-full -rotate-3 cursor-pointer transition-transform duration-500 ease-out hover:-rotate-1 hover:scale-[1.03]">
            <NfcCardFace tone="front" />
          </div>
        </div>
      </div>
    </div>
  )
}
