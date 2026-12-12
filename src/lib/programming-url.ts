/** Use server links; loopback HTTP is accepted only by a development build. */
export function safeProgrammingUrl(value: string | null | undefined, development = false): string | null {
  if (!value || Array.from(value).some((char) => char.charCodeAt(0) <= 32 || char.charCodeAt(0) === 127 || char === "\\")) return null
  try {
    const url = new URL(value)
    const host = url.hostname.toLowerCase().replace(/\.$/, "")
    if (url.username || url.password || url.search || url.hash || !/^\/nfc\/[^/]+\/?$/.test(url.pathname)) return null
    if (development && ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname) && ["http:", "https:"].includes(url.protocol) && url.port !== "0") return url.href
    if (url.protocol !== "https:" || url.port || !host.includes(".") || /^[\d.]+$/.test(host) || host.includes(":")) return null
    if (!host.split(".").every((label) => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(label))) return null
    if (["localhost", "local", "internal", "localdomain"].some((suffix) => host === suffix || host.endsWith(`.${suffix}`))) return null
    return url.href
  } catch { return null }
}
