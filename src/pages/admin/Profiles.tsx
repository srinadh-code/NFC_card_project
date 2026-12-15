import { useEffect, useMemo, useState } from "react"
import { Link, useSearchParams } from "react-router-dom"
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query"
import { toast } from "sonner"
import { Search, Plus, Eye, Pencil, Ban, CheckCircle2, ExternalLink } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { Label } from "@/components/ui/label"
import { Card, CardContent } from "@/components/ui/card"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Skeleton } from "@/components/ui/skeleton"
import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar"
import { Badge } from "@/components/ui/badge"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { StatusBadge } from "@/components/admin/StatusBadge"
import { TablePagination } from "@/components/admin/TablePagination"
import { ApiError, adminProfileApi, adminCustomerApi, fulfilmentConfiguration, type AdminManagedProfile } from "@/lib/api"
import { CopyLink } from "@/components/common/CopyLink"
import { AssignedCardsProgramming } from "@/components/admin/AssignedCardsProgramming"
import { AdminReviewGroups } from "@/components/admin/AdminReviewGroups"
import { formatDate } from "@/lib/mock-api"
import type { Profile } from "@/types"

const PAGE_SIZE = 10

function assignmentLink(profile: AdminManagedProfile, entry?: NonNullable<AdminManagedProfile["fulfilment"]>["orders"][number]) {
  const qs = new URLSearchParams({ assign: "1", profile: profile.id })
  const pending = profile.fulfilment?.orders.filter((order) => order.remaining > 0) ?? []
  const target = entry ?? (new Set(pending.map((order) => order.id)).size === 1 ? pending[0] : undefined)
  if (target) {
    qs.set("order", String(target.id))
    if (target.recipient_id != null) qs.set("recipient", String(target.recipient_id))
  }
  return `/admin/cards?${qs}`
}

