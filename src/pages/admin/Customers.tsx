import { useEffect, useId, useState } from "react"
import { Link, useNavigate } from "react-router-dom"
import { useQuery, keepPreviousData } from "@tanstack/react-query"
import { toast } from "sonner"
import { ChevronDown, Search, Download, Eye, MoreHorizontal } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Card, CardContent } from "@/components/ui/card"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar"
import { Skeleton } from "@/components/ui/skeleton"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { StatusBadge } from "@/components/admin/StatusBadge"
import { reviewGroupLink } from "@/components/admin/AdminReviewGroups"
import { TablePagination } from "@/components/admin/TablePagination"
import { downloadCsv } from "@/components/admin/export-csv"
import { adminCustomerApi, ApiError, INVENTORY_CONFIGURATION_LABELS, type AdminCustomerListItem } from "@/lib/api"
import { formatDate } from "@/lib/mock-api"

const PAGE_SIZE = 10

const DIGITAL_CONFIGURATIONS = [
  ["INDIVIDUAL", INVENTORY_CONFIGURATION_LABELS.INDIVIDUAL],
  ["SHARED", "Shared Profile"],
  ["EXISTING", "Existing Profile / Additional Cards"],
  ["LEGACY", "Legacy Profile"],
] as const

const REVIEW_CONFIGURATIONS = [
  ["REVIEW_INDIVIDUAL", INVENTORY_CONFIGURATION_LABELS.REVIEW_INDIVIDUAL],
  ["REVIEW_SHARED", "Shared Review"],
  ["LEGACY", "Legacy Review"],
] as const

function AssignedCards({ customer }: { customer: AdminCustomerListItem }) {
  const [expanded, setExpanded] = useState(false)
  const detailsId = useId()
  const { cardCount, activatedCardCount, assignedCardBreakdown } = customer
  const digital = assignedCardBreakdown?.digital_profile
  const review = assignedCardBreakdown?.google_review
  const products = [
    { title: "Digital Profile", data: digital, configurations: DIGITAL_CONFIGURATIONS, color: "text-blue-700 dark:text-blue-300" },
    { title: "Google Review", data: review, configurations: REVIEW_CONFIGURATIONS, color: "text-green-700 dark:text-green-300" },
  ]

  return (
    <div className="min-w-28 max-w-44 space-y-1.5">
      <button
        type="button"
        aria-expanded={expanded}
        aria-controls={detailsId}
        className="flex cursor-pointer items-center gap-1 rounded-sm font-medium hover:underline focus-visible:outline-2 focus-visible:outline-ring"
        onClick={() => setExpanded(!expanded)}
      >
        {cardCount} {cardCount === 1 ? "Card" : "Cards"}
        <ChevronDown aria-hidden="true" className={`size-3.5 ${expanded ? "rotate-180" : ""}`} />
      </button>
      {products.map(({ title, data, configurations, color }) => data && data.total > 0 && (
        <div key={title} className={`text-xs ${color}`}>
          <p className="font-medium">{title}: {data.total}</p>
          {configurations.map(([key, label]) => {
            const count = data.configurations[key]
            return count ? <p key={key}>{label}: {count}</p> : null
          })}
        </div>
      ))}
      <p className="text-xs text-muted-foreground">{activatedCardCount} active</p>
      <div id={detailsId} hidden={!expanded} className="space-y-1.5 border-t pt-1.5 text-xs">
        <p className="text-muted-foreground">{cardCount - activatedCardCount} non-active</p>
        {digital?.profile_ids.map((id) => (
          <Link key={id} to={`/admin/profiles?profile=${id}`} className="block text-blue-700 underline dark:text-blue-300">
            Digital Profile #{id}
          </Link>
        ))}
        {review?.review_group_ids.map((id) => (
          <Link key={id} to={reviewGroupLink(id)} className="block break-all text-green-700 underline dark:text-green-300">
            Review Group #{id}
          </Link>
        ))}
        <Link to={`/admin/customers/${customer.id}`} className="block text-primary underline">View customer details</Link>
      </div>
    </div>
  )
}

