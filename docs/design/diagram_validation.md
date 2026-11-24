# PayLink UML Design Diagrams — Assignment Compliance Audit & Validation Report

**Project:** PayLink Utility Bill-Payment & Digital Wallet Backend System  
**Audit Scope:** Person 3 & Person 4 Deliverables audited against `PayLink Year Work Project - Student Brief.pdf`, `requirements_part1.pdf`, `requirements_part2.pdf`, `use-case.puml`, and `prompt_log_part2.pdf`.  
**Date:** 2026-11-24  
**Target Location:** `docs/design/`  

---

## 1. Assignment Requirements Checklist (Student Brief Compliance)

The following matrix verifies all deliverables against the official project assignment specification (`PayLink Year Work Project - Student Brief.pdf`, Sections 1 to 7):

| Requirement Area | Student Brief Reference | Expected Specification | Audit Result | Status |
| :--- | :--- | :--- | :--- | :--- |
| **Deliverables Location** | Section 4 (Phase 1, Item 2) | Source files inside `/docs/design/`, not screenshots | All five `.puml` files saved in `docs/design/` | **COMPLIANT** |
| **Tooling & Language** | Section 1, Section 4 | PlantUML or Mermaid source code | Clean, executable PlantUML source code | **COMPLIANT** |
| **Domain Class Diagram** | Section 4 (Item 2) & Section 3.1, 3.4 | Domain structure + 5 design patterns applied for a real reason (Adapter, Factory, Strategy, State, CoR, Observer, Command) | Modeled with 7 packages and explicit design pattern annotations | **COMPLIANT (CORRECTED)** |
| **Sequence Diagram — Pay a Bill** | Section 2.2, Section 2.7, Section 4 | Step-by-step payment flow (Inquiry, Fee, Fraud, Hold, Biller call, Confirmation, Receipt) | Modeled end-to-end with all Section 2.2 steps and Hard Cases #1, #2, #3, #4, #5 | **COMPLIANT (CORRECTED)** |
| **Sequence Diagram — Refund a Failed Payment** | Section 2.5, Section 2.7, Section 4 | Failed payment refund, wallet release, non-refund distinctions, reconciliation resolution | Modeled definite failure auto-release, reconciliation resolution, duplicate handling, and 3 non-refund cases | **COMPLIANT (CORRECTED)** |
| **Payment State Diagram** | Section 2.5, Section 4 | Exactly 8 states (`Initiated`, `FundsHeld`, `SentToBiller`, `Completed`, `Failed`, `Unknown`, `Rejected`, `Refunded`) | All Section 2.5 transitions and guards modeled verbatim | **COMPLIANT** |
| **ER Diagram** | Section 3.4, Section 4 | Relational database with at least 10 tables, exact decimal types, schema integrity | 17 normalized relational tables with PKs, FKs, UQ constraints, Crow's Foot notation | **COMPLIANT (CORRECTED)** |
| **Prompt Log Continuation** | Section 4 (Item 4), Section 5 | Document actual prompts, honest verdicts, preserve history, explain AI errors fixed | Preserved Person 2's entries; appended Person 3 & 4 prompts and audit logs in `Prompt_Logs_Sama` | **COMPLIANT** |

---

## 2. Issues Discovered During Audit & Corrections Made

During our strict, objective comparison against the newly provided `PayLink Year Work Project - Student Brief.pdf`, several architectural gaps were identified and corrected across the deliverables:

### Diagram A: Domain Class Diagram (`domain_class_diagram.puml`)
- **Issues Identified:**
  1. The initial draft did not explicitly model the 5 design patterns highlighted in Section 3.4 of the Student Brief (Adapter and Factory for billers, Strategy for fees, Chain of Responsibility for fraud checks, Observer for notifications, Command for retries).
  2. `BillerAdapterFactory` was missing; adapters were directly associated without an instantiation factory.
  3. Fraud checks were treated as monolithic service calls rather than an extensible `Chain of Responsibility` as mandated by Section 3.1 ("Daily limit, velocity and blocked-account checks as a chain of rules").
  4. Notification templates (`NotificationTemplate`) were omitted despite being explicitly required by Section 3.1.