export default function AdminProfiles() {
  const queryClient = useQueryClient()
  const [searchParams, setSearchParams] = useSearchParams()
  const tab = searchParams.get("tab") === "google-review" ? "google-review" : "digital"
  const showDigital = tab === "digital"
  const profileParam = searchParams.get("profile")
  const linkedProfileId = profileParam && /^[1-9][0-9]*$/.test(profileParam) ? profileParam : null

  const [search, setSearch] = useState("")
  const [page, setPage] = useState(1)
  const [addOpen, setAddOpen] = useState(false)
  const [selectedCustomerId, setSelectedCustomerId] = useState("")
  const [viewingSnapshot, setViewing] = useState<AdminManagedProfile | null>(null)
  const [editing, setEditing] = useState<Profile | null>(null)
  const [editValues, setEditValues] = useState({
    fullName: "",
    designation: "",
    company: "",
    email: "",
    phone: "",
    bio: "",
  })

  const { data, isLoading, isError, error, refetch } = useQuery({
    queryKey: ["admin-profiles", search, page],
    queryFn: () => adminProfileApi.list({ search: search || undefined, page }),
    enabled: showDigital,
  })
  const profiles = data?.data ?? []
  const viewingId = linkedProfileId ?? viewingSnapshot?.id
  const detail = useQuery({ queryKey: ["admin-profile", viewingId], queryFn: () => adminProfileApi.detail(viewingId!), enabled: showDigital && Boolean(viewingId) })
  const viewing = detail.data ?? (viewingSnapshot?.id === viewingId ? viewingSnapshot : null)

  function changeTab(value: string) {
    const next = new URLSearchParams(searchParams)
    if (value === "google-review") {
      next.set("tab", value)
      next.delete("profile")
    } else {
      next.delete("tab")
      next.delete("reviewGroup")
    }
    setSearchParams(next)
  }

  function closeProfile() {
    setViewing(null)
    if (linkedProfileId) {
      const next = new URLSearchParams(searchParams)
      next.delete("profile")
      setSearchParams(next, { replace: true })
    }
  }

  // Every customer already has a profile from registration — this dialog
  // only matters for the rare legacy account that predates that, so a
  // single large customer page is enough for the picker.
  const { data: customerPage } = useQuery({
    queryKey: ["admin-customers-for-profile"],
    queryFn: () => adminCustomerApi.list({}),
    enabled: showDigital,
  })
  const customers = customerPage?.data ?? []

  const invalidate = () => queryClient.invalidateQueries({ predicate: (query) => String(query.queryKey[0]).startsWith("admin-profile") })

  // AdminProfileSerializer doesn't expose the underlying user id (only the
  // profile's own pk, which lives in a separate id space) — email is the
  // one field both sides share and is unique per user, so match on that.
  const customersWithoutProfile = useMemo(
    () => customers.filter((c) => !profiles.some((p) => p.email === c.email)),
    [customers, profiles],
  )

  const addMutation = useMutation({
    mutationFn: (customerId: string) => adminProfileApi.create(customerId),
    onSuccess: () => {
      invalidate()
      toast.success("Profile created for customer.")
      setAddOpen(false)
      setSelectedCustomerId("")
    },
    onError: () => toast.error("Couldn't create the profile. Please try again."),
  })

  const editMutation = useMutation({
    mutationFn: () => {
      if (!editing) throw new Error("No profile selected")
      return adminProfileApi.update(editing.id, editValues)
    },
    onSuccess: () => {
      invalidate()
      toast.success("Profile updated successfully.")
      setEditing(null)
    },
    onError: () => toast.error("Couldn't update the profile. Please try again."),
  })

  const statusMutation = useMutation({
    mutationFn: ({ id, status }: { id: string; status: Profile["status"] }) =>
      status === "Active" ? adminProfileApi.activate(id) : adminProfileApi.suspend(id),
    onSuccess: (_d, vars) => {
      invalidate()
      toast.success(`Profile ${vars.status === "Active" ? "activated" : "suspended"}.`)
    },
    onError: () => toast.error("Couldn't update the profile status. Please try again."),
  })

  useEffect(() => {
    if (editing) {
      setEditValues({
        fullName: editing.fullName,
        designation: editing.designation,
        company: editing.company,
        email: editing.email,
        phone: editing.phone,
        bio: editing.bio,
      })
    }
  }, [editing])

  const totalPages = Math.max(1, data?.numPages ?? 1)
  const pageItems = profiles

<<<<<<< HEAD
  const digitalProfiles = (
    <>
=======
  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Profiles</h1>
          <p className="text-sm text-muted-foreground">{data?.count ?? 0} digital profiles</p>
        </div>
        <Button onClick={() => setAddOpen(true)}>
          <Plus /> Add Profile
        </Button>
      </div>

>>>>>>> 07416a1e0e95cf424da918ae2ec26fa19fc1ed06
      <Card>
        <CardContent className="flex flex-col gap-4">
          <div className="relative">
            <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
            <Input
              placeholder="Search by name, username, or ID..."
              className="pl-9"
              value={search}
              onChange={(e) => {
                setSearch(e.target.value)
                setPage(1)
              }}
            />
          </div>

          {isLoading ? (
            <div className="flex flex-col gap-2">
              {Array.from({ length: 6 }).map((_, i) => (
                <Skeleton key={i} className="h-12 w-full" />
              ))}
            </div>
          ) : isError ? (
            <div className="flex flex-col items-center gap-3 py-6 text-center">
              <p className="text-sm text-muted-foreground">
                {error instanceof ApiError ? error.message : "Could not load profiles."}
              </p>
              <Button variant="outline" size="sm" onClick={() => refetch()}>
                Retry
              </Button>
            </div>
          ) : (
            <div className="overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Profile ID</TableHead>
                    <TableHead>Customer</TableHead>
                    <TableHead>Profile Link</TableHead>
                    <TableHead>Configuration</TableHead>
                    <TableHead>Purchased</TableHead>
                    <TableHead>Assigned</TableHead>
                    <TableHead>Remaining</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead>Created On</TableHead>
                    <TableHead className="text-right">Actions</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {pageItems.map((p) => (
                    <TableRow key={p.id}>
                      <TableCell className="font-medium">{p.id}</TableCell>
                      <TableCell>
                        <div className="flex items-center gap-2">
                          <Avatar className="size-7">
                            <AvatarImage src={p.avatar} alt={p.fullName} />
                            <AvatarFallback>{p.fullName.slice(0, 2).toUpperCase()}</AvatarFallback>
                          </Avatar>
                          {p.fullName}
                        </div>
                      </TableCell>
                      <TableCell>
                        <a
                          href={p.profileUrl ?? `/u/${p.username}`}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1 text-primary hover:underline"
                        >
                          /u/{p.username} <ExternalLink className="size-3" />
                        </a>
                      </TableCell>
                      <TableCell className="max-w-48 whitespace-normal text-xs">{p.fulfilment?.configurations.map((value) => fulfilmentConfiguration(value)).join(" / ") || "No eligible purchases"}</TableCell>
                      <TableCell>{p.fulfilment?.purchased ?? 0}</TableCell>
                      <TableCell>{p.fulfilment?.assigned ?? 0}</TableCell>
                      <TableCell>{p.fulfilment?.remaining ?? 0}</TableCell>
                      <TableCell>
                        <StatusBadge status={p.status} />
                      </TableCell>
                      <TableCell className="text-muted-foreground">{formatDate(p.createdOn)}</TableCell>
                      <TableCell className="text-right">
                        <div className="flex justify-end gap-1">
                          <Button asChild variant="outline" size="sm"><Link to={assignmentLink(p)}>Manage NFC Cards</Link></Button>
                          <Button variant="ghost" size="icon" onClick={() => setViewing(p)} title="View">
                            <Eye className="size-4" />
                          </Button>
                          <Button variant="ghost" size="icon" onClick={() => setEditing(p)} title="Edit">
                            <Pencil className="size-4" />
                          </Button>
                          <Button
                            variant="ghost"
                            size="icon"
                            title={p.status === "Active" ? "Suspend" : "Activate"}
                            onClick={() =>
                              statusMutation.mutate({
                                id: p.id,
                                status: p.status === "Active" ? "Suspended" : "Active",
                              })
                            }
                          >
                            {p.status === "Active" ? (
                              <Ban className="size-4" />
                            ) : (
                              <CheckCircle2 className="size-4" />
                            )}
                          </Button>
                        </div>
                      </TableCell>
                    </TableRow>
                  ))}
                  {pageItems.length === 0 && (
                    <TableRow>
                      <TableCell colSpan={10} className="py-6 text-center text-muted-foreground">
                        No profiles found.
                      </TableCell>
                    </TableRow>
                  )}
                </TableBody>
              </Table>
            </div>
          )}

          <TablePagination
            page={page}
            totalPages={totalPages}
            onPageChange={setPage}
            totalItems={data?.count ?? 0}
            pageSize={PAGE_SIZE}
          />
        </CardContent>
      </Card>

      {/* Add Profile */}
      <Dialog open={addOpen} onOpenChange={setAddOpen}>
        <DialogContent className="sm:max-w-sm">
          <DialogHeader>
            <DialogTitle>Add Profile</DialogTitle>
            <DialogDescription>
              Profiles are normally auto-created when a customer activates their first NFC card.
              Pick a customer without a profile to create one manually.
            </DialogDescription>
          </DialogHeader>
          {customersWithoutProfile.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              Every customer already has a profile.
            </p>
          ) : (
            <Select value={selectedCustomerId} onValueChange={setSelectedCustomerId}>
              <SelectTrigger className="w-full">
                <SelectValue placeholder="Select a customer" />
              </SelectTrigger>
              <SelectContent>
                {customersWithoutProfile.map((c) => (
                  <SelectItem key={c.id} value={c.id}>
                    {c.name} ({c.id})
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          )}
          <DialogFooter>
            <Button variant="outline" onClick={() => setAddOpen(false)}>
              Cancel
            </Button>
            <Button
              disabled={!selectedCustomerId}
              onClick={() => selectedCustomerId && addMutation.mutate(selectedCustomerId)}
            >
              Create Profile
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* View Profile */}
      <Dialog open={!!viewingId} onOpenChange={(open) => !open && closeProfile()}>
        <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-2xl">
          {!viewing && viewingId && <>
            <DialogHeader>
              <DialogTitle>Digital Profile</DialogTitle>
              <DialogDescription>{detail.isError ? "This profile is unavailable or could not be loaded." : "Loading profile details…"}</DialogDescription>
            </DialogHeader>
            {detail.isError && <Button variant="outline" size="sm" onClick={() => detail.refetch()}>Retry</Button>}
          </>}
          {viewing && (
            <>
              <DialogHeader>
                <DialogTitle>{viewing.fullName}</DialogTitle>
                <DialogDescription>@{viewing.username}</DialogDescription>
              </DialogHeader>
              <div className="flex flex-col gap-3">
                <div className="flex items-center justify-between text-sm"><span>Profile ID: {viewing.id}</span><StatusBadge status={viewing.status} /></div>
                <div className="flex items-center gap-3">
                  <Avatar className="size-14">
                    <AvatarImage src={viewing.avatar} alt={viewing.fullName} />
                    <AvatarFallback>{viewing.fullName.slice(0, 2).toUpperCase()}</AvatarFallback>
                  </Avatar>
                  <div>
                    <p className="text-sm font-medium">
                      {viewing.designation} at {viewing.company}
                    </p>
                    <p className="text-sm text-muted-foreground">{viewing.email}</p>
                    <p className="text-sm text-muted-foreground">{viewing.phone}</p>
                  </div>
                </div>
                {detail.isPending && <p role="status" className="text-sm text-muted-foreground">Refreshing fulfilment information…</p>}
                {detail.isError && <div role="alert"><p className="text-sm text-destructive">Could not refresh profile details.</p><Button variant="outline" size="sm" onClick={() => detail.refetch()}>Retry</Button></div>}
                {viewing.fulfilment?.public_url ? <CopyLink url={viewing.fulfilment.public_url} label="Public Profile URL" copyLabel="Copy Profile URL" openLabel="Open Profile" /> : <a className="break-all text-primary hover:underline" href={`/u/${viewing.username}`} target="_blank" rel="noreferrer">/u/{viewing.username}</a>}
                {viewing.fulfilment && <>
                  <p className="text-sm font-medium">{viewing.fulfilment.configurations.map((value) => fulfilmentConfiguration(value)).join(" / ") || "No eligible purchases"}</p>
                  <div className="grid grid-cols-3 gap-3 rounded-xl bg-primary/5 p-4 text-center">
                    {[["Purchased", viewing.fulfilment.purchased], ["Assigned", viewing.fulfilment.assigned], ["Remaining", viewing.fulfilment.remaining]].map(([label, count]) => <div key={label}><p className="text-xl font-semibold">{count}</p><p className="text-xs text-muted-foreground">{label}</p></div>)}
                  </div>
                  <p className="text-sm">This profile has {viewing.fulfilment.purchased} purchased physical NFC cards. {viewing.fulfilment.remaining} cards are remaining to be assigned.</p>
                  <Button asChild><Link to={assignmentLink(viewing)}>Manage NFC Card Assignment</Link></Button>
                  <h3 className="mt-2 font-semibold">Associated Orders</h3>
                  {viewing.fulfilment.orders.map((order) => <div key={`${order.id}:${order.item_id}`} className="space-y-2 rounded-xl border p-3 text-sm">
                    <Link className="font-semibold text-primary hover:underline" to={`/admin/orders?order=${order.id}`}>{order.order_number}</Link>
                    <p>{order.product_name} · {fulfilmentConfiguration(order.configuration)}</p>
                    <p className="text-muted-foreground">Purchased: {order.purchased} · Assigned: {order.assigned} · Remaining: {order.remaining}</p>
                    {order.remaining > 0 && <Button asChild size="sm" variant="outline"><Link to={assignmentLink(viewing, order)}>Assign Remaining Cards</Link></Button>}
                  </div>)}
                  <AssignedCardsProgramming cards={viewing.fulfilment.cards} />
                </>}
                <p className="text-sm text-muted-foreground">{viewing.bio}</p>
                <div>
                  <p className="mb-1.5 text-xs font-medium text-muted-foreground uppercase">Social Links</p>
                  <div className="flex flex-wrap gap-2">
                    {viewing.socialLinks.map((l) => (
                      <Badge key={l.platform} variant={l.enabled ? "soft" : "outline"}>
                        {l.platform}
                      </Badge>
                    ))}
                  </div>
                </div>
              </div>
            </>
          )}
        </DialogContent>
      </Dialog>

      {/* Edit Profile */}
      <Dialog open={!!editing} onOpenChange={(open) => !open && setEditing(null)}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>Edit Profile</DialogTitle>
          </DialogHeader>
          <div className="flex flex-col gap-3">
            <div className="flex flex-col gap-1.5">
              <Label>Full Name</Label>
              <Input
                value={editValues.fullName}
                onChange={(e) => setEditValues((v) => ({ ...v, fullName: e.target.value }))}
              />
            </div>
            <div className="flex flex-col gap-1.5">
              <Label>Designation</Label>
              <Input
                value={editValues.designation}
                onChange={(e) => setEditValues((v) => ({ ...v, designation: e.target.value }))}
              />
            </div>
            <div className="flex flex-col gap-1.5">
              <Label>Company</Label>
              <Input
                value={editValues.company}
                onChange={(e) => setEditValues((v) => ({ ...v, company: e.target.value }))}
              />
            </div>
            <div className="flex flex-col gap-1.5">
              <Label>Email</Label>
              <Input
                value={editValues.email}
                onChange={(e) => setEditValues((v) => ({ ...v, email: e.target.value }))}
              />
            </div>
            <div className="flex flex-col gap-1.5">
              <Label>Phone</Label>
              <Input
                value={editValues.phone}
                onChange={(e) => setEditValues((v) => ({ ...v, phone: e.target.value }))}
              />
            </div>
            <div className="flex flex-col gap-1.5">
              <Label>Bio</Label>
              <Textarea
                value={editValues.bio}
                onChange={(e) => setEditValues((v) => ({ ...v, bio: e.target.value }))}
              />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setEditing(null)}>
              Cancel
            </Button>
            <Button onClick={() => editMutation.mutate()}>Save Changes</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  )

  return (
    <Tabs value={tab} onValueChange={changeTab} className="gap-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Profiles</h1>
          {showDigital && <p className="text-sm text-muted-foreground">{data?.count ?? 0} digital profiles</p>}
        </div>
        {showDigital && <Button onClick={() => setAddOpen(true)}>
          <Plus /> Add Profile
        </Button>}
      </div>

      <TabsList>
        <TabsTrigger value="digital">Digital Profiles</TabsTrigger>
        <TabsTrigger value="google-review">Google Review</TabsTrigger>
      </TabsList>
      <TabsContent value="digital">{digitalProfiles}</TabsContent>
      <TabsContent value="google-review"><AdminReviewGroups /></TabsContent>
    </Tabs>
  )
}
