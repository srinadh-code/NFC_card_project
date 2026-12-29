import { useEffect, useState, type FormEvent } from "react"
import { Link, useLocation } from "react-router-dom"
import { useMutation, useQueryClient } from "@tanstack/react-query"
import { Copy, Download, Loader2, Pencil, Printer, QrCode, Share2, Star } from "lucide-react"
import { toast } from "sonner"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { StatusBadge } from "@/components/admin/StatusBadge"
import { ErrorState } from "@/components/customer/ErrorState"
import { downloadQrPng, downloadQrSvg, downloadQrPdf, getQrPngDataUrl, shareOrCopyLink } from "@/components/customer/qr-utils"
import { googleReviewApi, nfcApi, ApiError, fieldErrorMessage, toFrontendCard, type GoogleReviewDestination } from "@/lib/api"
import { googleReviewKey, useGoogleReview } from "@/hooks/useGoogleReview"
import { useCustomerAuthStore } from "@/store/auth-store"
import { refreshCustomerCards } from "@/lib/customer-card-queries"
import { populateQrPrintDocument } from "@/lib/qr-print"
import { safeNfcDestination } from "@/lib/nfc-destination"
import { CopyLink } from "@/components/common/CopyLink"
import { safeProgrammingUrl } from "@/lib/programming-url"

function ReviewQr({ url, businessName, assigned }: { url: string; businessName: string; assigned: boolean }) {
  const [qrResult, setQrResult] = useState({ url: "", image: "", error: false })
  const [busy, setBusy] = useState(false)
  const qrImage = qrResult.url === url ? qrResult.image : ""
  const qrError = qrResult.url === url && qrResult.error

  useEffect(() => {
    let current = true
    void getQrPngDataUrl(url).then((image) => {
      if (current) setQrResult({ url, image, error: false })
    }).catch(() => {
      if (current) setQrResult({ url, image: "", error: true })
    })
    return () => { current = false }
  }, [url])

  async function exportQr(kind: "png" | "svg" | "pdf") {
    setBusy(true)
    try {
      if (kind === "png") await downloadQrPng(url, "google-review-qr.png")
      else if (kind === "svg") await downloadQrSvg(url, "google-review-qr.svg")
      else await downloadQrPdf(url, "google-review-qr.pdf", businessName)
    } catch { toast.error("Couldn't download the QR code. Please try again.") }
    finally { setBusy(false) }
  }

  async function copy() {
    try { await navigator.clipboard.writeText(url); toast.success("NFC Google Review Card link copied.") }
    catch { toast.error("Couldn't copy the link.") }
  }

  async function share() {
    const result = await shareOrCopyLink(url, businessName)
    if (result === "copied") toast.success("NFC Google Review Card link copied.")
    if (result === "failed") toast.error("Couldn't share the link.")
  }

  function print() {
    if (!qrImage) return
    const iframe = document.createElement("iframe")
    Object.assign(iframe.style, { position: "fixed", width: "0", height: "0" })
    document.body.appendChild(iframe)
    const doc = iframe.contentWindow?.document
    if (doc) {
      populateQrPrintDocument(doc, qrImage, businessName)
      iframe.contentWindow?.focus()
      iframe.contentWindow?.print()
    }
    setTimeout(() => iframe.remove(), 1000)
  }

  return <section aria-label="Review QR code" className="space-y-3 rounded-xl border bg-background/50 p-4">
    <h4 className="font-semibold">Review QR code</h4>
    {assigned && <p className="text-sm text-muted-foreground">Activate this assigned card before customers scan it or tap the NFC card.</p>}
    <div className="flex justify-center rounded-xl border bg-white p-4">
      {qrImage ? <img src={qrImage} width={200} height={200} alt="Google Review QR code" />
        : <p className="py-10 text-sm text-slate-600">{qrError ? "Couldn't generate the QR preview. Downloads remain available." : "Generating QR code…"}</p>}
    </div>
    <p className="break-all text-xs text-muted-foreground">{url}</p>
    <div className="flex flex-wrap gap-2">
      <Button size="sm" onClick={() => exportQr("png")} disabled={busy}><Download />PNG</Button>
      <Button size="sm" variant="outline" onClick={() => exportQr("svg")} disabled={busy}>SVG</Button>
      <Button size="sm" variant="outline" onClick={() => exportQr("pdf")} disabled={busy}>PDF</Button>
      <Button size="sm" variant="outline" onClick={print} disabled={!qrImage}><Printer />Print</Button>
      <Button size="sm" variant="outline" onClick={copy}><Copy />Copy</Button>
      <Button size="sm" variant="outline" onClick={share}><Share2 />Share</Button>
    </div>
  </section>
}

