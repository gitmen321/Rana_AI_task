flowchart LR
    C[Business using Swagger] -->|Upload, Start, Status| A[FastAPI process]
    A -->|Save campaign and leads| DB[(PostgreSQL)]
    A -->|Read progress| DB
    DB -->|Ready leads| W[Python worker process]
    W -->|Claim lead, reserve slot and credit| DB
    W -->|After commit: pass attempt ID| F[Fake dialler inside worker]
    F -->|Simulated outcome and duration| W
    W -->|Settle once, retry later, or keep pending| DB