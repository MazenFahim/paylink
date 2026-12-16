# PayLink: Requirements (Part 1)

* **Scope:** Problem summary, stakeholders, user stories for FR-1 to FR-14, and review/open questions.

* **Author:** Person 1 (Phase 1). *Not covered here:* FR-15 to FR-28 (Person 2), non-functional requirements, and the AI question log.

* **Money convention:** All amounts are EGP, exact decimals with 2 places (never floating point).

## 1. Problem Summary

PayLink is a bill-payment and wallet backend for the Egyptian market, in the same space as Fawry or Vodafone Cash. People top up a digital wallet in EGP and use it to pay utility bills (electricity, water, mobile top-up and internet) from the mobile app, or through agents, who are small shops with a PayLink terminal and can pay on a customer's behalf. PayLink earns a small service fee on each payment and pays agents a commission.

### Problems it solves

* **Queues and friction.** Customers no longer have to go to a utility office to pay. They check what they owe and pay in a few taps.

* **Manual cash handling.** Money lives in wallets and is moved by recorded entries, not by hand. Agent cash is turned into wallet balance through a top-up.

* **Double charges and unconfirmed payments.** PayLink holds a customer's money, never spends it before the biller answers, and treats a repeated request (for example a slow network) as the same payment. If the biller's answer is unclear, the payment is marked `Unknown` and the money stays held. It is only returned once PayLink is sure the biller did not receive it.

* **Very different billers.** ElectroCo (fast REST/JSON), AquaCo (slow XML/SOAP-style), TopUpNet (asynchronous with callbacks) and NetCo (daily batch CSV) all behave differently. PayLink hides this behind one consistent payment experience, so adding a biller does not disturb the rest of the system.

**Primary objective:** A backend that is correct with money (no double charges, no negative balances, every movement traceable in an append-only ledger), easy to extend with new billers, and ready for the busiest day of the month.

### How people use it

* **Customer:** Registers (starts at the basic level), tops up the wallet, picks a biller, enters the required details (e.g. meter number), sees the bill, the PayLink fee and the total, then pays. Customers can follow their balance (available and held) and history.

* **Agent:** Tops up customers' wallets with cash and pays bills for walk-in customers at shop terminals. The agent's commission is covered by the Fees and Commissions module (FR-17) and is outside this part.

* **Behind the scenes:** A payment moves through a fixed life cycle (`Initiated` -> `FundsHeld` -> `SentToBiller` -> `Completed` / `Failed` / `Unknown`, then `Refunded` for failures). Admins manage billers and support staff investigate payments (both covered in later stories).

## 2. Stakeholders & Responsibilities

| Stakeholder | Category (Internal/External) | Role & Responsibilities | Key Concerns | 
| ----- | ----- | ----- | ----- | 
| **Customer** | External (human) | Registers, requests verification upgrade to verified level (FR-2), tops up the wallet, runs bill inquiries, pays bills, views balance and history. Provides correct biller input (meter or phone number). | Never being charged twice; knowing what is happening to money in `Unknown` or `Failed` payments; fast payment; clear fee and total before paying; privacy of personal data. | 
| **Agent** | External (human) | Operates a PayLink terminal in a shop. Accepts cash, tops up wallets, and pays on behalf of walk-in customers at shop terminals (agent payment story belongs to FR-17). Earns commission (40% of the service fee, on completion). | Correct and timely commission; cash handed over matches the wallet credit; simple terminal flow. | 
| **ElectroCo** | External (system, biller) | Electricity biller. Fast REST/JSON API (<1 s). Provides bill inquiry by meter number, confirms payments immediately, sends a nightly settlement file. | Receiving each payment once and correctly; unique payment reference; correct amounts (v2 moves to piasters and signed requests in Phase 2). | 
| **AquaCo** | External (system, biller) | Water biller. SOAP-style XML over HTTP, slow (2 to 4 s), own field names and error codes. Rejects payments above the bill amount. Sends a nightly settlement file. | Receiving exactly the bill amount; not being overloaded; clear error-code mapping. | 
| **TopUpNet** | External (system, biller) | Mobile top-up biller. REST/JSON, asynchronous: answers "accepted", then calls PayLink's callback with "success" or "failed" minutes later. | Callbacks reaching a reachable endpoint; duplicate callbacks being handled safely; delivery of top-ups. | 
| **NetCo** | External (system, biller) | Internet biller. Daily batch CSV: no live inquiry; receives a payments file once a day and returns a result file the next morning. (Optional integration in this project.) | Correct, well-formed daily files; results matched to the right payments. | 
| **System Admin** | Internal (human) | Adds, edits and disables billers and services (including required input fields and amount limits). Maintains fee and limit configuration (FR-24). | Safe changes with no redeploy; disabling a biller quickly in an outage; auditability of every admin action. | 
| **Customer Support Employee** | Internal (human) | Finds payments by reference and reads their full history, reviews reconciliation differences, blocks/unblocks accounts, approves refunds (later stories, FR-20 to FR-27). | A complete and trustworthy payment history (including `Unknown` cases); clear status and reason codes to explain to customers. | 
| **PayLink Management / Business Owner** | Internal (human) | Sets business rules (limits, fees, promotions, commission) and accepts the project outcome. | Fee income and commission correctness; no financial loss from duplicate or lost payments; reputation. | 
| **Financial Regulator / Auditor** | External (human / organisation) | Reviews that customer money is safely held and every movement is traceable. May request transaction evidence and audit logs. | Immutable ledger; no overwritten balances; evidence of who/when/why for money movements; handling of customer funds. | 
| **Notification Providers (SMS / email / push)** | External (system) | Deliver receipts and failure messages to customers (FR-22, FR-23). | Reliable, retried delivery; payments must not depend on their availability. | 
| **Development Team / Instructors & TAs** | Internal / External | Build, grade and review the system against this brief. | Testable, traceable requirements; no invented rules. | 

