"""Structured operational events without ticket text or model output."""

import json
import logging
import os
from datetime import datetime, timezone

from opentelemetry import trace
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

tracer = trace.get_tracer("export_investigator")
propagator = TraceContextTextMapPropagator()
logger = logging.getLogger("export_triage")


def record(event, **fields):
    if logger.isEnabledFor(logging.INFO):
        logger.info("%s", json.dumps({"event": event, "at": datetime.now(timezone.utc).isoformat(),
                                    **fields}, default=str))


def trace_headers():
    """Persist or transport W3C trace context without baggage or ticket content."""
    headers = {}
    propagator.inject(headers)
    return headers


def span(name, *, kind=trace.SpanKind.INTERNAL, headers=None, attributes=None):
    context = propagator.extract(headers) if headers is not None else None
    return tracer.start_as_current_span(name, context=context, kind=kind, attributes=attributes)


def configure_tracing(service):
    if not (os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT") or os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")):
        return

    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider(resource=Resource.create({"service.name": f"export-triage-{service}"}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
