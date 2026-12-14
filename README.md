# Safe Campaign Dialler

A FastAPI demo that uploads a CSV, accepts a campaign Start request, and uses a
separate worker with PostgreSQL as its queue. Calls are simulated in Python;
there is no telephony provider, payment system, or frontend. The API route
prefix is singular: `/campaign`.

## Quick Start (Windows PowerShell)

From the **cloned repository root**, enter the app folder. You need Python
3.12 and Docker Compose for this local PostgreSQL path. Compose starts only
the `db` service; the API and worker run as Python processes.

```powershell
Set-Location .\safe-campaign-dialler
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
docker compose up -d db
$env:DATABASE_URL = 'postgresql+psycopg://dialler:dialler_dev@127.0.0.1:54329/dialler'
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m app.demo
```

The URL and password above are the disposable local values in `compose.yaml`.
`app.demo` refuses a nonlocal database. It creates one synthetic lead in the
seeded `demo-a` workspace, then runs one fake 45-second call with an injected
09:30 IST clock on 1 January 2030, regardless of the laptop clock. It prints
the resulting campaign status; it does not send a call.

To use Swagger, set passwords of your choice for the two seeded demo accounts
in the **same PowerShell session**, then start the API:

```powershell
$env:DEMO_A_PASSWORD = ([pscredential]::new('demo-a', (Read-Host 'Choose demo-a password' -AsSecureString))).GetNetworkCredential().Password
$env:DEMO_B_PASSWORD = ([pscredential]::new('demo-b', (Read-Host 'Choose demo-b password' -AsSecureString))).GetNetworkCredential().Password
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000/docs`, choose **Authorize**, and enter username
`demo-a` or `demo-b` with the password you set. The server maps those names to
seeded workspaces. A workspace cannot read or start another workspace's
campaign. `/health` needs no credentials. Keep `DATABASE_URL` and demo
passwords in the server environment, outside Git and screenshots.

## Diagrams for screen share

1. **Open [architecture flow, full size](mermaid-diagram.png)** to follow
   Swagger → API → PostgreSQL → worker → fake dialler.

   ![Architecture flow from Swagger through FastAPI and PostgreSQL to the worker and fake dialler](mermaid-diagram.png)

2. **Open [database schema, full size](database_schema_diagram.png)** for
   workspace ownership, campaigns, leads, attempts, blocked numbers, and
   idempotency keys.

   ![Conceptual database schema showing workspaces, campaigns, leads, call attempts, do-not-call entries, and idempotency keys](database_schema_diagram.png)

The schema PNG is an earlier conceptual snapshot. It depicts
`idempotency_keys.workspace_id` and `request_key` as a composite primary key;
the implemented table has an `id` primary key and a unique constraint on that
pair. It also omits `call_attempts.workspace_id` and `outcome`. The
[Alembic revisions](safe-campaign-dialler/alembic/versions/) and [models](safe-campaign-dialler/app/models.py) are the
source of truth for the implemented columns and indexes. Speaker notes are in
[WALKTHROUGH.md](safe-campaign-dialler/WALKTHROUGH.md), separate from the images.

## API demo

The CSV is UTF-8, at most 256 KiB, and has exactly one `phone` column. This
sample uses synthetic `+999`-format numbers. Save it as a local
`sample-leads.csv` file and select that file in Swagger's `file` upload field:

```csv
phone
+999000000000001
+999 000 000 000 001
+999000000000002
```

The parser removes spaces, parentheses, and hyphens, validates the normalized
format, and uses a set to collapse the first two rows into one lead. An invalid
row rejects the whole upload and reports its line number.

| Request | What to show |
| --- | --- |
| `POST /campaign` | Multipart `file`; returns 201, campaign UUID, `draft`, 2 accepted leads, and 1 duplicate skipped for the sample above. |
| `GET /campaign/{campaign_id}` | Status, total leads, and counts by lead status from SQL aggregation. A foreign or missing campaign returns 404. |
| `POST /campaign/{campaign_id}/start` | Supply a nonblank `Idempotency-Key` of at most 128 characters; returns 202 with the saved acceptance body. |

Repeat Start on the **same campaign and key** to replay the saved status and
body. Upload a second campaign, then reuse that key on the second campaign to
show 409. A different key on an already started campaign is accepted without
resetting it. Start records acceptance; it does not itself call a lead.