## 3. Functional User Stories — Part 1 (FR-1 to FR-14)

### Conventions

* Story IDs `US-01` to `US-25`; every story maps to exactly one `FR-n`. Complex FRs are split into focused stories (e.g. FR-12 into hold and release) so that no two stories test the same behaviour.

* Priorities are inherited from the brief: `Must` for all FRs here except `FR-2`, which is `Should`.

* Example reference values: Sara's electricity bill is `350.00 EGP + fee 2.50 = 352.50 EGP` (from the brief).

* "Account" below means the customer's wallet account. Where a rule is owned by a later FR (e.g. FR-16 fee rules, FR-18 limit-rejection messages, FR-25 audit log, FR-22 notifications) the story only tests what is needed for its own FR.

### FR-1 — Customer registration

#### US-01

* **Story ID:** US-01

* **Mapped FR:** FR-1

* **Priority:** Must

* As a new customer, I want to register an account, so that I can use PayLink with a clearly defined starting verification level.

**Acceptance Criteria**

```
Scenario: Successful registration starts at the basic level
  Given a person who is not registered
  When they submit a valid registration request
  Then a customer account is created
  And its verification level is "basic"
  And its daily payment limit is 5,000.00 EGP

Scenario: Registration with missing mandatory data is rejected
  Given a person who is not registered
  When they submit a registration request with a mandatory field missing
  Then no account is created
  And the response names the missing field

Scenario: Duplicate registration is rejected
  Given a customer already registered with a given unique identifier
  When another registration request uses the same identifier
  Then no second account is created
  And the response states that the identifier is already registered

```

### FR-2 — Upgrade to verified

#### US-02

* **Story ID:** US-02

* **Mapped FR:** FR-2

* **Priority:** Should

* As a basic customer, I want to be upgraded to the verified level, so that I can make larger payments each day.

**Acceptance Criteria**

```
Scenario: Upgrade raises the daily limit
  Given a customer with verification level "basic" (daily limit 5,000.00 EGP)
  When the customer is upgraded to "verified"
  Then the verification level is "verified"
  And the daily payment limit is 30,000.00 EGP

Scenario: Upgrade of an already verified customer changes nothing
  Given a customer with verification level "verified"
  When an upgrade request is made again
  Then the level stays "verified"
  And the daily limit stays 30,000.00 EGP
  And the response states the customer is already verified

Scenario: Limits come from configuration, not code
  Given the configured verified daily limit is changed from 30,000.00 EGP to another value
  When a verified customer's daily limit is read
  Then the new configured value is returned

```

### FR-3 — Wallet balance and transaction history

#### US-03

* **Story ID:** US-03

* **Mapped FR:** FR-3

* **Priority:** Must

* As a customer, I want to see my available and held balance, so that I know how much I can spend and how much is reserved for payments in progress.

**Acceptance Criteria**

```
Scenario: Balance shows available and held separately
  Given a wallet with available 647.50 EGP and held 352.50 EGP
  When the customer requests the balance
  Then the response shows available = 647.50 EGP
  And held = 352.50 EGP

Scenario: New wallet starts at zero
  Given a customer who has just registered and made no transactions
  When the customer requests the balance
  Then available = 0.00 EGP and held = 0.00 EGP

Scenario: A customer cannot see another customer's balance
  Given two different customers A and B
  When customer A requests the balance of customer B's wallet
  Then the request is refused
  And no balance data of B is returned

```

#### US-04

* **Story ID:** US-04

* **Mapped FR:** FR-3

* **Priority:** Must

* As a customer, I want to view my transaction history, so that I can check what happened to my money.

**Acceptance Criteria**

```
Scenario: History lists movements, newest first
  Given a wallet with a top-up of 1,000.00 EGP and a completed payment of 352.50 EGP
  When the customer requests the transaction history
  Then both transactions appear with date/time, type, amount and status
  And the most recent transaction is listed first

Scenario: Held and released amounts are visible
  Given a payment of 352.50 EGP that failed and was refunded
  When the customer requests the transaction history
  Then the history shows the hold of 352.50 EGP and the release of 352.50 EGP for that payment

Scenario: Empty history
  Given a wallet with no transactions
  When the customer requests the transaction history
  Then an empty list is returned
  And no error occurs

```

### FR-4 — Wallet top-up

#### US-05

* **Story ID:** US-05

* **Mapped FR:** FR-4

* **Priority:** Must

* As a customer, I want to top up my wallet with a (simulated) card, so that I have money available to pay bills.

**Acceptance Criteria**

