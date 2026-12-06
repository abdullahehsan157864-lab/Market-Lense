"""
Market Lens — Real-Time eBay USA Profit Calculator (2026 Fee Schedule)
Supports:
- Tiered eBay Final Value Fee (13.6% up to $7,500 or 12.7% up to $2,500 with Store; 2.35% above)
- Per-order fixed fee ($0.30 <= $10.00, $0.40 > $10.00, or custom override)
- Optional buyer sales tax included in eBay FVF fee base
- Optional payment processing fee, international fee (1.65%), Promoted Listings ad fee, additional expenses
- Exact mathematical break-even selling price solver
"""
from typing import Any, Dict, Optional

from backend.config import DEFAULT_EBAY_FEE_CONFIG


def _compute_tiered_fvf(fee_base: float, primary_rate_pct: float, store_subscriber: bool) -> float:
    threshold = (
        DEFAULT_EBAY_FEE_CONFIG["store_threshold_usd"]
        if store_subscriber
        else DEFAULT_EBAY_FEE_CONFIG["no_store_threshold_usd"]
    )
    high_rate = DEFAULT_EBAY_FEE_CONFIG["high_tier_fvf_percent"] / 100.0
    primary_rate = primary_rate_pct / 100.0
    if fee_base <= threshold:
        return fee_base * primary_rate
    return (threshold * primary_rate) + ((fee_base - threshold) * high_rate)


def calculate_ebay_profit(
    selling_price: float,
    supplier_cost: float,
    shipping_cost: float = 0.0,
    buyer_paid_shipping: float = 0.0,
    ebay_fvf_percent: float = 13.6,
    per_order_fee: Optional[float] = None,
    payment_processing_percent: float = 0.0,
    payment_fixed_fee: float = 0.0,
    advertising_percent: float = 0.0,
    additional_expenses: float = 0.0,
    buyer_sales_tax_percent: float = 0.0,
    international_fee_enabled: bool = False,
    store_subscriber: bool = False,
) -> Dict[str, Any]:
    """Compute exact eBay USA profit, margin, ROI, expenses, and break-even selling price."""
    gross_revenue = selling_price + buyer_paid_shipping
    sales_tax_collected = gross_revenue * (buyer_sales_tax_percent / 100.0)
    # eBay calculates Final Value Fee on total sale amount (item + buyer shipping + sales tax)
    fee_base = gross_revenue + sales_tax_collected

    effective_fvf_rate = (
        min(ebay_fvf_percent, DEFAULT_EBAY_FEE_CONFIG["store_fvf_percent"])
        if store_subscriber and ebay_fvf_percent == DEFAULT_EBAY_FEE_CONFIG["no_store_fvf_percent"]
        else ebay_fvf_percent
    )

    if per_order_fee is not None:
        fixed_order_fee = per_order_fee
    else:
        fixed_order_fee = (
            DEFAULT_EBAY_FEE_CONFIG["per_order_fee_under_10"]
            if fee_base <= 10.0
            else DEFAULT_EBAY_FEE_CONFIG["per_order_fee_over_10"]
        )

    fvf_amount = _compute_tiered_fvf(fee_base, effective_fvf_rate, store_subscriber)
    intl_fee_amount = (
        fee_base * (DEFAULT_EBAY_FEE_CONFIG["international_fee_percent"] / 100.0)
        if international_fee_enabled
        else 0.0
    )
    payment_fee_amount = (gross_revenue * (payment_processing_percent / 100.0)) + payment_fixed_fee
    ad_fee_amount = fee_base * (advertising_percent / 100.0)

    total_product_cost = supplier_cost + shipping_cost
    total_selling_expenses = (
        fvf_amount
        + fixed_order_fee
        + intl_fee_amount
        + payment_fee_amount
        + ad_fee_amount
        + additional_expenses
    )
    total_all_costs = total_product_cost + total_selling_expenses
    net_profit = gross_revenue - total_all_costs

    profit_margin_pct = (net_profit / gross_revenue * 100.0) if gross_revenue > 0 else 0.0
    roi_pct = (net_profit / total_product_cost * 100.0) if total_product_cost > 0 else 0.0

    # Exact break-even selling price (where net_profit == 0)
    # gross_revenue = P + buyer_paid_shipping
    # fee_base = (P + buyer_paid_shipping) * (1 + tax_rate)
    # Variable fee ratio on gross_revenue = (1 + tax_rate) * (fvf + intl + ad) + pay_pct
    tax_mult = 1.0 + (buyer_sales_tax_percent / 100.0)
    intl_rate = (DEFAULT_EBAY_FEE_CONFIG["international_fee_percent"] / 100.0) if international_fee_enabled else 0.0
    var_rate_on_gross = (
        tax_mult * ((effective_fvf_rate / 100.0) + intl_rate + (advertising_percent / 100.0))
        + (payment_processing_percent / 100.0)
    )
    fixed_costs = total_product_cost + fixed_order_fee + payment_fixed_fee + additional_expenses
    if var_rate_on_gross < 0.99:
        breakeven_gross = fixed_costs / (1.0 - var_rate_on_gross)
        breakeven_selling_price = max(0.0, breakeven_gross - buyer_paid_shipping)
    else:
        breakeven_selling_price = 0.0

    return {
        "inputs": {
            "selling_price": round(selling_price, 2),
            "buyer_paid_shipping": round(buyer_paid_shipping, 2),
            "supplier_cost": round(supplier_cost, 2),
            "shipping_cost": round(shipping_cost, 2),
            "effective_fvf_percent": round(effective_fvf_rate, 2),
            "per_order_fee": round(fixed_order_fee, 2),
            "payment_processing_percent": round(payment_processing_percent, 2),
            "payment_fixed_fee": round(payment_fixed_fee, 2),
            "advertising_percent": round(advertising_percent, 2),
            "additional_expenses": round(additional_expenses, 2),
            "buyer_sales_tax_percent": round(buyer_sales_tax_percent, 2),
            "international_fee_enabled": international_fee_enabled,
            "store_subscriber": store_subscriber,
        },
        "gross_revenue": round(gross_revenue, 2),
        "fee_base_including_tax": round(fee_base, 2),
        "total_product_cost": round(total_product_cost, 2),
        "ebay_final_value_fee": round(fvf_amount, 2),
        "ebay_per_order_fee": round(fixed_order_fee, 2),
        "international_fee": round(intl_fee_amount, 2),
        "payment_processing_fee": round(payment_fee_amount, 2),
        "advertising_fee": round(ad_fee_amount, 2),
        "additional_expenses": round(additional_expenses, 2),
        "total_selling_expenses": round(total_selling_expenses, 2),
        "total_cost_and_expenses": round(total_all_costs, 2),
        "estimated_net_profit": round(net_profit, 2),
        "profit_margin_percent": round(profit_margin_pct, 2),
        "roi_percent": round(roi_pct, 2),
        "breakeven_selling_price": round(breakeven_selling_price, 2),
        "is_profitable": net_profit > 0,
        "provenance": "Calculated Estimate (eBay USA 2026 configurable fee formula)",
    }
