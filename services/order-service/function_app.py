import json
import uuid
import azure.functions as func
from azure.cosmos import exceptions
from pydantic import ValidationError

from ecommerce_common.auth import AuthError, verify_google_bearer_token
from ecommerce_common.config import get_settings
from ecommerce_common.db import get_container, try_mark_event_processed
from ecommerce_common.events import publish_domain_event
from ecommerce_common.logging import extract_correlation_id, get_logger
from ecommerce_common.models import (
    CreateOrderRequest,
    EventEnvelope,
    Order,
    OrderItem,
    OrderStatus,
    utc_now_iso,
)
from ecommerce_common.responses import json_response, problem_response

app = func.FunctionApp(http_auth_level=func.AuthLevel.ANONYMOUS)
logger = get_logger("order-service")


@app.route(route="v1/health", methods=["GET"])
def health(req: func.HttpRequest) -> func.HttpResponse:
    return json_response({"service": "order-service", "status": "healthy"})


@app.route(route="v1/auth/me", methods=["GET"])
def get_digital_pass(req: func.HttpRequest) -> func.HttpResponse:
    """
    Validates Google OIDC ID Token, registers/updates the customer in Cosmos DB,
    and returns the verified Digital Pass claims & permissions.
    """
    cid = extract_correlation_id(dict(req.headers))
    try:
        user = verify_google_bearer_token(req)
    except AuthError as ae:
        return problem_response(ae.status_code, "Authentication Error", ae.message, ae.code, cid)

    users_container = get_container("users")
    profile = {
        "id": user.sub,
        "email": user.email,
        "name": user.name,
        "picture": user.picture,
        "role": user.role,
        "permissions": user.permissions,
        "last_login_at": utc_now_iso(),
    }
    users_container.upsert_item(body=profile)

    return json_response(
        {
            "digital_pass": {
                "provider": "Google OIDC",
                "subject": user.sub,
                "email": user.email,
                "name": user.name,
                "picture": user.picture,
                "role": user.role,
                "permissions": user.permissions,
                "partition_scope": f"customer_id == '{user.sub}'",
            }
        },
        correlation_id=cid,
    )


@app.route(route="v1/orders", methods=["POST"])
def create_order(req: func.HttpRequest) -> func.HttpResponse:
    cid = extract_correlation_id(dict(req.headers))
    settings = get_settings()

    try:
        user = verify_google_bearer_token(req)
        payload = CreateOrderRequest.model_validate(req.get_json())
    except AuthError as ae:
        return problem_response(ae.status_code, "Authentication Error", ae.message, ae.code, cid)
    except (ValueError, ValidationError) as ve:
        return problem_response(400, "Invalid Order Request", str(ve), "validation_error", cid)

    products_container = get_container("products")
    order_items: list[OrderItem] = []
    total_kobo = 0

    for req_item in payload.items:
        try:
            product = products_container.read_item(
                item=req_item.product_id, partition_key=req_item.product_id
            )
        except exceptions.CosmosResourceNotFoundError:
            return problem_response(
                404,
                "Product Not Found",
                f"Product '{req_item.product_id}' does not exist.",
                "product_not_found",
                cid,
            )

        if int(product.get("stock_qty", 0)) < req_item.quantity:
            return problem_response(
                409,
                "Insufficient Stock",
                f"Only {product.get('stock_qty', 0)} units left for '{product['name']}'.",
                "insufficient_stock",
                cid,
            )

        unit_price = int(product["price_kobo"])
        line_total = unit_price * req_item.quantity
        total_kobo += line_total
        order_items.append(
            OrderItem(
                product_id=product["id"],
                sku=product["sku"],
                name=product["name"],
                unit_price_kobo=unit_price,
                quantity=req_item.quantity,
                line_total_kobo=line_total,
            )
        )

    order = Order(
        id=f"ORD-{uuid.uuid4().hex[:10].upper()}",
        customer_id=user.sub,
        customer_email=user.email,
        customer_name=user.name,
        items=order_items,
        total_kobo=total_kobo,
        shipping_address=payload.shipping_address,
    )

    orders_container = get_container("orders")
    saved_order = orders_container.create_item(body=order.model_dump())

    publish_domain_event(
        topic_name=settings.order_events_topic,
        event_type="OrderCreated",
        source="order-service",
        correlation_id=cid,
        data=saved_order,
    )

    logger.info(f"Created order {order.id} for {user.email}", extra={"correlation_id": cid})
    return json_response(saved_order, status_code=201, correlation_id=cid)