```
Scenario: Successful simulated card top-up
  Given a customer wallet with available 100.00 EGP
  When the customer tops up 500.00 EGP with an approved simulated card
  Then available balance becomes 600.00 EGP
  And one ledger entry of +500.00 EGP with type "top-up (card)" exists

Scenario: Declined card changes nothing
  Given a customer wallet with available 100.00 EGP
  When the customer tops up 500.00 EGP with a declined simulated card
  Then available balance remains 100.00 EGP
  And no credit ledger entry is created
  And the response states the card was declined

Scenario: Invalid top-up amount is rejected
  Given a customer wallet
  When the customer tops up 0.00 EGP or a negative amount
  Then the top-up is rejected
  And the balance is unchanged

```

#### US-06

* **Story ID:** US-06

* **Mapped FR:** FR-4

* **Priority:** Must

* As an agent, I want to top up a customer's wallet with cash I received, so that customers without a card can still use PayLink.

**Acceptance Criteria**

```
Scenario: Agent cash top-up credits the customer
  Given a customer wallet with available 0.00 EGP
  And an authenticated agent
  When the agent records a cash top-up of 200.00 EGP for that customer
  Then the customer's available balance becomes 200.00 EGP
  And one ledger entry of +200.00 EGP with type "top-up (agent cash)" references the agent

Scenario: Non-agent cannot perform an agent cash top-up
  Given an authenticated customer who is not an agent
  When they submit an agent cash top-up for another customer
  Then the request is refused
  And no ledger entry is created

Scenario: Unknown customer
  Given an authenticated agent
  When the agent submits a cash top-up for a customer that does not exist
  Then the top-up is rejected
  And no ledger entry is created

```

### FR-5 — Ledger

#### US-07

* **Story ID:** US-07

* **Mapped FR:** FR-5

* **Priority:** Must

* As a regulator/auditor (and PayLink management), I want every balance change recorded as an append-only ledger entry, so that all money movements can be traced and never silently altered.

**Acceptance Criteria**

```
Scenario: Every balance change creates a ledger entry
  Given a wallet
  When any of these happens: a top-up, a hold, a charge, a hold release
  Then exactly one new ledger entry is appended for each change
  And each entry records account, signed decimal amount, entry type, related reference and timestamp

Scenario: Ledger entries cannot be modified or deleted
  Given an existing ledger entry
  When an update or delete of that entry is attempted through any application interface
  Then the attempt is rejected
  And the entry is unchanged

Scenario: A correction is a new entry
  Given a wrong credit of 100.00 EGP was recorded
  When it is corrected
  Then a new reversing entry of -100.00 EGP is appended
  And the original entry remains unchanged

Scenario: Failed operation leaves no entry
  Given a top-up that is declined
  When the system processes the declined top-up
  Then no ledger entry is created for it

```

#### US-08

* **Story ID:** US-08

* **Mapped FR:** FR-5

* **Priority:** Must

* As a customer, I want my balance to always be the sum of my ledger entries, so that the figure I see is always consistent and exact.

**Acceptance Criteria**

```
Scenario: Balance equals the sum of ledger entries
  Given a wallet with ledger entries +1,000.00 and -352.50 (hold) and +0.00 neutral records
  When the balance is requested
  Then available = 647.50 EGP and held = 352.50 EGP
  And the figures equal the sum of the corresponding ledger entries

Scenario: Exact decimal arithmetic
  Given a wallet with ledger entries of 0.10 EGP and 0.20 EGP
  When the available balance is calculated
  Then it is exactly 0.30 EGP

Scenario: No direct balance overwrite
  Given any code path that changes a balance
  When it is executed
  Then it can only do so by appending ledger entries
  And no stored balance value is written directly

Scenario: A balance can be rebuilt
  Given the full ledger of a wallet
  When the balance is recomputed from scratch
  Then the result equals the balance shown to the customer

```

### FR-6 — Admin: manage billers and services

#### US-09

* **Story ID:** US-09

* **Mapped FR:** FR-6

* **Priority:** Must

* As an admin, I want to add and edit billers and their services, so that the catalogue stays up to date without code changes.

**Acceptance Criteria**

```
Scenario: Add a biller with a service
  Given an authenticated admin
  When the admin adds biller "ElectroCo" with service "Electricity bill" requiring input field "meter number"
  Then the biller and service exist in the catalogue
  And the service is active

Scenario: Edit a service
  Given an existing service "Electricity bill"
  When the admin changes its display name or required input fields
  Then the changes are stored
  And later reads return the new values

Scenario: Non-admin cannot change the catalogue
  Given an authenticated customer who is not an admin
  When they try to add or edit a biller
  Then the request is refused
  And the catalogue is unchanged

Scenario: Missing mandatory data
  Given an authenticated admin
  When the admin adds a service without a name or without at least one input field
  Then the request is rejected with the missing item named

```

#### US-10

* **Story ID:** US-10

* **Mapped FR:** FR-6

* **Priority:** Must

* As an admin, I want to disable a biller or service, so that customers cannot start payments to it (e.g. during an outage).

**Acceptance Criteria**

```
Scenario: Disable a service
  Given an active service "Water bill"
  When the admin disables it
  Then the service is marked disabled
  And it is no longer offered to customers

Scenario: New payment to a disabled service is refused
  Given a disabled service
  When a customer tries to run an inquiry or start a payment for it
  Then the request is refused with a "service unavailable" reason
  And no payment record and no hold are created

Scenario: Disabling does not erase history
  Given completed payments to a service
  When the service is disabled
  Then those payments and their history are still readable

Scenario: Re-enable
  Given a disabled service
  When the admin re-enables it
  Then it appears in the customer list again

```