export default function AdminCustomers() {
  const navigate = useNavigate()

  const [searchInput, setSearchInput] = useState("")
  const [search, setSearch] = useState("")
  const [statusFilter, setStatusFilter] = useState<"All" | "Active" | "Inactive">("All")
  const [page, setPage] = useState(1)
  const [exporting, setExporting] = useState(false)

  useEffect(() => {
    const t = setTimeout(() => {
      setSearch(searchInput)
      setPage(1)
    }, 300)
    return () => clearTimeout(t)
  }, [searchInput])

  const { data, isLoading, isFetching, isError, error, refetch } = useQuery({
    queryKey: ["admin-customers", page, search, statusFilter],
    queryFn: () => adminCustomerApi.list({ page, search: search || undefined, status: statusFilter }),
    placeholderData: keepPreviousData,
  })

  const customers = data?.data ?? []
  const totalItems = data?.count ?? 0
  const totalPages = Math.max(1, data?.numPages ?? 1)

  async function handleExport() {
    setExporting(true)
    try {
      const rows: typeof customers = []
      let currentPage = 1
      let numPages = 1
      do {
        const result = await adminCustomerApi.list({
          page: currentPage,
          search: search || undefined,
          status: statusFilter,
        })
        rows.push(...result.data)
        numPages = result.numPages
        currentPage += 1
      } while (currentPage <= numPages)

      downloadCsv(
        `customers-${new Date().toISOString().slice(0, 10)}.csv`,
        rows.map((c) => ({
          ID: c.id,
          Name: c.name,
          Email: c.email,
          Phone: c.phone,
          Company: c.company,
          Status: c.status,
          JoinedOn: formatDate(c.joinedOn),
          NfcCards: c.cardCount,
          RecipientAllocations: c.recipientAllocationCount,
          ActivatedCards: c.activatedCardCount,
          ProfileStatus: c.profileStatus,
          AccountActivation: c.activationStatus,
        })),
      )
      toast.success("Customers exported to CSV.")
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Could not export customers.")
    } finally {
      setExporting(false)
    }
  }

  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Customers</h1>
          <p className="text-sm text-muted-foreground">{totalItems} card recipients and existing customers</p>
        </div>
        <div className="flex gap-2">
          <Button variant="outline" onClick={handleExport} disabled={exporting}>
            <Download /> {exporting ? "Exporting..." : "Export"}
          </Button>
        </div>
      </div>

      <Card>
        <CardContent className="flex flex-col gap-4">
          <div className="flex flex-col gap-3 sm:flex-row">
            <div className="relative flex-1">
              <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
              <Input
                placeholder="Search by name or email..."
                className="pl-9"
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
              />
            </div>
            <Select
              value={statusFilter}
              onValueChange={(v) => {
                setStatusFilter(v as typeof statusFilter)
                setPage(1)
              }}
            >
              <SelectTrigger className="w-full sm:w-40">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="All">All Status</SelectItem>
                <SelectItem value="Active">Active</SelectItem>
                <SelectItem value="Inactive">Inactive</SelectItem>
              </SelectContent>
            </Select>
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
                {error instanceof ApiError ? error.message : "Could not load customers."}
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
                    <TableHead>ID</TableHead>
                    <TableHead>Name</TableHead>
                    <TableHead>Email</TableHead>
                    <TableHead>Phone</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead>Allocations</TableHead>
                    <TableHead>Assigned Cards</TableHead>
                    <TableHead>Profile</TableHead>
                    <TableHead>Account Activation</TableHead>
                    <TableHead>Joined On</TableHead>
                    <TableHead className="text-right">Actions</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody className={isFetching ? "opacity-60" : undefined}>
                  {customers.map((c) => (
                    <TableRow key={c.id}>
                      <TableCell className="font-medium">{c.id}</TableCell>
                      <TableCell>
                        <button
                          className="flex items-center gap-2 text-left hover:underline"
                          onClick={() => navigate(`/admin/customers/${c.id}`)}
                        >
                          <Avatar className="size-7">
                            <AvatarImage src={c.avatar} alt={c.name} />
                            <AvatarFallback>{c.name.slice(0, 2).toUpperCase()}</AvatarFallback>
                          </Avatar>
                          {c.name}
                        </button>
                      </TableCell>
                      <TableCell className="text-muted-foreground">{c.email}</TableCell>
                      <TableCell className="text-muted-foreground">{c.phone}</TableCell>
                      <TableCell>
                        <StatusBadge status={c.status} />
                      </TableCell>
                      <TableCell>{c.recipientAllocationCount}</TableCell>
                      <TableCell className="whitespace-normal"><AssignedCards customer={c} /></TableCell>
                      <TableCell><StatusBadge status={c.profileStatus} /></TableCell>
                      <TableCell><StatusBadge status={c.activationStatus} /></TableCell>
                      <TableCell className="text-muted-foreground">{formatDate(c.joinedOn)}</TableCell>
                      <TableCell className="text-right">
                        <DropdownMenu>
                          <DropdownMenuTrigger asChild>
                            <Button variant="ghost" size="icon">
                              <MoreHorizontal className="size-4" />
                            </Button>
                          </DropdownMenuTrigger>
                          <DropdownMenuContent align="end">
                            <DropdownMenuItem onClick={() => navigate(`/admin/customers/${c.id}`)}>
                              <Eye /> View Details
                            </DropdownMenuItem>
                          </DropdownMenuContent>
                        </DropdownMenu>
                      </TableCell>
                    </TableRow>
                  ))}
                  {customers.length === 0 && (
                    <TableRow>
                      <TableCell colSpan={11} className="py-6 text-center text-muted-foreground">
                        No customers found.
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
            totalItems={totalItems}
            pageSize={PAGE_SIZE}
          />
        </CardContent>
      </Card>
    </div>
  )
}
