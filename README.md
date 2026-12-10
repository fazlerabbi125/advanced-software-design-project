# BFS Gym API

BFS Gym is a gym membership and facility-access management API. The gym offers a gym floor, swimming pool, fitness classes, personal training sessions, and VIP wellness rooms (sauna, massage, and cold plunge).

The project has two versions of the same API:

| Version | Where | What it is |
|---|---|---|
| Part 1: modular monolith | `monolith` branch (`app/`) | One FastAPI application and one database |
| Part 2: microservices | `part2/msa` branch (`services/`, `shared/`, `gateway/`) | Six services behind an Nginx gateway, each with its own database |

Both keep the same `/api/v1` paths, so Swagger requests and the Postman collection work against either.
It is a proof of concept, not a complete production gym-management system.

To run either version, see [Running the app](#running-the-app).

## Gym Background

BFS Gym serves three tiers of members:

- **Basic:** gym floor access.
- **Standard:** gym floor access and class and pool bookings.
- **Premium:** Standard benefits plus refreshments, personal training, training plans, and VIP wellness areas.

These are the seeded plans; managers can configure plans and entitlements. Entry-door scanners perform face matching and send a trusted template ID plus confidence score to the API; the API validates access rules.

The business rules include membership plans with configurable booking windows and weekly limits, VIP room capacity enforcement with automatic waiting lists, booking eligibility checks before any reservation is accepted, and automated notifications when significant events occur.

## User Roles

| Role | What they can do |
|---|---|
| **Member** | Register, purchase/renew/cancel membership, book eligible activities, check in to sessions, receive in-app notifications |
| **Staff** | Everything a member can do, plus manually check in a member and view live zone occupancy |
| **Manager** | Everything staff can do, plus create and configure membership plans and view business reports |
| **Biometric scanner** | A trusted hardware device (identified by a secret device key) that submits check-in requests after a face-match |

## Implemented Features

- JWT authentication (access + refresh tokens) with member, staff, and manager roles.
- Membership plans (Basic, Standard, Premium) with entitlement-based access control.
- Stripe Checkout gateway (sandbox mode), pending memberships, and a verified, idempotent webhook that activates a membership only after payment succeeds.
- Booking creation, listing, cancellation, and eligibility feedback (active membership, plan entitlement, booking window, weekly limit, same-start conflict checks).
- VIP occupancy tracking, automatic waiting lists, and visit expiry using Redis sorted sets.
- Scanner/device check-in with indexed template lookup, confidence validation, denied-scan auditing, configurable device keys, and zone-specific access policies.
- Member biometric photo upload with local image-quality and single-face validation.
- Durable in-app notifications, Redis Pub/Sub delivery, and authenticated SSE streaming.

## Design Patterns Used

The role names use course/GoF terminology. Unless otherwise noted, paths refer to
Part 1 on the `monolith` branch. In Part 2, feature modules live under their owning
service, for example `services/access/app/modules/access/policies.py`.

### Strategy — choose an access rule without changing the check-in workflow

**Intent:** encapsulate interchangeable behaviours behind one interface. This keeps
`AccessService` from growing a large `if`/`elif` block for every type of gym zone.

- **Strategy:** `AccessPolicy` in `app/modules/access/policies.py` defines the
  common `check(...)` operation.
- **ConcreteStrategy:** `GymFloorPolicy` and `VipAreaPolicy` implement the rule for
  their respective zone types.
- **Context:** `AccessService` in `app/modules/access/access_service.py` selects the
  policy for the requested `AccessZone` and delegates the access decision to it.
- **Collaboration:** `build_policies(...)` assembles the zone-to-strategy mapping.
  Adding a new access rule means implementing `AccessPolicy` and registering it,
  instead of rewriting the check-in operation.

### Chain of Responsibility — run a sequence of independent checks

**Intent:** pass one request through a chain of handlers. Each handler owns one
rule, then forwards the request to its successor. This project deliberately collects
all booking failures instead of stopping at the first one.

- **Handler:** `EligibilityRule` in `app/modules/bookings/eligibility.py` provides
  `handle(...)`, a `check(...)` hook, and the successor link.
- **ConcreteHandler:** rules such as `ActiveMembershipRule`, `EntitlementRule`,
  `BookingWindowRule`, and `WeeklyLimitRule` each check one eligibility condition.
- **Client:** `BookingService` builds a `BookingContext` and sends it to the first
  handler returned by `build_eligibility_chain(...)`.
- **Outcome:** a member can see, for example, both an unavailable plan entitlement
  and a weekly-limit problem in one response.

The biometric-photo validator uses the same pattern for a different problem:
`PhotoValidationHandler` is the **Handler** and `ImageTypeHandler`,
`ReadabilityHandler`, `ImageQualityHandler`, and `SingleFaceHandler` are the
**ConcreteHandlers**. `PhotoValidator` creates the chain and is its **Client**.
The ordered checks reject an unsuitable upload before later checks need to process it.

### Factory Method — centralise payment-gateway creation

**Intent:** let client code depend on a product interface instead of directly
constructing a provider-specific object.

- **Product:** the abstract `PaymentGateway` in
  `app/modules/memberships/payment_gateway.py`.
- **ConcreteProduct:** `StripeCheckoutGateway`, which implements Stripe Checkout.
- **Creator / factory method:** `PaymentGatewayFactory.create(settings)` chooses and
  creates the configured gateway.
- **Client:** application startup calls the factory once and membership services use
  the returned `PaymentGateway` contract.

This acts as a dependency firewall: adding another provider changes the factory and
adds a new concrete product, rather than changing each service that takes payment.

### Observer — record and publish membership and booking events

**Intent:** let an event source notify interested work without tightly coupling the
source to the delivery mechanism.

- **Subject-like event sources:** booking, membership, and payment services create
  `NotificationEvent` values when their domain action succeeds.
- **Observer / ConcreteObserver:** `NotificationObserver.observe(...)` in
  `app/modules/notifications/service.py` records the event as a durable
  `Notification` in the current database transaction.
- **Notification delivery collaborator:** after a successful commit,
  `NotificationPublisher` publishes the saved notifications on a user-specific
  Redis channel; `NotificationFeed` exposes them to the member through SSE.

This is an application-specific publish/subscribe adaptation of Observer. Unlike a
textbook `Subject` that keeps an in-memory observer list, events are made durable
first and live delivery happens only after the transaction succeeds. That avoids
notifying a member about a change that is later rolled back.

**Part 2:** Booking and membership publish events to Redis Streams after committing.
The notification service consumes them in `services/notification/app/events.py`;
`NotificationService.record_event` stores each notification before live SSE delivery.
Publishing is best effort: a Redis failure after commit can leave an event unpublished.

### State — make membership actions depend on lifecycle state

**Intent:** represent state-specific behaviour in separate objects instead of
spreading status checks throughout a service.

- **State:** `MembershipState` in `app/modules/memberships/states.py` defines the
  operations that vary by state: `cancel(...)` and `renewal_terms(...)`.
- **ConcreteState:** `ActiveState`, `ExpiredState`, `PendingState`, and
  `CancelledState` implement the allowed behaviour for each lifecycle state.
- **Context / client:** `MembershipService` asks `state_of(membership, today)` for
  the current state and delegates the requested action to it.

For example, an active membership can be cancelled or renewed, while a pending
membership rejects both actions. The state object is selected from the persisted
membership status when needed, rather than stored as a long-lived object on the ORM
model.

### Builder — assemble a complete booking snapshot step by step

**Intent:** construct a complex object in clear steps, then return it only when it
is complete.

- **Builder:** `BookingContextBuilder` in `app/modules/bookings/builder.py` loads
  the timetable session, membership, weekly bookings, no-show status, and equipment
  usage through fluent `with_...` methods.
- **Product:** immutable `BookingContext`, the data required by the booking
  eligibility chain.
- **Director / client:** `BookingService._build_context(...)` chooses the build
  steps, then calls `build()` before running the eligibility handlers.

The builder keeps data-gathering details out of the booking operation and prevents a
partially populated context from reaching the business rules.

**Part 2:** The builder lives in `services/booking/app/modules/bookings/builder.py`
and obtains membership data through `MembershipReader` and Redis snapshots.

### Decorator — wrap the HTTP application with CORS behaviour

**Intent:** attach a responsibility to an object by wrapping it, instead of changing
the wrapped object's implementation. The wrapper keeps the same interface and
delegates the work it does not own to the wrapped component.

- **Component / ConcreteComponent:** the FastAPI application is the inner ASGI
  application that receives HTTP requests.
- **Decorator / ConcreteDecorator:** FastAPI's `CORSMiddleware` wraps that
  application when `app.add_middleware(...)` is called in `app/main.py`.
- **Collaboration:** the middleware receives the same ASGI call shape as the
  application, handles CORS preflight requests, adds allowed-origin headers, and
  delegates normal request processing to the application it wraps.

The same middleware therefore has two useful views: structurally it is a Decorator
around the application, while operationally it is an Interceptor at the HTTP request
processing point. Python `@...` syntax is also used in the codebase, but those
language-level decorators are separate from this GoF Decorator collaboration.


## Architecture

### Part 2: microservices

| Service | Paths | Owns |
|---|---|---|
| identity | `/auth`, `/members` | users, refresh tokens, member profiles, biometric photos |
| membership | `/memberships`, `/payments` | plans, entitlements, memberships, Stripe events |
| booking | `/sessions`, `/bookings` | timetable sessions, bookings, waiting list, a copy of equipment units |
| access | `/access` | access logs, denied scans; occupancy and VIP queues in Redis |
| equipment | `/equipment` | equipment units and faults |
| notification | `/notifications` | notifications; live delivery through Redis Pub/Sub |

- **Gateway** (`gateway/`): Nginx routes each `/api/v1/...` path to its service. It never routes `/internal` paths.
- **A database per service** on one PostgreSQL server (`bfs_identity`, `bfs_membership`, ...). No foreign keys cross services.
- **Events** on Redis Streams, one stream per producer (`events:membership`, `events:booking`, `events:equipment`, ...). Each consumer has its own group, and delivery is at least once.
- **Read models** in Redis: booking and access read snapshots written by membership and identity. On a cache miss, they call the owning service's internal endpoint.
- **Shared package** (`shared/`): token checks, settings, the event bus, snapshots and test helpers, installed by every service.
- Each service is in `services/<name>/`, with its own `app/`, `migrations/` and `tests/`, and keeps the MVC layering below.

### Part 1: modular monolith

The Part 1 code (`app/` on `monolith`) follows a **modular monolithic MVC/REST architecture**:

- **Models** (`app/models/`) — SQLAlchemy ORM models define the database schema.
- **Services** (`app/modules/*/service.py`, `app/modules/*/*_service.py`) — contain all business logic; routers never query the database directly.
- **Routers/Controllers** (`app/api/*`, `app/modules/*/endpoints/v1.py`) — FastAPI route handlers that validate requests, call services, and return responses.

### Part 1: Data Models & Entity Relationships

The following diagram and relationship table describe the Part 1 monolith. Part 2
uses separate service databases and does not have cross-service foreign keys.

```mermaid
erDiagram
    USER ||--o| MEMBER_PROFILE : "has profile (1:1)"
    USER ||--o{ REFRESH_TOKEN : "issues (1:N)"
    USER ||--o{ MEMBERSHIP : "purchases (1:N)"
    USER ||--o{ BOOKING : "reserves (1:N)"
    USER ||--o{ WAITLIST_ENTRY : "queues for (1:N)"
    USER ||--o{ ACCESS_LOG : "records (1:N)"
    USER ||--o{ NOTIFICATION : "receives (1:N)"

    MEMBERSHIP_PLAN ||--|{ PLAN_ENTITLEMENT : "defines (1:N)"
    MEMBERSHIP_PLAN ||--o{ MEMBERSHIP : "specifies (1:N)"

    TIMETABLE_SESSION ||--o{ BOOKING : "allocates (1:N)"
    TIMETABLE_SESSION ||--o{ WAITLIST_ENTRY : "queues for (1:N)"

    USER {
        uuid id PK
        string email UK
        string password_hash
        enum role "member | staff | manager"
        boolean is_active
    }
    MEMBER_PROFILE {
        int id PK
        uuid user_id FK,UK "1:1 unique"
        string name
        string phone "optional"
        date date_of_birth
        string biometric_image_key UK
        string biometric_content_type
        timestamp biometric_uploaded_at
        uuid biometric_template_id UK
    }
    MEMBERSHIP_PLAN {
        int id PK
        string name UK
        int price_minor
        string currency
        int duration_days
        int booking_window_days
        int weekly_booking_limit
        boolean is_active
    }
    PLAN_ENTITLEMENT {
        int id PK
        int plan_id FK
        enum entitlement "gym_floor | class | pool | vip_area | etc"
    }
    MEMBERSHIP {
        int id PK
        uuid user_id FK
        int plan_id FK
        enum status "active | expired | pending | cancelled"
        date starts_on
        date ends_on
        string payment_reference UK
    }
    TIMETABLE_SESSION {
        int id PK
        string resource_name
        enum resource_type "class | pool | personal_training | equipment"
        timestamp starts_at
        timestamp ends_at
        int capacity
        int allocated_count
        int station_count
    }
    BOOKING {
        int id PK
        uuid user_id FK
        int timetable_session_id FK "optional"
        string resource_name
        enum resource_type "class | pool | personal_training | equipment"
        timestamp starts_at
        timestamp ends_at "optional"
        enum status "confirmed | cancelled | checked_in | no_show"
    }
    WAITLIST_ENTRY {
        int id PK
        int session_id FK
        uuid user_id FK
        enum status "waiting | offered | accepted | expired"
        timestamp offered_at
    }
    ACCESS_LOG {
        int id PK
        uuid member_id FK
        enum event "check_in | check_out | manual_check_in"
        string zone
        timestamp occurred_at
        string source
    }
    DENIED_ACCESS_ATTEMPT {
        int id PK
        uuid biometric_template_id
        string scanner_key_fingerprint
        enum zone
        float confidence
        enum reason
        timestamp occurred_at
    }
    REFRESH_TOKEN {
        int id PK
        uuid user_id FK
        string jti UK
        string family_id
        timestamp expires_at
        timestamp revoked_at
    }
    NOTIFICATION {
        int id PK
        uuid user_id FK
        enum event_type
        json payload
        boolean is_read
        timestamp read_at
        timestamp created_at
    }
```

#### Key Relationships and Integrity Constraints

| Parent Model | Relationship | Child Model | Foreign Key / Constraint | Cascade / On-Delete | Description |
|---|---|---|---|---|---|
| `User` | **1 : 1 (Optional)** | `MemberProfile` | `member_profiles.user_id` (Unique) | `CASCADE` (orphan-removal in ORM) | One-to-one member name, phone, and biometric-photo reference. |
| `User` | **1 : N** | `RefreshToken` | `refresh_tokens.user_id` | `CASCADE` | Stores rotating JWT refresh tokens with family tracking and revocation. |
| `User` | **1 : N** | `Membership` | `memberships.user_id` | `CASCADE` | Tracks past, current, and renewed membership contracts per member. |
| `User` | **1 : N** | `Booking` | `bookings.user_id` | `CASCADE` | Active and historical facility reservations made by the member. |
| `User` | **1 : N** | `WaitlistEntry` | `waitlist_entries.user_id` | `CASCADE` | Tracks session waitlist positions requested by the member. |
| `User` | **1 : N** | `AccessLog` | `access_logs.member_id` | `CASCADE` | Physical-access history retained while the account exists. |
| `User` | **1 : N** | `Notification` | `notifications.user_id` | `CASCADE` | Durable in-app event history with read state. |
| `MembershipPlan` | **1 : N** | `PlanEntitlement` | `plan_entitlements.plan_id` | `CASCADE` (delete-orphan) | Defines feature privileges (e.g., VIP sauna access, pool bookings) granted by each plan tier. Unique on `(plan_id, entitlement)`. |
| `MembershipPlan` | **1 : N** | `Membership` | `memberships.plan_id` | `RESTRICT` | Associates purchased memberships with their parent plan rules (pricing, booking window, weekly limits). |
| `TimetableSession` | **1 : N** | `Booking` | `bookings.timetable_session_id` | `RESTRICT` | Links member bookings to scheduled classes, pool slots, personal training blocks, or equipment slots. |
| `TimetableSession` | **1 : N** | `WaitlistEntry` | `waitlist_entries.session_id` | `RESTRICT` | Queue of members waiting for spots on full timetable sessions. Unique on `(session_id, user_id)`. |

## Why No External Cloud AI for Door Scanners

The biometric scanner feature uses scanner-owned matching (mocked for this project), with no external API key. The API accepts only a trusted device key, template ID, and confidence score; it performs one indexed profile lookup, applies business rules, and logs denied scans without retaining the raw device key.

Biometric enrolment uploads are checked locally before storage. The API accepts only `image/png`,
`image/jpeg`, and `image/jpg`, verifies the matching PNG/JPEG bytes, requires at least 300×300 pixels,
rejects unsuitable brightness or blur, and requires exactly one visible frontal face using OpenCV's
bundled Haar cascade. It is separate from scanner-owned recognition and needs no Pydantic AI or
external API key.

### Test biometric scanner check-in

1. Set `SCANNER_DEVICE_KEYS='{"test-sauna-key":"vip_sauna"}'` and optionally set
   `BIOMETRIC_MIN_CONFIDENCE=0.80` in `.env.docker`, then recreate the access service
   (`docker compose --env-file .env.docker up -d --force-recreate access`; on `monolith`, the `api` service).
2. Register and log in as a member, upload an enrolment image, and copy the returned `template_id`.
   The bundled Postman collection saves it as `{{biometricTemplateId}}` automatically.
3. Send `POST /api/v1/access/device-check-in` with `X-Device-Key: test-sauna-key` and:

   ```json
   {"template_id":"<returned UUID>","confidence":0.92}
   ```

   A valid member with the required entitlement receives `201`. Unknown template IDs and confidence
   below the threshold receive specific `403` responses; a full VIP area returns `409`. Each rejection
   is recorded in `denied_access_attempts` with a hashed device-key fingerprint.

## Running the app

You need Docker Desktop. Both versions publish the same ports (8000, 6379, 5050 and Postgres), so
run one at a time: stop the first with `docker compose --env-file .env.docker down` before starting the other.

### Microservices (Part 2, this branch)

Copy `.env.docker.example` to `.env.docker` and replace the placeholder secrets
(`POSTGRES_PASSWORD`, `PGADMIN_DEFAULT_PASSWORD`, the two `JWT_*_SECRET_KEY` values,
`INTERNAL_SERVICE_TOKEN`, and a Stripe test key if you want to test payments). Then:

```bash
docker compose --env-file .env.docker up --build -d
docker compose --env-file .env.docker ps
```

The first build takes a few minutes. Each service applies its own migrations when it starts, and the
one-off `databases` container creates the six databases. Wait until every service shows `healthy`.

Everything goes through the gateway at `http://localhost:8000`. Each service has its own Swagger page:

| Service | Swagger |
|---|---|
| identity | http://localhost:8000/api/v1/auth/docs |
| membership | http://localhost:8000/api/v1/memberships/docs |
| booking | http://localhost:8000/api/v1/bookings/docs |
| access | http://localhost:8000/api/v1/access/docs |
| equipment | http://localhost:8000/api/v1/equipment/docs |
| notification | http://localhost:8000/api/v1/notifications/docs |

pgAdmin is at `http://localhost:5050`. If Postgres is already running on your machine on port 5432,
set `POSTGRES_PUBLISHED_PORT` in `.env.docker` to another port, such as `55432`.

To see the events passing between services, read a stream with `redis-cli`:

```bash
docker compose --env-file .env.docker exec cache-redis redis-cli XRANGE events:equipment - +
```

### Monolith (Part 1)

The monolith runs from the `monolith` branch:

```bash
git switch monolith
cp .env.docker.example .env.docker   # then replace the placeholder secrets
docker compose --env-file .env.docker up --build -d
```

The `migrate` service applies the schema before the API starts. Swagger is at
`http://localhost:8000/docs`; pgAdmin is at `http://localhost:5050`.

On `monolith`, two things in `.env.docker.example` need changing:

- `PGADMIN_DEFAULT_EMAIL`: pgAdmin rejects `admin@bfs-gym.local`, so use an address such as `admin@example.com`.
- Postgres is published on `POSTGRES_PORT` (5432), which the API also uses inside Docker. If Postgres is
  already running on your machine on 5432, stop it first rather than changing the port.

### Running the services without Docker (optional)

`compose.local.yml` starts only Redis and the gateway, pointed at services running on your machine on
ports 8001 to 8006 (identity, membership, notification, booking, access, equipment). Copy
`.env.example` to `.env`, create the six databases on your local Postgres, then for each service:

```bash
docker compose -f compose.local.yml --env-file .env up -d
cd services/identity
uv sync --all-groups
uv run --env-file ../../.env alembic upgrade head
uv run --env-file ../../.env fastapi dev app/main.py --port 8001
```

### Enable Stripe webhook forwarding

For the full Docker stack, start the Stripe CLI sidecar:

```powershell
docker compose --env-file .env.docker --profile stripe up -d --build
docker compose --env-file .env.docker --profile stripe logs -f stripe-listener
```

After it starts, copy the `whsec_...` signing secret from the `stripe-listener` container logs into `STRIPE_WEBHOOK_SECRET` in `.env.docker`, then recreate the membership container so it receives the new environment value (on `monolith`, recreate `api` instead):

```powershell
docker compose --env-file .env.docker up -d --force-recreate membership
```

The webhook verifies the Stripe signature, ignores duplicate event IDs, and activates only the matching pending membership after a paid Checkout event. It also handles delayed-payment success and failure events when those methods are enabled in the Stripe account.

### Test Stripe Checkout from Swagger or Postman

1. In the Stripe Dashboard **test mode**, enable **Cards** and the Apple Pay and Google Pay
   wallets under **Settings → Payment methods**. The API intentionally does not send
   `payment_method_types`: Stripe Checkout dynamically displays the enabled, eligible methods.
   Apple Pay and Google Pay are card wallets, not valid separate API method names.
2. Start the Stripe listener above and copy its current `whsec_...` value into
   `STRIPE_WEBHOOK_SECRET`; restart the API after changing it.
3. Ensure an active membership plan exists. In Swagger (`/api/v1/memberships/docs`, or `/docs` on `monolith`) sign in as a manager, create a
   plan with `POST /api/v1/memberships/plans`, then register/sign in as a member. In Postman, use
   the **Stripe Checkout** folder after setting `planId` and logging in; the collection saves the
   returned `checkoutUrl`.
4. Call `POST /api/v1/memberships/purchase` with `{"plan_id": <planId>}` and the member access
   token. Swagger/Postman returns a pending membership and `checkout_url`; open that URL in a
   browser. Complete a card test payment with Stripe's `4242 4242 4242 4242` test card, any future
   expiry date, and any CVC.
5. Watch the listener/API logs, then call `GET /api/v1/memberships/me`: the pending membership
   becomes `active` only after the verified webhook is received. Repeating the webhook is safe.

Apple Pay and Google Pay must be tested in the returned Checkout page on an eligible device and
browser with a configured wallet; neither Swagger nor Postman can display or force those buttons.
Stripe chooses whether to show them based on the account, customer device, browser, currency, and
regional eligibility. See Stripe's [dynamic payment-method documentation](https://docs.stripe.com/payments/existing-customers?platform=web&ui=stripe-hosted).

The normal test suite validates the Checkout request shape without network access. To run the
optional real sandbox-session test (it creates a session only, no charge), use a test key and:

```powershell
$env:BFS_STRIPE_INTEGRATION_TEST = "1";uv run --env-file .env python -m unittest discover -s tests -v

# Run all tests
$env:BFS_STRIPE_INTEGRATION_TEST = "1";uv run --env-file .env python -m unittest tests.test_payment_gateway -v
```

```bash
BFS_STRIPE_INTEGRATION_TEST=1 uv run --env-file .env python -m unittest tests.test_payment_gateway -v
```

For the host-run workflow (`compose.local.yml`), use the local sidecar instead. It forwards through the gateway to the membership service on your machine:

```powershell
docker compose -f compose.local.yml --env-file .env --profile stripe up -d
docker compose -f compose.local.yml --env-file .env --profile stripe logs -f stripe-listener
```

Copy the displayed `whsec_...` value into `.env` and restart the membership process.

### Test in-app notifications from Swagger, Postman, or curl

Redis must be running (`cache-redis` from either Compose file) before testing notifications.

1. Register and log in as a member. In Swagger, click **Authorize** and enter only the access token; Swagger adds the `Bearer` prefix.
2. In a second terminal, keep the authenticated stream open with curl:

   ```powershell
   curl.exe -N -H "Authorization: Bearer <access token>" http://localhost:8000/api/v1/notifications/stream
   ```

   Swagger documents the endpoint but does not continuously render an SSE stream. In Postman, create a
   `GET /api/v1/notifications/stream` request with `Authorization: Bearer {{accessToken}}` and use its
   streaming response view. Do not put a JWT in the URL.
3. In Swagger or Postman, create/cancel a booking, accept a waitlist offer, cancel/renew membership, or
   complete a Stripe Checkout payment. The stream returns `event: notification` with a JSON payload and
   notification ID.
4. Copy that ID and call `PATCH /api/v1/notifications/{notification_id}/read` with the same member token.
   A different member receives `404`. Reconnect the stream to replay unread rows; clients should deduplicate
   messages by notification ID.

To apply a new migration, rebuild and restart the service that owns it; it runs `alembic upgrade head` when it starts:

```bash
docker compose --env-file .env.docker up -d --build booking
```

## Verification

Each service, and the shared package, has its own tests, run from its folder. Database and Redis
tests need a disposable PostgreSQL database and a Redis (database 15 by default), because they create
and drop tables; without `BFS_TEST_DATABASE_URL` they are skipped.

```bash
cd services/booking
uv sync --all-groups
BFS_TEST_DATABASE_URL=postgresql+asyncpg://bfs_gym:your-password@localhost:5432/bfs_test \
BFS_TEST_REDIS_URL=redis://127.0.0.1:6379/15 \
uv run python -m unittest discover -s tests -t . -v
```

Run static checks in each service and in the shared package:

```bash
uv run ruff check .
uv run ruff format --check .
```

For each service, also check its migrations against its models:

```bash
uv run alembic check
```

CI (`.github/workflows/ci.yml`) runs static checks and tests for each service and the shared
package, plus migration checks for services. A "Software metrics" job reports Radon complexity,
maintainability and size per service.

The live Stripe sandbox test is opt-in. Run it only with a valid `sk_test_...` key from `services/membership`;
it creates a Checkout Session but never charges a card:

```bash
BFS_STRIPE_INTEGRATION_TEST=1 uv run --env-file ../../.env python -m unittest tests.test_payment_gateway -v
```

The Part 1 tests are in `tests/` on `monolith` and run from the repository root with
`uv run python -m unittest discover -s tests -v`.

## Assignment Mapping

| Rubric Item | Evidence location |
|---|---|
| Scenario narrative | Report section 1 |
| Use-case diagrams | Report section 4.2 |
| UML diagram sources (PlantUML and Mermaid) | [`docs/diagrams/`](docs/diagrams/README.md) |
| Design-pattern roles and code mapping | [Design Patterns Used](#design-patterns-used) |
| Automated tests | Part 1: `tests/` on `monolith`; Part 2: `shared/tests/` and `services/*/tests/` (Unit, Integration, and DB tests) |
| CI/CD | `.github/workflows/ci.yml` (Lint, DB Integration Tests, Metrics) |
| Metrics + refactoring | `BookingService.create` refactored (complexity 10 -> 2), Radon CI job |
| AI Chain of Responsibility (Feature A) | `app/modules/members/photo_validation.py` on `monolith`; `services/identity/app/modules/members/photo_validation.py` in Part 2 *(OpenCV photo quality check)* |
| Part 2: microservices | `services/`, `shared/`, `gateway/`, `compose.yml` |
| Part 2: decomposition, MicroValid scores and OCL | `docs/msa/` |
| Part 2: CI per service and metrics | `.github/workflows/ci.yml` |
