import json
import uuid
import azure.functions as func
import httpx
from azure.identity import ClientSecretCredential
from pydantic import BaseModel, EmailStr

from ecommerce_common.auth import AuthError, verify_google_bearer_token
from ecommerce_common.config import get_settings
from ecommerce_common.db import get_container, try_mark_event_processed
from ecommerce_common.logging import extract_correlation_id, get_logger
from ecommerce_common.models import EventEnvelope, utc_now_iso
from ecommerce_common.responses import json_response, problem_response

app = func.FunctionApp(http_auth_level=func.AuthLevel.ANONYMOUS)
logger = get_logger("notification-service")


class TestEmailRequest(BaseModel):
    recipient_email: str | None = None
    subject: str = "Enterprise Serverless E-Commerce — Graph Notification Test"


def _send_graph_email(
    recipient_email: str,
    subject: str,
    html_body: str,
    correlation_id: str,
) -> dict:
    """
    Sends email via Microsoft Graph using an Entra ID App Registration whose
    Mail.Send capability is scoped to a single mailbox in Exchange Online RBAC.
    """
    settings = get_settings()
    if not all([settings.entra_tenant_id, settings.entra_client_id, settings.entra_client_secret, settings.graph_sender_email]):
        raise RuntimeError("Entra ID / GRAPH_SENDER_EMAIL configuration is incomplete.")

    credential = ClientSecretCredential(
        tenant_id=settings.entra_tenant_id,
        client_id=settings.entra_client_id,
        client_secret=settings.entra_client_secret,
    )
    access_token = credential.get_token("https://graph.microsoft.com/.default").token

    graph_url = f"https://graph.microsoft.com/v1.0/users/{settings.graph_sender_email}/sendMail"
    payload = {
        "message": {
            "subject": subject,
            "body": {"contentType": "HTML", "content": html_body},
            "toRecipients": [{"emailAddress": {"address": recipient_email}}],
        },
        "saveToSentItems": True,
    }

    with httpx.Client(timeout=15.0) as client:
        resp = client.post(
            graph_url,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            },
            json=payload,
        )

    status = "SENT" if resp.status_code == 202 else "FAILED"
    log_entry = {
        "id": f"notif-{uuid.uuid4().hex[:10]}",
        "sender": settings.graph_sender_email,
        "recipient": recipient_email,
        "subject": subject,
        "status": status,
        "http_status": resp.status_code,
        "error": None if resp.status_code == 202 else resp.text,
        "correlation_id": correlation_id,
        "created_at": utc_now_iso(),
    }
    get_container("notification_logs").create_item(body=log_entry)

    if resp.status_code != 202:
        raise RuntimeError(f"Graph sendMail failed ({resp.status_code}): {resp.text}")

    logger.info(f"Sent Graph email to {recipient_email}", extra={"correlation_id": correlation_id})
    return log_entry


def _format_ngn(kobo: int) -> str:
    return f"₦{kobo / 100:,.2f}"


@app.route(route="v1/health", methods=["GET"])
def health(req: func.HttpRequest) -> func.HttpResponse:
    return json_response({"service": "notification-service", "status": "healthy"})


@app.route(route="v1/notifications/test", methods=["POST"])
def send_test_notification(req: func.HttpRequest) -> func.HttpResponse:
    cid = extract_correlation_id(dict(req.headers))
    try:
        user = verify_google_bearer_token(req)
        body = req.get_json() if req.get_body() else {}
        parsed = TestEmailRequest.model_validate(body)
    except AuthError as ae:
        return problem_response(ae.status_code, "Authentication Error", ae.message, ae.code, cid)
    except Exception as exc:
        return problem_response(400, "Invalid Request", str(exc), "validation_error", cid)

    target = parsed.recipient_email or user.email
    html = f"""
    <div style="font-family:Arial,sans-serif;max-width:600px;margin:auto;padding:24px;border:1px solid #e2e8f0;border-radius:12px;">
      <h2 style="color:#0f172a;">Microsoft Graph Single-Mailbox Test</h2>
      <p>Hello <strong>{user.name}</strong>,</p>
      <p>This test email was dispatched by the <code>notification-service</code> Azure Function via Microsoft Graph <code>Mail.Send</code> (RBAC-restricted sender).</p>
      <p style="font-size:12px;color:#64748b;">Correlation ID: {cid}</p>
    </div>
    """
    try:
        result = _send_graph_email(target, parsed.subject, html, cid)
        return json_response(result, status_code=202, correlation_id=cid)
    except Exception as exc:
        return problem_response(502, "Email Dispatch Failed", str(exc), "graph_send_error", cid)


