# IP Exchange live dashboards

Engineering review on 15 December 2026. The dashboards use the existing login destinations and the role stored in the database. Public registration permits innovator and organisation accounts. Administrators must be provisioned separately.

## Role specifications and acceptance criteria

### Innovator · `/patents`

- [x] The signed-in owner sees their own listings. The portfolio loads every page of 100 and counts drafts, pending reviews, information requests, verified, listed, sold and rejected patents. Selecting a count filters the list and **All** resets it.
- [x] Active deals exclude completed and cancelled deals. The three most recently updated open deals show the patent, stage and NDA signature count. **All deals** opens the full list including closed deals. Each row links to the corresponding deal.
- [x] An owner can expand a card, download uploaded proof, read feedback, edit an eligible listing and resubmit it. A submission requires proof. Pending verification locks editing. A request for more information restores editing and document upload.
- [x] A remote decision updates the counts, card and inbox. An unrelated refresh leaves an unsaved edit intact.

[Portfolio on a phone](dashboard-review/portfolio.png)

### Organisation · `/browse`

- [x] Keyword and semantic searches return only listed patents. The history records the requested mode, trimmed query, submission time and number returned on the first page, including zero. Semantic search may use keyword fallback. History preserves the requested mode for replay.
- [x] The latest five searches appear first. **Show all searches** reveals up to 20 per account. A replay runs a new search against current listings. Pagination, opening history, invalid submissions and automatic refresh add no entries.
- [x] **Clear history** requires confirmation and affects only the current account. Another organisation sees its own history. Other roles cannot read or delete organisation history.
- [x] **My deals** leads to the organisation's buyer activity. Interest, NDA progress, documents, requests, signatures and closure are available in the deal workflow.

[Keyword result and history on desktop](dashboard-review/search.png)

### Admin · `/admin`

- [x] The verification queue is admin-only. The combined view puts listed patents last. Within each group the oldest created patents come first. The counts filter pending, information requested, verified and listed records.
- [x] Reviewers can inspect uploaded proof, request information, reject with feedback, approve and publish. Approval and publication remain separate. Sold and rejected records leave the queue. Manually marking a listing sold asks for confirmation.
- [x] **Signing** opens `/admin?tab=deals`. The four filters count negotiating deals, deals with requests awaiting admin release, deals awaiting party signatures and signed deals ready for closure. A deal with several requests can appear in both waiting groups. The status selector also exposes initiated, completed and cancelled deals.
- [x] Expanding a deal shows participants, NDA progress, documents, requests, signatures and the deal audit trail. Admins can create and initiate signing, cancel outstanding requests and finalize signed deals. Completion marks the patent sold and cancels competing open deals. Admins cannot sign for a party.
- [x] **Audit trail** opens `/admin?tab=audit`. Filtering by resource type reloads up to 150 entries.

[Verification on a phone](dashboard-review/verification.png) · [Expanded signing queue on desktop](dashboard-review/signing.png)

## How near-real-time updates work

The shared [live query hook](../frontend/lib/use-live-query.ts) fetches on mount and checks every 15 seconds while the tab is visible. Data typically arrives within one interval plus network and server time. These are independent requests, so counts, details and inbox can update at slightly different moments.

- The portfolio, personal deals, deal detail, expanded proof lists, history, verification, signing, expanded oversight, audit and inbox refresh automatically. The app never reruns a search in the background. Existing result sets reflect their search time. Replay to see changes.
- A successful workflow action requests a fresh snapshot of the affected screen. Clicking the update time retries manually. Opening the inbox reloads it. Returning to a visible tab or reconnecting triggers an immediate check if no request is running.
- Automatic checks skip a busy query. A more recent refresh supersedes an older response. The last successful snapshot stays visible if a refresh fails. A warning and retry control show the failure. GET requests through the shared API client time out after 12 seconds. The next interval retries.
- Signing out stops account polling. Authentication remains in memory. A full browser reload requires sign-in again, and an expired token calls for signing out and back in. An email takes the recipient to the site's sign-in page. The inbox then links to the relevant role screen or deal.

## Notification matrix and email template list

Each event below creates an in-app item and, when SMTP is enabled, a plain-text email for each listed recipient. The [template keys and exact text](../app/notifications/service.py) are shared by both channels. The subject starts with **IP Exchange |** followed by the first sentence. The body includes the resource number and a sign-in link. Feedback, prices, search terms, document contents and signing notes stay out of email.