@app.route(route="v1/orders", methods=["GET"])
def list_my_orders(req: func.HttpRequest) -> func.HttpResponse:
    """
    Returns ONLY orders belonging to the authenticated Google user (single-partition query).
    Admins may pass ?scope=all to inspect all orders.
    """
    cid = extract_correlation_id(dict(req.headers))
    try:
        user = verify_google_bearer_token(req)
    except AuthError as ae:
        return problem_response(ae.status_code, "Authentication Error", ae.message, ae.code, cid)

    orders_container = get_container("orders")
    scope_all = req.params.get("scope") == "all" and user.role == "admin"

    if scope_all:
        orders = list(
            orders_container.query_items(
                query="SELECT * FROM c ORDER BY c.created_at DESC",
                enable_cross_partition_query=True,
            )
        )
    else:
        orders = list(
            orders_container.query_items(
                query="SELECT * FROM c WHERE c.customer_id = @sub ORDER BY c.created_at DESC",
                parameters=[{"name": "@sub", "value": user.sub}],
                partition_key=user.sub,
            )
        )

    return json_response({"items": orders, "count": len(orders)}, correlation_id=cid)


@app.route(route="v1/orders/{order_id}", methods=["GET"])
def get_order_by_id(req: func.HttpRequest) -> func.HttpResponse:
    cid = extract_correlation_id(dict(req.headers))
    order_id = req.route_params.get("order_id")
    try:
        user = verify_google_bearer_token(req)
    except AuthError as ae:
        return problem_response(ae.status_code, "Authentication Error", ae.message, ae.code, cid)

    orders_container = get_container("orders")
    try:
        order = orders_container.read_item(item=order_id, partition_key=user.sub)
        return json_response(order, correlation_id=cid)
    except exceptions.CosmosResourceNotFoundError:
        if user.role == "admin":
            results = list(
                orders_container.query_items(
                    query="SELECT * FROM c WHERE c.id = @oid",
                    parameters=[{"name": "@oid", "value": order_id}],
                    enable_cross_partition_query=True,
                )
            )
            if results:
                return json_response(results[0], correlation_id=cid)
        return problem_response(
            404,
            "Order Not Found",
            f"Order '{order_id}' was not found for your account.",
            "order_not_found",
            cid,
        )


@app.service_bus_topic_trigger(
    arg_name="msg",
    topic_name="payment-events",
    subscription_name="order-service-sub",
    connection="ServiceBusConnection",
)
def handle_payment_events(msg: func.ServiceBusMessage) -> None:
    raw = json.loads(msg.get_body().decode("utf-8"))
    envelope = EventEnvelope.model_validate(raw)

    if not try_mark_event_processed(envelope.event_id, "order-service"):
        return

    order_id = envelope.data["order_id"]
    customer_id = envelope.data["customer_id"]
    reference = envelope.data.get("reference")
    orders_container = get_container("orders")

    try:
        order = orders_container.read_item(item=order_id, partition_key=customer_id)
    except exceptions.CosmosResourceNotFoundError:
        logger.error(f"Order {order_id} not found for payment event", extra={"correlation_id": envelope.correlation_id})
        return

    if envelope.event_type == "PaymentSucceeded":
        order["status"] = OrderStatus.PAID.value
        order["payment_reference"] = reference
    elif envelope.event_type == "PaymentFailed":
        order["status"] = OrderStatus.PAYMENT_FAILED.value
        order["payment_reference"] = reference
    else:
        return

    order["updated_at"] = utc_now_iso()
    orders_container.replace_item(item=order_id, body=order)
    logger.info(
        f"Order {order_id} transitioned to {order['status']}",
        extra={"correlation_id": envelope.correlation_id},
    )