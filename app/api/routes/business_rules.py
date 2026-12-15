from datetime import datetime, timezone
from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException, Header
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.business_rules import Biller, BillerService, FeeRule, Promotion, SystemLimit
from app.schemas.business_rules import (
    FeeQuoteDTO,
    FraudCheckRequestDTO,
    FraudCheckResultDTO,
    ServiceConfigDTO,
)
from app.services.fee_service import (
    FeeCalculatorService,
    FixedFeeStrategy,
    PercentageFeeStrategy,
    PromotionalFeeStrategy,
    TieredFeeStrategy,
)
from app.services.fraud_service import FraudCheckPipeline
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
    paylink_payments: list[PayLinkPaymentSnapshot]
    settlement_items: list[SettlementLineItem]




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
    service = BillerService(**payload.model_dump())
    db.add(service)
    db.commit()
    db.refresh(service)
    return {"service_id": service.service_id, "service_code": service.service_code}




@router.get("/rules/quote", response_model=FeeQuoteDTO)
def calculate_fee_quote(
    service_id: str,
    bill_amount: Decimal,
    has_agent: bool = False,
    db: Session = Depends(get_db),
) -> FeeQuoteDTO:
    service = db.query(BillerService).filter(BillerService.service_id == service_id).first()
    if not service or not service.is_active:
        raise HTTPException(status_code=404, detail="SERVICE_UNAVAILABLE")

    rule = (
        db.query(FeeRule)
        .filter(FeeRule.service_id == service_id, FeeRule.is_active.is_(True))
        .order_by(FeeRule.version.desc())
        .first()
    )

    if rule and rule.fee_type == "PERCENTAGE":
        strategy = PercentageFeeStrategy(rule.percentage_rate or Decimal("0.015"), rule.min_fee or Decimal("1.00"))
    elif rule and rule.fee_type == "TIERED":
        strategy = TieredFeeStrategy(
            rule.tier_threshold or Decimal("200.00"),
            rule.tier1_fee or Decimal("2.00"),
            rule.tier2_fee or Decimal("4.00"),
        )
    else:
        strategy = FixedFeeStrategy(rule.fixed_fee if rule and rule.fixed_fee is not None else Decimal("2.50"))

    now_utc = datetime.now(timezone.utc)
    promo = (
        db.query(Promotion)
        .filter(
            Promotion.biller_id == service.biller_id,
            Promotion.is_active.is_(True),
            Promotion.start_date <= now_utc,
            Promotion.end_date >= now_utc,
        )
        .first()
    )
    if promo:
        strategy = PromotionalFeeStrategy(strategy, promo.promo_fee, promo.start_date, promo.end_date)

    calculator = FeeCalculatorService(strategy=strategy)
    return calculator.calculate(
        bill_amount=bill_amount,
        has_agent=has_agent,
        now_utc=now_utc,
        rule_id=rule.fee_rule_id if rule else None,
    )


@router.put("/admin/fee-rules/{rule_id}", dependencies=[Depends(require_admin)])
def update_fee_rule(rule_id: str, payload: UpdateFeeRuleRequest, db: Session = Depends(get_db)) -> dict:
    rule = db.query(FeeRule).filter(FeeRule.fee_rule_id == rule_id).first()
    if not rule:
        raise HTTPException(status_code=404, detail="Fee rule not found")
    for key, val in payload.model_dump(exclude_unset=True).items():
        setattr(rule, key, val)
    rule.version += 1
    db.commit()
    return {"fee_rule_id": rule.fee_rule_id, "version": rule.version}


@router.put("/admin/limits/{config_key}", dependencies=[Depends(require_admin)])
def update_system_limit(config_key: str, payload: UpdateLimitRequest, db: Session = Depends(get_db)) -> dict:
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
def evaluate_fraud_and_limits(payload: FraudCheckRequestDTO) -> FraudCheckResultDTO:
    pipeline = FraudCheckPipeline()
    return pipeline.evaluate(payload)


@router.post("/admin/reconciliation/run", response_model=list[ReconciliationOutcome], dependencies=[Depends(require_admin)])
def run_reconciliation(payload: ReconciliationRunRequest) -> list[ReconciliationOutcome]:
    service = ReconciliationService()
    return service.reconcile(payload.paylink_payments, payload.settlement_items)