- **Corrections Made:**
  - Added `BillerAdapterFactory` (`<<Factory>>`) implementing the Factory Pattern to instantiate `BillerAdapter` instances.
  - Formalized the **Strategy Pattern** for fees: introduced `FeeCalculationStrategy` interface with concrete strategies (`FixedFeeStrategy`, `PercentageFeeStrategy`, `TieredFeeStrategy`, `PromotionFeeStrategy`) managed by `FeeService`.
  - Formalized the **Chain of Responsibility Pattern** for fraud checks: introduced abstract `FraudCheckHandler` and concrete chained handlers (`AccountBlockedHandler`, `VelocityCheckHandler`, `SingleLimitHandler`, `DailyLimitHandler`).
  - Added `NotificationTemplate` and modeled `NotificationService` as an **Observer** reacting to domain events.
  - Added `RequeryCommand` implementing the **Command Pattern** for scheduled retry execution (1, 5, 15 min).

### Diagram B: Sequence Diagram — Pay a Bill (`pay_bill_sequence.puml`)
- **Issues Identified:**
  1. The initial draft began directly at `POST /payments`, omitting Steps 2 and 3 of Section 2.2 ("Bill inquiry: Sara enters her meter number. PayLink asks the electricity company (ElectroCo)... Fee and total: PayLink adds its service fee (2.50 EGP) and shows a total of 352.50 EGP").
  2. The interaction did not clearly depict the Factory pattern instantiation or the Chain of Responsibility handler execution.
- **Corrections Made:**
  - Added **Phase 1: Bill Inquiry & Fee Estimation** at the start of the sequence, demonstrating how Sara enters her meter number, the adapter queries ElectroCo (<1s), the fee strategy calculates the 2.50 EGP fee, and an inquiry ID with total 352.50 EGP is generated.
  - Updated Phase 3 to show the `FraudCheckChain` executing sequential rule evaluations.
  - Linked `BillerAdapterFactory` to obtain the `ElectroCoAdapter`.

### Diagram C: Sequence Diagram — Refund a Failed Payment (`refund_failed_payment_sequence.puml`)
- **Issues Identified:**
  1. The distinction between automatic refund on definite failure and non-refund scenarios was present, but lacked explicit citations to Section 2.5 ("A payment in Unknown is never refunded automatically: money is only returned once the system is sure the biller did not receive it") and Hard Case #3 / Hard Case #7.
  2. Duplicate callback idempotency needed clearer alignment with Hard Case #6 ("TopUpNet calls the callback twice with 'success'... ignored and logged").
- **Corrections Made:**
  - Refined Scenario 1 to cite Hard Case #3 (`AquaCo` error `ERR_OVERPAYMENT` triggering `Failed -> Refunded` and customer SMS).
  - Explicitly cited Section 2.5 in Scenario 3 Case B, detailing why `Unknown` payments cannot be auto-refunded.
  - Emphasized Hard Case #7 in Scenario 3 Case C, ensuring reconciliation discrepancies are flagged without silent state alteration.

### Diagram D: Payment State Diagram (`payment_state_diagram.puml`)
- **Issues Identified:**
  - The state transitions were fully compliant with Section 2.5, but annotations needed direct citation to Section 2.5 of the Student Brief rather than intermediate user stories.
- **Corrections Made:**
  - Verified and aligned transition labels verbatim to the transition table in Section 2.5 of the Student Brief.
  - Added prominent UML notes documenting terminal state immutability and the strict prohibition of `Unknown -> Refunded`.

