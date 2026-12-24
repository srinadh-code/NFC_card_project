import { useId, useState } from "react"
import { useMutation, useQueryClient } from "@tanstack/react-query"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { CopyLink } from "@/components/common/CopyLink"
import { StatusBadge } from "@/components/admin/StatusBadge"
import { adminFulfilmentApi, fulfilmentConfiguration, ApiError, type FulfilmentCard } from "@/lib/api"

export function AssignedCardsProgramming({ cards }: { cards: FulfilmentCard[] }) {
  const client = useQueryClient()
  const readbackId = useId()
  const [readbacks, setReadbacks] = useState<Record<number, string>>({})
  const mutation = useMutation({
    mutationFn: ({ id, confirmed, readback }: { id: number; confirmed: boolean; readback?: string }) =>
      adminFulfilmentApi.programming(id, confirmed, readback),
    onSuccess: (_, { id }) => {
      setReadbacks((current) => ({ ...current, [id]: "" }))
      void client.invalidateQueries({ predicate: (query) => String(query.queryKey[0]).startsWith("admin-") })
      toast.success("Manual programming confirmation saved.")
    },
    onError: (err) => toast.error(err instanceof ApiError ? err.message : "Could not save programming confirmation."),
  })
  const programmed = cards.filter((card) => card.programmed_at).length
  return <section className="space-y-3">
    <h3 className="font-semibold">Assigned Cards &amp; Programming</h3>
    <p className="text-sm text-muted-foreground">Assigned: {cards.length} · Programmed and tested: {programmed} · Programming remaining: {cards.length - programmed}</p>
    <p className="text-xs text-muted-foreground">Write each card's programming URL in My NFC. Test the physical card before recording confirmation.</p>
    {!cards.length && <p className="text-sm text-muted-foreground">No physical cards assigned yet.</p>}
    {cards.map((card) => <div key={card.id} className="space-y-3 rounded-xl border bg-card p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 text-sm">
          {card.card_type === "REVIEW" && card.business_name
            ? <p className="break-all font-medium"><span className="font-mono">{card.uid}</span> · {card.business_name}</p>
            : <p className="break-all font-mono font-medium">{card.uid}</p>}
          <p className="break-all text-muted-foreground">Serial: {card.serial_number}</p>
          <p>{card.recipient_name}{(card.card_type !== "REVIEW" || card.order_number) && <> · {card.order_number}</>}</p>
          {card.replaces_card_id && <p className="text-muted-foreground">Replacement for Card #{card.replaces_card_id}</p>}
        </div>
        <StatusBadge status={card.status.toLowerCase().replace(/^./, (value) => value.toUpperCase())} />
      </div>
      {card.card_type === "REVIEW" && <>
        <p className="text-xs text-muted-foreground">{fulfilmentConfiguration(card.configuration ?? "LEGACY", card.card_type)}{card.review_group && ` · Review group #${card.review_group}`}</p>
        {card.review_destination && <CopyLink url={card.review_destination} label="Google Review destination" copyLabel="Copy destination" openLabel="Open destination to verify" />}
        {card.review_unavailable && <p className="text-sm text-muted-foreground">{card.review_unavailable}</p>}
        {!card.order_id && <p className="text-sm text-muted-foreground">An associated order is required to record a programming test.</p>}
      </>}
      {card.profile_path && <a className="block break-all text-sm text-primary hover:underline" href={card.profile_url ?? card.profile_path} target="_blank" rel="noreferrer">Profile: {card.profile_path}</a>}
      {card.programming_url ? <CopyLink url={card.programming_url} label="NFC Programming URL" copyLabel="Copy NFC Programming URL" readOnlyField openLabel={card.card_type === "REVIEW" ? "Open Programming URL" : "Open URL"} /> : <p className="text-sm text-muted-foreground">Programming URL unavailable. Configure the public frontend URL for this environment.</p>}
      {!card.programmed_at && card.requires_readback && (
        <div className="space-y-1.5">
          <label htmlFor={`${readbackId}-${card.id}`} className="text-sm font-medium">URL read from this physical card</label>
          <p id={`${readbackId}-help-${card.id}`} className="text-xs text-muted-foreground">
            Open the Google Review destination above to verify it, then scan the physical card in My NFC and paste the URL it reads.
          </p>
          <Input id={`${readbackId}-${card.id}`} type="url" value={readbacks[card.id] ?? ""}
            aria-describedby={`${readbackId}-help-${card.id}`}
            onChange={(event) => setReadbacks((current) => ({ ...current, [card.id]: event.target.value }))} />
        </div>
      )}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs text-muted-foreground">{card.programmed_at ? `Confirmed ${new Date(card.programmed_at).toLocaleString()}` : "Awaiting programming and testing"}</p>
        <Button type="button" size="sm" variant={card.programmed_at ? "outline" : "default"}
          disabled={mutation.isPending || (card.card_type === "REVIEW" && !card.order_id) || (!card.programmed_at && (
            !card.programming_url || card.can_confirm_programming === false || (card.requires_readback && !readbacks[card.id]?.trim())
          ))}
          onClick={() => mutation.mutate({ id: card.id, confirmed: !card.programmed_at, readback: card.requires_readback ? readbacks[card.id] : undefined })}>
          {card.programmed_at ? "Clear Confirmation" : "Mark Programmed and Tested"}
        </Button>
      </div>
    </div>)}
  </section>
}
