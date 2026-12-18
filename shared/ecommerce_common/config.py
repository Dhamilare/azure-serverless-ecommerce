import os
from functools import lru_cache
from pydantic import BaseModel


class Settings(BaseModel):
    service_name: str = os.getenv("SERVICE_NAME", "ecommerce-service")
    environment: str = os.getenv("ENVIRONMENT", "development")

    # Google OIDC Identity
    google_client_id: str = os.getenv("GOOGLE_CLIENT_ID", "")
    admin_emails: list[str] = [
        e.strip().lower()
        for e in os.getenv("ADMIN_EMAILS", "").split(",")
        if e.strip()
    ]

    # Azure Cosmos DB (Serverless)
    cosmos_endpoint: str = os.getenv("COSMOS_ENDPOINT", "")
    cosmos_key: str = os.getenv("COSMOS_KEY", "")
    cosmos_database: str = os.getenv("COSMOS_DATABASE", "ecommerce_db")

    # Azure Service Bus
    service_bus_conn_str: str = os.getenv("ServiceBusConnection", "")
    order_events_topic: str = os.getenv("ORDER_EVENTS_TOPIC", "order-events")
    payment_events_topic: str = os.getenv("PAYMENT_EVENTS_TOPIC", "payment-events")
    local_mock_bus: bool = os.getenv("LOCAL_MOCK_BUS", "false").lower() == "true"

    # Paystack
    paystack_secret_key: str = os.getenv("PAYSTACK_SECRET_KEY", "")
    paystack_base_url: str = os.getenv("PAYSTACK_BASE_URL", "https://api.paystack.co")
    paystack_callback_url: str = os.getenv(
        "PAYSTACK_CALLBACK_URL", "http://localhost:5500/index.html"
    )

    # Microsoft Graph (Entra ID App + Exchange Online Single-Mailbox RBAC)
    entra_tenant_id: str = os.getenv("ENTRA_TENANT_ID", "")
    entra_client_id: str = os.getenv("ENTRA_CLIENT_ID", "")
    entra_client_secret: str = os.getenv("ENTRA_CLIENT_SECRET", "")
    graph_sender_email: str = os.getenv("GRAPH_SENDER_EMAIL", "")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()