### FR-7 — Biller list and required inputs

#### US-11

* **Story ID:** US-11

* **Mapped FR:** FR-7

* **Priority:** Must

* As a customer, I want to see the list of available billers and the information each one needs, so that I know what to enter before paying.

**Acceptance Criteria**

```
Scenario: List active billers with required inputs
  Given active billers ElectroCo (meter number), AquaCo and TopUpNet (phone number)
  When the customer requests the biller list
  Then each biller/service is returned with its required input fields
  And ElectroCo lists "meter number" and TopUpNet lists "phone number"

Scenario: Disabled billers are hidden
  Given one service is disabled
  When the customer requests the biller list
  Then the disabled service is not in the list

Scenario: Each service shows its amount limits
  Given an active service with minimum and maximum single payment amounts
  When the customer requests the biller list
  Then those limits are shown with the service

Scenario: Empty catalogue
  Given no active billers
  When the customer requests the biller list
  Then an empty list is returned and no error occurs

```

### FR-8 — Bill inquiry

#### US-12

* **Story ID:** US-12

* **Mapped FR:** FR-8

* **Priority:** Must

* As a customer, I want to run a bill inquiry and see the bill amount, service fee and total before I pay, so that I know exactly what I will be charged.

**Acceptance Criteria**

```
Scenario: Inquiry returns amount, fee and total
  Given an active ElectroCo service and meter number "M-1001"
  And ElectroCo reports 350.00 EGP due for that meter
  When the customer runs a bill inquiry
  Then the response shows bill amount = 350.00 EGP
  And service fee = 2.50 EGP
  And total = 352.50 EGP

Scenario: Inquiry does not move money
  Given a wallet with available 1,000.00 EGP
  When the customer runs a bill inquiry
  Then available stays 1,000.00 EGP and held stays 0.00 EGP
  And no ledger entry is created

Scenario: Missing required input
  Given an active service that requires "meter number"
  When the customer runs an inquiry without it
  Then the inquiry is rejected
  And the response names the missing field

Scenario: Biller cannot be reached
  Given the biller does not answer the inquiry
  When the customer runs a bill inquiry
  Then the customer gets an error saying the bill could not be retrieved
  And no payment record is created

Scenario: No bill due
  Given the biller reports no outstanding bill for the given input
  When the customer runs a bill inquiry
  Then the response states that nothing is due
  And no payment can be started from it

```

### FR-9 — Pay a bill from the wallet

#### US-13

* **Story ID:** US-13

* **Mapped FR:** FR-9

* **Priority:** Must

* As a customer, I want to pay a bill from my wallet, so that I do not need to queue or use cash.

**Acceptance Criteria**

```
Scenario: Successful payment
  Given a verified customer with available 1,000.00 EGP
  And an inquiry showing bill 350.00 EGP, fee 2.50 EGP, total 352.50 EGP for ElectroCo
  And ElectroCo confirms the payment within 10 seconds
  When the customer pays
  Then the payment ends in state "Completed"
  And available balance is 647.50 EGP and held balance is 0.00 EGP
  And the biller received exactly 350.00 EGP with a unique reference

Scenario: Payment to a disabled service
  Given the service is disabled
  When the customer tries to pay
  Then the payment is refused
  And no hold is created

```

#### US-14

* **Story ID:** US-14

* **Mapped FR:** FR-9

* **Priority:** Must

* As a customer, I want payments only accepted within the allowed single-payment range and biller/service limits, so that I get a clear decision at the edges of the rules. (Daily-limit rejection messages are owned by FR-18; this story tests only single-payment and service/biller amount limits.)

**Acceptance Criteria**

```
Scenario Outline: Boundaries of the single-payment amount
  Given a verified customer with available 20,000.00 EGP and no payments today
  When the customer pays a bill of <amount> EGP
  Then the payment is <outcome>

  Examples:
    | amount    | outcome                                         |
    | 4.99      | Rejected (below the 5.00 EGP minimum)           |
    | 5.00      | accepted for processing (at the minimum)        |
    | 10,000.00 | accepted for processing (at the maximum)        |
    | 10,000.01 | Rejected (above the 10,000.00 EGP maximum)      |

Scenario: Payment outside a service's configured min/max limits is rejected
  Given a service configured with minimum 20.00 EGP and maximum 3,000.00 EGP (test configuration values)
  And a verified customer with available 5,000.00 EGP
  When the customer attempts to pay 19.99 EGP or 3,000.01 EGP
  Then the payment is rejected
  And no hold ledger entry is created

Scenario: AquaCo rejects payments exceeding the bill amount
  Given an AquaCo water bill of 200.00 EGP
  And a verified customer with available 1,000.00 EGP
  When the customer attempts to pay 200.01 EGP
  Then the payment is rejected
  And no hold ledger entry is created
  And available stays 1,000.00 EGP

Scenario: Rejected amount creates no hold
  Given a payment rejected for amount outside 5.00 to 10,000.00 EGP
  When the outcome is recorded
  Then no hold ledger entry exists for it
  And the response states the allowed range

Scenario: Limits are read from configuration
  Given the configured minimum single payment is changed
  When a payment is submitted
  Then the new configured value is used

```

#### US-15

* **Story ID:** US-15

* **Mapped FR:** FR-9

* **Priority:** Must

