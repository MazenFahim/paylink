from decimal import Decimal

from app.schemas.business_rules import DiscrepancyType
from app.services.reconciliation_service import (
    PayLinkPaymentSnapshot,
    ReconciliationService,
    SettlementLineItem,
)


def test_reconciliation_flags_hard_case_7_and_resolves_unknowns() -> None:
    paylink_records = [
        PayLinkPaymentSnapshot(payment_reference="PAY-001", status="Completed", bill_amount=Decimal("350.00")),
        PayLinkPaymentSnapshot(payment_reference="PAY-002", status="Failed", bill_amount=Decimal("350.00")),
        PayLinkPaymentSnapshot(payment_reference="PAY-003", status="Unknown", bill_amount=Decimal("200.00")),
        PayLinkPaymentSnapshot(payment_reference="PAY-004", status="Unknown", bill_amount=Decimal("150.00")),
        PayLinkPaymentSnapshot(payment_reference="PAY-005", status="Completed", bill_amount=Decimal("100.00")),
    ]

    settlement_items = [
        SettlementLineItem(payment_reference="PAY-001", biller_reference="ELC-1", bill_amount=Decimal("350.00"), status="PAID"),
        SettlementLineItem(payment_reference="PAY-002", biller_reference="ELC-2", bill_amount=Decimal("350.00"), status="PAID"),
        SettlementLineItem(payment_reference="PAY-003", biller_reference="ELC-3", bill_amount=Decimal("200.00"), status="PAID"),
        SettlementLineItem(payment_reference="PAY-005", biller_reference="ELC-5", bill_amount=Decimal("120.00"), status="PAID"),
        SettlementLineItem(payment_reference="PAY-999", biller_reference="ELC-9", bill_amount=Decimal("80.00"), status="PAID"),
    ]

    service = ReconciliationService()
    report = service.reconcile(paylink_records, settlement_items)

    by_ref = {item.payment_reference: item for item in report}

    assert by_ref["PAY-001"].discrepancy_type == DiscrepancyType.MATCHED
    assert by_ref["PAY-002"].discrepancy_type == DiscrepancyType.BILLER_PAID_PAYLINK_FAILED
    assert by_ref["PAY-002"].resolution_action == "FLAGGED_FOR_SUPPORT_REVIEW"
    assert by_ref["PAY-003"].resolution_action == "RESOLVE_UNKNOWN_TO_COMPLETED"
    assert by_ref["PAY-004"].resolution_action == "RESOLVE_UNKNOWN_TO_FAILED_AND_REFUND"
    assert by_ref["PAY-005"].discrepancy_type == DiscrepancyType.AMOUNT_MISMATCH
    assert by_ref["PAY-999"].discrepancy_type == DiscrepancyType.MISSING_AT_PAYLINK