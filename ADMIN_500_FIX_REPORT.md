# Admin HTTP 500 investigation — 16 November 2026

The local development SQLite schema was behind the checked-in models. All
four failures were reproduced with existing records through Django's request
handler and the terminal tracebacks were inspected (`admin-500-before.log`).

| API | Exception before repair | After repair |
| --- | --- | --- |
| `/api/admin/customers/` | OperationalError: no such column: profiles_profile.google_review_business_name | 200, 3 records |
| `/api/admin/purchasers/` | OperationalError: no such column: orders_orderrecipient.card_type | 200, 3 records |
| `/api/admin/profiles/` | OperationalError: no such column: profiles_profile.google_review_business_name | 200, 3 records |
| `/api/admin/orders/` | OperationalError: no such column: orders_orderrecipient.card_type | 200, 3 records |

## Request flow and diagnosis

React Customers, Profiles and Orders use their corresponding admin APIs in
`frontend/src/lib/api.ts`; Purchasers uses `frontend/src/lib/purchasers-api.ts`.
The shared fetch client sends the admin Bearer token, refreshes expired tokens,
and consumes the backend's `data`/`pagination` envelope. List URLs match
`admin_api/urls.py`; the four views share `IsAdminRole` and `StandardPagination`.
The pages already expose error messages and Retry controls.

Customers and Profiles select Profile rows, so the newly added review business
name column is required even though the admin list serializer does not expose
it. Customers additionally prefetch recipients. Orders and Purchasers prefetch
OrderRecipient rows and their profiles, which require both current schemas.
Database introspection confirmed the missing columns. There was no need to
change ORM expressions, serializers, authentication, or frontend response handling.

## Database repair

A consistent SQLite backup was created with SQLite's backup API before changes:
`db.sqlite3.backup-admin-500-20261116` (ignored by Git; contains private data).
Applied existing migrations, without generating or faking migrations:

- `profiles.0011_profile_google_review_business_name_and_more`: adds business
  name and increases review URL length.
- `orders.0020_orderrecipient_card_type_and_more`: adds product types to
  recipients and email allocations, backfills identifiable historical products,
  and replaces global email uniqueness with email/product uniqueness.
- `analytics.0002_alter_tapevent_action`: review-card action choices.
- `nfc_cards.0006_alter_nfccard_card_type`: review-card inventory choices.
- `customer_orders.0003_alter_orderitem_card_type`: matching legacy order choices.

The unrelated `website_content.0021_company_publication_review` remains pending:
it unpublishes active company entries and requires separate business review.
Do not blindly apply it as part of fixing these lists.

Compared with the backup, counts remain unchanged: 5 users, 3 profiles,
3 orders, 3 order items, 3 recipients, 5 email allocations, 0 reservations.
No database reset, record deletion, table-drop command, or fake migration was used.

## Verification

Requests used a signed admin JWT for an existing active admin. Only the test
request host and HTTPS redirect were overridden; authentication and permissions
were active. No existing account credentials were changed.

- All four list and all returned detail endpoints: HTTP 200.
- All four pagination and no-match searches: HTTP 200; no-match data was empty.
- Matching-name searches: Customers, Purchasers and Orders passed.
- Customer active and order PROCESSING filters: HTTP 200, returned statuses checked.
- Traversing every list page (the export retrieval pattern): record counts matched.
- All four unauthenticated list requests: HTTP 401.
- Dashboard, cards, customer-onboarding, transactions, analytics summary,
  reports history/customers/orders and website admin settings: HTTP 200.
- `manage.py check`: passed; `makemigrations --check --dry-run`: no changes.
- Admin API suite: 43 tests passed with HTTPS redirect disabled in the test process.
- Full Django regression suite: 894 tests completed successfully (1 skipped,
  2 expected failures). Test-process overrides disabled HTTPS redirect, used
  Django's fast MD5 password hasher, and cleared the email provider key.
  The initial run inherited local HTTPS redirect settings and produced failures;
  the isolated regression run above passed. No application settings were edited.
- Frontend suite: 231 tests passed outside the sandbox using
  `node --experimental-strip-types --test --test-force-exit tests/*.test.mjs`.
  The force-exit flag allowed tests that start Vite servers to finish cleanly.
- Frontend TypeScript and Vite production build: passed outside the sandbox;
  existing large-chunk warning remains.

## Changed files and limits

Application backend and frontend source files: none. `README.md` now documents
reviewing and applying migrations after backend updates; this report records
the database repair and verification.

This verifies the configured local SQLite database, not a deployed PostgreSQL
environment. Browser console/network inspection, rendered page interactions,
Retry after an actual network failure, and downloaded CSV contents have not
been verified. API export retrieval was checked, not the complete browser export.