function ReviewDestinationSection({ destination, showInitialQr }: { destination: GoogleReviewDestination; showInitialQr: boolean }) {
  const customer = useCustomerAuthStore((state) => state.customer)
  const queryClient = useQueryClient()
  const [editing, setEditing] = useState(false)
  const [businessName, setBusinessName] = useState(destination.business_name)
  const [reviewUrl, setReviewUrl] = useState(destination.google_review_url)
  const [selectedCardId, setSelectedCardId] = useState<number>()
  const connectedCards = [...destination.cards].sort((first, second) =>
    Number(first.configuration === "EXISTING") - Number(second.configuration === "EXISTING"))
  const qrCards = destination.cards.filter((card) => (card.status === "ACTIVE" || (card.status === "ASSIGNED" && card.purchase_type !== "REPLACEMENT"))
    && safeProgrammingUrl(card.programming_url, import.meta.env.DEV))
  const qrCard = qrCards.find((card) => card.id === selectedCardId)
    ?? (showInitialQr && selectedCardId === undefined ? qrCards.find((card) => card.status === "ACTIVE") ?? qrCards[0] : undefined)
  const qrUrl = destination.configured && qrCard ? safeProgrammingUrl(qrCard.programming_url, import.meta.env.DEV) : null
  const title = destination.business_name || "Unnamed review destination"
  const savedUrl = safeNfcDestination(destination.google_review_url, window.location.origin)
  const savedDestination = savedUrl && /^https:\/\/(?:search|www|maps)\.google\.com\//.test(savedUrl) ? savedUrl : null
  const inputId = destination.id === "legacy" ? "" : '-' + destination.id

  const save = useMutation({
    mutationFn: () => googleReviewApi.update({ business_name: businessName.trim(), google_review_url: reviewUrl.trim(), group_id: destination.id }),
    onSuccess: (updated) => {
      queryClient.setQueryData(googleReviewKey(customer?.id), updated)
      setEditing(false)
      void refreshCustomerCards(queryClient, customer?.id)
      toast.success("Business settings saved.")
    },
    onError: (error) => toast.error(error instanceof ApiError ? error.message : "Couldn't save the destination."),
  })
  const activate = useMutation({
    mutationFn: (id: number) => nfcApi.activateAssigned(String(id)),
    onSuccess: () => refreshCustomerCards(queryClient, customer?.id),
    onError: (error) => toast.error(error instanceof ApiError ? error.message : "Could not activate this card."),
  })
  const reviewUrlError = save.error instanceof ApiError ? fieldErrorMessage(save.error.errors, "google_review_url") : null
  const businessNameError = save.error instanceof ApiError ? fieldErrorMessage(save.error.errors, "business_name") : null

  function editDestination() {
    save.reset()
    setBusinessName(destination.business_name)
    setReviewUrl(destination.google_review_url)
    setEditing(true)
  }

  return <Card id={'review-' + destination.id} className="scroll-mt-20 rounded-2xl">
    <CardHeader>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <CardTitle className="break-words">{title}</CardTitle>
        <Badge variant={destination.configured ? "success" : "secondary"}>{destination.configured ? "Configured" : "Setup required"}</Badge>
      </div>
      {destination.order_number && <CardDescription>Original order {destination.order_number}</CardDescription>}
      <div className="flex flex-wrap gap-2 pt-1">
        <Badge variant="secondary">{destination.id === "legacy" && !destination.order_number ? "Existing destination" : destination.configuration === "SHARED" ? "Shared Business Review" : "Individual Review"}</Badge>
        <Badge variant="outline">{destination.cards.length} linked</Badge>
        <Badge variant="success">{destination.counts.active} Active</Badge>
        <Badge variant="secondary">{destination.counts.inactive} Inactive</Badge>
        <Badge variant="destructive">{destination.counts.lost ?? 0} Lost</Badge>
        {destination.total_cards > destination.cards.length && <Badge variant="outline">{destination.total_cards - destination.cards.length} pending assignment</Badge>}
      </div>
    </CardHeader>
    <CardContent className="space-y-4">
      <div className="flex flex-wrap items-end gap-2">
        {savedDestination ? <CopyLink url={savedDestination} label="Google Review Destination" copyLabel="Copy destination" />
          : <p className="text-sm text-muted-foreground">Save a valid Google Maps business link or direct review link to configure this destination.</p>}
        {!editing && <Button type="button" size="sm" variant="outline" onClick={editDestination}><Pencil />Edit Destination</Button>}
      </div>
      {editing && (
        <form onSubmit={(event: FormEvent) => { event.preventDefault(); if (!save.isPending) save.mutate() }} className="space-y-3 rounded-xl border bg-background/50 p-4">
          {destination.total_cards > 1 && <p className="text-sm text-muted-foreground">Changes apply to every card linked to this review group.</p>}
          <div className="space-y-2">
            <Label htmlFor={'review-business-name' + inputId}>Business name</Label>
            <Input id={'review-business-name' + inputId} required maxLength={150} value={businessName}
              onChange={(event) => setBusinessName(event.target.value)} aria-invalid={!!businessNameError}
              aria-describedby={businessNameError ? 'review-business-name-error' + inputId : undefined} />
            {businessNameError && <p id={'review-business-name-error' + inputId} role="alert" className="text-sm text-destructive">{businessNameError}</p>}
          </div>
          <div className="space-y-2">
            <Label htmlFor={'google-review-url' + inputId}>Google Maps / Google Review URL</Label>
            <Input id={'google-review-url' + inputId} required type="url" maxLength={2048} value={reviewUrl}
              placeholder="https://maps.app.goo.gl/your-business" onChange={(event) => setReviewUrl(event.target.value)}
              aria-invalid={!!reviewUrlError} aria-describedby={reviewUrlError ? 'google-review-url-error' + inputId : undefined} />
            <p className="text-xs text-muted-foreground">In Google Maps, choose Share and copy the link to your business.</p>
            {reviewUrlError && <p id={'google-review-url-error' + inputId} role="alert" className="text-sm text-destructive">{reviewUrlError}</p>}
          </div>
          {save.isError && !reviewUrlError && !businessNameError && <p role="alert" className="text-sm text-destructive">{save.error.message}</p>}
          <div className="flex flex-wrap gap-2">
            <Button type="submit" disabled={save.isPending}>{save.isPending ? "Saving…" : "Save Changes"}</Button>
            <Button type="button" variant="outline" disabled={save.isPending} onClick={() => setEditing(false)}>Cancel</Button>
          </div>
        </form>
      )}
      <div className="space-y-3 border-t pt-4">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h3 className="font-semibold">Connected Physical Cards ({destination.cards.length})</h3>
          <p className="text-xs text-muted-foreground">{destination.stats.taps} NFC taps · {destination.stats.qr_scans} QR scans · {destination.stats.total} Total opens</p>
        </div>
        {connectedCards.map((card) => (
          <article key={card.id} className="space-y-2 rounded-xl border bg-background/50 p-3" aria-label={card.uid}>
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="min-w-0 space-y-1">
                <h4 className="text-sm font-semibold">{card.purchase_type === "REPLACEMENT" ? "Replacement Card" : card.configuration === "EXISTING" ? "Additional Card" : destination.id === "legacy" ? "NFC Google Review Card" : "Original Card"}</h4>
                {card.replaces_card_id && <p className="text-xs text-muted-foreground">Replaces Card #{card.replaces_card_id}</p>}
                {card.replacement?.card_id && <p className="text-xs text-muted-foreground">Replaced by Card #{card.replacement.card_id}</p>}
                <p className="break-all font-mono text-xs text-muted-foreground">{card.uid} · {card.serial_number}</p>
                {card.order_number && <p className="text-xs text-muted-foreground">Order {card.order_number}</p>}
                {card.stats && <p className="text-xs text-muted-foreground">{card.stats.taps} NFC taps · {card.stats.qr_scans} QR scans</p>}
              </div>
              <StatusBadge status={toFrontendCard(card).status} />
            </div>
            <div className="flex flex-wrap gap-2">
              {card.status === "ASSIGNED" && (card.purchase_type !== "REPLACEMENT" || card.programmed_at) && <Button size="sm" variant="outline" disabled={activate.isPending} onClick={() => activate.mutate(card.id)}>Activate Card</Button>}
              {destination.configured && qrCards.some((available) => available.id === card.id) && (
                <Button type="button" size="sm" variant="outline" aria-pressed={qrCard?.id === card.id} onClick={() => setSelectedCardId(card.id)}>
                  <QrCode />{qrCard?.id === card.id ? "QR selected" : "Show QR"}
                </Button>
              )}
            </div>
          </article>
        ))}
        {!destination.cards.length ? <p className="text-sm text-muted-foreground">NFC link and QR code will appear automatically after a physical NFC Google Review Card is assigned.</p>
          : !destination.configured ? <p className="text-sm text-muted-foreground">Save your business name and Google Maps destination to configure the QR code.</p>
          : qrUrl && qrCard ? <ReviewQr url={qrUrl} businessName={title} assigned={qrCard.status === "ASSIGNED"} />
          : !qrCards.length ? <p className="text-sm text-muted-foreground">The public NFC link is unavailable for these cards.</p> : null}
      </div>
    </CardContent>
  </Card>
}

export default function GoogleReview() {
  const query = useGoogleReview()
  const { hash } = useLocation()
  useEffect(() => {
    if (query.data && hash) document.getElementById(hash.slice(1))?.scrollIntoView({ block: "start" })
  }, [query.data?.eligible, hash])
  if (query.isPending) return <div className="flex justify-center p-12"><Loader2 className="size-6 animate-spin" aria-label="Loading Google Review" /></div>
  if (query.isError) return <ErrorState error={query.error} onRetry={() => query.refetch()} />
  if (!query.data.eligible) return <div className="mx-auto max-w-xl space-y-4 rounded-2xl border bg-card p-6"><h1 className="text-xl font-bold">NFC Google Review Card</h1><p className="text-muted-foreground">This account has no NFC Google Review Card allocation. An order purchased for someone else belongs in your purchase history.</p><Button asChild><Link to="/shop">View cards</Link></Button><Button variant="outline" asChild><Link to="/purchaser/orders">My orders</Link></Button></div>

  const { data } = query
  const active = data.cards.filter((card) => card.status === "ACTIVE").length
  const inactive = data.cards.filter((card) => card.status === "INACTIVE").length
  const lost = data.cards.filter((card) => card.status === "LOST").length
  const destinations = data.destinations ?? [{
    ...data, id: data.group_id ?? "legacy", configuration: data.configuration ?? "INDIVIDUAL",
    order_number: data.groups?.find((group) => group.id === data.group_id)?.order_number ?? null,
    total_cards: data.total_cards ?? data.cards.length,
    counts: { total: data.cards.length, active, inactive, lost, awaiting_activation: 0 },
  }]
  const counts = data.card_counts ?? { total: data.cards.length, active, inactive, lost, review_destinations: destinations.length }
  return <div className="mx-auto max-w-5xl space-y-5">
    <div>
      <h1 className="flex items-center gap-2 text-2xl font-bold"><Star className="size-6 text-primary" />NFC Google Review Cards</h1>
      <p className="mt-1 text-muted-foreground">Manage your review destinations and connected cards.</p>
    </div>
    <div className="grid grid-cols-2 gap-3 lg:grid-cols-5" aria-label="NFC Google Review Card totals">
      {([["Total NFC Google Review Cards", counts.total], ["Review Destinations", counts.review_destinations],
        ["Active Cards", counts.active], ["Inactive Cards", counts.inactive], ["Lost Cards", counts.lost ?? lost]] as const).map(([label, value]) => (
        <Card key={label}><CardContent className="p-4"><p className="text-sm text-muted-foreground">{label}</p><p className="mt-2 text-2xl font-semibold">{value}</p></CardContent></Card>
      ))}
    </div>
    <section className="space-y-4" aria-label="My Review Destinations">
      <h2 className="text-lg font-semibold">My Review Destinations</h2>
      {destinations.length ? destinations.map((destination) => (
        <ReviewDestinationSection key={destination.id} destination={destination} showInitialQr={destinations.length === 1} />
      )) : <p className="rounded-xl border border-dashed p-4 text-muted-foreground">No review destinations are available for these cards. Contact support about the card assignment.</p>}
    </section>
    <p className="text-xs text-muted-foreground">These counts record opens of your review card link. They do not measure submitted Google reviews.</p>
  </div>
}
