import hashlib
import hmac
import json
import uuid
import azure.functions as func
import httpx
from azure.cosmos import exceptions
from pydantic import ValidationError

from ecommerce_common.auth import AuthError, verify_google_bearer_token
from ecommerce_common.config import get_settings
from ecommerce_common.db import get_container, try_mark_event_processed
from ecommerce_common.events import publish_domain_event
from ecommerce_common.logging import extract_correlation_id, get_logger
from ecommerce_common.models import (
    InitializePaymentRequest,
    OrderStatus,
    PaymentStatus,
    utc_now_iso,
)
from ecommerce_common.responses import json_response, problem_response

app = func.FunctionApp(http_auth_level=func.AuthLevel.ANONYMOUS)
logger = get_logger("payment-service")


def _paystack_headers(secret_key: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {secret_key}",
        "Content-Type": "application/json",
    }


def _finalize_successful_payment(
    reference: str,
    paystack_data: dict,
    correlation_id: str,
) -> dict:
    settings = get_settings()
    payments_container = get_container("payments")

    results = list(
        payments_container.query_items(
            query="SELECT * FROM c WHERE c.reference = @ref",
            parameters=[{"name": "@ref", "value": reference}],
            enable_cross_partition_query=True,
        )
    )
    if not results:
        raise LookupError(f"Payment reference '{reference}' not found in database.")

    payment = results[0]
    paid_kobo = int(paystack_data.get("amount", 0))
    if paid_kobo < int(payment["amount_kobo"]):
        raise ValueError("Paid amount is less than expected order total.")

    if payment["status"] == PaymentStatus.SUCCEEDED.value:
        return payment

    payment["status"] = PaymentStatus.SUCCEEDED.value
    payment["gateway_response"] = paystack_data.get("gateway_response", "Approved")
    payment["channel"] = paystack_data.get("channel")
    payment["paid_at"] = paystack_data.get("paid_at") or utc_now_iso()
    payment["updated_at"] = utc_now_iso()
    payments_container.replace_item(item=payment["id"], body=payment)

    # Emit event once (idempotent via reference-derived event_id)
    event_id = f"pay-success-{reference}"
    if try_mark_event_processed(event_id, "payment-publisher"):
        publish_domain_event(
            topic_name=settings.payment_events_topic,
            event_type="PaymentSucceeded",
            source="payment-service",
            correlation_id=correlation_id,
            event_id=event_id,
            data={
                "order_id": payment["order_id"],
                "customer_id": payment["customer_id"],
                "customer_email": payment["customer_email"],
                "customer_name": payment.get("customer_name", "Customer"),
                "amount_kobo": payment["amount_kobo"],
                "reference": reference,
                "channel": payment.get("channel"),
            },
        )
    return payment


@app.route(route="v1/health", methods=["GET"])
def health(req: func.HttpRequest) -> func.HttpResponse:
    return json_response({"service": "payment-service", "status": "healthy"})


