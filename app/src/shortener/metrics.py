"""Prometheus metrics: Rate, Errors and Duration for every endpoint."""

import time

from prometheus_client import Counter, Gauge, Histogram
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

REQUESTS = Counter(
    "http_requests_total",
    "Total HTTP requests",
    ["method", "route", "status"],
)

LATENCY = Histogram(
    "http_request_duration_seconds",
    "HTTP request latency in seconds",
    ["method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5),
)

LINKS_STORED = Gauge("shortener_links_stored", "Number of links currently stored")


class MetricsMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        start = time.perf_counter()
        response = await call_next(request)
        # Use the route template ("/{code}"), not the real path, or every code
        # becomes its own time series.
        route = request.scope.get("route")
        route_path = getattr(route, "path", "unmatched")
        if route_path != "/metrics":
            LATENCY.labels(request.method, route_path).observe(time.perf_counter() - start)
            REQUESTS.labels(request.method, route_path, str(response.status_code)).inc()
        return response
