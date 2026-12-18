from functools import lru_cache
from azure.cosmos import CosmosClient, PartitionKey, exceptions
from .config import get_settings
from .models import utc_now_iso


CONTAINER_SPECS = {
    "products": "/id",
    "users": "/id",
    "orders": "/customer_id",       # Single-partition customer order queries
    "payments": "/order_id",
    "notification_logs": "/id",
    "processed_events": "/id",      # Idempotency inbox
}


@lru_cache(maxsize=1)
def get_cosmos_client() -> CosmosClient:
    settings = get_settings()
    if not settings.cosmos_endpoint or not settings.cosmos_key:
        raise RuntimeError("COSMOS_ENDPOINT and COSMOS_KEY must be configured.")
    return CosmosClient(settings.cosmos_endpoint, credential=settings.cosmos_key)


def get_container(name: str):
    settings = get_settings()
    client = get_cosmos_client()
    db = client.create_database_if_not_exists(id=settings.cosmos_database)
    pk_path = CONTAINER_SPECS[name]
    return db.create_container_if_not_exists(
        id=name,
        partition_key=PartitionKey(path=pk_path),
    )


def try_mark_event_processed(event_id: str, consumer_name: str) -> bool:
    """
    Idempotency Inbox Pattern:
    Returns True if this is the first time `consumer_name` sees `event_id`.
    Returns False if already processed (safe to skip duplicate Service Bus / Webhook deliveries).
    """
    inbox = get_container("processed_events")
    record_id = f"{consumer_name}:{event_id}"
    try:
        inbox.create_item(
            body={
                "id": record_id,
                "event_id": event_id,
                "consumer": consumer_name,
                "processed_at": utc_now_iso(),
            }
        )
        return True
    except exceptions.CosmosResourceExistsError:
        return False