| Event | Template key | Recipient | Inbox destination |
| --- | --- | --- | --- |
| Submit or resubmit proof for verification | `pending_verification` | Active admins | Verification |
| Request more information | `additional_info_requested` | Patent owner | Portfolio |
| Approve or reject | `verified`, `rejected` | Patent owner | Portfolio |
| Publish or manually mark sold | `listed`, `sold` | Patent owner | Portfolio |
| Express interest | `interest` | Seller | Deal |
| Upload NDA or share a deal document | `nda_uploaded`, `document_shared` | Other party, or both parties for an admin upload | Deal |
| First NDA signature | `nda_signed` | Other party | Deal |
| Final NDA signature | `nda_complete` | Other party and active admins | Deal or signing queue |
| Request a document | `document_requested` | Seller | Deal |
| Approve or decline the request | `document_approved`, `document_declined` | Buyer | Deal |
| Release or cancel a signing request | `esign_requested`, `esign_cancelled` | Both parties | Deal |
| First agreement signature or refusal | `esign_signed`, `esign_rejected` | Other party and active admins | Deal or signing queue |
| Both parties signed | `deal_signed` | Other party and active admins | Deal or signing queue |
| Complete deal and mark patent sold | `deal_completed` | Both parties | Deal |
| Cancel or automatically close competing deal | `deal_cancelled` | Other party, or both parties for admin and automatic cancellation | Affected deal |

Draft edits, signing drafts awaiting release, downloads, searches and failed transitions send no alerts. The signing queue displays drafts immediately. Completion sends one combined sale notice per party.

The [inbox](dashboard-review/inbox.png) shows the latest 30 items and counts all unread items. Opening an item marks it read. **Mark all read** covers items through the newest displayed ID, leaving newer arrivals unread. Every read operation checks the authenticated recipient.

| API | Behaviour |
| --- | --- |
| `POST /search/keyword?offset=0`, `POST /search/semantic` | Use `query` and `top_k`. The dashboard requests 20 results. Public `GET /patents` remains read-only. |
| `GET /search/history`, `DELETE /search/history` | Read or clear the current organisation's recent searches. |
| `GET /notifications?limit=30` | Return `unread` and `items`. The maximum limit is 100. |
| `PATCH /notifications/{id}/read`, `PATCH /notifications/read-all?through={id}` | Mark one item or the account's items through the supplied ID. |
| `GET /patents/{patent_id}/documents/{doc_id}/download` | Download a locally uploaded proof PDF as owner or admin. |

## Deployment and delivery

1. Back up the target database. For Alembic-managed installations, run `python -m alembic upgrade head` from the project root **before** starting the updated API. Revision `b2c3d4e5f607` adds history and notifications and adds the information-request status to older PostgreSQL enums. Existing demo databases created solely by SQLAlchemy need a matching migration baseline before using Alembic. The API retains its startup creation of missing tables, including the existing document and signing request tables.
2. Set the SMTP relay, sender, credentials, STARTTLS and public frontend URL in the backend environment using [.env.example](../.env.example). The default is port 587 with STARTTLS. Leave `SMTP_HOST` unset for inbox-only operation. No old inbox-only items are mailed when the relay is enabled later.
3. Start FastAPI with lifespan enabled. The workflow transaction stores inbox and pending email together. A background worker checks for pending email every five seconds when idle, claims one row for five minutes, and releases the database lock before SMTP. It skips inactive recipients and retries failed deliveries after 1, 2, 4 and 8 minutes. After five failures the row has no due time or sent time. Inspect worker warnings and `email_attempts` to diagnose delivery. A crash after SMTP acceptance can cause a duplicate on lease expiry.
4. Build the frontend with the intended `NEXT_PUBLIC_API_URL` and allow its origin in the API's CORS configuration. Existing defaults target local development. Resolve the Next.js 16.4.3 build advisory before production rollout.

## Responsive checklist and engineering sign-off

| Check | Result |
| --- | --- |
| 320 × 700 and 390 × 844 | Passed. Navigation, filters and actions wrap. No page-width overflow on the three role dashboards, personal deals or deal detail. |
| 768 × 1024 and 1440 × 960 | Passed. Summary grids, search bar, history and expanded signing details fit the viewport. |
| Short 320 × 520 viewport | Passed. The review dialog scrolls internally. Escape closes it. |
| Interaction polish | Passed. Selected filters have a visible and programmatic state, labels accompany status colours, keyboard focus is visible, and reduced-motion styles shorten animations. System fonts avoid external font requests. |
| Cross-role update | Passed. An admin information request reached an open innovator screen in about 13 seconds. The unread badge changed and unsaved draft text survived. Signing notes also survived a polling interval. |
| Recovery and navigation | Passed. An offline refresh retained history, reconnection restored updates, and clearing history succeeded. Search replay, listing filters, signing initiation, inbox navigation to the deal and marking all read were exercised. |

**Engineering sign-off** — Passed for the local Chrome production build using isolated SQLite data and sample accounts. The checklist combines browser checks and automated API coverage. The example screenshots use synthetic data. This review covers desktop Chrome with emulated viewport sizes. Physical devices, other browser engines, live PostgreSQL and external SMTP delivery remain unverified. No production deployment or stakeholder approval is implied.

Run `python -m pytest tests -q` from the project root and `npm run lint`, `npx tsc --noEmit` and `npm run build` in `frontend`. The automated tests exercise role boundaries, retention, verification resubmission, recipient isolation, rollback, mocked SMTP failure and retry, and the deal lifecycle. A separate loopback SMTP capture accepted exactly one test email. The migration chain was executed in SQLite and PostgreSQL SQL generation was checked offline.
