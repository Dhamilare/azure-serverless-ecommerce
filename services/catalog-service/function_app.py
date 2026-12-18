import json
import uuid
import azure.functions as func
from azure.cosmos import exceptions
from pydantic import ValidationError

from ecommerce_common.auth import AuthError, require_admin, verify_google_bearer_token
from ecommerce_common.db import get_container, try_mark_event_processed
from ecommerce_common.logging import extract_correlation_id, get_logger
from ecommerce_common.models import EventEnvelope, Product, ProductCreate, utc_now_iso
from ecommerce_common.responses import json_response, problem_response

app = func.FunctionApp(http_auth_level=func.AuthLevel.ANONYMOUS)
logger = get_logger("catalog-service")

DEMO_PRODUCTS = [
    {
        "id": "prod-macbook-m3",
        "sku": "APL-MBP-M3",
        "name": "MacBook Pro 14\" M3 Pro",
        "description": "18GB Unified Memory, 512GB SSD, Liquid Retina XDR Display.",
        "category": "Laptops",
        "price_kobo": 245000000,
        "stock_qty": 15,
        "image_url": "https://images.unsplash.com/photo-1517336714731-489689fd1ca8?w=700",
    },
    {
        "id": "prod-sony-xm5",
        "sku": "SNY-WH1000-XM5",
        "name": "Sony WH-1000XM5 Wireless ANC",
        "description": "Industry-leading noise canceling headphones with 30-hour battery.",
        "category": "Audio",
        "price_kobo": 48500000,
        "stock_qty": 40,
        "image_url": "https://images.unsplash.com/photo-1618366712010-f4ae9c647dcb?w=700",
    },
    {
        "id": "prod-keychron-q1",
        "sku": "KYC-Q1-PRO",
        "name": "Keychron Q1 Pro Mechanical Keyboard",
        "description": "CNC Aluminum Wireless QMK/VIA Custom Mechanical Keyboard.",
        "category": "Accessories",
        "price_kobo": 29500000,
        "stock_qty": 25,
        "image_url": "https://images.unsplash.com/photo-1595225476474-87563907a212?w=700",
    },
    {
        "id": "prod-lg-ultragear",
        "sku": "LG-34-OLED",
        "name": "LG UltraGear 34\" Curved OLED",
        "description": "240Hz WQHD Gaming & Creator Monitor with 0.03ms response.",
        "category": "Monitors",
        "price_kobo": 135000000,
        "stock_qty": 10,
        "image_url": "https://images.unsplash.com/photo-1527443224154-c4a3942d3acf?w=700",
    },
]


@app.route(route="v1/health", methods=["GET"])
def health(req: func.HttpRequest) -> func.HttpResponse:
    return json_response({"service": "catalog-service", "status": "healthy"})


@app.route(route="v1/products", methods=["GET"])
def list_products(req: func.HttpRequest) -> func.HttpResponse:
    cid = extract_correlation_id(dict(req.headers))
    category = req.params.get("category")
    search = (req.params.get("q") or "").strip().lower()

    container = get_container("products")
    if category and category.lower() != "all":
        query = "SELECT * FROM c WHERE c.active = true AND LOWER(c.category) = @cat"
        params = [{"name": "@cat", "value": category.lower()}]
    else:
        query = "SELECT * FROM c WHERE c.active = true"
        params = []

    items = list(
        container.query_items(query=query, parameters=params, enable_cross_partition_query=True)
    )
    if search:
        items = [
            p for p in items
            if search in p.get("name", "").lower() or search in p.get("description", "").lower()
        ]

    return json_response({"items": items, "count": len(items)}, correlation_id=cid)


@app.route(route="v1/products/{product_id}", methods=["GET"])
def get_product(req: func.HttpRequest) -> func.HttpResponse:
    cid = extract_correlation_id(dict(req.headers))
    product_id = req.route_params.get("product_id")
    container = get_container("products")

    try:
        item = container.read_item(item=product_id, partition_key=product_id)
        return json_response(item, correlation_id=cid)
    except exceptions.CosmosResourceNotFoundError:
        return problem_response(404, "Product Not Found", f"Product '{product_id}' does not exist.", "product_not_found", cid)


@app.route(route="v1/products", methods=["POST"])
def create_product(req: func.HttpRequest) -> func.HttpResponse:
    cid = extract_correlation_id(dict(req.headers))
    try:
        user = verify_google_bearer_token(req)
        require_admin(user)
        payload = ProductCreate.model_validate(req.get_json())
    except AuthError as ae:
        return problem_response(ae.status_code, "Authentication/Authorization Error", ae.message, ae.code, cid)
    except (ValueError, ValidationError) as ve:
        return problem_response(400, "Invalid Product Payload", str(ve), "validation_error", cid)

    product = Product(id=f"prod-{uuid.uuid4().hex[:8]}", **payload.model_dump())
    container = get_container("products")
    created = container.create_item(body=product.model_dump())
    logger.info(f"Admin {user.email} created product {product.id}", extra={"correlation_id": cid})
    return json_response(created, status_code=201, correlation_id=cid)


@app.route(route="v1/products/seed", methods=["POST"])
def seed_products(req: func.HttpRequest) -> func.HttpResponse:
    """Seeds demo products idempotently for UI & API testing."""
    cid = extract_correlation_id(dict(req.headers))
    try:
        user = verify_google_bearer_token(req)
    except AuthError as ae:
        return problem_response(ae.status_code, "Authentication Error", ae.message, ae.code, cid)

    container = get_container("products")
    seeded = []
    for raw in DEMO_PRODUCTS:
        product = Product(**raw)
        item = container.upsert_item(body=product.model_dump())
        seeded.append(item)

    logger.info(f"Catalog seeded by {user.email}", extra={"correlation_id": cid})
    return json_response({"seeded_count": len(seeded), "items": seeded}, status_code=201, correlation_id=cid)


@app.service_bus_topic_trigger(
    arg_name="msg",
    topic_name="order-events",
    subscription_name="catalog-service-sub",
    connection="ServiceBusConnection",
)
def handle_order_events(msg: func.ServiceBusMessage) -> None:
    """
    Event-driven inventory updates:
    - OrderCreated -> decrements available stock_qty
    - OrderPaymentFailed / OrderCancelled -> restores stock_qty
    """
    raw = json.loads(msg.get_body().decode("utf-8"))
    envelope = EventEnvelope.model_validate(raw)

    if not try_mark_event_processed(envelope.event_id, "catalog-service"):
        logger.info(f"Duplicate event skipped: {envelope.event_id}", extra={"correlation_id": envelope.correlation_id})
        return

    container = get_container("products")
    items = envelope.data.get("items", [])

    if envelope.event_type == "OrderCreated":
        delta_sign = -1
    elif envelope.event_type in ("OrderPaymentFailed", "OrderCancelled"):
        delta_sign = 1
    else:
        return

    for line in items:
        pid = line["product_id"]
        qty = int(line["quantity"])
        try:
            product = container.read_item(item=pid, partition_key=pid)
            product["stock_qty"] = max(0, int(product["stock_qty"]) + (delta_sign * qty))
            product["updated_at"] = utc_now_iso()
            container.replace_item(item=pid, body=product)
        except exceptions.CosmosResourceNotFoundError:
            logger.error(f"Product {pid} missing during stock update", extra={"correlation_id": envelope.correlation_id})