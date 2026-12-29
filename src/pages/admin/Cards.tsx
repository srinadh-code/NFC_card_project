import { useEffect, useState } from "react"
import { useSearchParams } from "react-router-dom"
import { useQuery, useMutation, useQueryClient, keepPreviousData } from "@tanstack/react-query"
import { toast } from "sonner"
import {
  Search,
  Users,
  Plus,
  MoreHorizontal,
  Eye,
  Zap,
  UserPlus,
  Ban,
  MapPinOff,
  Trash2,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import { Input } from "@/components/ui/input"
import { Card, CardContent } from "@/components/ui/card"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { TableCell, TableRow } from "@/components/ui/table"
import { Skeleton } from "@/components/ui/skeleton"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { StatusBadge } from "@/components/admin/StatusBadge"
import { PlanTypeBadge } from "@/components/admin/PlanTypeBadge"
import { TablePagination } from "@/components/admin/TablePagination"
import { CardFormDialog, type CardFormValues } from "@/components/admin/CardFormDialog"
import { CustomerPicker } from "@/components/admin/CustomerPicker"
import { ConfirmDialog } from "@/components/admin/ConfirmDialog"
import { adminNfcApi, ApiError, INVENTORY_CONFIGURATION_LABELS, type InventoryConfigurationFilter } from "@/lib/api"
import { InventoryCardTable, ProfileInventoryGroup } from "@/components/admin/CardInventoryViews"
import { cn } from "@/lib/utils"
import { formatDate } from "@/lib/mock-api"
import type { CardStatus, NfcCard } from "@/types"

const PAGE_SIZE = 10
const STATUS_OPTIONS: (CardStatus | "All")[] = [
  "All",
  "Active",
  "Assigned",
  "Inactive",
  "Blocked",
  "Lost",
  "Unassigned",
]

function errorMessage(err: unknown, fallback: string) {
  return err instanceof ApiError ? err.message : fallback
}

export default function AdminCards() {
  const queryClient = useQueryClient()
  const [params, setParams] = useSearchParams()
  const groupParam = params.get("group")
  const linkedReviewGroup = groupParam && /^review:[1-9][0-9]*$/.test(groupParam) ? groupParam : undefined

  const [searchInput, setSearchInput] = useState("")
  const [search, setSearch] = useState("")
  const [statusFilter, setStatusFilter] = useState<CardStatus | "All">("All")
  const [page, setPage] = useState(1)
  const [configuration, setConfiguration] = useState<InventoryConfigurationFilter>("All")
  const [view, setView] = useState<"cards" | "profiles">(linkedReviewGroup || params.get("view") === "profiles" ? "profiles" : "cards")
  const [groupPage, setGroupPage] = useState(1)
  const [focusedGroup, setFocusedGroup] = useState(linkedReviewGroup)
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set(linkedReviewGroup ? [linkedReviewGroup] : []))
  const [formOpen, setFormOpen] = useState(false)
  const [editing, setEditing] = useState<NfcCard | null>(null)
  const [deleting, setDeleting] = useState<NfcCard | null>(null)
  const [restoring, setRestoring] = useState<NfcCard | null>(null)
  const [assigning, setAssigning] = useState<NfcCard | null>(null)
  const [assignEmail, setAssignEmail] = useState("")
  const [assignRecipientId, setAssignRecipientId] = useState<number | undefined>()

  function changeFormOpen(open: boolean) {
    setFormOpen(open)
    if (!open && params.get("assign") === "1") {
      const next = new URLSearchParams(params)
      for (const key of ["assign", "order", "profile", "recipient", "reviewGroup"]) next.delete(key)
      setParams(next, { replace: true })
    }
  }

  useEffect(() => {
    const t = setTimeout(() => {
      setSearch(searchInput)
      setPage(1)
      setGroupPage(1)
    }, 300)
    return () => clearTimeout(t)
  }, [searchInput])

  const { data, isLoading, isFetching, isError, error, refetch } = useQuery({
    queryKey: ["admin-cards", page, search, statusFilter, configuration],
    queryFn: () => adminNfcApi.list({ page, search: search || undefined, status: statusFilter, configuration }),
    enabled: view === "cards",
    placeholderData: keepPreviousData,
  })

  const filters = { search: search || undefined, status: statusFilter, configuration }
  const filtered = Boolean(search) || statusFilter !== "All" || configuration !== "All"
  const groupQuery = useQuery({
    queryKey: ["admin-card-profiles", groupPage, search, statusFilter, configuration, focusedGroup],
    queryFn: () => adminNfcApi.groups({ ...filters, page: groupPage, groupKey: focusedGroup }),
    enabled: view === "profiles",
  })
  const summary = (view === "cards" ? data : groupQuery.data)?.summary
  const loading = view === "cards" ? isLoading : groupQuery.isPending
  const failed = view === "cards" ? isError : groupQuery.isError
  const failure = view === "cards" ? error : groupQuery.error
  const retry = () => view === "cards" ? refetch() : groupQuery.refetch()
  function chooseConfiguration(value: InventoryConfigurationFilter) {
    setConfiguration(value)
    setPage(1)
    setGroupPage(1)
  }

  const cards = data?.data ?? []
  const invalidate = () => {
    if (statusFilter !== "All" || configuration !== "All") {
      setPage(1)
      setGroupPage(1)
    }
    return Promise.all([
    queryClient.invalidateQueries({ predicate: (query) => String(query.queryKey[0]).startsWith("admin-") }),
    queryClient.invalidateQueries({ queryKey: ["customer-picker"] }),
    ])
  }

  const addMutation = useMutation({
    mutationFn: (values: CardFormValues) =>
      adminNfcApi.create({
        uid: values.uid || undefined,
        serialNumber: values.serialNumber || undefined,
        cardType: values.cardType,
        color: values.color,
        status: values.status,
        purchaseDate: values.purchaseDate,
        notes: values.notes,
        customerEmail: values.customerEmail,
        recipientId: values.recipientId,
      }),
    onSuccess: () => {
      invalidate()
      toast.success("Card added successfully.")
      changeFormOpen(false)
    },
    onError: (err) => toast.error(errorMessage(err, "Could not add card.")),
  })

  const editMutation = useMutation({
    mutationFn: ({ id, values }: { id: string; values: CardFormValues }) =>
      adminNfcApi.update(id, {
        uid: values.uid,
        serialNumber: values.serialNumber,
        cardType: values.cardType,
        color: values.color,
        status: values.status,
        purchaseDate: values.purchaseDate,
        notes: values.notes,
        customerEmail: values.customerEmail,
        recipientId: values.recipientId,
      }),
    onSuccess: () => {
      invalidate()
      toast.success("Card updated successfully.")
      setFormOpen(false)
      setEditing(null)
    },
    onError: (err) => toast.error(errorMessage(err, "Could not update card.")),
  })

  const deleteMutation = useMutation({
    mutationFn: (id: string) => adminNfcApi.remove(id),
    onSuccess: () => {
      invalidate()
      toast.success("Card deleted.")
      setPage(1)
      setGroupPage(1)
      setDeleting(null)
    },
    onError: (err) => toast.error(errorMessage(err, "Could not delete card.")),
  })

  const activateMutation = useMutation({
    mutationFn: (card: NfcCard) => adminNfcApi.activate(card.id, card.status === "Lost"),
    onSuccess: () => {
      invalidate()
      toast.success("Card activated.")
    },
    onError: (err) => toast.error(errorMessage(err, "Could not activate card.")),
  })

  const blockMutation = useMutation({
    mutationFn: (id: string) => adminNfcApi.block(id),
    onSuccess: () => {
      invalidate()
      toast.success("Card blocked.")
    },
    onError: (err) => toast.error(errorMessage(err, "Could not block card.")),
  })

  const lostMutation = useMutation({
    mutationFn: (id: string) => adminNfcApi.markLost(id),
    onSuccess: () => {
      invalidate()
      toast.success("Card marked as lost.")
    },
    onError: (err) => toast.error(errorMessage(err, "Could not update card.")),
  })

  const assignMutation = useMutation({
    mutationFn: ({ id, email, recipientId }: { id: string; email: string; recipientId?: number }) => adminNfcApi.assign(id, email, recipientId),
    onSuccess: () => {
      invalidate()
      toast.success("Card assigned to customer.")
      setAssigning(null)
      setAssignEmail("")
    },
    onError: (err) => toast.error(errorMessage(err, "Could not assign card.")),
  })

  const renderRow = (c: NfcCard, className?: string) => (
    <TableRow key={c.id} className={className}>
      <TableCell className="font-medium">{c.id}</TableCell>
      <TableCell className="text-muted-foreground">{c.uid}</TableCell>
      <TableCell>
        <PlanTypeBadge cardType={c.cardType} />
      </TableCell>
      <TableCell>{c.customerName ?? "Unassigned"}</TableCell>
      <TableCell className="text-muted-foreground">{c.customerEmail || "—"}</TableCell>
      <TableCell>{INVENTORY_CONFIGURATION_LABELS[c.configuration ?? "LEGACY"]}
        {c.replacesCardId && <div className="mt-1 space-y-1"><Badge variant="soft">Replacement Card</Badge><p className="text-xs text-muted-foreground">Replaces Card #{c.replacesCardId}</p></div>}
      </TableCell>
      <TableCell>{c.profileId ? `#${c.profileId}` : "\u2014"}</TableCell>
      <TableCell>
        <StatusBadge status={c.status} />
      </TableCell>
      <TableCell className="text-muted-foreground">
        {c.activatedOn ? formatDate(c.activatedOn) : "—"}
      </TableCell>
      <TableCell className="text-right">
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="ghost" size="icon">
              <MoreHorizontal className="size-4" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem
              onClick={() => {
                setEditing(c)
                setFormOpen(true)
              }}
            >
              <Eye /> View / Edit
            </DropdownMenuItem>
            {c.status !== "Active" && (
              <DropdownMenuItem onClick={() => c.status === "Lost" ? setRestoring(c) : activateMutation.mutate(c)}>
                <Zap /> {c.status === "Lost" ? "Restore Recovered Card" : "Activate"}
              </DropdownMenuItem>
            )}
            <DropdownMenuItem
              onClick={() => {
                setAssigning(c)
                setAssignEmail(c.customerEmail ?? "")
                setAssignRecipientId(undefined)
              }}
            >
              <UserPlus /> Assign
            </DropdownMenuItem>
            {c.profileId && c.groupKey && <DropdownMenuItem onClick={() => {
              setView("profiles")
              setFocusedGroup(c.groupKey)
              setGroupPage(1)
              setExpanded((previous) => new Set(previous).add(c.groupKey!))
            }}><Users /> View Profile Group</DropdownMenuItem>}
            <DropdownMenuSeparator />
            {c.status !== "Blocked" && c.status !== "Lost" && (
              <DropdownMenuItem onClick={() => blockMutation.mutate(c.id)}>
                <Ban /> Block
              </DropdownMenuItem>
            )}
            {c.status !== "Lost" && (
              <DropdownMenuItem onClick={() => lostMutation.mutate(c.id)}>
                <MapPinOff /> Mark Lost
              </DropdownMenuItem>
            )}
            {c.status !== "Lost" && !c.replacesCardId && <DropdownMenuItem variant="destructive" onClick={() => setDeleting(c)}>
              <Trash2 /> Delete
            </DropdownMenuItem>}
          </DropdownMenuContent>
        </DropdownMenu>
      </TableCell>
    </TableRow>
  )

  const totalItems = data?.count ?? 0
  const totalPages = Math.max(1, data?.numPages ?? 1)

  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">NFC Cards</h1>
          <p className="text-sm text-muted-foreground">{summary?.total ?? totalItems} cards in inventory</p>
        </div>
        <Button
          onClick={() => {
            setParams({}, { replace: true })
            setEditing(null)
            setFormOpen(true)
          }}
        >
          <Plus /> Add Card
        </Button>
      </div>

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {([
          { label: "Total NFC Cards", count: summary?.total, filter: "All" },
          { label: "Individual Profile Cards", count: summary?.individual, filter: "INDIVIDUAL" },
          { label: "Shared Profile Cards", count: summary?.shared, filter: "SHARED" },
          { label: INVENTORY_CONFIGURATION_LABELS.EXISTING, count: summary?.existing, filter: "EXISTING" },
          { label: "NFC Google Review Cards", count: summary?.review, filter: "REVIEW" },
          { label: "Unassigned Cards", count: summary?.unassigned, filter: "UNASSIGNED" },
        ] as const).map((item) => <button key={item.label} type="button" aria-pressed={configuration === item.filter} onClick={() => chooseConfiguration(item.filter)} className={cn("rounded-xl border bg-card p-4 text-left transition-colors hover:border-primary/50", configuration === item.filter && "border-primary bg-primary/5")}>
          <span className="block text-sm text-muted-foreground">{item.label}</span><span className="mt-1 block text-2xl font-semibold">{item.count ?? "\u2014"}</span>
        </button>)}
      </div>
      <div className="flex flex-wrap gap-2">
        <Badge variant="success">{summary?.active ?? "—"} Active</Badge>
        <Badge variant="secondary">{summary?.inactive ?? "—"} Inactive</Badge>
        <Badge variant="destructive">{summary?.lost ?? "—"} Lost</Badge>
      </div>

      <Card>
        <CardContent className="flex flex-col gap-4">
          <div className="flex flex-col gap-3 sm:flex-row">
            <div className="relative flex-1">
              <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
              <Input
                placeholder="Search card ID, UID, serial, customer, profile ID or order..."
                className="pl-9"
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
              />
            </div>
            <Select value={configuration} onValueChange={(value) => chooseConfiguration(value as InventoryConfigurationFilter)}>
              <SelectTrigger className="w-full sm:w-56" aria-label="Filter purchase configuration"><SelectValue /></SelectTrigger>
              <SelectContent><SelectItem value="All">All Configurations</SelectItem><SelectItem value="REVIEW">NFC Google Review Cards</SelectItem><SelectItem value="REPLACEMENT">Replacement Cards</SelectItem>{Object.entries(INVENTORY_CONFIGURATION_LABELS).map(([value, label]) => <SelectItem key={value} value={value}>{label}</SelectItem>)}</SelectContent>
            </Select>
            <Select
              value={statusFilter}
              onValueChange={(v) => {
                setStatusFilter(v as CardStatus | "All")
                setPage(1)
                setGroupPage(1)
              }}
            >
              <SelectTrigger className="w-full sm:w-44">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {STATUS_OPTIONS.map((s) => (
                  <SelectItem key={s} value={s}>
                    {s === "All" ? "All Status" : s}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div role="group" aria-label="Inventory view" className="inline-flex rounded-full bg-muted p-1">
              <Button type="button" size="sm" variant={view === "cards" ? "secondary" : "ghost"} className="rounded-full" aria-pressed={view === "cards"} onClick={() => setView("cards")}>All Cards</Button>
              <Button type="button" size="sm" variant={view === "profiles" ? "secondary" : "ghost"} className="rounded-full" aria-pressed={view === "profiles"} onClick={() => { setView("profiles"); setFocusedGroup(undefined) }}>Group by Profile</Button>
            </div>
            {view === "profiles" && focusedGroup && <Button type="button" variant="outline" size="sm" onClick={() => { setFocusedGroup(undefined); setGroupPage(1) }}>Show All Groups</Button>}
          </div>

          {loading ? (
            <div className="flex flex-col gap-2">
              {Array.from({ length: 6 }).map((_, i) => (
                <Skeleton key={i} className="h-12 w-full" />
              ))}
            </div>
          ) : failed ? (
            <div className="flex flex-col items-center gap-3 py-6 text-center">
              <p className="text-sm text-muted-foreground">{errorMessage(failure, "Could not load cards.")}</p>
              <Button variant="outline" size="sm" onClick={() => retry()}>
                Retry
              </Button>
            </div>
          ) : view === "cards" ? <>
            <InventoryCardTable cards={cards} groups={data?.groups} renderRow={renderRow} highlightGroups filtered={filtered} fetching={isFetching} />
            <p className="text-xs text-muted-foreground">Showing {cards.length} of {totalItems} matching physical cards across {data?.profileCount ?? "\u2014"} profiles. Groups may continue on another page.</p>
            <TablePagination page={page} totalPages={totalPages} onPageChange={setPage} totalItems={totalItems} pageSize={PAGE_SIZE} />
          </> : <>
            <div className="space-y-3">
              {groupQuery.data?.data.map((group) => <ProfileInventoryGroup key={`${group.key}:${search}:${statusFilter}:${configuration}`} group={group} filters={filters} filtered={filtered} expanded={expanded.has(group.key)} onToggle={() => setExpanded((previous) => {
                const next = new Set(previous)
                if (next.has(group.key)) next.delete(group.key)
                else next.add(group.key)
                return next
              })} renderRow={renderRow} />)}
              {!groupQuery.data?.data.length && <p className="py-6 text-center text-muted-foreground">No cards found.</p>}
            </div>
            <p className="text-xs text-muted-foreground">{groupQuery.data?.matchingCardCount ?? 0} matching physical cards across {groupQuery.data?.profileCount ?? 0} profiles. Unassigned, Review and legacy sections are listed separately.</p>
            <TablePagination page={groupPage} totalPages={groupQuery.data?.numPages ?? 1} onPageChange={setGroupPage} totalItems={groupQuery.data?.count ?? 0} pageSize={PAGE_SIZE} />
          </>}
        </CardContent>
      </Card>

      <CardFormDialog
        key={`${editing?.id ?? "new"}:${params.toString()}`}
        open={formOpen || params.get("assign") === "1"}
        onOpenChange={changeFormOpen}
        card={editing}
        initialOrderId={params.get("order") ?? undefined}
        profileId={params.get("profile") ?? undefined}
        recipientId={params.get("recipient") ?? undefined}
        reviewGroupId={params.get("reviewGroup") ?? undefined}
        onSubmit={(values) => {
          if (editing) editMutation.mutate({ id: editing.id, values })
          else addMutation.mutate(values)
        }}
      />

      <ConfirmDialog
        open={!!deleting}
        onOpenChange={(open) => !open && setDeleting(null)}
        title="Delete card"
        description={`Are you sure you want to delete card ${deleting?.id}? This action cannot be undone.`}
        onConfirm={() => deleting && deleteMutation.mutate(deleting.id)}
      />
      <ConfirmDialog open={!!restoring} onOpenChange={(open) => { if (!open) setRestoring(null) }}
        title="Restore this recovered card?" description="Confirm you have recovered the physical card. Restoring it enables public NFC access again."
        confirmLabel="Restore Card" destructive={false} onConfirm={() => { if (restoring) activateMutation.mutate(restoring) }} />

      <Dialog open={!!assigning} onOpenChange={(open) => !open && setAssigning(null)}>
        <DialogContent className="sm:max-w-sm">
          <DialogHeader>
            <DialogTitle>Assign Card</DialogTitle>
            <DialogDescription>Assign card {assigning?.id} to a customer.</DialogDescription>
          </DialogHeader>
          <CustomerPicker key={assigning?.id} value={assignEmail} cardType={assigning?.cardType} onChange={(email, recipientId) => { setAssignEmail(email); setAssignRecipientId(recipientId) }} placeholder="Select a paid recipient allocation..." />
          <DialogFooter>
            <Button variant="outline" onClick={() => setAssigning(null)}>
              Cancel
            </Button>
            <Button
              disabled={!assignEmail || assignMutation.isPending}
              onClick={() => assigning && assignMutation.mutate({ id: assigning.id, email: assignEmail, recipientId: assignRecipientId })}
            >
              Assign
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
