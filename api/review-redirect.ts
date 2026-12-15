import type { IncomingMessage, ServerResponse } from "node:http"
import { reviewIdentifier, reviewRedirectUrl, serveReviewRedirect } from "../server/review-redirect.ts"

export default function reviewRedirect(request: IncomingMessage, response: ServerResponse) {
  const url = reviewRedirectUrl(request)
  const identifier = reviewIdentifier(url) ?? url.searchParams.get("identifier") ?? ""
  const clientIp = request.headers["x-vercel-forwarded-for"]
  return serveReviewRedirect(request, response, process.env.VITE_API_BASE_URL ?? "", identifier, url.searchParams.get("source"),
    typeof clientIp === "string" ? clientIp : undefined)
}
