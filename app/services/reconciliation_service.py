import csv
import io
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from app.schemas.business_rules import DiscrepancyType


@dataclass
class PayLinkPaymentSnapshot:
    payment_reference: str
    status: str
    bill_amount: Decimal


@dataclass
class SettlementLineItem:
    payment_reference: str
    biller_reference: str
    bill_amount: Decimal
    status: str


@dataclass
class ReconciliationOutcome:
    payment_reference: str
    biller_reference: str | None
    discrepancy_type: DiscrepancyType
    paylink_amount: Decimal | None
    biller_amount: Decimal | None
    resolution_action: str


class ReconciliationService:
    REQUIRED_CSV_COLUMNS = frozenset(
        {"payment_reference", "biller_reference", "bill_amount", "status"}
    )

    def parse_settlement_csv(self, csv_text: str) -> list[SettlementLineItem]:
        """Parse and validate a nightly biller settlement CSV file."""
        reader = csv.DictReader(io.StringIO(csv_text.strip()))
        if not reader.fieldnames or not self.REQUIRED_CSV_COLUMNS.issubset(set(reader.fieldnames)):
            raise ValueError(
                f"Malformed settlement CSV: required columns are {sorted(self.REQUIRED_CSV_COLUMNS)}"
            )
        items: list[SettlementLineItem] = []
        for idx, row in enumerate(reader, start=1):
            try:
                ref = (row.get("payment_reference") or "").strip()
                biller_ref = (row.get("biller_reference") or "").strip()
                amount = Decimal((row.get("bill_amount") or "").strip())
                status = (row.get("status") or "").strip()
            except (InvalidOperation, AttributeError) as exc:
                raise ValueError(f"Malformed settlement CSV row {idx}") from exc
            if not ref or not status:
                raise ValueError(f"Missing payment_reference or status at CSV row {idx}")
            items.append(
                SettlementLineItem(
                    payment_reference=ref,
                    biller_reference=biller_ref,
                    bill_amount=amount,
                    status=status,
                )
            )
        return items

    def reconcile(
        self,
        paylink_payments: list[PayLinkPaymentSnapshot],
        settlement_items: list[SettlementLineItem],
    ) -> list[ReconciliationOutcome]:
        outcomes: list[ReconciliationOutcome] = []
        paylink_map = {p.payment_reference: p for p in paylink_payments}
        seen_refs: set[str] = set()

        for item in settlement_items:
            seen_refs.add(item.payment_reference)
            pl = paylink_map.get(item.payment_reference)

            if pl is None:
                outcomes.append(
                    ReconciliationOutcome(
                        payment_reference=item.payment_reference,
                        biller_reference=item.biller_reference,
                        discrepancy_type=DiscrepancyType.MISSING_AT_PAYLINK,
                        paylink_amount=None,
                        biller_amount=item.bill_amount,
                        resolution_action="FLAGGED_FOR_SUPPORT_REVIEW",
                    )
                )
            elif pl.status in ("Failed", "Refunded", "Rejected") and item.status.upper() == "PAID":
                outcomes.append(
                    ReconciliationOutcome(
                        payment_reference=pl.payment_reference,
                        biller_reference=item.biller_reference,
                        discrepancy_type=DiscrepancyType.BILLER_PAID_PAYLINK_FAILED,
                        paylink_amount=pl.bill_amount,
                        biller_amount=item.bill_amount,
                        resolution_action="FLAGGED_FOR_SUPPORT_REVIEW",
                    )
                )
            elif pl.status == "Unknown" and item.status.upper() == "PAID":
                action = (
                    "RESOLVE_UNKNOWN_TO_COMPLETED"
                    if pl.bill_amount == item.bill_amount
                    else "FLAGGED_FOR_SUPPORT_REVIEW"
                )
                discrepancy = (
                    DiscrepancyType.MATCHED
                    if pl.bill_amount == item.bill_amount
                    else DiscrepancyType.AMOUNT_MISMATCH
                )
                outcomes.append(
                    ReconciliationOutcome(
                        payment_reference=pl.payment_reference,
                        biller_reference=item.biller_reference,
                        discrepancy_type=discrepancy,
                        paylink_amount=pl.bill_amount,
                        biller_amount=item.bill_amount,
                        resolution_action=action,
                    )
                )
            elif pl.bill_amount != item.bill_amount:
                outcomes.append(
                    ReconciliationOutcome(
                        payment_reference=pl.payment_reference,
                        biller_reference=item.biller_reference,
                        discrepancy_type=DiscrepancyType.AMOUNT_MISMATCH,
                        paylink_amount=pl.bill_amount,
                        biller_amount=item.bill_amount,
                        resolution_action="FLAGGED_FOR_SUPPORT_REVIEW",
                    )
                )
            else:
                outcomes.append(
                    ReconciliationOutcome(
                        payment_reference=pl.payment_reference,
                        biller_reference=item.biller_reference,
                        discrepancy_type=DiscrepancyType.MATCHED,
                        paylink_amount=pl.bill_amount,
                        biller_amount=item.bill_amount,
                        resolution_action="NONE",
                    )
                )

        for ref, pl in paylink_map.items():
            if ref in seen_refs:
                continue
            if pl.status == "Unknown":
                outcomes.append(
                    ReconciliationOutcome(
                        payment_reference=pl.payment_reference,
                        biller_reference=None,
                        discrepancy_type=DiscrepancyType.MISSING_AT_BILLER,
                        paylink_amount=pl.bill_amount,
                        biller_amount=None,
                        resolution_action="RESOLVE_UNKNOWN_TO_FAILED_AND_REFUND",
                    )
                )
            elif pl.status == "Completed":
                outcomes.append(
                    ReconciliationOutcome(
                        payment_reference=pl.payment_reference,
                        biller_reference=None,
                        discrepancy_type=DiscrepancyType.MISSING_AT_BILLER,
                        paylink_amount=pl.bill_amount,
                        biller_amount=None,
                        resolution_action="FLAGGED_FOR_SUPPORT_REVIEW",
                    )
                )

        return outcomes
    