# Checkout location autofill — 16 November 2026

## Root cause

`src/lib/checkout-location.ts` rejected every browser fix above 100 metres
before reverse geocoding. A valid 115-metre fix therefore could not populate
the form. This was an application restriction, not evidence of denied permission
or a broken geocoding provider.

## Changes

- `src/lib/checkout-location.ts`: retain latitude, longitude and accuracy;
  request high accuracy with a 20-second timeout and no cached fix; replace
  the accuracy rejection with a distinct consent result containing the original
  coordinates. Validate finite accuracy and valid coordinate ranges as before.
  Share reverse lookup and address-result validation between both paths.
- `src/components/checkout/GuestCheckout.tsx`: show accuracy and offer
  **Use approximate location** / **Enter address manually** above the existing
  form. Acceptance reverse-geocodes the same coordinates without another GPS
  request. A synchronous ref prevents simultaneous requests even before React
  rerenders. Explicit messages cover offline and insecure contexts, alongside
  existing permission, unavailable-location, timeout and provider errors.
- `tests/checkout.test.mjs` and `tests/checkout-location-ui.test.mjs`: update
  accuracy/timeout expectations and verify acceptance, refusal, actual controlled
  input values, retained contacts/manual edits, duplicate clicks, missing address
  components, errors and unmount handling.

The 100-metre value now controls when a choice is shown; it does not prevent
customers from using a less accurate fix. Approximate results carry a warning
to check the street and PIN. No automatic GPS retries were introduced.

## Reverse geocoding and form handling

The existing backend provider is retained: OpenStreetMap Nominatim reverse
lookup, with existing India Post reconciliation and India-only delivery checks.
Available street, area, landmark, city, district, state and PIN values continue
through the existing field mapping. Missing fields are not invented. Country
remains India under the existing checkout delivery policy.

Autofill fills empty, unprotected fields only. Existing manual text and fields
edited or deliberately cleared during lookup remain unchanged; purchaser name,
purchaser phone and delivery phone remain unchanged. Inputs remain editable.
No payment, order creation, mobile/email validation or submission logic changed.

No API key, new environment variable, dependency or migration is required.
Existing backend setting overrides (`GEOCODING_REVERSE_URL`,
`GEOCODING_SEARCH_URL`, `GEOCODING_USER_AGENT`) remain supported as before.

## Verification

- Full frontend regression suite: **235 passed**.
- Additional expanded focused suite: **37 passed**, including the five tests
  added after the full run started.
- Backend customer address/geocoding suite: **45 passed** with HTTPS redirect
  disabled and a fast password hasher in the test process only.
- TypeScript and Vite production build: passed; existing large-chunk warning.
- `git diff --check`: passed.

Tests use simulated browser positions and provider responses. No hardcoded
coordinates or addresses were added to production code. Actual Windows Edge,
Chrome and Android hardware GPS/permission dialogs, live provider availability,
and physical delivery-address correctness were not verified in this environment.

## Browser usage

Use localhost during development and HTTPS in production. Allow location for
the site in the browser and enable Location services in Windows/Android settings.
If approximate access is all the device provides, choose whether to use it and
review the returned street/PIN. High accuracy requests cannot guarantee GPS
precision; see [MDN's Geolocation documentation](https://developer.mozilla.org/en-US/docs/Web/API/Geolocation/getCurrentPosition).
