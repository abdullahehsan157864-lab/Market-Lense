"""
Market Lens — Real-Time eBay Profit Calculator Router
"""
from typing import Any, Dict

from fastapi import APIRouter

from backend.config import DEFAULT_EBAY_FEE_CONFIG
from backend.models import ProfitCalculatorRequest
from backend.services.profit_calculator import calculate_ebay_profit

router = APIRouter(prefix="/api/profit", tags=["Profit Calculator"])


@router.get("/fee-config")
def get_default_fee_config() -> Dict[str, Any]:
    return DEFAULT_EBAY_FEE_CONFIG


@router.post("/calculate")
def compute_profit(req: ProfitCalculatorRequest) -> Dict[str, Any]:
    return calculate_ebay_profit(
        selling_price=req.selling_price,
        supplier_cost=req.supplier_cost,
        shipping_cost=req.shipping_cost,
        buyer_paid_shipping=req.buyer_paid_shipping,
        ebay_fvf_percent=req.ebay_fvf_percent,
        per_order_fee=req.per_order_fee,
        payment_processing_percent=req.payment_processing_percent,
        payment_fixed_fee=req.payment_fixed_fee,
        advertising_percent=req.advertising_percent,
        additional_expenses=req.additional_expenses,
        buyer_sales_tax_percent=req.buyer_sales_tax_percent,
        international_fee_enabled=req.international_fee_enabled,
        store_subscriber=req.store_subscriber,
    )