@app.route(route="v1/payments/initialize", methods=["POST"])
def initialize_payment(req: func.HttpRequest) -> func.HttpResponse:
    cid = extract_correlation_id(dict(req.headers))
    settings = get_settings()

    try:
        user = verify_google_bearer_token(req)
        payload = InitializePaymentRequest.model_validate(req.get_json())
    except AuthError as ae:
        return problem_response(ae.status_code, "Authentication Error", ae.message, ae.code, cid)
    except (ValueError, ValidationError) as ve:
        return problem_response(400, "Invalid Payment Request", str(ve), "validation_error", cid)

    orders_container = get_container("orders")
    try:
        order = orders_container.read_item(item=payload.order_id, partition_key=user.sub)
    except exceptions.CosmosResourceNotFoundError:
        return problem_response(404, "Order Not Found", "Order not found for your account.", "order_not_found", cid)

    if order["status"] == OrderStatus.PAID.value:
        return problem_response(409, "Order Already Paid", "This order has already been paid.", "already_paid", cid)

    reference = f"PSK-{order['id']}-{uuid.uuid4().hex[:6].upper()}"
    amount_kobo = int(order["total_kobo"])

    paystack_payload = {
        "email": user.email,
        "amount": amount_kobo,
        "currency": "NGN",
        "reference": reference,
        "callback_url": payload.callback_url or settings.paystack_callback_url,
        "metadata": {
            "order_id": order["id"],
            "customer_id": user.sub,
            "correlation_id": cid,
        },
    }

    with httpx.Client(timeout=15.0) as client:
        resp = client.post(
            f"{settings.paystack_base_url}/transaction/initialize",
            headers=_paystack_headers(settings.paystack_secret_key),
            json=paystack_payload,
        )

    if resp.status_code >= 400:
        return problem_response(502, "Paystack Initialization Failed", resp.text, "paystack_error", cid)

    ps_json = resp.json()
    ps_data = ps_json.get("data", {})

    payments_container = get_container("payments")
    payment_record = {
        "id": f"pay-{uuid.uuid4().hex[:10]}",
        "order_id": order["id"],
        "customer_id": user.sub,
        "customer_email": user.email,
        "customer_name": user.name,
        "reference": reference,
        "amount_kobo": amount_kobo,
        "currency": "NGN",
        "status": PaymentStatus.INITIALIZED.value,
        "authorization_url": ps_data.get("authorization_url"),
        "access_code": ps_data.get("access_code"),
        "created_at": utc_now_iso(),
        "updated_at": utc_now_iso(),
    }
    payments_container.create_item(body=payment_record)

    return json_response(
        {
            "reference": reference,
            "authorization_url": ps_data.get("authorization_url"),
            "access_code": ps_data.get("access_code"),
            "amount_kobo": amount_kobo,
        },
        status_code=201,
        correlation_id=cid,
    )


@app.route(route="v1/payments/verify/{reference}", methods=["GET"])
def verify_payment(req: func.HttpRequest) -> func.HttpResponse:
    cid = extract_correlation_id(dict(req.headers))
    settings = get_settings()
    reference = req.route_params.get("reference")

    try:
        verify_google_bearer_token(req)
    except AuthError as ae:
        return problem_response(ae.status_code, "Authentication Error", ae.message, ae.code, cid)

    with httpx.Client(timeout=15.0) as client:
        resp = client.get(
            f"{settings.paystack_base_url}/transaction/verify/{reference}",
            headers=_paystack_headers(settings.paystack_secret_key),
        )

    if resp.status_code >= 400:
        return problem_response(502, "Paystack Verify Failed", resp.text, "paystack_verify_error", cid)

    ps_data = resp.json().get("data", {})
    if ps_data.get("status") != "success":
        return json_response(
            {"reference": reference, "status": ps_data.get("status"), "verified": False},
            correlation_id=cid,
        )

    try:
        payment = _finalize_successful_payment(reference, ps_data, cid)
    except (LookupError, ValueError) as err:
        return problem_response(400, "Verification Error", str(err), "verification_failed", cid)

    return json_response({"verified": True, "payment": payment}, correlation_id=cid)


@app.route(route="v1/payments/webhook", methods=["POST"])
def paystack_webhook(req: func.HttpRequest) -> func.HttpResponse:
    """
    Paystack Webhook Endpoint:
    1. Reads raw request body bytes.
    2. Validates HMAC-SHA512 signature from 'x-paystack-signature'.
    3. Finalizes payment & publishes PaymentSucceeded to Azure Service Bus.
    """
    cid = extract_correlation_id(dict(req.headers))
    settings = get_settings()
    raw_body = req.get_body()
    signature = req.headers.get("x-paystack-signature") or req.headers.get("X-Paystack-Signature") or ""

    expected_sig = hmac.new(
        settings.paystack_secret_key.encode("utf-8"),
        raw_body,
        hashlib.sha512,
    ).hexdigest()

    if not signature or not hmac.compare_digest(expected_sig, signature):
        logger.warning("Rejected Paystack webhook with invalid HMAC signature", extra={"correlation_id": cid})
        return problem_response(401, "Invalid Webhook Signature", "HMAC mismatch.", "invalid_signature", cid)

    payload = json.loads(raw_body.decode("utf-8"))
    event_name = payload.get("event")
    data = payload.get("data", {})

    if event_name == "charge.success" and data.get("status") == "success":
        reference = data.get("reference")
        try:
            _finalize_successful_payment(reference, data, cid)
        except Exception as exc:
            logger.error(f"Webhook processing failed: {exc}", extra={"correlation_id": cid})
            return problem_response(500, "Webhook Processing Error", str(exc), "webhook_error", cid)

    return json_response({"received": True}, status_code=200, correlation_id=cid)