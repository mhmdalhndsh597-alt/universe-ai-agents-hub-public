# Local Monetization Ledger / دفتر الاعتمادات المحلي

## Scope / النطاق

The monetization package implements a local, auditable accounting prototype. It stores client credit balances, hashed customer API keys, agent manifests, usage reservations, refunds, and the proposed 80/20 attribution in SQLite. It does **not** accept card payments, create recurring subscriptions, hold customer funds, perform KYC/tax processing, or transfer developer payouts. The 80/20 ledger is not a payment promise or an approved legal agreement.

تُنفّذ الحزمة دفترًا محليًا قابلًا للتدقيق للاعتمادات ومفاتيح العملاء وملفات الوكلاء وحجوزات الاستخدام والاسترداد وتوزيع 80/20 المقترح. لا يوجد ربط ببطاقات أو اشتراكات متكررة أو تحويل أرباح أو إجراءات ضريبية/امتثال؛ لذلك ليست الأرصدة مالًا حقيقيًا ولا وعدًا بالدفع.

## Local setup

1. Copy `.env.example` to `.env` and create a strong administrator key (at least 32 characters):

   ```bash
   python -c 'import secrets; print(secrets.token_urlsafe(32))'
   ```

2. Put the generated value in `HUB_ADMIN_KEY` in the untracked local `.env`. Set `MONETIZATION_DB_PATH` to a protected writable location. Do not commit `.env`, the SQLite file, or backups.
3. Start FastAPI and Streamlit. Both load `.env` with `python-dotenv`; existing environment variables take precedence.
4. Open the Streamlit page **💰 لوحة أرباح المطورين والاشتراكات**. Admin actions require the same strong `HUB_ADMIN_KEY` on both processes.
5. Sync manifests, review each one, and explicitly approve an agent before any metered use. New or materially changed manifests are always set to `pending_review`, even if a file claims `approved`.
6. Create a client, issue an API key, and copy it once. Only a SHA-256 digest and a short prefix are stored. Add credits manually with a unique reference; reusing a reference with identical details is idempotent.

## API endpoints

- Public: `GET /health`, `GET /providers`, `GET /agents`, `GET /agents/{agent_id}`.
- Run: `POST /agents/{agent_id}/run`. Demo with no tools is free and requires no key. A non-demo provider or any tool requires a customer `X-API-Key`, sufficient credits, and an approved agent manifest.
- File tool: `POST /tools/analyze` accepts multipart upload in memory (2 MB limit; allowlisted text/code/PDF types), requires a customer key, credits, and approved `file-analyzer` manifest. Arbitrary server paths are not accepted.
- Admin (all require `X-Admin-Key`): `/admin/clients`, `/admin/clients/{id}/keys`, `/admin/clients/{id}/credits`, `/admin/keys/{id}`, `/admin/agents/sync-manifests`, `/admin/agents/{id}/status`, and summary routes.

Use HTTPS and a secret manager when deployed. Never put either admin or customer keys in source, query strings, Issues, or logs. `HUB_ADMIN_KEY` must be at least 32 characters. The dashboard reads it from the server environment and does not display it.

## Accounting details

`CREDITS_PER_RUN` is a server-side fixed charge (default `1`, allowed range `1..1000`). One credit is modeled as `$0.01` (`10,000` micro-USD) solely for local reporting; this is not a market price. Credits are reserved atomically before work. Failed or demo-fallback-only paid-provider runs are refunded; successful paid generation or a successful tool is settled. Reports count only settled events. The developer share is 80% and platform share is 20% using integer micro-USD.

SQLite is suitable for a single local/small instance only. For production or multiple workers, replace it with a managed transactional database, add idempotent payment webhooks and reconciliation, define a legally reviewed agreement and developer identity verification, establish abuse/rate controls, and run a security review before enabling external traffic.
