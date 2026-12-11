# order-service

A small mock system of record (Java 17, Spring Boot 3.5) that the SubmitIQ agent writes to:
customers, policy/order records with a status lifecycle and audit trail, and human review tasks.

```bash
mvn test                                   # API tests (H2 in memory)
mvn spring-boot:run                        # http://localhost:8081, H2 in memory
docker compose up order-service            # from the repo root: PostgreSQL-backed
```

## Endpoints (`/api/v1`)

| method | path | what | errors |
|---|---|---|---|
| POST | `/customers` | create a customer (`name`, `fein`, `state`, `naicsCode`) | 400 `VALIDATION_FAILED`, 409 `DUPLICATE_CUSTOMER` (+ `context.customerId`) |
| GET | `/customers/{id}` | one customer | 404 `CUSTOMER_NOT_FOUND` |
| GET | `/customers/lookup?fein=&name=` | FEIN exact, else normalized name ("Acme, LLC" = "ACME LLC") | 404 `CUSTOMER_NOT_FOUND` |
| POST | `/policies` | create a policy record in `SUBMITTED`; `submissionId` is the idempotency key | 400, 404 `CUSTOMER_NOT_FOUND`, 409 `DUPLICATE_SUBMISSION` (+ `context.policyId`) |
| GET | `/policies?status=&customerId=&submissionId=&page=&size=` | list, paged | 400 |
| GET | `/policies/{id}` | one record | 404 `POLICY_NOT_FOUND` |
| PATCH | `/policies/{id}/status` | `{status, reason, expectedVersion?}`; same status again is a no-op | 409 `INVALID_STATUS_TRANSITION` (+ `context.allowed`), 409 `CONCURRENT_MODIFICATION` |
| GET | `/policies/{id}/history` | status audit trail | 404 |
| POST | `/review-tasks` | `{submissionId, policyId?, reasons[], priority}`; one open task per submission | 400, 404 |
| GET | `/review-tasks?submissionId=&status=` | list | |

Lifecycle: `SUBMITTED → APPROVED | PENDING_REVIEW | DECLINED`, `PENDING_REVIEW → APPROVED | DECLINED`,
`APPROVED → BOUND | PENDING_REVIEW`; `DECLINED` and `BOUND` are final.

Every error has the same body: `{code, message, retryable, violations[], context{}, path, timestamp}`.
Clients branch on `code` and `retryable`, never on the message.

**Fault injection** (off by default, `FAULT_INJECTION_ENABLED=true`): a request with `X-Fault-Inject: n` and
`Idempotency-Key: k` gets a 503 (`SERVICE_UNAVAILABLE`, `Retry-After: 0`) the first `n` times. The integration
eval uses it to check that client retries never create duplicate records.
