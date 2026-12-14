erDiagram
    WORKSPACES ||--o{ CAMPAIGNS : owns
    CAMPAIGNS ||--o{ LEADS : contains
    LEADS ||--o{ CALL_ATTEMPTS : has
    WORKSPACES ||--o{ DO_NOT_CALL : blocks
    WORKSPACES ||--o{ IDEMPOTENCY_KEYS : remembers
    CAMPAIGNS ||--o{ IDEMPOTENCY_KEYS : references

    WORKSPACES {
        uuid id PK
        int available_seconds
        int call_cap
    }
    CAMPAIGNS {
        uuid id PK
        uuid workspace_id FK
        string status
    }
    LEADS {
        uuid id PK
        uuid campaign_id FK
        string phone_normalized
        string status
        datetime next_attempt_at
    }
    CALL_ATTEMPTS {
        uuid id PK
        uuid lead_id FK
        int attempt_number
        string status
        int reserved_seconds
        int charged_seconds
    }
    DO_NOT_CALL {
        uuid workspace_id PK, FK
        string phone_normalized PK
    }
    IDEMPOTENCY_KEYS {
        uuid workspace_id PK, FK
        string request_key PK
        uuid campaign_id FK
        int response_status
        json response_body
    }