* As a customer, I want a clear refusal when I do not have enough money, so that I am never charged beyond my balance.

**Acceptance Criteria**

```
Scenario: Insufficient available balance
  Given a customer with available 300.00 EGP
  And a bill with total 352.50 EGP
  When the customer pays
  Then the payment ends in state "Rejected"
  And available stays 300.00 EGP and held stays 0.00 EGP
  And the biller is not called

Scenario: Exactly enough balance
  Given a customer with available 352.50 EGP
  And a bill with total 352.50 EGP
  When the customer pays
  Then funds are held (352.50 EGP)
  And available becomes 0.00 EGP

Scenario: One piaster short
  Given a customer with available 352.49 EGP
  And a bill with total 352.50 EGP
  When the customer pays
  Then the payment ends in state "Rejected"

```

### FR-10 — Idempotency

#### US-16

* **Story ID:** US-16

* **Mapped FR:** FR-10

* **Priority:** Must

* As a customer on a slow network, I want a repeated request with the same idempotency key to return the original result, so that I am never charged twice.

**Acceptance Criteria**

```
Scenario: Same key returns the original result
  Given a payment of total 352.50 EGP was created with idempotency key "K-123" and is "Completed"
  When the same request is sent again with key "K-123"
  Then the response returns the same payment id and the same status "Completed"
  And only one debit of 352.50 EGP exists in the ledger
  And the biller was called only once

Scenario: Duplicate while the first is still in progress
  Given a payment with key "K-124" is in state "SentToBiller"
  When the same request is sent again with key "K-124"
  Then no second payment is created
  And the response returns the existing payment with its current status

Scenario: Two identical requests at the same moment
  Given two requests with key "K-125" arrive simultaneously
  When both are processed
  Then exactly one payment is created
  And exactly one hold exists

Scenario: A new key is a new payment
  Given a completed payment with key "K-123"
  When a new request with key "K-999" is sent
  Then it is processed as a separate new payment

Scenario: Rejected result is also replayed
  Given a payment with key "K-126" that ended "Rejected" for insufficient funds
  When the same request is sent again with key "K-126"
  Then the same "Rejected" result is returned
  And no new payment is created

```

### FR-11 — Payment life cycle

#### US-17

* **Story ID:** US-17

* **Mapped FR:** FR-11

* **Priority:** Must

* As a support employee/auditor, I want each payment to be in exactly one state and move only along the allowed transitions, so that payment status is always reliable.

**Acceptance Criteria**

```
Scenario Outline: Allowed transitions
  Given a payment in state "<from>"
  When the event "<event>" happens
  Then the payment moves to state "<to>"

  Examples:
    | from         | event                                            | to           |
    | Initiated    | fraud checks pass and wallet has enough funds    | FundsHeld    |
    | Initiated    | fraud check fails or funds are insufficient      | Rejected     |
    | FundsHeld    | request sent to biller                           | SentToBiller |
    | SentToBiller | biller confirms                                  | Completed    |
    | SentToBiller | biller refuses                                   | Failed       |
    | SentToBiller | no answer within 10 seconds                      | Unknown      |
    | Unknown      | biller later confirms (callback, retry or file)  | Completed    |
    | Unknown      | biller later refuses or reconciliation finds none| Failed       |
    | Failed       | hold released to the wallet                      | Refunded     |

Scenario: A payment has exactly one state
  Given any payment
  When its state is read at any time
  Then exactly one of the eight states is returned

Scenario: Every transition is recorded
  Given a payment that moves from "FundsHeld" to "SentToBiller"
  When the transition happens
  Then the history of the payment records the old state, the new state and the time

```

#### US-18

* **Story ID:** US-18

* **Mapped FR:** FR-11

* **Priority:** Must

* As a support employee/auditor, I want every other transition to be impossible, so that money is never moved by an illegal state change.

**Acceptance Criteria**

```
Scenario Outline: Forbidden transitions are refused
  Given a payment in state "<from>"
  When a change to state "<to>" is attempted
  Then the change is refused
  And the state remains "<from>"
  And no ledger entry is created

  Examples:
    | from      | to        |
    | Initiated | Completed |
    | FundsHeld | Completed |
    | Unknown   | Refunded  |
    | Completed | Failed    |
    | Completed | Refunded  |
    | Rejected  | FundsHeld |
    | Refunded  | Completed |

Scenario: Final states cannot change
  Given a payment in state "Completed", "Rejected" or "Refunded"
  When any event arrives for that payment
  Then its state does not change

Scenario: Unknown is never refunded automatically
  Given a payment in state "Unknown"
  When time passes without a biller answer
  Then the payment is not moved to "Refunded"
  And the hold stays in place

```

### FR-12 — Hold and release of funds

#### US-19

* **Story ID:** US-19

* **Mapped FR:** FR-12

* **Priority:** Must

* As a customer, I want my money to be held (not spent) before the biller is called, so that it is reserved for my payment and cannot be used twice.

**Acceptance Criteria**

