import { useState } from "react"
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { toast } from "sonner"
import { Mail, Search } from "lucide-react"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { TablePagination } from "@/components/admin/TablePagination"
import { ApiError, adminOnboardingApi, type ApiCustomerOnboarding, type EmailDeliveryStatus } from "@/lib/api"
import { formatDate, formatDateTime } from "@/lib/mock-api"

const PAGE_SIZE = 10

const EMAIL_LABEL: Record<EmailDeliveryStatus, "Not Sent" | "Sent" | "Failed"> = {
  NOT_QUEUED: "Not Sent",
  QUEUED: "Not Sent",
  ACCEPTED: "Sent",
  FAILED: "Failed",
  BOUNCED: "Failed",
  UNVERIFIED: "Not Sent",
}

const LEGACY_EMAIL_STATUS = { PENDING: "NOT_QUEUED", SENT: "ACCEPTED", FAILED: "FAILED" } as const

function ActivationEmailBadge({ row }: { row: ApiCustomerOnboarding }) {
  const status = row.email_delivery_status ?? LEGACY_EMAIL_STATUS[row.email_status]
  const label = EMAIL_LABEL[status]
  const variant = label === "Failed" ? "destructive" : label === "Sent" ? "warning" : "secondary"

  let details: string | undefined
  if (status === "ACCEPTED") {
    details = "The email service accepted the message. Delivery remains unverified."
  } else if (status === "UNVERIFIED") {
    details = "Email service acceptance is unverified. Check provider records before retrying."
  } else if (label === "Failed" && row.email_last_error) {
    details = `${row.email_attempts} attempts · ${row.email_last_error}`
  }

  if (!details) return <Badge variant={variant}>{label}</Badge>

  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Badge variant={variant} tabIndex={0}>{label}</Badge>
      </TooltipTrigger>
      <TooltipContent className="max-w-xs whitespace-normal wrap-break-word">{details}</TooltipContent>
    </Tooltip>
  )
}

function titleCase(value: string | null) {
  if (!value) return "—"
  return value
    .toLowerCase()
    .split("_")
    .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
    .join(" ")
}

/**
 * Accounts created automatically from a paid order (accounts.
 * CustomerOnboarding): verification, activation and activation-email
 * status. The activation email (a single-use "Set Your Password" link) is
 * sent when the order is moved to Processing; "Resend" issues a new link
 * and retires the old one. Passwords and links are never shown.
 */
