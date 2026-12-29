import { useEffect, useState } from "react"
import { Input } from "@/components/ui/input"
import { AlertTriangle, Circle, CircleX, Info, Loader2 } from "lucide-react"
import type { CheckoutRecipient } from "@/store/checkout-verification-store"
import type { RecipientEmailStatus } from "@/hooks/useRecipientEmailAvailability"
import type { RecipientErrors } from "@/lib/checkout-recipients"

export type BulkRecipientErrors = RecipientErrors[]

function EmailCheckRetry({ retryAt, onRetry }: { retryAt: number; onRetry: () => void }) {
  const [now, setNow] = useState(Date.now)
  const seconds = Math.max(0, Math.ceil((retryAt - now) / 1000))
  const waiting = seconds > 0
  useEffect(() => {
    if (!waiting) return
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [waiting])

  return (
    <button type="button" className="font-medium underline disabled:opacity-50" disabled={waiting} onClick={onRetry}>
      {waiting ? `Retry in ${seconds}s` : "Retry"}
    </button>
  )
}

export function BulkRecipientFields({
  count,
  recipients,
  errors,
  emailStatuses = [],
  onRetryEmailCheck,
  onChange,
}: {
  count: number
  recipients: CheckoutRecipient[]
  errors: BulkRecipientErrors
  emailStatuses?: RecipientEmailStatus[]
  onRetryEmailCheck?: (email?: string) => void
  onChange: (index: number, field: keyof CheckoutRecipient, value: string) => void
}) {
  const retryAt = Math.max(0, ...emailStatuses.map((status) => status.state === "rate-limited" ? status.retryAt : 0))
  const reviewCount = recipients.filter((recipient) => recipient.card_type === "REVIEW").length
  const accountCount = reviewCount
    ? new Set(recipients.map((recipient, index) => recipient.email.trim().toLowerCase() || index)).size : count

  return (
    <section className="rounded-2xl border bg-card p-6 shadow-sm" aria-labelledby="recipient-heading">
      <div className="flex items-center justify-between gap-3">
        <h2 id="recipient-heading" className="text-lg font-semibold text-foreground">
          Recipient Details
        </h2>
        <span className="text-xs text-muted-foreground">{recipients.reduce((total, r) => total + (r.quantity ?? 1), 0)} physical cards · {accountCount} recipient accounts · {recipients.length - reviewCount} digital profiles{reviewCount > 0 && <> · {reviewCount} review destinations</>}</span>
      </div>
      <div className="mt-3 flex items-start gap-2 rounded-lg border border-blue-200 bg-blue-50 px-3 py-2 text-sm text-blue-900 dark:border-blue-900/60 dark:bg-blue-950/40 dark:text-blue-100">
        <Info className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <p><strong>Important:</strong> Verify the recipient&apos;s name, email and phone number. These details determine card ownership.</p>
      </div>
      <p className="mt-2 text-sm text-muted-foreground">Enter the full name, email and phone number of the person who will use each card, including when buying for yourself.</p>
      <div className="mt-4 space-y-4">
        {Array.from({ length: count }, (_, index) => (
          <div key={index} className="rounded-xl border bg-background/60 p-4">
            {recipients[index]?.repeat_source_id && <p className="mb-3 text-sm font-semibold">{recipients[index].card_type === "REVIEW" ? "Existing Review Group" : "Existing Profile"}: {recipients[index].profile_name ?? recipients[index].full_name} — recipient details are fixed for this purchase.</p>}
            {recipients[index]?.profile_configuration === "SHARED" && !(recipients[index].card_type === "REVIEW" && recipients[index].repeat_source_id) && <p className="mb-3 rounded-lg bg-primary/10 p-3 text-sm text-foreground">{recipients[index]?.card_type === "REVIEW" ? "Shared Business Review - Business Owner / Manager. All selected NFC Google Review Cards will be linked to this single recipient account and common Google Review destination." : "Shared Business Profile — Profile Owner / Manager. All selected NFC cards will be linked to this single digital profile and recipient account."}</p>}
            <p className="mb-3 text-sm font-medium text-foreground">
              {recipients[index]?.card_type === "REVIEW" && recipients[index].profile_configuration === "SHARED" && !recipients[index].repeat_source_id
                ? <>Shared Business Details · {recipients[index].quantity ?? 1} {(recipients[index].quantity ?? 1) === 1 ? "card" : "cards"}</>
                : <>Recipient {index + 1}{recipients[index]?.card_type && <> · {recipients[index].card_type === "REVIEW" ? "NFC Google Review Card" : "NFC Digital Business Card"}</>}</>}
            </p>
            <div className="grid gap-4 sm:grid-cols-3">
              <div className="space-y-1.5">
                <label htmlFor={`bulk-recipient-name-${index}`} className="text-sm font-medium text-foreground">
                  Full Name
                </label>
                <Input
                  id={`bulk-recipient-name-${index}`}
                  autoComplete={`section-recipient-${index} name`}
                  required
                  readOnly={Boolean(recipients[index]?.repeat_source_id)}
                  value={recipients[index]?.full_name ?? ""}
                  onChange={(event) => onChange(index, "full_name", event.target.value)}
                  aria-invalid={Boolean(errors[index]?.full_name)}
                />
                {errors[index]?.full_name && <p className="text-sm text-destructive">{errors[index].full_name}</p>}
              </div>
              <div className="space-y-1.5">
                <label htmlFor={`bulk-recipient-email-${index}`} className="text-sm font-medium text-foreground">
                  Email Address
                </label>
                <Input
                  id={`bulk-recipient-email-${index}`}
                  type="email"
                  autoComplete={`section-recipient-${index} email`}
                  required
                  readOnly={Boolean(recipients[index]?.repeat_source_id)}
                  value={recipients[index]?.email ?? ""}
                  onChange={(event) => onChange(index, "email", event.target.value)}
                  aria-invalid={Boolean(errors[index]?.email || (
                    emailStatuses[index] && ["invalid", "allocated", "reserved", "duplicate", "network-error", "rate-limited"].includes(emailStatuses[index].state)
                  ))}
                />
                {(() => {
                  const status = emailStatuses[index]
                  const message = errors[index]?.email ?? (
                    status && "message" in status ? status.message : undefined
                  )
                  if (status?.state === "checking") {
                    return <p role="status" className="flex items-center gap-1.5 text-sm text-muted-foreground"><Loader2 className="size-3.5 animate-spin" />Checking email availability...</p>
                  }
                  if (status?.state === "available") return null
                  if (status?.state === "allocated" || status?.state === "reserved") {
                    return (
                      <div role="status" className="space-y-0.5 text-sm text-destructive">
                        <p className="flex items-center gap-1.5"><CircleX className="size-3.5" />{
                          status.state === "reserved" ? "Email Temporarily Reserved"
                            : recipients[index]?.card_type === "REVIEW" ? "Email Unavailable" : "Email Already Assigned"
                        }</p>
                        <p>{message}</p>
                        {onRetryEmailCheck && <button type="button" className="font-medium underline" onClick={() => onRetryEmailCheck(status.email)}>Check again</button>}
                      </div>
                    )
                  }
                  if (status?.state === "network-error") {
                    return (
                      <div role="status" className="flex flex-wrap items-center gap-2 text-sm text-warning">
                        <span className="flex items-center gap-1.5"><AlertTriangle className="size-3.5" />Check Failed: {message}</span>
                        {onRetryEmailCheck && <button type="button" className="font-medium underline" onClick={() => onRetryEmailCheck(status.email)}>Retry</button>}
                      </div>
                    )
                  }
                  if (status?.state === "rate-limited") {
                    return (
                      <div role="status" className="flex flex-wrap items-center gap-2 text-sm text-warning">
                        <span className="flex items-center gap-1.5"><AlertTriangle className="size-3.5" />Check Paused: {message}</span>
                        {onRetryEmailCheck && (
                          <EmailCheckRetry key={retryAt} retryAt={retryAt} onRetry={() => onRetryEmailCheck(status.email)} />
                        )}
                      </div>
                    )
                  }
                  if (status?.state === "invalid" || status?.state === "duplicate" || errors[index]?.email) {
                    return message ? <p role="alert" className="flex items-center gap-1.5 text-sm text-destructive"><CircleX className="size-3.5 shrink-0" />{message}</p> : null
                  }
                  return <p role="status" className="flex items-center gap-1.5 text-sm text-muted-foreground"><Circle className="size-3.5" />Email availability not checked yet.</p>
                })()}
              </div>
              <div className="space-y-1.5">
                <label htmlFor={`bulk-recipient-phone-${index}`} className="text-sm font-medium text-foreground">Phone Number</label>
                <Input
                  id={`bulk-recipient-phone-${index}`}
                  type="tel"
                  autoComplete={`section-recipient-${index} tel`}
                  required
                  readOnly={Boolean(recipients[index]?.repeat_source_id)}
                  placeholder="+919876543210"
                  value={recipients[index]?.phone ?? ""}
                  onChange={(event) => onChange(index, "phone", event.target.value)}
                  aria-invalid={Boolean(errors[index]?.phone)}
                />
                {errors[index]?.phone && <p className="text-sm text-destructive">{errors[index].phone}</p>}
              </div>
            </div>
            {recipients[index]?.card_type === "REVIEW" && (
              <div className="mt-4 space-y-3 border-t pt-4">
                {recipients[index].repeat_source_id ? <>
                  <p className="text-sm font-medium">Existing business details</p>
                  {recipients[index].business_name && <p className="break-words text-sm">{recipients[index].business_name}</p>}
                  <p className="break-all text-sm text-muted-foreground">{recipients[index].google_review_url
                    || "The recipient must configure a Google Review destination before programming verification."}</p>
                </> : <>
                  <div className="space-y-1.5">
                    <label htmlFor={`review-business-name-${index}`} className="text-sm font-medium">Business Name *</label>
                    <Input id={`review-business-name-${index}`} value={recipients[index].business_name ?? ""} maxLength={150} required
                      onChange={(event) => onChange(index, "business_name", event.target.value)}
                      aria-invalid={Boolean(errors[index]?.business_name)}
                      aria-describedby={errors[index]?.business_name ? `review-business-error-${index}` : undefined} />
                    {errors[index]?.business_name && <p id={`review-business-error-${index}`} role="alert" className="text-sm text-destructive">{errors[index].business_name}</p>}
                  </div>
                  <div className="space-y-1.5">
                    <label htmlFor={`review-destination-${index}`} className="text-sm font-medium">Google Maps / Review URL *</label>
                    <Input id={`review-destination-${index}`} type="url" value={recipients[index].google_review_url ?? ""} maxLength={2048} required
                      placeholder="https://maps.app.goo.gl/…" onChange={(event) => onChange(index, "google_review_url", event.target.value)}
                      aria-invalid={Boolean(errors[index]?.google_review_url)}
                      aria-describedby={`review-destination-help-${index}${errors[index]?.google_review_url ? ` review-destination-error-${index}` : ""}`} />
                    {errors[index]?.google_review_url && <p id={`review-destination-error-${index}`} role="alert" className="text-sm text-destructive">{errors[index].google_review_url}</p>}
                    <p id={`review-destination-help-${index}`} className="flex gap-2 rounded-lg bg-primary/5 p-2.5 text-xs text-muted-foreground">
                      <Info className="size-4 shrink-0 text-primary" aria-hidden="true" />
                      Open Google Maps, search for your business, select Share, copy the link and paste it here.
                    </p>
                  </div>
                </>}
              </div>
            )}
          </div>
        ))}
      </div>
    </section>
  )
}
