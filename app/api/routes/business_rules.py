from datetime import date, datetime, timezone
from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException, Header
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.business_rules import (
    Biller,
    BillerService,
    FeeRule,
    Promotion,
    ReconciliationRecord,
    SettlementFile,
    SystemLimit,
)
from app.schemas.business_rules import (
    FeeQuoteDTO,
    FraudCheckRequestDTO,
    FraudCheckResultDTO,
    ServiceConfigDTO,
)
from app.services.business_rules_service import BusinessRulesService
from app.services.reconciliation_service import (
    PayLinkPaymentSnapshot,
    ReconciliationOutcome,
    ReconciliationService,
    SettlementLineItem,
)

router = APIRouter(tags=["business-rules"])




class CreateBillerRequest(BaseModel):
    biller_code: str
    biller_name: str
    adapter_type: str
    is_active: bool = True


class CreateServiceRequest(BaseModel):
    biller_id: str
    service_code: str
    service_name: str
    required_input_field: str
    min_amount: Decimal | None = Decimal("5.00")
    max_amount: Decimal | None = Decimal("10000.00")
    supports_live_inquiry: bool = True
    is_active: bool = True


class UpdateServiceRequest(BaseModel):
    service_name: str | None = None
    required_input_field: str | None = None
    min_amount: Decimal | None = None
    max_amount: Decimal | None = None
    supports_live_inquiry: bool | None = None
    is_active: bool | None = None


class CreateFeeRuleRequest(BaseModel):
    biller_id: str | None = None
    service_id: str | None = None
    fee_type: str
    fixed_fee: Decimal | None = None
    percentage_rate: Decimal | None = None
    min_fee: Decimal | None = None
    tier_threshold: Decimal | None = None
    tier1_fee: Decimal | None = None
    tier2_fee: Decimal | None = None


class CreatePromotionRequest(BaseModel):
    biller_id: str
    promo_fee: Decimal = Decimal("0.00")
    start_date: datetime
    end_date: datetime
    timezone: str = "Africa/Cairo"
    is_active: bool = True


class UpdateFeeRuleRequest(BaseModel):
    fee_type: str
    fixed_fee: Decimal | None = None
    percentage_rate: Decimal | None = None
    min_fee: Decimal | None = None
    tier_threshold: Decimal | None = None
    tier1_fee: Decimal | None = None
    tier2_fee: Decimal | None = None


class UpdateLimitRequest(BaseModel):
    config_value: str
    description: str | None = None


class ReconciliationRunRequest(BaseModel):
    biller_id: str | None = None
    file_name: str = "settlement.csv"
    settlement_date: date | None = None
    paylink_payments: list[PayLinkPaymentSnapshot]
    settlement_items: list[SettlementLineItem] = []
    csv_content: str | None = None




def require_admin(x_user_role: str = Header(default="customer")) -> None:
    if x_user_role.lower() != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required.")




@router.get("/billers", response_model=list[ServiceConfigDTO])
def list_active_services(db: Session = Depends(get_db)) -> list[ServiceConfigDTO]:
    services = (
        db.query(BillerService)
        .join(Biller)
        .filter(Biller.is_active.is_(True), BillerService.is_active.is_(True))
        .all()
    )
    return [
        ServiceConfigDTO(
            service_id=s.service_id,
            biller_id=s.biller_id,
            biller_code=s.biller.biller_code,
            service_code=s.service_code,
            service_name=s.service_name,
            required_input_field=s.required_input_field,
            min_amount=s.min_amount,
            max_amount=s.max_amount,
            supports_live_inquiry=s.supports_live_inquiry,
            is_active=s.is_active,
        )
        for s in services
    ]


@router.post("/admin/billers", dependencies=[Depends(require_admin)])
def create_biller(payload: CreateBillerRequest, db: Session = Depends(get_db)) -> dict:
    biller = Biller(
        biller_code=payload.biller_code,
        biller_name=payload.biller_name,
        adapter_type=payload.adapter_type,
        is_active=payload.is_active,
    )
    db.add(biller)
    db.commit()
    db.refresh(biller)
    return {"biller_id": biller.biller_id, "biller_code": biller.biller_code, "is_active": biller.is_active}


@router.patch("/admin/billers/{biller_id}/status", dependencies=[Depends(require_admin)])
def toggle_biller_status(biller_id: str, is_active: bool, db: Session = Depends(get_db)) -> dict:
    biller = db.query(Biller).filter(Biller.biller_id == biller_id).first()
    if not biller:
        raise HTTPException(status_code=404, detail="Biller not found")
    biller.is_active = is_active
    db.commit()
    return {"biller_id": biller.biller_id, "is_active": biller.is_active}


@router.post("/admin/services", dependencies=[Depends(require_admin)])
def create_service(payload: CreateServiceRequest, db: Session = Depends(get_db)) -> dict:
    if (
        payload.min_amount is not None
        and payload.max_amount is not None
        and payload.min_amount > payload.max_amount
    ):
        raise HTTPException(status_code=422, detail="min_amount cannot exceed max_amount")
    service = BillerService(**payload.model_dump())
    db.add(service)
    db.commit()
    db.refresh(service)
    return {"service_id": service.service_id, "service_code": service.service_code}


@router.put("/admin/services/{service_id}", dependencies=[Depends(require_admin)])
def update_service(service_id: str, payload: UpdateServiceRequest, db: Session = Depends(get_db)) -> dict:
    service = db.query(BillerService).filter(BillerService.service_id == service_id).first()
    if not service:
        raise HTTPException(status_code=404, detail="Service not found")
    updates = payload.model_dump(exclude_unset=True)
    new_min = updates.get("min_amount", service.min_amount)
    new_max = updates.get("max_amount", service.max_amount)
    if new_min is not None and new_max is not None and new_min > new_max:
        raise HTTPException(status_code=422, detail="min_amount cannot exceed max_amount")
    for key, val in updates.items():
        setattr(service, key, val)
    db.commit()
    db.refresh(service)
    return {"service_id": service.service_id, "service_name": service.service_name, "is_active": service.is_active}


