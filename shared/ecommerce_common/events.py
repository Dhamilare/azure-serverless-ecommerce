import uuid
from azure.servicebus import ServiceBusClient, ServiceBusMessage
from .config import get_settings
from .logging import get_logger
from .models import EventEnvelope

logger = get_logger("ecommerce.events")


def publish_domain_event(
    topic_name: str,
    event_type: str,
    source: str,
    correlation_id: str,
    data: dict,
    event_id: str | None = None,
) -> EventEnvelope:
    settings = get_settings()
    envelope = EventEnvelope(
        event_id=event_id or str(uuid.uuid4()),
        event_type=event_type,
        source=source,
        correlation_id=correlation_id,
        data=data,
    )

    if settings.local_mock_bus or not settings.service_bus_conn_str:
        logger.warning(
            f"[LOCAL_MOCK_BUS] Simulated publish to topic '{topic_name}': {event_type}",
            extra={"correlation_id": correlation_id, "extra_data": envelope.model_dump()},
        )
        return envelope

    with ServiceBusClient.from_connection_string(settings.service_bus_conn_str) as sb_client:
        with sb_client.get_topic_sender(topic_name=topic_name) as sender:
            msg = ServiceBusMessage(
                body=envelope.model_dump_json(),
                content_type="application/json",
                correlation_id=correlation_id,
                subject=event_type,
                message_id=envelope.event_id,
            )
            sender.send_messages(msg)

    logger.info(
        f"Published event '{event_type}' to topic '{topic_name}'",
        extra={"correlation_id": correlation_id, "extra_data": {"event_id": envelope.event_id}},
    )
    return envelope