## Worker and accounting

`python -m app.worker` runs a polling worker against the configured database.
It selects a bounded set of due leads from started campaigns. New fake calls
can start from 09:00 inclusive to 21:00 exclusive in `Asia/Kolkata`; a call
started before 21:00 may finish afterward. The current workspace do-not-call
list is checked before reservation and again just before fake dispatch,
including on retries.

The `Worker` constructor accepts `max_seconds` (default **60**) and an
injected clock. The fake dialler rejects simulated durations above that bound.
Neither setting is a public API override. In the isolated smoke and race
fixtures, a workspace starts with 60 available seconds and one free slot:
reserve 60 → available 0 and one held slot; fake success lasts 45 → charge 45,
return 15, available 15 and zero held slots. This is a whole-second simulation,
not a telephony bill.

Confirmed temporary failures retry after 30 then 60 seconds, with at most
three attempts total. No answer is terminal. An unknown outcome retains its
slot and credit hold and exposes an unresolved attempt ID. The worker can look
up the same ID in its process-local fake dialler, but automatic recovery after
a process restart is incomplete; inspect and reconcile such attempts manually.

## Tests and CI

The [CI workflow](.github/workflows/postgres-tests.yml) runs on push and
pull request with a disposable PostgreSQL 17 service. It installs this app's
requirements, applies Alembic migrations, and runs `python -m pytest -q`.
PostgreSQL integration tests require `TEST_DATABASE_URL` to point to a local
database named `dialler_test`; they fail if it is absent or points elsewhere.
They use separate connections, a barrier, and a fixed in-hours clock. No
hosted Supabase database is used for those tests.

From `safe-campaign-dialler`, with a migrated disposable `dialler_test`
database and `TEST_DATABASE_URL` set to it, run the two interview races:

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/test_postgres_integration.py::test_credit_race_two_slots_one_reservation
.\.venv\Scripts\python.exe -m pytest -q tests/test_postgres_integration.py::test_slot_race_across_campaigns
```

The first checks two free slots competing for only one 60-second credit hold.
The second checks two campaigns sharing one workspace with only one free slot.
Both inspect committed attempt rows, the fake dispatch count, and the balance;
the tests also cover a same-lead race, concurrent Start replay, and duplicate
settlement. Unit tests cover do-not-call checks, calling-window boundaries,
workspace isolation, retries, and unknown outcomes.

## Optional hosted Supabase demo smoke check

Docker is not needed for the separate [hosted smoke command](safe-campaign-dialler/app/hosted_smoke.py).
It requires an explicit opt-in and a dedicated Supabase **demo** project at
Alembic head `e62d91f3b08c`. The project ref must match the direct or session
pooler database URL; the transaction pooler port is rejected. Enter the URL at
a secure prompt instead of writing it to a file or command history:

```powershell
$env:HOSTED_DEMO_PROJECT_REF = Read-Host 'Dedicated demo project ref'
$env:HOSTED_DEMO_SMOKE_OPT_IN = 'YES_RUN_HOSTED_DEMO'
$env:DATABASE_URL = ([pscredential]::new('ignored', (Read-Host 'Dedicated demo DATABASE_URL' -AsSecureString))).GetNetworkCredential().Password
.\.venv\Scripts\python.exe -m app.hosted_smoke
```

The smoke command creates a fresh, uniquely marked workspace and one
synthetic lead, runs the actual worker at fixed 09:30 IST with a 45-second
fake result, and prints a scoped PostgreSQL verification query. Expected:
`reserved_seconds = 60`, `charged_seconds = 45`, `available_seconds = 15`,
`held_slots = 0`, and `charged_attempts = 1`. Rows remain for inspection.
Cleanup is a separate opt-in command restricted to the printed run ID:

```powershell
.\.venv\Scripts\python.exe -m app.hosted_smoke --cleanup-run-id YOUR_RUN_UUID
Remove-Item Env:DATABASE_URL
Remove-Item Env:HOSTED_DEMO_SMOKE_OPT_IN
Remove-Item Env:HOSTED_DEMO_PROJECT_REF
```

The hosted smoke command never applies migrations or changes the seeded demo
workspaces. The local `app.demo` guard remains in place.