@router.post("/admin/fee-rules", dependencies=[Depends(require_admin)])
def create_fee_rule(payload: CreateFeeRuleRequest, db: Session = Depends(get_db)) -> dict:
    for val in (payload.fixed_fee, payload.percentage_rate, payload.min_fee, payload.tier1_fee, payload.tier2_fee):
        if val is not None and val < 0:
            raise HTTPException(status_code=422, detail="Fee rule values cannot be negative")
    rule = FeeRule(**payload.model_dump())
    db.add(rule)
    db.commit()
    db.refresh(rule)
    return {"fee_rule_id": rule.fee_rule_id, "version": rule.version}


@router.post("/admin/promotions", dependencies=[Depends(require_admin)])
def create_promotion(payload: CreatePromotionRequest, db: Session = Depends(get_db)) -> dict:
    if payload.promo_fee < 0:
        raise HTTPException(status_code=422, detail="promo_fee cannot be negative")
    if payload.end_date <= payload.start_date:
        raise HTTPException(status_code=422, detail="end_date must be after start_date")
    promo = Promotion(**payload.model_dump())
    db.add(promo)
    db.commit()
    db.refresh(promo)
    return {"promotion_id": promo.promotion_id, "biller_id": promo.biller_id}




@router.get("/rules/quote", response_model=FeeQuoteDTO)
def calculate_fee_quote(
    service_id: str,
    bill_amount: Decimal,
    has_agent: bool = False,
    db: Session = Depends(get_db),
) -> FeeQuoteDTO:
    try:
        return BusinessRulesService(db).validate_service_and_calculate_fee(
            service_id=service_id,
            bill_amount=bill_amount,
            target_input="quote",
            agent_id="quote-agent" if has_agent else None,
        )
    except ValueError as exc:
        detail = str(exc)
        code = 404 if "SERVICE_UNAVAILABLE" in detail else 400
        raise HTTPException(status_code=code, detail=detail) from exc


@router.put("/admin/fee-rules/{rule_id}", dependencies=[Depends(require_admin)])
def update_fee_rule(rule_id: str, payload: UpdateFeeRuleRequest, db: Session = Depends(get_db)) -> dict:
    rule = db.query(FeeRule).filter(FeeRule.fee_rule_id == rule_id).first()
    if not rule:
        raise HTTPException(status_code=404, detail="Fee rule not found")
    updates = payload.model_dump(exclude_unset=True)
    for field in ("fixed_fee", "percentage_rate", "min_fee", "tier1_fee", "tier2_fee"):
        if field in updates and updates[field] is not None and updates[field] < 0:
            raise HTTPException(status_code=422, detail=f"{field} cannot be negative")
    for key, val in updates.items():
        setattr(rule, key, val)
    rule.version += 1
    db.commit()
    return {"fee_rule_id": rule.fee_rule_id, "version": rule.version}


@router.put("/admin/limits/{config_key}", dependencies=[Depends(require_admin)])
def update_system_limit(config_key: str, payload: UpdateLimitRequest, db: Session = Depends(get_db)) -> dict:
    try:
        numeric_val = Decimal(payload.config_value)
    except Exception as exc:
        raise HTTPException(status_code=422, detail="config_value must be a valid number") from exc
    if numeric_val < 0:
        raise HTTPException(status_code=422, detail="config_value cannot be negative")

    limit = db.query(SystemLimit).filter(SystemLimit.config_key == config_key).first()
    if not limit:
        limit = SystemLimit(config_key=config_key, config_value=payload.config_value, description=payload.description)
        db.add(limit)
    else:
        limit.config_value = payload.config_value
        if payload.description:
            limit.description = payload.description
        limit.version += 1
    db.commit()
    return {"config_key": limit.config_key, "config_value": limit.config_value, "version": limit.version}




@router.post("/rules/fraud-check", response_model=FraudCheckResultDTO)
def evaluate_fraud_and_limits(
    payload: FraudCheckRequestDTO,
    db: Session = Depends(get_db),
) -> FraudCheckResultDTO:
    return BusinessRulesService(db).evaluate_fraud_request(payload)


@router.post("/admin/reconciliation/run", response_model=list[ReconciliationOutcome], dependencies=[Depends(require_admin)])
def run_reconciliation(
    payload: ReconciliationRunRequest,
    db: Session = Depends(get_db),
) -> list[ReconciliationOutcome]:
    service = ReconciliationService()
    items = payload.settlement_items
    if payload.csv_content is not None:
        try:
            items = service.parse_settlement_csv(payload.csv_content)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    outcomes = service.reconcile(payload.paylink_payments, items)

    if payload.biller_id:
        total_amt = sum((item.bill_amount for item in items), Decimal("0.00"))
        sfile = SettlementFile(
            biller_id=payload.biller_id,
            file_name=payload.file_name,
            settlement_date=payload.settlement_date or datetime.now(timezone.utc).date(),
            total_records=len(items),
            total_amount=total_amt,
        )
        db.add(sfile)
        db.flush()
        for out in outcomes:
            db.add(
                ReconciliationRecord(
                    settlement_file_id=sfile.file_id,
                    biller_id=payload.biller_id,
                    payment_reference=out.payment_reference,
                    biller_reference=out.biller_reference,
                    discrepancy_type=out.discrepancy_type.value,
                    paylink_amount=out.paylink_amount,
                    biller_amount=out.biller_amount,
                    resolution_action=out.resolution_action,
                )
            )
        db.commit()
    return outcomes