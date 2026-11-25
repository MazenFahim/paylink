# PayLink: Requirements (Part 2)

> **Scope:** Functional User Stories for `FR-15` to `FR-28` (`US-26` to `US-43`), measurable Non-Functional Requirements (`NFR-1` to `NFR-7`), Ambiguities & Team Decisions (`Q1`–`Q25` from Part 1 + `Q26`–`Q35` for Part 2), and Verification Checklist.  
> **Author:** Person 2 — Mazen Ashraf (Phase 1).  
> **Companion Document:** Combines with `docs/requirements-part1.md` (`FR-1` to `FR-14`, `US-01` to `US-25`) into `/docs/requirements.md`.  
> **Money Convention:** All amounts are in **EGP**, represented with exact decimal arithmetic to 2 decimal places (`ROUND_HALF_UP`), never floating point.

### Overlap Boundaries Confirmed with Part 1 (`requirements_part1.pdf`, p. 18)

| Area | Part 1 Ownership (`FR-1`–`FR-14`) | Part 2 Ownership (`FR-15`–`FR-28`) |
|---|---|---|
| **Service Fees (`FR-16`)** | `US-12` uses `2.50` EGP electricity fee solely to illustrate `amount + fee = total`. | `US-28` & `US-29` own fixed, percentage (min `1.00`), tiered, and promotion fee rules. |
| **Limits & Rejections (`FR-18`)** | `US-02` verifies limit changes on upgrade; `US-14` covers single-payment range (`5.00`–`10,000.00`), per-service limits, and AquaCo bill cap. | `US-32` owns daily-limit enforcement (`5,000.00` basic / `30,000.00` verified) and structured limit-rejection reason codes/messages. |
| **Agent Payments (`FR-17`)** | `US-06` covers agent cash wallet top-ups only. | `US-30` & `US-31` own agent bill payment on behalf of a customer and `40%` commission on completion. |
| **Notifications & Audit (`FR-22`, `FR-23`, `FR-25`)** | Out of scope in Part 1 stories. | `US-36`, `US-37`, and `US-39` own SMS/push notifications, 3-attempt retries, and immutable audit logging. |
| **Refunds (`FR-27`)** | `US-20` covers automatic release/refund of a held amount when a payment enters `Failed`. | `US-41` & `US-42` own customer-requested refunds of already `Completed` payments requiring support approval. |

---

## 1. Functional User Stories — Part 2 (`FR-15` to `FR-28`)

### Conventions
- Story IDs continue from Part 1 (`US-25`) starting at `US-26` through `US-43`.
- Priorities match the Student Brief (Section 3.2, pp. 8–9) verbatim.
- Reference values follow Section 2.6 of the Student Brief (`2.50` EGP, `1.5%` min `1.00` EGP, `2.00`/`4.00` EGP, `40%` commission, `5,000.00`/`30,000.00` EGP daily limits, `5.00`–`10,000.00` EGP single-payment limits, `5` payments in `60` seconds / `10`-minute block, `10` s timeout, `3` notification retries).

---

### FR-15 — Multi-biller support and protocol isolation

#### US-26
- **Story ID:** US-26
- **Mapped FR:** FR-15
- **Priority:** Must
- **As a** customer, **I want** to pay bills across ElectroCo, AquaCo, TopUpNet (and optionally NetCo) through one consistent PayLink experience, **so that** protocol differences between billers never affect how I pay.

**Acceptance Criteria**

```gherkin
Scenario: ElectroCo fast REST/JSON inquiry and immediate completion
  Given an active "ElectroCo" service using REST/JSON and meter number "M-1001" with 350.00 EGP due
  And a verified customer with available balance 1,000.00 EGP
  When the customer pays the bill
  Then the ElectroCo adapter translates the request into ElectroCo's JSON schema
  And ElectroCo responds within 1 second
  And the payment ends in state "Completed" with available balance 647.50 EGP

Scenario: AquaCo slow SOAP/XML integration maps fields and error codes
  Given an active "AquaCo" service using SOAP-style XML over HTTP (2 to 4 seconds response time)
  And a verified customer with available balance 1,000.00 EGP paying a 200.00 EGP water bill
  When the customer submits the payment
  Then the AquaCo adapter constructs the SOAP/XML envelope with AquaCo-specific field names
  And if AquaCo returns an AquaCo XML error code (e.g., "ERR_OVERPAYMENT"), PayLink maps it to a canonical failure reason
  And if AquaCo confirms within the 10-second timeout, the payment ends in state "Completed"

Scenario: TopUpNet asynchronous REST payment enters SentToBiller and awaits callback
  Given an active "TopUpNet" service using asynchronous REST/JSON
  And a verified customer with available balance 500.00 EGP paying a 100.00 EGP mobile top-up (fee 1.50 EGP)
  When the customer submits the payment
  Then TopUpNet replies "accepted"
  And the payment stays in state "SentToBiller" with 101.50 EGP held until TopUpNet's callback arrives

Scenario: NetCo daily batch CSV requires no live inquiry (optional biller)
  Given NetCo is enabled as a daily batch CSV biller with no live inquiry endpoint
  When a customer prepares a NetCo internet payment of 150.00 EGP
  Then PayLink does not call a live inquiry endpoint and queues the confirmed payment for the daily NetCo CSV batch
  And the payment remains in state "SentToBiller" until the next morning's NetCo result CSV is processed
```