```
Scenario: Funds are held before the biller is called
  Given a customer with available 1,000.00 EGP
  And a payment with total 352.50 EGP that passed the fraud checks
  When the payment moves to "FundsHeld"
  Then available = 647.50 EGP and held = 352.50 EGP
  And the biller has not yet been called

Scenario: The biller is called only after the hold exists
  Given a payment in state "Initiated"
  When the system processes it
  Then the hold ledger entry is written before the request is sent to the biller

Scenario: Two payments at the same moment, balance covers only one
  Given a customer with available 400.00 EGP
  When two payments of total 352.50 EGP are submitted at the same moment
  Then exactly one payment is "FundsHeld"
  And the other is "Rejected"
  And available is never below 0.00 EGP

Scenario: Held funds cannot be spent
  Given held 352.50 EGP and available 0.00 EGP
  When the customer submits another payment of 5.00 EGP
  Then the payment is "Rejected"

```

#### US-20

* **Story ID:** US-20

* **Mapped FR:** FR-12

* **Priority:** Must

* As a customer, I want held money released back to my available balance when a payment fails, so that I am not charged for something that did not happen.

**Acceptance Criteria**

```
Scenario: Biller refuses, hold is released
  Given a payment of total 352.50 EGP in state "SentToBiller" with funds held
  And available = 647.50 EGP and held = 352.50 EGP
  When the biller refuses with an error code
  Then the payment becomes "Failed" and then "Refunded"
  And available = 1,000.00 EGP and held = 0.00 EGP
  And the ledger contains one hold entry and one release entry for the payment

Scenario: Release happens once
  Given a payment already "Refunded"
  When the failure event is received again
  Then no second release entry is created
  And the balance is unchanged

Scenario: Completed payments are not released
  Given a payment in state "Completed"
  When a release is attempted
  Then it is refused
  And the balance is unchanged

```

### FR-13 — Timeout and retries

#### US-21

* **Story ID:** US-21

* **Mapped FR:** FR-13

* **Priority:** Must

* As a customer, I want a payment that gets no answer in time to be treated as "being processed", so that my money is neither lost nor refunded too early.

**Acceptance Criteria**

```
Scenario: Biller answers within the timeout
  Given a live biller that answers after 9 seconds with "paid"
  When the payment is sent
  Then the payment becomes "Completed"

Scenario: Biller does not answer within 10 seconds
  Given ElectroCo takes 12 seconds to answer
  When the payment is sent and 10 seconds pass without an answer
  Then the payment becomes "Unknown"
  And the customer is told the payment is being processed
  And the 352.50 EGP stays held

Scenario: A late answer is still handled
  Given a payment already "Unknown" because of a 12-second answer
  When the biller's answer "paid" arrives after 12 seconds
  Then the payment becomes "Completed"
  And the hold becomes a final charge

```

#### US-22

* **Story ID:** US-22

* **Mapped FR:** FR-13

* **Priority:** Must

* As a support employee, I want unknown payments re-queried on a fixed schedule, so that most of them resolve themselves before reconciliation.

**Acceptance Criteria**

```
Scenario: Re-query schedule
  Given a payment that became "Unknown"
  When no answer is obtained
  Then the biller is re-queried 3 times, after 1 minute, 5 minutes and 15 minutes
  And each attempt is recorded in the payment history

Scenario: Retries stop after the third attempt
  Given the third re-query still gives no definite answer
  When the schedule ends
  Then no fourth re-query is made
  And the payment stays "Unknown" with funds held, waiting for reconciliation

Scenario: Retry stops once resolved
  Given the first re-query returns "paid"
  When the answer is processed
  Then the payment becomes "Completed"
  And the 5 and 15 minute re-queries are not performed

```

#### US-23

* **Story ID:** US-23

* **Mapped FR:** FR-13

* **Priority:** Must

* As a customer, I want an unknown payment to end correctly once the biller's real answer is known, so that the money ends up in the right place.

**Acceptance Criteria**

```
Scenario: Unknown resolves as paid
  Given a payment "Unknown" with 352.50 EGP held
  When a re-query, callback or settlement file shows the biller received it
  Then the payment becomes "Completed"
  And held decreases by 352.50 EGP and the charge is final

Scenario: Unknown resolves as refused
  Given a payment "Unknown" with 352.50 EGP held
  When the biller later refuses it
  Then the payment becomes "Failed" and then "Refunded"
  And 352.50 EGP returns to available

Scenario: Reconciliation finds no payment at the biller
  Given a payment "Unknown" after all 3 re-queries
  When reconciliation finds no payment at the biller
  Then the payment becomes "Failed" and then "Refunded"

Scenario: No automatic refund while unclear
  Given a payment "Unknown" and no definite answer
  When 24 hours pass without a settlement file result
  Then the payment is still "Unknown"
  And the funds are still held

```

### FR-14 — TopUpNet asynchronous callbacks

#### US-24

* **Story ID:** US-24

* **Mapped FR:** FR-14

* **Priority:** Must

* As a customer paying a mobile top-up, I want PayLink to process TopUpNet's later callback, so that my payment is completed or refunded when the result arrives.

**Acceptance Criteria**

```
Scenario: Accepted first, then success callback
  Given a TopUpNet payment sent and answered "accepted"
  And the payment is "SentToBiller" with the amount held
  When TopUpNet calls the callback with "success" and the payment reference
  Then the payment becomes "Completed"
  And the hold becomes a final charge

Scenario: Failed callback
  Given a TopUpNet payment "SentToBiller"
  When TopUpNet calls the callback with "failed"
  Then the payment becomes "Failed" and then "Refunded"
  And the held amount returns to available

Scenario: Callback for an unknown reference
  Given no payment exists with the given reference
  When TopUpNet calls the callback
  Then no payment changes
  And the callback is logged as unmatched

Scenario: Callback arrives for an "Unknown" payment
  Given a TopUpNet payment in state "Unknown"
  When the callback with "success" arrives
  Then the payment becomes "Completed"

```

