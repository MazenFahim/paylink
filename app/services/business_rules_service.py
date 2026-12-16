"""Unified Business Rules service implementing Person 3's BusinessRulesProtocol."""

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.business_rules import Biller, BillerService, FeeRule, Promotion, SystemLimit
from app.schemas.business_rules import FeeQuoteDTO, FraudCheckRequestDTO, FraudCheckResultDTO
from app.services.fee_service import (
    FeeCalculatorService,
    FeeCalculationStrategy,
    FixedFeeStrategy,
    PercentageFeeStrategy,
    PromotionalFeeStrategy,
    TieredFeeStrategy,
)
from app.services.fraud_service import FraudCheckPipeline


class BusinessRulesService:
    """Facade exposing catalog validation, fee calculation, and fraud/limit checks."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def resolve_service(self, service_id: str) -> BillerService | None:
        """Find a BillerService by UUID service_id, service_code, or biller_code."""
        service = self.db.query(BillerService).filter(BillerService.service_id == service_id).first()
        if service is not None:
            return service

        service = (
            self.db.query(BillerService)
            .filter(BillerService.service_code == service_id.strip().lower())
            .first()
        )
        if service is not None:
            return service

        normalized = service_id.strip().lower().split("-")[0]
        return (
            self.db.query(BillerService)
            .join(Biller)
            .filter(Biller.biller_code == normalized)
            .first()
        )

    def _build_strategy(self, service: BillerService, rule: FeeRule | None, now_utc: datetime) -> FeeCalculationStrategy:
        if rule and rule.fee_type == "PERCENTAGE":
            strategy: FeeCalculationStrategy = PercentageFeeStrategy(
                rule.percentage_rate or Decimal("0.015"),
                rule.min_fee or Decimal("1.00"),
            )
        elif rule and rule.fee_type == "TIERED":
            strategy = TieredFeeStrategy(
                rule.tier_threshold or Decimal("200.00"),
                rule.tier1_fee or Decimal("2.00"),
                rule.tier2_fee or Decimal("4.00"),
            )
        else:
            fixed_val = rule.fixed_fee if rule and rule.fixed_fee is not None else Decimal("2.50")
            strategy = FixedFeeStrategy(fixed_val)

        promo = (
            self.db.query(Promotion)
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
        return strategy

    def validate_service_and_calculate_fee(
        self,
        service_id: str,
        bill_amount: Decimal,
        target_input: str,
        agent_id: str | None = None,
    ) -> FeeQuoteDTO:
        """Validate service availability and required input, then calculate fee & commission."""
        if bill_amount <= Decimal("0"):
            raise ValueError("Bill amount must be positive")

        service = self.resolve_service(service_id)
        if not service or not service.is_active or not service.biller.is_active:
            raise ValueError("SERVICE_UNAVAILABLE")

        if not target_input.strip():
            raise ValueError(f"Missing required input: {service.required_input_field}")

        rule = (
            self.db.query(FeeRule)
            .filter(FeeRule.service_id == service.service_id, FeeRule.is_active.is_(True))
            .order_by(FeeRule.version.desc())
            .first()
        )
        now_utc = datetime.now(timezone.utc)
        strategy = self._build_strategy(service, rule, now_utc)
        calculator = FeeCalculatorService(strategy=strategy, commission_rate=settings.agent_commission_rate)
        return calculator.calculate(
            bill_amount=bill_amount,
            has_agent=bool(agent_id),
            now_utc=now_utc,
            rule_id=rule.fee_rule_id if rule else None,
        )

    def evaluate_fraud_request(self, payload: FraudCheckRequestDTO) -> FraudCheckResultDTO:
        """Run the fraud/limit Chain of Responsibility using runtime SystemLimit config."""
        limits = {row.config_key: row.config_value for row in self.db.query(SystemLimit).all()}
        service = self.resolve_service(payload.service_id) if payload.service_id else None
        if service and (payload.service_min_amount is None or payload.service_max_amount is None):
            payload = payload.model_copy(
                update={
                    "service_min_amount": (
                        payload.service_min_amount if payload.service_min_amount is not None else service.min_amount
                    ),
                    "service_max_amount": (
                        payload.service_max_amount if payload.service_max_amount is not None else service.max_amount
                    ),
                }
            )

        pipeline = FraudCheckPipeline(
            max_velocity_attempts=int(limits.get("velocity_max_attempts", settings.velocity_max_attempts)),
            block_minutes=int(limits.get("velocity_block_minutes", settings.velocity_block_minutes)),
            min_single=Decimal(limits.get("min_single_payment", str(settings.min_single_payment))),
            max_single=Decimal(limits.get("max_single_payment", str(settings.max_single_payment))),
            basic_daily_limit=Decimal(limits.get("basic_daily_limit", str(settings.basic_daily_limit))),
            verified_daily_limit=Decimal(limits.get("verified_daily_limit", str(settings.verified_daily_limit))),
        )
        return pipeline.evaluate(payload)

    def run_fraud_and_limit_checks(
        self,
        customer: Any,
        total_amount: Decimal,
        *,
        service_id: str = "",
        bill_amount: Decimal | None = None,
        today_spent: Decimal = Decimal("0.00"),
        recent_attempts_60s: int = 0,
    ) -> FraudCheckResultDTO:
        """Implement Person 3's BusinessRulesProtocol.run_fraud_and_limit_checks."""
        level = getattr(customer.verification_level, "value", str(customer.verification_level))
        status_val = getattr(customer.status, "value", str(customer.status))
        blocked_until = getattr(customer, "blocked_until", None)

        request = FraudCheckRequestDTO(
            customer_id=customer.customer_id,
            service_id=service_id,
            bill_amount=bill_amount if bill_amount is not None else total_amount,
            verification_level=level,
            account_status=status_val,
            blocked_until=blocked_until,
            today_spent=today_spent,
            recent_attempts_60s=recent_attempts_60s,
        )
        return self.evaluate_fraud_request(request)


