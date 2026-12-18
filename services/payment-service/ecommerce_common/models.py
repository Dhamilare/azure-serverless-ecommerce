from datetime import datetime, timezone
from enum import Enum
from typing import Any
from pydantic import BaseModel, Field


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class OrderStatus(str, Enum):
    PENDING_PAYMENT = "PENDING_PAYMENT"
    PAID = "PAID"
    PAYMENT_FAILED = "PAYMENT_FAILED"
    CANCELLED = "CANCELLED"
    FULFILLED = "FULFILLED"


class PaymentStatus(str, Enum):
    INITIALIZED = "INITIALIZED"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"


class AuthenticatedUser(BaseModel):
    sub: str
    email: str
    name: str
    picture: str | None = None
    role: str = "customer"
    permissions: list[str] = Field(default_factory=list)


class ProductCreate(BaseModel):
    sku: str = Field(..., min_length=3, max_length=64)
    name: str = Field(..., min_length=2, max_length=140)
    description: str = Field(..., min_length=4, max_length=1000)
    category: str = Field(..., min_length=2, max_length=64)
    price_kobo: int = Field(..., gt=0, description="Price in kobo (NGN * 100)")
    stock_qty: int = Field(..., ge=0)
    image_url: str = Field(
        default="https://images.unsplash.com/photo-1523275335684-37898b6baf30?w=600"
    )


class Product(ProductCreate):
    id: str
    active: bool = True
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)


class OrderItemRequest(BaseModel):
    product_id: str
    quantity: int = Field(..., gt=0, le=50)


class CreateOrderRequest(BaseModel):
    items: list[OrderItemRequest] = Field(..., min_length=1)
    shipping_address: str = Field(..., min_length=5, max_length=300)


class OrderItem(BaseModel):
    product_id: str
    sku: str
    name: str
    unit_price_kobo: int
    quantity: int
    line_total_kobo: int


class Order(BaseModel):
    id: str
    customer_id: str  # Google 'sub' -> Cosmos DB Partition Key
    customer_email: str
    customer_name: str
    items: list[OrderItem]
    total_kobo: int
    currency: str = "NGN"
    status: OrderStatus = OrderStatus.PENDING_PAYMENT
    shipping_address: str
    payment_reference: str | None = None
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)


class InitializePaymentRequest(BaseModel):
    order_id: str
    callback_url: str | None = None


class EventEnvelope(BaseModel):
    event_id: str
    event_type: str
    source: str
    correlation_id: str
    occurred_at: str = Field(default_factory=utc_now_iso)
    data: dict[str, Any]