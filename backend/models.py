"""
Market Lens â€” Pydantic Schemas & Data Provenance Models
"""
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, validator


class RegisterRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=254)
    full_name: str = Field(..., min_length=2, max_length=120)
    password: str = Field(..., min_length=8, max_length=128)

    @validator("email")
    def normalize_email(cls, v: str) -> str:
        v = v.strip().lower()
        if "@" not in v or "." not in v.split("@")[-1]:
            raise ValueError("Please provide a valid email address.")
        return v


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=254)
    password: str = Field(..., min_length=1, max_length=128)

    @validator("email")
    def normalize_email(cls, v: str) -> str:
        return v.strip().lower()


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1)
    new_password: str = Field(..., min_length=8, max_length=128)


class ProductSearchRequest(BaseModel):
    query: str = Field(..., min_length=2, max_length=160)
    search_mode: str = Field("keyword", description="keyword or title")
    category_id: Optional[str] = Field(None, description="Optional Home & Kitchen subcategory ID")
    min_price: Optional[float] = Field(None, ge=0)
    max_price: Optional[float] = Field(None, ge=0)
    condition: Optional[str] = Field("NEW", description="NEW, USED, or ALL")
    sort_by: str = Field("best_match", description="best_match, price_asc, price_desc, newly_listed")
    limit: int = Field(25, ge=5, le=100)


class SaveProductRequest(BaseModel):
    ebay_item_id: str = Field(..., min_length=3, max_length=120)
    notes: str = Field("", max_length=1000)
    product_snapshot: Dict[str, Any]


class TitleBuilderRequest(BaseModel):
    seed_input: str = Field(..., min_length=2, max_length=200)
    reference_titles: Optional[List[str]] = Field(
        None,
        description="Optional user-supplied competitor eBay titles to analyze if live API is unconfigured",
    )
    use_live_ebay_data: bool = Field(True)
    max_variations: int = Field(5, ge=1, le=10)
    primary_keyword: Optional[str] = Field(None, max_length=120)
    secondary_keywords: Optional[List[str]] = Field(None, description="Optional secondary keywords to include")
    brand: Optional[str] = Field(None, max_length=80)
    product_type: Optional[str] = Field(None, max_length=120)
    key_features: Optional[List[str]] = Field(None, description="Important features/specs to include when relevant")
    material: Optional[str] = Field(None, max_length=80)
    size: Optional[str] = Field(None, max_length=60)
    color: Optional[str] = Field(None, max_length=60)
    target_buyer: Optional[str] = Field(None, max_length=120, description="Target buyer/search intent")


class ProfitCalculatorRequest(BaseModel):
    selling_price: float = Field(..., gt=0, le=1000000)
    supplier_cost: float = Field(..., ge=0, le=1000000)
    shipping_cost: float = Field(0.0, ge=0, le=100000)
    buyer_paid_shipping: float = Field(0.0, ge=0, le=100000)
    ebay_fvf_percent: float = Field(13.6, ge=0, le=50)
    per_order_fee: Optional[float] = Field(None, ge=0, le=50)
    payment_processing_percent: float = Field(0.0, ge=0, le=20)
    payment_fixed_fee: float = Field(0.0, ge=0, le=50)
    advertising_percent: float = Field(0.0, ge=0, le=50)
    additional_expenses: float = Field(0.0, ge=0, le=100000)
    buyer_sales_tax_percent: float = Field(0.0, ge=0, le=25)
    international_fee_enabled: bool = Field(False)
    store_subscriber: bool = Field(False)


class SettingsUpdateRequest(BaseModel):
    theme_preference: Optional[str] = Field(None)
    fee_settings: Optional[Dict[str, Any]] = Field(None)

    @validator("theme_preference")
    def validate_theme(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in {"dark", "light"}:
            raise ValueError("Theme must be 'dark' or 'light'.")
        return v


class SubscriptionChangeRequest(BaseModel):
    plan_code: str = Field(..., description="free_trial, starter, professional, business")


class ExportRequest(BaseModel):
    session_id: Optional[str] = None
    products: Optional[List[Dict[str, Any]]] = None
    format: str = Field("csv", description="csv or xlsx")
    filename_prefix: str = Field("market_lens_research")


class ProductHunterSearchRequest(BaseModel):
    """Product Hunter search: keyword OR category_id is required (validated in router)."""

    query: Optional[str] = Field(None, max_length=200, description="Keyword search (Browse API q)")
    category_id: Optional[str] = Field(None, max_length=32, description="eBay category ID (Browse API category_ids)")
    seller_username: Optional[str] = Field(None, max_length=128, description="Competitor seller username filter")
    marketplace: str = Field("US", description="US, UK, AU, DE or CA")
    min_price: Optional[float] = Field(None, ge=0)
    max_price: Optional[float] = Field(None, ge=0)
    condition: Optional[str] = Field(None, description="NEW, USED or ALL")
    limit: int = Field(50, ge=1, le=200)
    offset: int = Field(0, ge=0, le=10000)


class ProductHunterWatchlistRequest(BaseModel):
    ebay_item_id: str = Field(..., min_length=3, max_length=128)
    title: str = Field(..., min_length=1, max_length=500)
    image_url: Optional[str] = Field(None, max_length=2000)
    item_url: Optional[str] = Field(None, max_length=2000)
    price: Optional[float] = Field(None, ge=0)
    currency: Optional[str] = Field(None, max_length=8)
    seller: Optional[str] = Field(None, max_length=256)
    sold_qty: Optional[int] = Field(None, ge=0)
    notes: str = Field("", max_length=1000)


class ProductHunterDraftRequest(BaseModel):
    """Import-as-draft payload: title/image/price only. Never auto-publishes."""

    title: str = Field(..., min_length=1, max_length=500)
    image_url: Optional[str] = Field(None, max_length=2000)
    price: Optional[float] = Field(None, ge=0)
    currency: Optional[str] = Field(None, max_length=8)