export default function AdminAccountActivation() {
  const queryClient = useQueryClient()
  const [search, setSearch] = useState("")
  const [activation, setActivation] = useState("ALL")
  const [emailStatus, setEmailStatus] = useState("ALL")
  const [page, setPage] = useState(1)

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["admin-onboarding", page, search, activation, emailStatus],
    queryFn: () =>
      adminOnboardingApi.list({
        page,
        search: search || undefined,
        activation: activation === "ALL" ? undefined : activation,
        emailStatus: emailStatus === "ALL" ? undefined : emailStatus,
      }),
    placeholderData: keepPreviousData,
  })
  const rows = data?.items ?? []
  const totalItems = data?.pagination?.count ?? 0
  const totalPages = Math.max(1, data?.pagination?.num_pages ?? 1)

  const resend = useMutation({
    mutationFn: (id: number) => adminOnboardingApi.resend(id),
    onSuccess: (updated) => {
      if (updated.email_delivery_status === "FAILED" || updated.email_delivery_status === "BOUNCED" || updated.email_status === "FAILED") toast.error("The setup email failed. Check the email status before retrying.")
      else if (updated.email_delivery_status === "UNVERIFIED") toast.info("Email outcome unverified. Check provider records before retrying.")
      else if (updated.email_delivery_status === "ACCEPTED" || updated.email_status === "SENT") toast.success("Accepted by email service; delivery unverified.")
      else toast.info("Setup email queued; delivery unverified.")
      queryClient.invalidateQueries({ queryKey: ["admin-onboarding"] })
    },
    onError: (err) => toast.error(err instanceof ApiError ? err.message : "Couldn't resend the activation email."),
  })

  return (
    <div className="flex flex-col gap-5">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Account Activation</h1>
        <p className="text-sm text-muted-foreground">
          Customer accounts created automatically after a paid order — {totalItems} total
        </p>
      </div>

      <Card>
        <CardContent className="flex flex-col gap-4">
          <div className="flex flex-col gap-3 lg:flex-row">
            <div className="relative flex-1">
              <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
              <Input
                className="pl-9"
                placeholder="Search by name, email or order ID…"
                value={search}
                onChange={(e) => {
                  setSearch(e.target.value)
                  setPage(1)
                }}
                aria-label="Search accounts"
              />
            </div>
            <Select value={activation} onValueChange={(v) => { setActivation(v); setPage(1) }}>
              <SelectTrigger className="w-full lg:w-60" aria-label="Activation status">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="ALL">All account statuses</SelectItem>
                <SelectItem value="PENDING_PROCESSING">Pending Processing</SelectItem>
                <SelectItem value="EMAIL_QUEUED">Email Queued</SelectItem>
                <SelectItem value="EMAIL_SENT">Email Sent</SelectItem>
                <SelectItem value="ACTIVATED">Activated</SelectItem>
              </SelectContent>
            </Select>
            <Select value={emailStatus} onValueChange={(v) => { setEmailStatus(v); setPage(1) }}>
              <SelectTrigger className="w-full lg:w-48" aria-label="Email status">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="ALL">All email statuses</SelectItem>
                <SelectItem value="SENT">Sent</SelectItem>
                <SelectItem value="FAILED">Failed</SelectItem>
                <SelectItem value="PENDING">Not Sent</SelectItem>
              </SelectContent>
            </Select>
          </div>

          {isLoading ? (
            <div className="space-y-2">
              {Array.from({ length: 5 }).map((_, i) => (
                <Skeleton key={i} className="h-12 w-full" />
              ))}
            </div>
          ) : isError ? (
            <div className="flex flex-col items-center gap-3 py-6 text-center text-sm text-muted-foreground">
              Couldn&apos;t load accounts.
              <Button variant="outline" size="sm" onClick={() => refetch()}>
                Retry
              </Button>
            </div>
          ) : (
            <div className="overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Customer</TableHead>
                    <TableHead>Phone</TableHead>
                    <TableHead>OTP Verification</TableHead>
                    <TableHead>Order</TableHead>
                    <TableHead>Account Created</TableHead>
                    <TableHead>Account Status</TableHead>
                    <TableHead>Activation Email</TableHead>
                    <TableHead className="text-right">Actions</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {rows.map((r) => (
                    <TableRow key={r.id}>
                      <TableCell>
                        <p className="font-medium">{r.customer_name || "—"}</p>
                        <p className="text-xs text-muted-foreground">{r.customer_email}</p>
                      </TableCell>
                      <TableCell className="text-muted-foreground">{r.customer_phone || "—"}</TableCell>
                      <TableCell className="text-xs">
                        <p>Email: {r.email_verified_by_otp ? "Verified" : "—"}</p>
                        <p className="text-muted-foreground">Mobile: {r.phone_verified_by_otp ? "Verified" : "Not verified"}</p>
                      </TableCell>
                      <TableCell>
                        <p className="font-mono text-xs">{r.order_number ?? "—"}</p>
                        <p className="text-xs text-muted-foreground">{titleCase(r.order_status)}</p>
                      </TableCell>
                      <TableCell className="text-muted-foreground">{formatDate(r.account_created_at)}</TableCell>
                      <TableCell>
                        <Badge variant={r.account_status === "ACTIVATED" ? "success" : "secondary"}>
                          {r.account_status === "ACTIVATED" ? "Activated" : "Pending Activation"}
                        </Badge>
                        {r.account_status === "ACTIVATED" && r.password_set_at && (
                          <p className="mt-1 text-xs text-muted-foreground">{formatDateTime(r.password_set_at)}</p>
                        )}
                      </TableCell>
                      <TableCell>
                        <ActivationEmailBadge row={r} />
                      </TableCell>
                      <TableCell className="text-right">
                        {r.account_status === "EMAIL_SENT" || r.account_status === "EMAIL_FAILED" ? (
                          <Button
                            variant="outline"
                            size="sm"
                            disabled={resend.isPending}
                            onClick={() => resend.mutate(r.id)}
                            aria-label={`Resend activation email to ${r.customer_email}`}
                            title="Email a new set-password link"
                          >
                            <Mail className="size-3.5" /> Resend
                          </Button>
                        ) : (
                          <span className="text-xs text-muted-foreground">—</span>
                        )}
                      </TableCell>
                    </TableRow>
                  ))}
                  {rows.length === 0 && (
                    <TableRow>
                      <TableCell colSpan={8} className="py-6 text-center text-muted-foreground">
                        No automatically created accounts yet.
                      </TableCell>
                    </TableRow>
                  )}
                </TableBody>
              </Table>
            </div>
          )}

          <TablePagination page={page} totalPages={totalPages} onPageChange={setPage} totalItems={totalItems} pageSize={PAGE_SIZE} />
        </CardContent>
      </Card>
    </div>
  )
}
