import json
from typing import Any
import azure.functions as func


def json_response(
    data: Any,
    status_code: int = 200,
    correlation_id: str | None = None,
) -> func.HttpResponse:
    headers = {"Content-Type": "application/json"}
    if correlation_id:
        headers["X-Correlation-Id"] = correlation_id
    return func.HttpResponse(
        body=json.dumps(data, default=str),
        status_code=status_code,
        headers=headers,
        mimetype="application/json",
    )


def problem_response(
    status_code: int,
    title: str,
    detail: str,
    error_code: str,
    correlation_id: str | None = None,
    instance: str | None = None,
) -> func.HttpResponse:
    """RFC 7807 Problem Details response for enterprise API consistency."""
    payload = {
        "type": f"https://api.ecommerce.local/errors/{error_code}",
        "title": title,
        "status": status_code,
        "detail": detail,
        "error_code": error_code,
        "correlation_id": correlation_id,
        "instance": instance,
    }
    return json_response(payload, status_code=status_code, correlation_id=correlation_id)