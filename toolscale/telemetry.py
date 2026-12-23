"""Optional OpenTelemetry console trace export. Attributes contain no request bodies."""
import os

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter


def configure():
    if os.getenv("TOOLSCALE_OTEL_CONSOLE")!="1":
        return
    if isinstance(trace.get_tracer_provider(),TracerProvider):
        return
    provider=TracerProvider(resource=Resource.create({"service.name":"toolscale"}))
    provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
    trace.set_tracer_provider(provider)