#### US-25

* **Story ID:** US-25

* **Mapped FR:** FR-14

* **Priority:** Must

* As a support employee, I want duplicate TopUpNet callbacks ignored and logged, so that the customer is never charged or refunded twice.

**Acceptance Criteria**

```
Scenario: Duplicate success callback
  Given a TopUpNet payment already "Completed" from a "success" callback
  When TopUpNet sends the same "success" callback again
  Then the payment stays "Completed"
  And no second charge or ledger entry is created
  And the duplicate is written to the log

Scenario: Duplicate failed callback
  Given a TopUpNet payment already "Refunded" from a "failed" callback
  When the same "failed" callback is received again
  Then no second release entry is created
  And the duplicate is logged

Scenario: Duplicates arriving at the same moment
  Given two identical "success" callbacks arrive simultaneously
  When both are processed
  Then the payment completes exactly once
  And one of them is logged as a duplicate

```

## 4. Review Checklist & Open Questions

### 4.1 Verification table

| Story | FR | Priority | Single focus (why it is not a duplicate) | Happy path | Boundary/failure | Uses brief numbers | 
| ----- | ----- | ----- | ----- | ----- | ----- | ----- | 
| US-01 | FR-1 | Must | Create account at basic level | ✓ | ✓ missing data, duplicate | 5,000.00 | 
| US-02 | FR-2 | Should | Change level, limit rises | ✓ | ✓ already verified | 5,000.00 / 30,000.00 | 
| US-03 | FR-3 | Must | Read available/held balance | ✓ | ✓ zero, other customer | 647.50 / 352.50 | 
| US-04 | FR-3 | Must | Read history list | ✓ | ✓ empty, refunded payment | 352.50 | 
| US-05 | FR-4 | Must | Card top-up | ✓ | ✓ declined, invalid amount | n/a | 
| US-06 | FR-4 | Must | Agent cash top-up | ✓ | ✓ not an agent, unknown customer | n/a | 
| US-07 | FR-5 | Must | Append-only ledger entries | ✓ | ✓ edit/delete blocked | n/a | 
| US-08 | FR-5 | Must | Balance computed from ledger | ✓ | ✓ decimal exactness, rebuild | 0.10 + 0.20 = 0.30 | 
| US-09 | FR-6 | Must | Add/edit billers | ✓ | ✓ non-admin, missing data | n/a | 
| US-10 | FR-6 | Must | Disable biller/service | ✓ | ✓ refused payment, history kept | n/a | 
| US-11 | FR-7 | Must | List billers and fields | ✓ | ✓ disabled hidden, empty | n/a | 
| US-12 | FR-8 | Must | Inquiry: amount + fee + total | ✓ | ✓ biller down, nothing due | 350.00 + 2.50 = 352.50 | 
| US-13 | FR-9 | Must | Pay end to end | ✓ | ✓ disabled service | 352.50, 10 s | 
| US-14 | FR-9 | Must | Single-payment & service/AquaCo limits | ✓ | ✓ 4.99/5.00/10,000.00/10,000.01, service limits, AquaCo overpayment | 5.00, 10,000.00, 200.00 | 
| US-15 | FR-9 | Must | Insufficient funds | ✓ | ✓ exact, one piaster short | 352.50 / 352.49 | 
| US-16 | FR-10 | Must | Idempotency | ✓ | ✓ in progress, concurrent, rejected replay | 352.50 | 
| US-17 | FR-11 | Must | Allowed transitions | ✓ | ✓ one state, history | 10 s | 
| US-18 | FR-11 | Must | Forbidden transitions, final states | n/a | ✓ | n/a | 
| US-19 | FR-12 | Must | Hold before biller call | ✓ | ✓ concurrency, held funds | 400.00 vs 352.50 | 
| US-20 | FR-12 | Must | Release on failure | ✓ | ✓ single release, completed | 352.50 | 
| US-21 | FR-13 | Must | 10 s timeout, Unknown | ✓ | ✓ 9 s vs 12 s, late answer | 9 s, 10 s, 12 s | 
| US-22 | FR-13 | Must | Re-query schedule | ✓ | ✓ stops after 3, stops on success | 1/5/15 min | 
| US-23 | FR-13 | Must | Resolve Unknown | ✓ | ✓ no auto refund | 352.50 | 
| US-24 | FR-14 | Must | Process callbacks | ✓ | ✓ failed, unmatched | n/a | 
| US-25 | FR-14 | Must | Ignore duplicate callbacks | ✓ | ✓ concurrent duplicates | n/a | 

#### Checks performed

