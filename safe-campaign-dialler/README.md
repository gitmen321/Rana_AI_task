# Safe Campaign Dialler API

This stage supports uploading a draft campaign, accepting Start, reading
status, and simulating calls with a separate worker. It sends no real calls.
The route prefix is singular:
`POST /campaign`, `POST /campaign/{campaign_id}/start`, and
`GET /campaign/{campaign_id}`. `/health` remains available without credentials.

## Setup

Install `requirements.txt` and set `DATABASE_URL` in the server environment to
a PostgreSQL URL. The API and Alembic accept `postgresql://` and
`postgresql+psycopg://` URLs. Do not put the hosted URL in this repository or
send it to a client. Run `alembic upgrade head` to create the tables and seed
the two demo workspaces. Set `DEMO_A_PASSWORD` and `DEMO_B_PASSWORD` in the
server environment, then run `uvicorn app.main:app`. Credentials have no
built-in password defaults.

Use HTTP Basic in Swagger (`/docs`) with username `demo-a` or `demo-b` and the
corresponding password. The server maps these users to fixed, seeded workspace
IDs. All campaign reads and writes use that workspace ID. An unknown campaign,
including one owned by the other workspace, returns 404.

## Upload and status

Send a multipart form upload with field name `file` to `POST /campaign`. The
CSV must be UTF-8, at most 256 KiB, with exactly one `phone` header column and
at least one valid phone. Numbers must have a `+` country code; spaces,
parentheses, and hyphens are removed before validation and deduplication.
Invalid CSV returns 400 with a line number when applicable; oversized input
returns 413. No campaign is saved for either error.

The 201 response contains `campaign_id` (UUID), `status: draft`,
`accepted_leads`, and `duplicates_skipped`. `GET /campaign/{campaign_id}`
returns the UUID, campaign status, `total_leads`, and `lead_counts` by lead
status. Counts come from a grouped SQL query. Upload does not call leads or
spend credit.

## Start

Send `POST /campaign/{campaign_id}/start` with a nonblank `Idempotency-Key`
header of at most 128 characters. The response is 202 with `campaign_id` and
`status: started`. A repeat with the same key and campaign replays its saved
status code and body. Reusing a key for another campaign in the same workspace
returns 409. A key is independent across workspaces. A missing or foreign
campaign returns 404. A second key for an already started campaign is accepted
without resetting its state. Start only records acceptance; the worker handles
calling hours and credit later.

## Worker

Run `python -m app.worker` against a migrated PostgreSQL database. It polls a
bounded set of due leads from started campaigns and sleeps when none are ready.
New attempts start only from 09:00 inclusive to 21:00 exclusive in
Asia/Kolkata. A call begun before 21:00 may finish after 21:00. Each attempt
holds one workspace slot and its maximum billable seconds until settlement.
The default maximum is 60 seconds. Temporary failures retry after 30 and 60
seconds, with at most three attempts total. Busy/no answer is terminal.

The two seeded demo do-not-call numbers are `+12025550199` in demo-a and
`+12025550198` in demo-b. Each new attempt and its final dispatch check read
the current workspace list. Unknown outcomes retain their slot and credit
hold. On startup, the worker logs unresolved attempt IDs for manual review;
it does not redial them. The process-local fake dialler can look up a result
by attempt ID, but automatic recovery across worker restarts is not yet
implemented. No public API accepts a clock override.

For a deterministic local fake call, use the local Compose database only:

```powershell
docker compose up -d db
$env:DATABASE_URL = 'postgresql+psycopg://dialler:dialler_dev@127.0.0.1:54329/dialler'
alembic upgrade head
python -m app.demo
```

The demo refuses a nonlocal database, creates one synthetic lead, and runs a
single 45-second fake call at a fixed 09:30 IST on 1 January 2030. This clock
is injected into the local worker process only, so the demo works even when
the actual clock is outside calling hours.

## Hosted Supabase demo smoke check

`app.hosted_smoke` is a separate, explicit opt-in command. It leaves
`app.demo`'s local-only guard intact. Use only a dedicated demo Supabase
project whose database is at Alembic head `e62d91f3b08c`. It accepts a direct
connection or a session pooler connection, and checks that the project ref in
the URL matches the one you supply. It refuses the transaction pooler port.
The [Supabase connection guide](https://supabase.com/docs/guides/database/connecting-to-postgres)
shows where to copy a connection string. Keep the URL outside files and shell
history by entering it at the secure prompt:

```powershell
$env:HOSTED_DEMO_PROJECT_REF = Read-Host 'Dedicated demo project ref'
$env:HOSTED_DEMO_SMOKE_OPT_IN = 'YES_RUN_HOSTED_DEMO'
$env:DATABASE_URL = ([pscredential]::new('ignored', (Read-Host 'Dedicated demo DATABASE_URL' -AsSecureString))).GetNetworkCredential().Password
.\.venv\Scripts\python.exe -m app.hosted_smoke
```

The command creates a fresh workspace UUID with 60 seconds and a cap of one,
plus one synthetic lead and a uniquely marked campaign. It runs the actual
worker with a fixed 09:30 IST clock and a 45-second fake result. It prints
the run ID and a SQL query you can paste into the Supabase SQL editor. The
query should return one row with `reserved_seconds = 60`,
`charged_seconds = 45`, `available_seconds = 15`, `held_slots = 0`, and
`charged_attempts = 1`. The command also verifies that repeating settlement
does not charge again.

Rows are retained for inspection. To remove only this run's marked rows,
use its printed run ID:

```powershell
.\.venv\Scripts\python.exe -m app.hosted_smoke --cleanup-run-id YOUR_RUN_UUID
Remove-Item Env:DATABASE_URL
Remove-Item Env:HOSTED_DEMO_SMOKE_OPT_IN
Remove-Item Env:HOSTED_DEMO_PROJECT_REF
```

The cleanup checks the derived campaign and lead IDs, synthetic phone,
workspace ownership, and marker before deleting. It stops if the workspace
contains unexpected rows. The smoke command never applies migrations or
touches the seeded demo workspaces.
