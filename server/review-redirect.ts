import { createHash } from "node:crypto"
import type { IncomingMessage, ServerResponse } from "node:http"

const signedPath = /^\/nfc\/([A-Za-z0-9_-]{1,32}\.[A-Za-z0-9_-]{43})\/?$/
const signedIdentifier = /^[A-Za-z0-9_-]{1,32}\.[A-Za-z0-9_-]{43}$/

export function reviewRedirectUrl(request: IncomingMessage) {
  return new URL(request.url ?? "/", "http://localhost")
}

export function reviewIdentifier(url: URL) {
  return signedPath.exec(url.pathname)?.[1]
}

export async function serveReviewRedirect(request: IncomingMessage, response: ServerResponse, apiBase: string, identifier: string, source: string | null, clientIp?: string) {
  response.setHeader("Cache-Control", "no-store")
  response.setHeader("Referrer-Policy", "no-referrer")
  response.setHeader("Content-Type", "text/plain; charset=utf-8")

  if (request.method !== "GET" && request.method !== "HEAD") {
    response.statusCode = 405
    response.setHeader("Allow", "GET, HEAD")
    response.end("Method not allowed.")
    return
  }
  if (!signedIdentifier.test(identifier)) {
    response.statusCode = 404
    response.end("This review card is unavailable.")
    return
  }

  const params = new URLSearchParams({ redirect: "1" })
  if (source === "qr") params.set("source", "qr")
  const headers: Record<string, string> = { Accept: "application/json" }
  if (request.headers["user-agent"]) headers["User-Agent"] = request.headers["user-agent"]
  // Keep tap deduplication distinct across visitors without forwarding their IP.
  if (clientIp) headers["X-NFC-Visitor"] = createHash("sha256").update(clientIp).digest("hex")
  try {
    const upstream = await fetch(`${apiBase.replace(/\/+$/, "")}/nfc/cards/${identifier}/?${params}`, {
      method: request.method, redirect: "manual", headers, signal: AbortSignal.timeout(15000),
    })
    const destination = upstream.headers.get("location")
    if (upstream.status === 302 && destination) {
      response.statusCode = 302
      response.setHeader("Location", destination)
      response.end()
      return
    }
    if (upstream.status === 404) {
      const body: unknown = await upstream.json().catch(() => null)
      response.statusCode = 404
      response.end(body && typeof body === "object" && "message" in body && typeof body.message === "string" ? body.message : "This review card is unavailable.")
      return
    }
  } catch {
    // The programming link can be retried after a temporary API failure.
  }
  response.statusCode = 503
  response.end("Could not open this review card. Please try again.")
}