| Check | Result | 
| ----- | ----- | 
| Every FR from FR-1 to FR-14 appears in at least one story | ✓ (FR-1: US-01; FR-2: US-02; FR-3: US-03, 04; FR-4: US-05, 06; FR-5: US-07, 08; FR-6: US-09, 10; FR-7: US-11; FR-8: US-12; FR-9: US-13 to 15; FR-10: US-16; FR-11: US-17, 18; FR-12: US-19, 20; FR-13: US-21 to 23; FR-14: US-24, 25) | 
| Priorities match the brief (`FR-2` = Should, all others Must) | ✓ | 
| No two stories test the same behaviour | ✓ Split FRs were separated by behaviour (e.g. balance vs history, hold vs release, timeout vs retry vs resolution, new vs duplicate callback) | 
| All criteria are Given/When/Then and testable | ✓ | 
| Exact numbers from the brief used (5.00, 10,000.00, 5,000.00, 30,000.00, 2.50, 10 s, 1/5/15 min) | ✓ | 
| No new business rules invented | ✓ Anything not in the brief is listed below as an open question | 
| FR-15 to FR-28 not written | ✓ | 
| Total stories in this part | 25, already meeting the team minimum of 25. Person 2's stories (FR-15 to FR-28) add to this total | 

#### Overlap boundaries with Person 2's part (please confirm with them)

* **FR-16 (fee rules):** US-12 only shows the electricity fee of 2.50 EGP as an example of "amount + fee + total". Percentage, tiered and promotion fees are tested in FR-16 stories.

* **FR-18 (limit rejection reason):** US-14 tests only the 5.00 to 10,000.00 single-payment range, per-service limits, and AquaCo overpayment limits. Daily-limit rejection (5,000.00/30,000.00) belongs to FR-18. US-02 only checks that the limit value changes with the level.

* **FR-17 / FR-22 / FR-25 / FR-27:** Agent payment and commission, notifications, audit log and customer refund requests are out of scope here. US-20 covers only the automatic release/refund of a failed payment (not the customer-requested refund in FR-27).

### 4.2 Open Questions

These are gaps or ambiguities in FR-1 to FR-14. We did not guess answers; each needs a team or TA decision.

**Registration and verification (FR-1, FR-2)**

1. What data identifies a customer at registration (mobile number, email, national ID)? Which one must be unique? Is a wallet created automatically on registration?

2. What does "verified" require (documents, manual approval by support, automatic check)? Who can approve an upgrade? Can a customer be downgraded?

3. Is a basic account limited in anything other than the 5,000.00 EGP daily limit (for example the wallet balance)?

**Wallet, top-up and ledger (FR-3, FR-4, FR-5)**
4. Are there minimum/maximum amounts or daily limits for top-ups? Do top-ups count toward the daily payment limit?
5. For agent cash top-ups: is the agent's own wallet debited, or does PayLink credit the customer separately? Is there any fee or commission on a top-up?
6. What does a simulated card top-up look like (a fixed set of test cards that approve/decline)?
7. Is transaction history paged or filterable, and how far back must it go?
8. How should "held" be modelled in the ledger (a separate account or an entry type), and what are the allowed ledger entry types? (Design choice for the design pack, but affects the tests.)
9. What is the "day" for the daily limit: calendar day in Cairo time or a rolling 24 hours? Do pending (held) and failed payments count toward the daily total?

**Billers and inquiry (FR-6, FR-7, FR-8)**
10. Are the 5.00 and 10,000.00 EGP limits global or can each biller/service have its own limits (the brief says the catalogue holds min/max amounts per service)? If per service, which wins when they conflict?
11. What happens to in-flight payments when a biller is disabled? Can a biller or service be deleted, or only disabled?
12. NetCo has no live inquiry. What does the customer see for FR-8 with NetCo, and is NetCo in scope (the brief says optional)?
13. How long is an inquiry valid? Can a customer pay a different amount from the one inquired (AquaCo rejects amounts above the bill; can customers pay part of a bill)?
14. Is the 10,000.00 EGP maximum applied to the bill amount or to the total including fee? (We tested it against the bill amount, which must be confirmed.) Is there a timeout for the inquiry call itself, given AquaCo takes 2 to 4 seconds?

**Payment, idempotency and life cycle (FR-9 to FR-12)**
15. Who generates the idempotency key (client or server), how long is it stored, and is it unique per customer or global? What should happen if the same key is reused with a different amount or biller?
16. Is the customer notified of the final result (SMS/push) in the same story or only in FR-22?
17. If the customer's wallet is blocked or the account is blocked by a fraud rule, which state does the payment get (the brief says "Rejected" for failed checks, but the exact reason codes are not defined)?
18. What exact reasons should be returned to the customer for each rejection, and in which language(s)?

**Timeout, retries and callbacks (FR-13, FR-14)**
19. Is the 10-second timeout "exactly 10 s" or "more than 10 s"? How is it measured (from sending the request, or including connection time)?
20. Are the retries at 1, 5 and 15 minutes after the timeout (cumulative: 1, 6, 21 min) or each after the previous attempt (1, 5, 15 from the timeout)?
21. What exactly does a re-query ask the biller (e.g. lookup by PayLink's unique reference), and what happens if the biller returns "not found" on a re-query?
22. How long may a payment stay Unknown waiting for the settlement file? Is there an escalation to support after that?
23. TopUpNet: there is no stated timeout for the callback after "accepted". Does the 10-second rule apply only to the first answer? What if no callback ever arrives?
24. How are TopUpNet callbacks authenticated (secret, signature, IP)? How should a duplicate be recognised (same reference and same result, or a callback id)? What should happen with a conflicting callback (success then failed)? We assumed it is ignored and logged for support, which needs confirmation.
25. When the callback is "failed", is the refund automatic? We assumed `Failed` -> `Refunded` happens automatically per the brief's life cycle, because the biller definitely refused.
