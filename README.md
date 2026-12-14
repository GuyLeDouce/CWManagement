# Cedar Winds Design-Build Portal

A server-rendered project portal that keeps project access, proposals, approved scope adjustments, field information, and invoice reconciliation in one application.

## Run locally

Use Python 3.12. Install `requirements.txt`. A local SQLite database is used if `DATABASE_URL` is absent.

```bash
export OWNER_EMAIL=owner@example.com
export CEDAR_OWNER_PASSWORD=choose-a-local-test-password
flask --app portal.app run
```

On Railway the application requires `DATABASE_URL`, `APP_SECRET`, and an `OWNER_EMAIL`. The current database is used with the dedicated `cedar_portal` schema. The owner can set a password using the sign-in recovery form and the configured SMTP service. Other users are invited in Company → People & Partners, then added from the project's settings. SMTP TLS is required.

The website contact form can POST JSON to `/api/website/leads` from its server using `Authorization: Bearer <CEDAR_WEBSITE_LEAD_SECRET>`. Send `name`, `email`, and optional `phone`, `address`, `message`, and `reference` (a stable form-submission ID). Store the credential server-side. The app does not post to the existing marketing site.

QuickBooks Desktop owns issued invoices, applied credits, and payments. The portal generates a draft and records Finance's manual reconciliation. Files are authenticated and stored in the portal schema. No real project data ships with this public repository.