#### US-27
- **Story ID:** US-27
- **Mapped FR:** FR-15
- **Priority:** Must
- **As a** PayLink engineer, **I want** each biller hidden behind a dedicated adapter and configuration, **so that** adding a new biller or isolating an outage never disturbs the rest of the system. *(Covers Hard Case #8 & Resilience)*

**Acceptance Criteria**

```gherkin
Scenario: Adding a new biller touches only Biller Integration and configuration (Hard Case #8)
  Given a new utility biller "GasCo" needs to be supported
  When a new GasCo adapter implementing the BillerAdapter interface is registered in Biller Integration and configured in the Biller Catalog
  Then customers can inquire and pay GasCo bills through the existing payment workflow
  And Accounts and Wallet, Payment Processing, Fees and Commissions, and Notifications code remain unchanged

Scenario: An outage on one biller does not stop payments to other billers
  Given "AquaCo" is unreachable or timing out on every request
  And "ElectroCo" is healthy
  When a verified customer submits an ElectroCo payment of 350.00 EGP (fee 2.50 EGP)
  Then the ElectroCo payment completes normally in state "Completed"
  And AquaCo failures remain isolated to AquaCo transactions
```

---

### FR-16 — Fee calculation and promotions

#### US-28
- **Story ID:** US-28
- **Mapped FR:** FR-16
- **Priority:** Must
- **As a** customer, **I want** the PayLink service fee calculated accurately according to the biller category and exact decimal rules, **so that** I am always charged the exact published fee.

**Acceptance Criteria**

```gherkin
Scenario: Fixed fee for electricity and water bills
  Given no active promotion for the selected biller
  When the fee is calculated for an ElectroCo electricity bill of 350.00 EGP or an AquaCo water bill of 200.00 EGP
  Then the calculated service fee is 2.50 EGP

Scenario Outline: Percentage fee with minimum for mobile top-up (1.5%, min 1.00 EGP)
  Given no active promotion for TopUpNet
  When the fee is calculated for a TopUpNet mobile top-up of <bill_amount> EGP
  Then the calculated service fee is <fee> EGP (using exact decimal ROUND_HALF_UP)

  Examples:
    | bill_amount | fee  |
    | 50.00       | 1.00 |
    | 66.66       | 1.00 |
    | 100.00      | 1.50 |
    | 100.50      | 1.51 |
    | 333.33      | 5.00 |

Scenario Outline: Tiered fee for internet bills (2.00 EGP up to 200.00 EGP, 4.00 EGP above)
  Given no active promotion for NetCo
  When the fee is calculated for a NetCo internet bill of <bill_amount> EGP
  Then the calculated service fee is <fee> EGP

  Examples:
    | bill_amount | fee  |
    | 50.00       | 2.00 |
    | 199.99      | 2.00 |
    | 200.00      | 2.00 |
    | 200.01      | 4.00 |
    | 500.00      | 4.00 |
```

#### US-29
- **Story ID:** US-29
- **Mapped FR:** FR-16
- **Priority:** Must
- **As a** customer, **I want** a zero service fee when paying a biller during an active promotion period, **so that** I receive the advertised discount automatically.

**Acceptance Criteria**

```gherkin
Scenario: Zero fee for the chosen biller during active promotion dates
  Given a promotion is configured for "ElectroCo" from 2026-12-01 00:00:00 to 2026-12-07 23:59:59 (Africa/Cairo)
  And the current date is 2026-12-03
  When a customer runs an inquiry or pays a 350.00 EGP ElectroCo bill
  Then the service fee is 0.00 EGP
  And the total charged is 350.00 EGP

Scenario: Other billers are unaffected by a single-biller promotion
  Given an active promotion configured exclusively for "ElectroCo"
  When a customer calculates the fee for a 200.00 EGP "AquaCo" water bill during the promotion
  Then the service fee remains 2.50 EGP

Scenario: Standard fee applies before start date and after end date
  Given a promotion configured for "ElectroCo" from 2026-12-01 to 2026-12-07
  When the fee for a 350.00 EGP ElectroCo bill is calculated on 2026-11-30 or 2026-12-08
  Then the standard service fee of 2.50 EGP is applied
```

---

### FR-17 — Agent-assisted payment and commission

#### US-30
- **Story ID:** US-30
- **Mapped FR:** FR-17
- **Priority:** Should
- **As an** agent, **I want** to pay a utility bill on behalf of a walk-in customer from my PayLink terminal, **so that** customers without direct app access can still pay bills through PayLink.

**Acceptance Criteria**

```gherkin
Scenario: Authenticated agent initiates a valid payment on behalf of a customer
  Given an authenticated agent "AG-10" with an active agent wallet
  And a registered customer "C-200" with available balance 1,000.00 EGP and daily limit remaining
  And an ElectroCo bill of 350.00 EGP with fee 2.50 EGP (total 352.50 EGP)
  When the agent submits the payment on behalf of customer "C-200"
  Then the customer's wallet holds 352.50 EGP and the payment records agent_id = "AG-10"
  And when ElectroCo confirms, the payment moves to "Completed" and customer available balance becomes 647.50 EGP

Scenario: Non-agent cannot pay on behalf of another customer
  Given an authenticated regular customer "C-100" who does not hold the agent role
  When "C-100" attempts to initiate an agent payment on behalf of customer "C-200"
  Then the request is refused with authorization error (HTTP 403)
  And no payment, hold, or ledger entry is created

Scenario: Agent payment for unknown or blocked customer is rejected
  Given an authenticated agent "AG-10"
  When the agent submits a payment for a non-existent or blocked customer ID
  Then the request is rejected with a clear error code
  And no ledger entry is created
```

#### US-31
- **Story ID:** US-31
- **Mapped FR:** FR-17
- **Priority:** Should
- **As an** agent, **I want** to earn a 40% commission of the service fee credited to my wallet when an agent-assisted payment completes, **so that** I am paid accurately for serving walk-in customers.

**Acceptance Criteria**

```gherkin
Scenario: Agent earns 40% of the service fee upon payment completion
  Given an authenticated agent "AG-10" with agent wallet balance 50.00 EGP
  And an agent-assisted payment for ElectroCo (bill 350.00 EGP, service fee 2.50 EGP)
  When the payment transitions to "Completed"
  Then an append-only ledger entry of +1.00 EGP (40% of 2.50 EGP) with type "agent_commission" is credited to "AG-10"
  And the agent's available balance becomes 51.00 EGP

Scenario: Commission calculation uses exact decimal rounding for percentage fees
  Given an agent-assisted TopUpNet payment of 100.00 EGP with service fee 1.50 EGP
  When the payment completes
  Then the agent commission credited is +0.60 EGP (40% of 1.50 EGP)

Scenario: Zero commission during a zero-fee promotion
  Given an agent-assisted payment during an active 0.00 EGP fee promotion
  When the payment completes
  Then the commission amount is 0.00 EGP and no positive commission credit is appended

Scenario: No commission is credited for Failed, Rejected, or Unknown payments
  Given an agent-assisted payment of 350.00 EGP (fee 2.50 EGP) that ends in "Failed", "Rejected", or stays "Unknown"
  When the outcome is recorded
  Then no "agent_commission" ledger entry is created for agent "AG-10"
  And if an "Unknown" payment later resolves to "Completed", the +1.00 EGP commission is credited once at that completion moment
```

---

### FR-18 — Single-payment and daily limit rejections

#### US-32
- **Story ID:** US-32
- **Mapped FR:** FR-18
- **Priority:** Must
- **As a** customer, **I want** payments exceeding my single-payment limit or daily limit to be rejected immediately with a clear reason, **so that** I understand why my payment did not go through and no funds are held.

**Acceptance Criteria**

```gherkin
Scenario: Basic customer exceeds the 5,000.00 EGP daily limit
  Given a "basic" customer (daily limit 5,000.00 EGP) with available balance 10,000.00 EGP
  And completed payments today totaling 4,500.00 EGP
  When the customer submits a new payment with bill amount 500.01 EGP
  Then the payment ends in state "Rejected" with reason code "DAILY_LIMIT_EXCEEDED"
  And the response message clearly states the 5,000.00 EGP daily limit has been exceeded
  And no hold ledger entry is created and the biller is not called

Scenario: Basic customer exactly at the 5,000.00 EGP daily limit succeeds
  Given a "basic" customer with available balance 10,000.00 EGP and completed payments today totaling 4,500.00 EGP
  When the customer submits a payment with bill amount 500.00 EGP
  Then the daily limit check passes and the payment proceeds to "FundsHeld"

Scenario: Verified customer exceeds the 30,000.00 EGP daily limit
  Given a "verified" customer (daily limit 30,000.00 EGP) with available balance 40,000.00 EGP
  And completed/held payments today totaling 28,000.00 EGP
  When the customer submits a payment with bill amount 2,000.01 EGP
  Then the payment ends in state "Rejected" with reason code "DAILY_LIMIT_EXCEEDED"
  And the response states the 30,000.00 EGP daily limit would be exceeded

Scenario: Single-payment limit rejection includes a clear reason
  Given a verified customer with available balance 20,000.00 EGP
  When the customer attempts to pay a bill of 4.99 EGP or 10,000.01 EGP
  Then the payment ends in state "Rejected" with reason code "SINGLE_LIMIT_EXCEEDED"
  And the response explicitly states the violated minimum (5.00 EGP) or maximum (10,000.00 EGP) single-payment limit

Scenario: Failed and rejected payments do not consume daily limit
  Given a "basic" customer who had a 4,000.00 EGP payment end in "Rejected" or "Failed" today and 0.00 EGP in "Completed" or active "FundsHeld"/"SentToBiller"/"Unknown" payments
  When the customer submits a valid 3,000.00 EGP payment today
  Then the daily limit check passes
```

---

### FR-19 — Velocity fraud check

#### US-33
- **Story ID:** US-33
- **Mapped FR:** FR-19
- **Priority:** Should
- **As a** PayLink fraud analyst, **I want** an account submitting more than 5 payments within 60 seconds to be automatically blocked for 10 minutes, **so that** automated abuse or runaway scripts are stopped quickly.

**Acceptance Criteria**

```gherkin
Scenario: Up to 5 distinct payments within 60 seconds are allowed
  Given an unblocked verified customer with sufficient balance
  When the customer submits 5 distinct payments (with 5 distinct idempotency keys) within 60 seconds
  Then all 5 payments pass the velocity check and are not blocked

Scenario: 6th distinct payment within 60 seconds triggers a 10-minute account block
  Given a customer who has already submitted 5 distinct payments in the last 60 seconds
  When the customer submits a 6th distinct payment within that 60-second rolling window
  Then the 6th payment ends in state "Rejected" with reason code "VELOCITY_LIMIT_EXCEEDED"
  And the customer account is automatically blocked for 10 minutes
  And no hold ledger entry is created and the biller is not called

Scenario: Payments during the 10-minute block are rejected; payments after 10 minutes succeed
  Given a customer account blocked by the velocity rule until T + 10 minutes
  When the customer submits a payment at T + 5 minutes
  Then the payment is "Rejected" with reason code "ACCOUNT_BLOCKED"
  When the customer submits a payment after T + 10 minutes has elapsed
  Then the temporary block has expired and the payment is processed normally

Scenario: Idempotent retries do not trigger the velocity limit
  Given a customer who sends the same payment with idempotency key "K-100" six times in 10 seconds due to a slow network
  When all six requests are processed
  Then they count as 1 distinct payment attempt
  And the account is not velocity-blocked

Scenario: Velocity threshold and block duration come from configuration
  Given the configured velocity limit and block duration are read from runtime settings (defaults: 5 payments / 60 seconds / 10 minutes)
  When the configured values are updated
  Then subsequent velocity evaluations enforce the configured values
```

---

### FR-20 — Support payment lookup and history

#### US-34
- **Story ID:** US-34
- **Mapped FR:** FR-20
- **Priority:** Must
- **As a** customer support employee, **I want** to search for any payment by its unique reference and inspect its full lifecycle history, **so that** I can answer customer inquiries accurately and investigate stuck or failed payments.

**Acceptance Criteria**

```gherkin
Scenario: Support retrieves full lifecycle and ledger details by payment reference
  Given a payment with unique reference "PAY-2026-0001" that moved through Initiated -> FundsHeld -> SentToBiller -> Unknown -> Completed
  And an authenticated customer support employee
  When the support employee searches for "PAY-2026-0001"
  Then the response returns current state "Completed", biller, bill amount, fee, total, customer_id, and timestamps
  And it lists every state transition in chronological order with old state, new state, transition time, and reason/event
  And it includes any re-query attempts and linked ledger entry references

Scenario: Unknown payment reference returns not found
  Given an authenticated customer support employee
  When they search for non-existent reference "PAY-UNKNOWN-999"
  Then the system returns a clear 404 "payment not found" response

Scenario: Unauthorized user cannot access support payment search
  Given an authenticated regular customer (not a support employee or admin)
  When the customer queries the support payment-search endpoint for another customer's reference
  Then the request is refused (HTTP 403)
```

---

### FR-21 — Support block and unblock customer account

#### US-35
- **Story ID:** US-35
- **Mapped FR:** FR-21
- **Priority:** Should
- **As a** customer support employee, **I want** to manually block and unblock a customer account with a documented reason, **so that** I can stop suspicious activity and restore legitimate users after verification.

**Acceptance Criteria**

```gherkin
Scenario: Support blocks an active account and payments are refused
  Given an active customer "C-200" with available balance 1,000.00 EGP
  And an authenticated support employee
  When the support employee blocks "C-200" with reason "Suspected account takeover"
  Then "C-200" status becomes "blocked"
  And an audit log entry records the support employee, timestamp, and reason
  And when "C-200" attempts a new payment, it ends in "Rejected" with reason code "ACCOUNT_BLOCKED" and no hold is created

Scenario: Support unblocks a blocked account and payments resume
  Given a blocked customer "C-200" with available balance 1,000.00 EGP
  When the support employee unblocks "C-200" with reason "Identity verified by support"
  Then "C-200" status becomes "active"
  And an audit log entry records the unblock action
  And "C-200" can immediately submit valid payments again

Scenario: Blocking an already blocked account or missing reason
  Given an already blocked customer "C-200"
  When a support employee submits a block request without a reason
  Then the request is rejected naming the missing reason
  When a support employee submits a block for an already manually blocked account
  Then the account remains blocked without duplicating side effects

Scenario: Non-support user cannot block or unblock accounts
  Given an authenticated customer or agent without support/admin privileges
  When they attempt to block or unblock an account
  Then the request is refused (HTTP 403) and the account status is unchanged
```

---

### FR-22 — Customer notifications on completion and failure

#### US-36
- **Story ID:** US-36
- **Mapped FR:** FR-22
- **Priority:** Must
- **As a** customer, **I want** to receive both an SMS and a push notification when my payment completes or fails, **so that** I get immediate confirmation or a clear failure explanation without refreshing the app. *(Covers Hard Cases #3 & #5)*

**Acceptance Criteria**

```gherkin
Scenario: Customer receives SMS and push receipt on payment completion
  Given a customer with valid phone number and push token
  And an ElectroCo payment of 350.00 EGP (fee 2.50 EGP, total 352.50 EGP) transitions to "Completed"
  When the completion event is processed by Notifications
  Then one SMS receipt and one push notification are dispatched to the customer
  And both messages contain the payment reference, biller name, bill amount, fee, total (352.50 EGP), and status "Completed"

Scenario: Customer receives SMS and push with clear reason on payment failure (Hard Case #3)
  Given an AquaCo payment transitions to "Failed" due to error code "ERR_OVERPAYMENT" and is "Refunded"
  When the failure event is processed by Notifications
  Then one SMS and one push notification are dispatched containing the payment reference, status "Failed", the clear failure reason, and confirmation that 352.50 EGP was released to available balance

Scenario: Notification provider outage never blocks or delays payment completion (Hard Case #5)
  Given the SMS and push notification providers are unreachable or returning errors
  When a customer completes an ElectroCo payment of 352.50 EGP
  Then the payment still completes in state "Completed" and the ledger/balance updates succeed
  And the failed notification deliveries are queued for asynchronous retry

Scenario: Unknown payment does not send a final completion or failure receipt
  Given a payment enters state "Unknown" after a 10-second timeout
  When the transition to "Unknown" happens
  Then no final "Completed" or "Failed" receipt is sent (the API informs the customer the payment is being processed)
```

---

### FR-23 — Notification retry and undelivered marking

#### US-37
- **Story ID:** US-37
- **Mapped FR:** FR-23
- **Priority:** Should
- **As a** PayLink support employee, **I want** failed SMS, push, or email notifications retried up to 3 times and then marked undelivered, **so that** transient provider glitches recover automatically and permanent failures are visible. *(Covers Hard Case #5)*

**Acceptance Criteria**

```gherkin
Scenario: Notification fails 3 retries and is marked undelivered (Hard Case #5)
  Given an SMS notification for a completed payment fails on its initial send
  When the SMS provider continues failing across all 3 retry attempts
  Then the notification record reaches attempt_count = 3 retries after initial send
  And its final status is marked "undelivered" with the last provider error recorded
  And no 4th retry is attempted

Scenario: Notification succeeds on second retry and stops retrying
  Given an SMS notification fails initially and fails retry #1
  When retry #2 succeeds with the SMS provider
  Then the notification status becomes "delivered"
  And retry #3 is not executed

Scenario: Channel failures are independent
  Given the SMS provider is down while the push provider is healthy for a completed payment
  When notifications are dispatched
  Then the push notification is marked "delivered" immediately
  And only the SMS notification enters the 3-attempt retry flow
```

---

### FR-24 — Admin runtime configuration of fees and limits

#### US-38
- **Story ID:** US-38
- **Mapped FR:** FR-24
- **Priority:** Should
- **As a** system admin, **I want** to edit service fees, single/daily payment limits, velocity thresholds, and promotion windows at runtime without redeploying, **so that** business rules can be updated safely in production.

**Acceptance Criteria**

```gherkin
Scenario: Admin updates a fee rule and daily limit at runtime
  Given an authenticated system admin
  And the current "verified" daily limit is 30,000.00 EGP and ElectroCo fee is 2.50 EGP
  When the admin updates the "verified" daily limit to 35,000.00 EGP and ElectroCo fixed fee to 3.00 EGP
  Then subsequent inquiries and new payments immediately use the 3.00 EGP fee and 35,000.00 EGP daily limit without restarting or redeploying the service
  And an audit log entry records the old values, new values, admin ID, timestamp, and reason

Scenario: In-flight payments retain their snapshotted fee
  Given a payment initiated with snapshotted fee 2.50 EGP is currently in state "SentToBiller" or "Unknown"
  When the admin updates ElectroCo's fee to 3.00 EGP
  Then the in-flight payment settles at its original snapshotted fee of 2.50 EGP

Scenario: Invalid configuration values are rejected
  Given an authenticated system admin
  When the admin attempts to set a negative fee, a minimum single limit greater than the maximum single limit, or a promotion end date before its start date
  Then the update is rejected with a clear validation error and existing configuration remains unchanged

Scenario: Non-admin cannot modify runtime configuration
  Given an authenticated customer, agent, or support employee
  When they attempt to update fee, limit, or promotion settings
  Then the request is refused (HTTP 403)
```

---

### FR-25 — Immutable audit log

#### US-39
- **Story ID:** US-39
- **Mapped FR:** FR-25
- **Priority:** Must
- **As a** financial regulator/auditor, **I want** every money movement and every admin/support action recorded in an immutable audit log with who, when, and why, **so that** the system is 100% traceable for regulatory inspection.

**Acceptance Criteria**

```gherkin
Scenario: Every money movement produces a complete audit record
  Given any wallet money movement (card top-up, agent cash top-up, hold, final charge/capture, hold release, agent commission, or approved refund)
  When the movement is committed
  Then an audit record is created containing actor_id, actor_role, UTC timestamp, action_type, target_entity_ref, amount, reason, and correlation_id

Scenario: Every admin and support action produces an audit record
  Given an admin adds/edits/disables a biller or updates fees/limits, or a support employee blocks/unblocks an account or approves/rejects a refund
  When the action succeeds
  Then an audit record is created capturing actor_id, actor_role, UTC timestamp, action_type, target_entity, before_state, after_state, and reason

Scenario: Audit log entries cannot be modified or deleted
  Given an existing audit log entry
  When an update or delete operation is attempted through any application API or service interface
  Then the attempt is refused and the audit record remains intact
```

---

### FR-26 — Daily reconciliation report

#### US-40
- **Story ID:** US-40
- **Mapped FR:** FR-26
- **Priority:** Should
- **As a** support employee / finance operator, **I want** PayLink to compare daily settlement files from billers against internal payment records and produce a difference report, **so that** silent discrepancies are caught and unresolved `Unknown` payments are finalized. *(Covers Hard Case #7)*

**Acceptance Criteria**

```gherkin
Scenario: Settlement file flags a payment settled at biller but Failed in PayLink (Hard Case #7)
  Given PayLink has payment "PAY-101" in state "Failed" (and "Refunded") for 350.00 EGP
  And ElectroCo's nightly settlement file includes "PAY-101" with status "PAID" and amount 350.00 EGP
  When the daily reconciliation job runs on the settlement file
  Then the reconciliation report flags "PAY-101" under discrepancy type "BillerPaid_PayLinkFailed" for support review
  And PayLink does not silently alter the already "Refunded" payment state

Scenario: Reconciliation resolves Unknown payments
  Given payment "PAY-102" is in state "Unknown" (352.50 EGP held) after all 3 re-queries
  When the nightly settlement file lists "PAY-102" as paid for 350.00 EGP
  Then "PAY-102" moves from "Unknown" to "Completed" and the hold becomes a final charge
  Given payment "PAY-103" is in state "Unknown" (352.50 EGP held) after all 3 re-queries
  When the settlement file for that day does NOT list "PAY-103"
  Then "PAY-103" moves from "Unknown" to "Failed" and then "Refunded", releasing 352.50 EGP to available balance

Scenario: Reconciliation categorizes matches, amount mismatches, and missing records
  Given a settlement file containing a matching payment, a payment with a different amount, a biller-only reference, and a PayLink "Completed" payment missing from the file
  When reconciliation completes
  Then the report summarizes counts and lists each item under "Matched", "AmountMismatch", "MissingAtPayLink", or "MissingAtBiller"

Scenario: Malformed settlement file is rejected safely
  Given a corrupted or missing-column settlement CSV file
  When reconciliation is triggered
  Then processing halts with a clear validation error and no payment states are modified
```

---

### FR-27 — Customer refund request and support approval

#### US-41
- **Story ID:** US-41
- **Mapped FR:** FR-27
- **Priority:** Could
- **As a** customer, **I want** to submit a refund request for one of my completed payments with a reason, **so that** support can review disputes and return my funds if approved.

**Acceptance Criteria**

```gherkin
Scenario: Customer submits a refund request for a Completed payment
  Given an authenticated customer "C-200" with a "Completed" payment "PAY-500" of total 352.50 EGP
  When "C-200" submits a refund request for "PAY-500" with reason "Duplicate utility bill charged"
  Then a RefundRequest record is created in state "PendingApproval" linked to "PAY-500"
  And "PAY-500" remains in state "Completed" (preserving the FR-11 final-state rule)
  And the wallet balance does not change until support approves

Scenario: Non-completed payment or duplicate open request is rejected
  Given a payment in state "Pending"/"SentToBiller"/"Unknown"/"Failed"/"Rejected"/"Refunded" OR a "Completed" payment that already has a "PendingApproval" or "Approved" refund request
  When the customer submits a refund request
  Then the request is rejected with a clear reason and no duplicate RefundRequest is created

Scenario: Customer cannot request a refund for another customer's payment
  Given customer "C-100" and a "Completed" payment belonging to customer "C-200"
  When "C-100" requests a refund for "C-200"'s payment
  Then the request is refused (HTTP 403)
```

#### US-42
- **Story ID:** US-42
- **Mapped FR:** FR-27
- **Priority:** Could
- **As a** customer support employee, **I want** to approve or reject a customer's refund request, **so that** valid disputes are credited safely via the ledger with full auditability.

**Acceptance Criteria**

```gherkin
Scenario: Support approves a refund request and credits the customer wallet
  Given a RefundRequest in state "PendingApproval" for "Completed" payment "PAY-500" (total 352.50 EGP) and customer available balance 647.50 EGP
  And an authenticated support employee
  When the support employee approves the refund request
  Then the RefundRequest moves to "Approved"
  And an append-only ledger entry of +352.50 EGP with type "refund_credit" referencing the RefundRequest is created
  And the customer's available balance becomes 1,000.00 EGP
  And "PAY-500" retains its payment state "Completed"
  And an audit log entry and customer notification are generated

Scenario: Support rejects a refund request
  Given a RefundRequest in state "PendingApproval"
  When the support employee rejects it with reason "Biller confirmed service delivered"
  Then the RefundRequest moves to "Rejected" with the decision reason stored
  And no ledger entry is created and the customer's balance is unchanged
  And an audit log entry and customer notification are generated

Scenario: Repeated approval does not double-credit the customer
  Given a RefundRequest already in state "Approved"
  When an approve action is submitted again
  Then the request is rejected or returns idempotently without creating a second +352.50 EGP ledger entry

Scenario: Non-support user cannot approve or reject a refund request
  Given an authenticated customer or agent
  When they attempt to approve or reject a RefundRequest
  Then the request is refused (HTTP 403)
```

---

### FR-28 — Admin daily totals report

#### US-43
- **Story ID:** US-43
- **Mapped FR:** FR-28
- **Priority:** Could
- **As a** system admin / business owner, **I want** to view daily summary totals for payments, fees earned, agent commissions paid, and failures per biller, **so that** I can monitor platform revenue and biller health.

**Acceptance Criteria**

```gherkin
Scenario: Admin retrieves daily totals for a given date
  Given on 2026-12-01 (Africa/Cairo) ElectroCo had 2 Completed payments (total bills 700.00 EGP, fees 5.00 EGP, agent commissions 1.00 EGP) and 1 Failed payment
  And AquaCo had 1 Completed payment (bill 200.00 EGP, fee 2.50 EGP, commission 0.00 EGP) and 2 Failed payments
  And an authenticated system admin
  When the admin requests daily totals for 2026-12-01
  Then the report returns:
    | metric                     | value    |
    | completed_payments_count   | 3        |
    | completed_bill_volume      | 900.00   |
    | fees_earned                | 7.50     |
    | commissions_paid           | 1.00     |
    | failures_by_biller.ElectroCo | 1      |
    | failures_by_biller.AquaCo  | 2        |

Scenario: Day with no transactions returns zeroed totals without error
  Given no payments occurred on 2026-12-02
  When an admin requests daily totals for 2026-12-02
  Then the response returns 0 count, 0.00 EGP volume/fees/commissions, and empty or zeroed biller failure counts

Scenario: Non-admin cannot view admin daily totals
  Given an authenticated customer or agent
  When they request the admin daily totals report
  Then the request is refused (HTTP 403)
```

---

## 2. Non-Functional Requirements (`NFR-1` to `NFR-7`)

All 6 required NFR categories from Student Brief Section 3.3 (pp. 9–10) plus `NFR-7` (Security & RBAC) are specified below with concrete measurable targets and verification methods.

| ID | Quality Attribute | Requirement Statement | Measurable Target | Verification / Measurement Method |
|---|---|---|---|---|
| **NFR-1** | **Correctness** | The wallet, ledger, and payment state machine must never produce double charges, duplicate refunds, or negative balances under concurrency, duplicate requests, or duplicate callbacks. | **0** double charges, **0** negative balances, **0** illegal state transitions, and **0.00** rounding drift across all money calculations (`Decimal`, 2 d.p.). | Automated concurrency & idempotency tests (Hard Cases #1, #4, #6) + decimal arithmetic unit tests (`0.10 + 0.20 == 0.30`). |
| **NFR-2** | **Performance** | The payment API must sustain peak load on the busiest day of the month against mock billers without degrading latency or dropping committed records. | **>= 100 payments/second** sustained for **1 minute (60 s)** against local mock billers with **0%** 5xx errors and **p95 <= 500 ms** for fast-biller / hold-step processing (excluding external biller wait where applicable). | Load test suite (Locust / k6 / `pytest-benchmark` async harness) executed in Docker Compose against mock billers, storing throughput & latency metrics in CI/test report. |
| **NFR-3** | **Resilience** | Failures or slowness in one external biller or in notification providers must be isolated so other billers and core payment completion continue unaffected. | **0%** impact on healthy billers during a simulated outage of another biller; **100%** of payments complete normally when notification providers fail; biller calls time out strictly at **10 s** and execute up to **3** scheduled retries (`1, 5, 15 min`); failed notifications retry **3** times. | Automated fault-injection tests simulating biller outage/timeout (Hard Case #2), SMS/push outage (Hard Case #5), and per-biller timeout isolation. |
| **NFR-4** | **Modifiability** | Adding a new biller or changing a single biller's protocol/version (e.g., ElectroCo v2) must be localized strictly to that biller's adapter and configuration. | **0** lines modified in `Accounts & Wallet`, `Payment Processing`, `Fees & Commissions`, or `Notifications` when adding a biller or migrating ElectroCo v1 -> v2; **<= 1** adapter module added/edited + config entry. | Git diff verification check + Hard Case #8 automated test + Phase 2 ElectroCo v2 change-request diff audit. |
| **NFR-5** | **Auditability** | Every money movement and privileged admin/support operation must leave an immutable, traceable audit and ledger trail. | **100%** of ledger entries and admin/support actions have a corresponding immutable audit record with `actor_id` (who), UTC timestamp (when), and `action` + `reason` (why); **0** mutable/deletable ledger or audit rows via app APIs. | Integration & negative mutation tests verifying every balance-changing and admin/support endpoint writes an audit entry and rejects `UPDATE`/`DELETE`. |
| **NFR-6** | **Testability** | Domain logic must be modular, decoupled from external I/O, and thoroughly covered by automated tests executed in CI. | **>= 70%** line coverage on domain logic modules; **100%** of the 8 Hard Cases (Section 2.7) automated and passing in CI on every push. | `pytest --cov` coverage report generated and enforced (`--cov-fail-under=70`) in GitHub Actions CI pipeline. |
| **NFR-7** | **Security & Access Control** | Endpoints and financial data must enforce authentication, role-based access control (RBAC), and callback verification. | **100%** of role-restricted endpoints (Agent, Support, Admin, Wallet ownership) return HTTP `401`/`403` to unauthorized callers; **100%** of unauthenticated/invalidly signed TopUpNet callbacks are rejected. | Automated negative security/RBAC test matrix across Customer, Agent, Support, Admin, and webhook signature endpoints. |

---

## 3. Ambiguities & Team Decisions

### 3.1 Resolutions for Part 1 Open Questions (`Q1`–`Q25`)

Every open question identified in `requirements_part1.pdf` (Section 4.2, pp. 18–19) has been resolved below so all team members design and test against identical rules.

| # | Area | Open Question (from Part 1) | Team Decision |
|---|---|---|---|
| **Q1** | Registration (`FR-1`) | What data identifies a customer at registration, which field is unique, and is a wallet created automatically? | Registration requires `full_name`, `mobile_number` (Egyptian format `01xxxxxxxxx`, **unique**), `email` (**unique**), `national_id` (14 digits, **unique**), and `password`. Submitting any duplicate unique identifier returns `409 Conflict` naming the field. A single EGP wallet (`available = 0.00`, `held = 0.00`) is **created atomically** upon registration. |
| **Q2** | Verification (`FR-2`) | What does `"verified"` require, who approves it, and can a customer be downgraded? | Upgrading requires submitting a national ID reference/KYC payload and is approved by an authenticated **Support/Admin** user (or automated KYC stub in tests). Already-verified requests return `200`/`409` no-op `"already verified"`. Downgrading is out of scope for Phase 1–2 (manual block via `FR-21` handles risk). |
| **Q3** | Basic Account (`FR-1`/`FR-2`) | Is a basic account limited in anything other than the `5,000.00` EGP daily payment limit? | No additional balance cap is invented beyond the brief; basic accounts are constrained only by the `5,000.00` EGP daily payment limit and global/service single-payment limits. |
| **Q4** | Top-ups (`FR-4`) | Are there min/max/daily limits on top-ups, and do top-ups count toward the daily payment limit? | Top-ups must be `> 0.00` EGP (minimum `1.00` EGP, configurable max `50,000.00` EGP per top-up). Top-ups **do not** count toward the daily bill-payment limit (`5,000.00` / `30,000.00` EGP applies only to payments). |
| **Q5** | Agent Top-up (`FR-4`) | Is the agent's wallet debited for cash top-ups, and is there a fee or commission on top-ups? | An agent receives physical cash from the customer; PayLink records a cash top-up credit (`topup_agent_cash`) to the customer's wallet referencing `agent_id` (plus an offsetting cash-settlement tracking entry, without requiring pre-funded agent balance). There is **0.00 EGP fee and 0.00 EGP commission on top-ups**; agent commissions apply only to bill payments (`FR-17`). |
| **Q6** | Card Simulation (`FR-4`) | What does a simulated card top-up look like? | A deterministic simulated card gateway accepts a `card_token` / test card number: standard test tokens (e.g., `tok_approved`, last-4 `4242`) approve; `tok_declined` (last-4 `0002`) declines and returns `"card_declined"` with zero ledger entries written. |
| **Q7** | History (`FR-3`) | Is transaction history paged or filterable, and how far back does it go? | Transaction history returns all movements ordered **newest first**, supporting cursor/page pagination (`page`, `page_size`, default `20`, max `100`) and optional filters (`type`, `from_date`, `to_date`), retaining full ledger history indefinitely. |
| **Q8** | Ledger Model (`FR-5`) | How is `"held"` modelled in the ledger, and what are the allowed entry types? | Single append-only `ledger_entries` table per wallet with `balance_bucket` (`AVAILABLE` or `HELD`) or balanced dual-bucket entries: a **hold** appends `-total` (`AVAILABLE`) and `+total` (`HELD`); **capture/settlement** on completion appends `-total` (`HELD`); **release** on failure appends `-total` (`HELD`) and `+total` (`AVAILABLE`). Allowed entry types: `topup_card`, `topup_agent_cash`, `payment_hold`, `payment_capture`, `payment_release`, `agent_commission`, `refund_credit`, `adjustment_reversal`. Balances are always `SUM(amount)` grouped by bucket. |
| **Q9** | Daily Limit Day (`FR-2`/`FR-18`) | Is a "day" calendar day in Cairo time or rolling 24h, and which payment states count? | Calendar day in **`Africa/Cairo`** (`00:00:00` to `23:59:59` local time). Payments in `FundsHeld`, `SentToBiller`, `Unknown`, and `Completed` count toward the daily limit; `Initiated`, `Rejected`, `Failed`, and `Refunded` do **not**. |
| **Q10** | Min/Max Precedence (`FR-6`/`FR-9`) | Are `5.00` and `10,000.00` EGP global or per service, and which wins on conflict? | Both exist: global system limits (`5.00`–`10,000.00` EGP) and per-service catalogue limits. When both are set, the **strictest intersection** wins: `effective_min = max(global_min, service_min)` and `effective_max = min(global_max, service_max)` (e.g., `[20.00, 3,000.00]` inside `[5.00, 10,000.00]`). |
| **Q11** | Disabling Billers (`FR-6`) | What happens to in-flight payments when a biller is disabled, and can billers be deleted? | Disabling is a **soft-disable** (`is_active = false`): new inquiries and new payments are rejected (`SERVICE_UNAVAILABLE`), while existing in-flight payments (`SentToBiller`, `Unknown`) continue resolving via callbacks, retries, and reconciliation. Billers/services with history are **never hard-deleted** to preserve ledger/audit integrity. |
| **Q12** | NetCo Scope (`FR-7`/`FR-8`) | What does the customer see for NetCo (no live inquiry), and is NetCo in scope? | NetCo is **optional** (Phase 2 focuses on ElectroCo, AquaCo, TopUpNet as mandatory, with NetCo supported via `BatchCsvAdapter`). In the catalog, NetCo exposes `supports_live_inquiry = false`, so customers supply their subscription ID and enter/confirm the bill amount directly to see the fee (`2.00`/`4.00` EGP) and total before paying. |
| **Q13** | Inquiry Rules (`FR-8`/`FR-9`) | How long is an inquiry valid, and can a customer pay a different amount from the inquired bill? | Each bill inquiry gets an `inquiry_id` valid for **10 minutes** (configurable). For live inquired bills (ElectroCo, AquaCo), payment uses the inquired amount; AquaCo explicitly rejects any amount `> bill_amount` (`OVERPAYMENT_NOT_ALLOWED`). TopUpNet allows customer-selected top-up amounts within min/max limits. |
| **Q14** | Cap Basis & Inquiry Timeout (`FR-8`/`FR-9`) | Does the `10,000.00` EGP max apply to bill amount or total, and is there an inquiry timeout? | Single-payment limits (`5.00`–`10,000.00` EGP) apply to the **bill amount** (matching `US-14`), while wallet balance checks apply to **`total = bill_amount + service_fee`**. Live bill inquiries use the same **10-second** HTTP timeout (allowing AquaCo's 2–4 s response time comfortably). |
| **Q15** | Idempotency (`FR-10`) | Who generates the key, how long is it kept, scope, and what if reused with different payload? | **Client-generated** UUID/string via `Idempotency-Key` header, scoped uniquely per `(customer_id, idempotency_key)`, stored for at least **24 hours** (retained in payment record). Reusing the same key with identical payload replays the stored response; reusing the same key with a **different amount, biller, or target input** returns `422`/`409` (`IDEMPOTENCY_KEY_CONFLICT`). |
| **Q16** | Notification Timing (`FR-9`/`FR-22`) | Is the customer notified in `FR-9` or only `FR-22`? | Notifications are emitted asynchronously via the **Notifications module (`FR-22`, `FR-23`)** upon reaching `Completed` or `Failed` (including `Failed -> Refunded`); Payment Processing publishes domain events and never waits on SMS/push providers. |
| **Q17** | Blocked State (`FR-9`/`FR-11`) | Which state does a payment get if the account/wallet is blocked? | It ends in **`Rejected`** (`Initiated -> Rejected`) with no hold created and reason code `ACCOUNT_BLOCKED`. |
| **Q18** | Rejection Reasons (`FR-9`/`FR-18`) | What exact reasons should be returned for rejections, and in which language? | API returns machine-readable uppercase reason codes plus clear **English** user messages (e.g., `INSUFFICIENT_FUNDS`, `DAILY_LIMIT_EXCEEDED`, `SINGLE_LIMIT_EXCEEDED`, `SERVICE_UNAVAILABLE`, `ACCOUNT_BLOCKED`, `VELOCITY_LIMIT_EXCEEDED`, `BILLER_OVERPAYMENT`). |
| **Q19** | 10 s Timeout (`FR-13`) | Is 10 s exact or `> 10 s`, and how is it measured? | Measured end-to-end as total HTTP client request timeout (connect + read) configured at **10.0 seconds**; responses strictly within `<= 10.0 s` resolve immediately (`9 s` succeeds), while exceeding `10.0 s` triggers timeout handling and transitions `SentToBiller -> Unknown`. |
| **Q20** | Retry Schedule (`FR-13`) | Are retries cumulative (`1, 6, 21 min`) or elapsed from timeout (`1, 5, 15 min`)? | Scheduled at **`T + 1 min`, `T + 5 min`, and `T + 15 min` measured from the initial timeout (`T`)** (matching "after 1, 5 and 15 minutes" in the brief and `US-22`). After attempt 3 with no definitive result, retries stop and the payment waits for nightly reconciliation. |
| **Q21** | Re-query Semantics (`FR-13`) | What does a re-query ask the biller, and what if the biller returns `"not found"`? | Re-query calls the biller's status-lookup endpoint using PayLink's **unique payment reference**. If the biller definitively confirms `"not_found"` (verified never received), it is treated as refused (`Unknown -> Failed -> Refunded`); if `"pending"` or unreachable/timeout, the payment stays `Unknown` for the next retry or reconciliation. |
| **Q22** | Unknown Escalation (`FR-13`) | How long can a payment stay `Unknown` waiting for reconciliation, and is there escalation? | Payments never auto-refund while `Unknown`. Once all 3 retries complete and **24 hours** elapse without settlement-file resolution, the payment is flagged `NEEDS_SUPPORT_ESCALATION` in support queues/alerts while funds remain held. |
| **Q23** | TopUpNet Timeout (`FR-14`) | Does 10 s apply only to `"accepted"`, and what if no callback ever arrives? | Yes: the **10-second** timeout applies to the initial synchronous HTTP call expecting `"accepted"`. If no callback arrives within a configurable callback wait window (default **15 minutes**), the payment transitions `SentToBiller -> Unknown` and enters the standard retry/reconciliation lifecycle. |
| **Q24** | Callback Security & Conflicts (`FR-14`) | How are callbacks authenticated, duplicates detected, and conflicting callbacks handled? | Callbacks are authenticated via an **HMAC-SHA256 signature header** (`X-TopUpNet-Signature`) using a shared secret in configuration. PayLink stores `callback_id` / `(payment_reference, status)`: exact duplicate callbacks are ignored and logged (`200 OK` idempotent ack); **conflicting callbacks** after a final state (`Completed` then `"failed"`, or `Refunded` then `"success"`) do **not** change state, are logged as `CONFLICTING_CALLBACK`, and raise a support alert. |
| **Q25** | Failed Callback Refund (`FR-14`) | When TopUpNet calls back `"failed"`, is the refund automatic? | **Yes.** Because TopUpNet definitively refused the top-up, `SentToBiller` (or `Unknown`) -> `Failed` -> `Refunded` executes atomically, releasing the held funds back to `available`. |

---

### 3.2 Part 2 Ambiguities & Decisions (`Q26`–`Q35`)

| # | Area | Ambiguity / AI Question | Team Decision |
|---|---|---|---|
| **Q26** | Money Rounding (`FR-16`) | What rounding mode applies when `1.5%` mobile fee or `40%` commission produces more than 2 decimal places? | All money calculations use Python `Decimal` quantized to `0.01` with **`ROUND_HALF_UP`** (e.g., `1.5%` of `100.50` = `1.5075 -> 1.51` EGP). |
| **Q27** | Tiered Fee Boundary (`FR-16`) | For Internet bills (`2 EGP up to 200 EGP, 4 EGP above`), which fee applies at exactly `200.00` EGP? | `"Up to 200 EGP"` is inclusive (`bill_amount <= 200.00 -> 2.00 EGP`; `bill_amount > 200.00 -> 4.00 EGP`). Thus `200.00` pays `2.00`, and `200.01` pays `4.00`. |
| **Q28** | Promotion Rules (`FR-16`) | Can multiple promotions overlap, what timezone governs promotion dates, and what happens to agent commission during a `0.00` promo? | Only **one** active promotion for **one** chosen biller at a time (config validation prevents overlapping active promos). Dates are evaluated in **`Africa/Cairo`**. During a `0.00` fee promo, `40% * 0.00 = 0.00` EGP commission. |
| **Q29** | Agent Payment Flow (`FR-17`) | Whose wallet is debited when an agent pays a bill on behalf of a customer, and when is the commission paid? | The **customer's** wallet is held and charged (enforcing the customer's limits/balance; agent can top up the customer with cash first via `FR-4` if needed). The **40% commission** is credited to the **agent's** wallet strictly on `Completed` (never before). |
| **Q30** | Velocity Rule Scope (`FR-19`) | Is the 60-second velocity window fixed-minute or rolling, and does it count top-ups or idempotent retries? | **Rolling 60-second window** counting distinct bill-payment initiation attempts (`customer_id` + unique `idempotency_key`), excluding top-ups and idempotent replays. Reaching `> 5` (i.e., the 6th distinct attempt) rejects that 6th request and blocks the account for **10 minutes** (`blocked_until = now + 10 min`). |
| **Q31** | FR-27 vs Final State (`FR-11`/`FR-27`) | `FR-11` says `Completed` is a final state, yet `FR-27` allows a customer to request a refund of a `Completed` payment after support approval. How are both satisfied? | A `Completed` payment **never leaves state `Completed`** in the Payment state machine. Instead, `FR-27` creates a separate **`RefundRequest`** entity (`PendingApproval -> Approved / Rejected`). On support approval, a compensating `refund_credit` ledger entry returns the money without violating `FR-11` immutability. |
| **Q32** | Refund Amount (`FR-27`) | When a customer-requested refund is approved (`FR-27`), is the service fee refunded along with the bill amount? | Standard approved refund returns the **full `total_amount` (`bill_amount + service_fee`)** via a single `refund_credit` ledger entry, restoring the exact amount deducted from the customer's wallet. |
| **Q33** | Notifications (`FR-22`/`FR-23`) | Which channels are mandatory on completion/failure, and do they retry independently? | Both **SMS and Push** are mandatory (`FR-22`); **Email** is additionally supported by the module (`3.1`). Each channel creates its own notification dispatch record and retries independently up to **3 times** before marking `undelivered`. |
| **Q34** | Runtime Config (`FR-24`) | Where are runtime-editable fees, limits, velocity settings, and promotions stored when updated without redeploying? | Stored in versioned PostgreSQL configuration tables (`fee_rules`, `system_limits`, `promotions`, `biller_services`) seeded from initial defaults/env at startup; updates take effect immediately for new requests without restart, while active payments snapshot the fee at initiation. |
| **Q35** | Reconciliation (`FR-26`) | Which date window and discrepancy categories must the daily reconciliation report support? | Groups transactions by **`Africa/Cairo` calendar date** matching settlement files by `payment_reference` and `bill_amount`, outputting: `Matched`, `BillerPaid_PayLinkFailed` (Hard Case #7), `MissingAtBiller`, `MissingAtPayLink`, `AmountMismatch`, plus automated resolution outcomes for `Unknown` payments. |

---

## 4. Review Checklist & Verification Table

### 4.1 Verification Table (`US-26` to `US-43`)

| Story | FR | Priority | Single Focus | Happy Path | Boundary / Failure Cases | Uses Brief Numbers |
|---|---|---|---|---|---|---|
| **US-26** | FR-15 | Must | Unified payment across ElectroCo, AquaCo, TopUpNet, NetCo | ✔ | ✔ AquaCo XML errors, TopUpNet async, NetCo batch | 350.00, 200.00, 100.00, 10 s |
| **US-27** | FR-15 | Must | Biller adapter isolation & new-biller modifiability | ✔ | ✔ Biller outage isolation (Hard Case #8) | n/a |
| **US-28** | FR-16 | Must | Fixed, percentage, tiered fee rules & decimal rounding | ✔ | ✔ 50.00/66.66/100.50/333.33; 199.99/200.00/200.01 | 2.50, 1.5%, 1.00, 2.00, 4.00, 200.00 |
| **US-29** | FR-16 | Must | Single-biller zero-fee promotion window | ✔ | ✔ Other billers unaffected, outside window | 0.00, 2.50, 350.00 |
| **US-30** | FR-17 | Should | Agent pays bill on behalf of customer | ✔ | ✔ Non-agent 403, unknown/blocked customer | 350.00, 2.50, 352.50 |
| **US-31** | FR-17 | Should | Agent 40% commission on completion only | ✔ | ✔ Exact rounding, promo 0.00, no comm on fail/unknown | 40%, 1.00, 0.60, 0.00 |
| **US-32** | FR-18 | Must | Daily & single-payment limit rejections with reason | ✔ | ✔ 5,000.00 / 500.01; 30,000.00 / 2,000.01; 4.99 / 10,000.01 | 5,000.00, 30,000.00, 5.00, 10,000.00 |
| **US-33** | FR-19 | Should | Velocity rule (> 5 payments in 60 s -> 10 min block) | ✔ | ✔ 5 allowed, 6th blocked, expiry, idempotency excluded | 5, 60 s, 10 min |
| **US-34** | FR-20 | Must | Support search by reference and full history | ✔ | ✔ 404 unknown ref, 403 non-support | n/a |
| **US-35** | FR-21 | Should | Support block & unblock customer account | ✔ | ✔ Missing reason, duplicate block, 403 non-support | n/a |
| **US-36** | FR-22 | Must | SMS + push notifications on Completed / Failed | ✔ | ✔ Provider outage non-blocking (Hard Cases #3, #5), Unknown silent | 350.00, 2.50, 352.50 |
| **US-37** | FR-23 | Should | 3 notification retries then `undelivered` | ✔ | ✔ Stops on retry #2 success, channel independence (Hard Case #5) | 3 retries |
| **US-38** | FR-24 | Should | Runtime admin config update without redeploy | ✔ | ✔ In-flight snapshot kept, invalid values rejected, 403 | 2.50, 30,000.00 |
| **US-39** | FR-25 | Must | Immutable audit log (who, when, why) | ✔ | ✔ Update/delete refused, 100% coverage | n/a |
| **US-40** | FR-26 | Should | Daily reconciliation report & Unknown resolution | ✔ | ✔ `BillerPaid_PayLinkFailed` (Hard Case #7), malformed CSV | 350.00, 352.50 |
| **US-41** | FR-27 | Could | Customer requests refund for Completed payment | ✔ | ✔ Non-completed rejected, duplicate rejected, 403 | 352.50 |
| **US-42** | FR-27 | Could | Support approves/rejects refund via ledger credit | ✔ | ✔ Double-approval idempotency, 403, `Completed` preserved | 352.50 |
| **US-43** | FR-28 | Could | Admin daily totals report | ✔ | ✔ Zero-activity day, 403 non-admin | 700.00, 5.00, 1.00, 200.00, 2.50 |

### 4.2 Checks Performed

| Check | Result |
|---|---|
| Every FR from `FR-15` to `FR-28` covered | ✔ (`FR-15`: US-26,27; `FR-16`: US-28,29; `FR-17`: US-30,31; `FR-18`: US-32; `FR-19`: US-33; `FR-20`: US-34; `FR-21`: US-35; `FR-22`: US-36; `FR-23`: US-37; `FR-24`: US-38; `FR-25`: US-39; `FR-26`: US-40; `FR-27`: US-41,42; `FR-28`: US-43) |
| Combined team user story total (`Part 1 + Part 2`) | ✔ **43 stories** (`US-01`–`US-25` in Part 1 + `US-26`–`US-43` in Part 2), exceeding the 25 minimum with zero duplicate behaviors |
| Priorities match Brief Section 3.2 | ✔ (`FR-15,16,18,20,22,25` = Must; `FR-17,19,21,23,24,26` = Should; `FR-27,28` = Could) |
| At least 6 measurable NFRs | ✔ **7 NFRs** (`NFR-1` to `NFR-7`) covering all 6 Brief Section 3.3 qualities + Security/RBAC |
| All 8 Hard Cases (Section 2.7) traceable | ✔ Hard Cases #1, #2, #4, #6 in Part 1 (`US-16,19,21,25`) & NFR-1/3; Hard Cases #3, #5, #7, #8 in Part 2 (`US-27,36,37,40`) & NFR-3/4 |
| All Part 1 & Part 2 ambiguities resolved | ✔ `Q1`–`Q25` (from `requirements_part1.pdf`) + `Q26`–`Q35` (Part 2) resolved with concrete decisions |