def seed_default_catalog(db: Session) -> None:
    """Idempotently seed default billers, services, fee rules, and system limits (Q34)."""
    default_limits = {
        "min_single_payment": str(settings.min_single_payment),
        "max_single_payment": str(settings.max_single_payment),
        "basic_daily_limit": str(settings.basic_daily_limit),
        "verified_daily_limit": str(settings.verified_daily_limit),
        "velocity_max_attempts": str(settings.velocity_max_attempts),
        "velocity_block_minutes": str(settings.velocity_block_minutes),
    }
    for key, val in default_limits.items():
        if not db.query(SystemLimit).filter(SystemLimit.config_key == key).first():
            db.add(SystemLimit(config_key=key, config_value=val))

    if db.query(Biller).count() == 0:
        electroco = Biller(biller_code="electroco", biller_name="ElectroCo", adapter_type="rest_json", is_active=True)
        aquaco = Biller(biller_code="aquaco", biller_name="AquaCo", adapter_type="soap_xml", is_active=True)
        topupnet = Biller(biller_code="topupnet", biller_name="TopUpNet", adapter_type="rest_async", is_active=True)
        db.add_all([electroco, aquaco, topupnet])
        db.flush()

        ec_svc = BillerService(
            biller_id=electroco.biller_id,
            service_code="electricity",
            service_name="Electricity Bill",
            required_input_field="meter_number",
            min_amount=Decimal("5.00"),
            max_amount=Decimal("10000.00"),
            supports_live_inquiry=True,
            is_active=True,
        )
        aq_svc = BillerService(
            biller_id=aquaco.biller_id,
            service_code="water",
            service_name="Water Bill",
            required_input_field="account_number",
            min_amount=Decimal("5.00"),
            max_amount=Decimal("10000.00"),
            supports_live_inquiry=True,
            is_active=True,
        )
        tu_svc = BillerService(
            biller_id=topupnet.biller_id,
            service_code="mobile_topup",
            service_name="Mobile Top-Up",
            required_input_field="phone_number",
            min_amount=Decimal("5.00"),
            max_amount=Decimal("10000.00"),
            supports_live_inquiry=False,
            is_active=True,
        )
        db.add_all([ec_svc, aq_svc, tu_svc])
        db.flush()

        db.add_all(
            [
                FeeRule(
                    biller_id=electroco.biller_id,
                    service_id=ec_svc.service_id,
                    fee_type="FIXED",
                    fixed_fee=Decimal("2.50"),
                ),
                FeeRule(
                    biller_id=aquaco.biller_id,
                    service_id=aq_svc.service_id,
                    fee_type="FIXED",
                    fixed_fee=Decimal("2.50"),
                ),
                FeeRule(
                    biller_id=topupnet.biller_id,
                    service_id=tu_svc.service_id,
                    fee_type="PERCENTAGE",
                    percentage_rate=Decimal("0.0150"),
                    min_fee=Decimal("1.00"),
                ),
            ]
        )

    db.commit()