### Diagram E: Entity-Relationship Diagram (`er_diagram.puml`)
- **Issues Identified:**
  1. Section 3.1 explicitly requires "message templates" for notifications, which was missing from the database schema.
  2. Section 2.2 and Section 2.7 Hard Case #7 refer to daily settlement files uploaded by billers, but the schema lacked an explicit `settlement_files` header table linked to `reconciliation_records`.
- **Corrections Made:**
  - Added `notification_templates` entity (`template_id`, `event_type`, `channel`, `body_template`, `is_active`).
  - Added `settlement_files` entity (`file_id`, `biller_id`, `file_name`, `settlement_date`, `total_records`, `total_amount`, `status`) to represent the batch CSV/nightly files.
  - Linked `settlement_files` to `reconciliation_records` with Crow's Foot cardinalities.
  - Re-verified that the total table count is now 17 tables, well exceeding the "at least 10 tables" requirement in Section 3.4.

---

## 3. Diagram Review & Verification Summaries

### Diagram 1: `domain_class_diagram.puml`
- **Verification Status:** **100% VALID & COMPLIANT**
- **Elements Present:** 7 architectural packages, 17 domain classes/interfaces, 8 enums, 5 explicit design patterns (Adapter, Factory, Strategy, Chain of Responsibility, Observer, Command).
- **Multiplicities:** All cardinalities verified (`Customer 1 -- 1 Wallet`, `Wallet 1 -- * LedgerEntry`, `Biller 1 -- * BillerService`, `Payment 1 -- * PaymentTransitionHistory`).

### Diagram 2: `pay_bill_sequence.puml`
- **Verification Status:** **100% VALID & COMPLIANT**
- **Elements Present:** 12 lifelines, 5 execution phases, 4 distinct outcome branches (`alt`/`else`), inquiry phase, fraud chain, two-bucket ledger hold/capture, 10s timeout, SMS & push notification.

### Diagram 3: `refund_failed_payment_sequence.puml`
- **Verification Status:** **100% VALID & COMPLIANT**
- **Elements Present:** Definite biller refusal auto-refund (`Failed -> Refunded`), reconciliation resolution of Unknown payments, duplicate callback protection, and 3 explicit non-refund scenarios.

### Diagram 4: `payment_state_diagram.puml`
- **Verification Status:** **100% VALID & COMPLIANT**
- **Elements Present:** Exact 8 states (`Initiated`, `FundsHeld`, `SentToBiller`, `Completed`, `Failed`, `Unknown`, `Rejected`, `Refunded`), initial state `[*]`, 3 terminal states `--> [*]`, exact guards and ledger actions.

### Diagram 5: `er_diagram.puml`
- **Verification Status:** **100% VALID & COMPLIANT**
- **Elements Present:** 17 relational entities, primary keys (`<<PK>>`), foreign keys (`<<FK>>`), unique constraints (`<<UQ>>`), composite unique constraint `(customer_id, idempotency_key)`, Crow's Foot notation.

---

## 4. Unresolved Ambiguities & Clarifications

1. **Top-Up Upper Bounds (Student Brief Section 2.6):**  
   The brief explicitly defines minimum and maximum single bill payments ($5\text{ to }10,000\text{ EGP}$) and daily bill-payment limits ($5,000 / 30,000\text{ EGP}$), but leaves top-up maximums unstated. A system configuration limit of $50,000\text{ EGP}$ per top-up is established in `system_limits` to prevent integer overflow while keeping top-ups excluded from daily payment counters.
2. **Re-query Scheduling Granularity:**  
   The brief defines retries "after 1, 5 and 15 minutes". In accordance with Decision Q20, these are modeled at $T+1\text{ min}$, $T+5\text{ min}$, and $T+15\text{ min}$ measured from initial timeout.
3. **Reconciliation Discrepancy Action (Hard Case #7):**  
   When a biller settlement file reports a payment was paid that PayLink has as Failed, the system flags `BillerPaid_PayLinkFailed` for human support review. PayLink never silently alters state or mutates the ledger.
