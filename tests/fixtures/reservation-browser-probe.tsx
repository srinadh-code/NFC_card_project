// Loaded only by the isolated browser verification script, with all API traffic mocked.
import React from "react"
import { createRoot } from "react-dom/client"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { MemoryRouter } from "react-router-dom"
import { useCheckoutVerificationStore } from "../../src/store/checkout-verification-store"
import { useCartStore } from "../../src/store/cart-store"
import { GuestCheckout } from "../../src/components/checkout/GuestCheckout"
import { paymentsApi } from "../../src/lib/api"

export function mount(Component: typeof GuestCheckout = GuestCheckout, proof?: {token:string;sessionRef:string}) {
  const contact = { channel: "EMAIL" as const, destination: "buyer@example.com", token: proof?.token ?? "fixture-proof", verifiedAt: Date.now() }
  useCheckoutVerificationStore.setState({sessionRef: proof?.sessionRef ?? "fixture", contact, email: contact, recipients: [{full_name: "Card Owner", email: "recipient@example.com", phone: "9876543210"}]})
  useCartStore.getState().addLine({productId: "PRD-NEXORA-CUSTOM", qty: 1, price: 500, cardType: "Custom", name: "NFC Card", color: {name: "Black", hex: "#000"}})
  createRoot(document.getElementById("probe")!).render(<QueryClientProvider client={new QueryClient({defaultOptions:{queries:{retry:false}}})}><MemoryRouter><Component /></MemoryRouter></QueryClientProvider>)
}

export async function mountActual() {
  const sessionRef = crypto.randomUUID()
  await paymentsApi.sendOtp("EMAIL", "buyer@example.com", sessionRef)
  const state = await (await fetch("/__test__/state")).json()
  const proof = await paymentsApi.verifyOtp("EMAIL", "buyer@example.com", state.otp, sessionRef)
  mount(GuestCheckout, {token:proof.verification_token,sessionRef})
}