@app.route(route="v1/notifications/logs", methods=["GET"])
def list_notification_logs(req: func.HttpRequest) -> func.HttpResponse:
    cid = extract_correlation_id(dict(req.headers))
    try:
        user = verify_google_bearer_token(req)
    except AuthError as ae:
        return problem_response(ae.status_code, "Authentication Error", ae.message, ae.code, cid)

    container = get_container("notification_logs")
    if user.role == "admin":
        logs = list(
            container.query_items(
                query="SELECT TOP 30 * FROM c ORDER BY c.created_at DESC",
                enable_cross_partition_query=True,
            )
        )
    else:
        logs = list(
            container.query_items(
                query="SELECT TOP 30 * FROM c WHERE c.recipient = @email ORDER BY c.created_at DESC",
                parameters=[{"name": "@email", "value": user.email}],
                enable_cross_partition_query=True,
            )
        )
    return json_response({"items": logs, "count": len(logs)}, correlation_id=cid)


@app.service_bus_topic_trigger(
    arg_name="msg",
    topic_name="payment-events",
    subscription_name="notification-service-sub",
    connection="ServiceBusConnection",
)
def handle_payment_notifications(msg: func.ServiceBusMessage) -> None:
    raw = json.loads(msg.get_body().decode("utf-8"))
    envelope = EventEnvelope.model_validate(raw)

    if not try_mark_event_processed(envelope.event_id, "notification-service"):
        return

    if envelope.event_type != "PaymentSucceeded":
        return

    data = envelope.data
    html = f"""
    <div style="font-family:Arial,sans-serif;max-width:600px;margin:auto;padding:24px;border:1px solid #e2e8f0;border-radius:12px;">
      <h2 style="color:#059669;">Payment Confirmed — Order {data['order_id']}</h2>
      <p>Hi <strong>{data.get('customer_name', 'Customer')}</strong>,</p>
      <p>We received your Paystack payment of <strong>{_format_ngn(int(data['amount_kobo']))}</strong>.</p>
      <ul>
        <li><strong>Order ID:</strong> {data['order_id']}</li>
        <li><strong>Paystack Reference:</strong> {data['reference']}</li>
        <li><strong>Channel:</strong> {data.get('channel') or 'Paystack'}</li>
      </ul>
      <p>You can view your order anytime using your Google Digital Pass in the storefront.</p>
    </div>
    """
    _send_graph_email(
        recipient_email=data["customer_email"],
        subject=f"Receipt for Order {data['order_id']} ({_format_ngn(int(data['amount_kobo']))})",
        html_body=html,
        correlation_id=envelope.correlation_id,
    )


@app.service_bus_topic_trigger(
    arg_name="msg",
    topic_name="order-events",
    subscription_name="notification-service-sub",
    connection="ServiceBusConnection",
)
def handle_order_notifications(msg: func.ServiceBusMessage) -> None:
    raw = json.loads(msg.get_body().decode("utf-8"))
    envelope = EventEnvelope.model_validate(raw)

    if not try_mark_event_processed(envelope.event_id, "notification-service"):
        return

    if envelope.event_type != "OrderCreated":
        return

    data = envelope.data
    rows = "".join(
        f"<li>{item['name']} × {item['quantity']} — {_format_ngn(int(item['line_total_kobo']))}</li>"
        for item in data.get("items", [])
    )
    html = f"""
    <div style="font-family:Arial,sans-serif;max-width:600px;margin:auto;padding:24px;border:1px solid #e2e8f0;border-radius:12px;">
      <h2 style="color:#4f46e5;">Order Received — {data['id']}</h2>
      <p>Hi <strong>{data['customer_name']}</strong>, your order is awaiting Paystack payment.</p>
      <ul>{rows}</ul>
      <p><strong>Total: {_format_ngn(int(data['total_kobo']))}</strong></p>
    </div>
    """
    _send_graph_email(
        recipient_email=data["customer_email"],
        subject=f"Order Created: {data['id']} (Pending Payment)",
        html_body=html,
        correlation_id=envelope.correlation_id,
    )