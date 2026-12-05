"""Tracing (ticket 11): OpenTelemetry spans for voice checks, the agents' model and tool calls, and
the A2A call from the app to the Risk Specialist.

KAVACH_TRACING picks where spans go:
  ""         nowhere (the default, and the tests)
  "console"  printed to the terminal as JSON (local development)
  "cloud"    Cloud Trace, through Google's Telemetry API (Cloud Run; scripts/deploy.sh sets it)

Who makes which spans:
  - Kavach: one "voice_check" span per call or counter check (gateway.run_check).
  - ADK: an "invocation" span per agent run, with "call_llm" and "execute_tool" spans under it.
  - The A2A SDK's OpenTelemetry plugin: a client span in the app and a server span in the Risk
    Specialist, joined by a traceparent header, so a whole check is one trace across both services.

What stays out: message content. ADK puts prompts and replies on its spans unless told not to, and
they hold what the customer said and, for a demo participant, their name (invariant 6). The A2A
plugin records ids, never message text. Our own span carries ids, the language and the outcome.
"""

import os

from kavach.config import Settings

# ADK reads this when it builds a run's telemetry config: "false" keeps prompts, replies and tool
# arguments off its spans.
NO_CONTENT = {"ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS": "false"}


def setup_tracing(settings: Settings, service: str) -> None:
    """Install the tracer provider for this process (once, before serving)."""
    if not settings.tracing:
        return
    os.environ.update(NO_CONTENT)  # forced, not a default: never content in traces
    os.environ.setdefault("OTEL_SERVICE_NAME", service)

    from a2a import plugins
    from a2a.plugins.otel import OpenTelemetryPlugin
    from google.adk.telemetry.setup import OTelHooks, maybe_set_otel_providers

    if settings.tracing == "console":
        from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor

        hooks = OTelHooks(span_processors=[SimpleSpanProcessor(ConsoleSpanExporter())])
        resource = None
    else:
        from google.adk.telemetry.google_cloud import get_gcp_exporters, get_gcp_resource

        hooks = get_gcp_exporters(enable_cloud_tracing=True)
        resource = get_gcp_resource(settings.gcp_project or None)
    maybe_set_otel_providers([hooks], otel_resource=resource)
    # Before any A2A client or request handler exists: they pick up the global plugins then.
    plugins.set_global(plugins.sequential(OpenTelemetryPlugin()))
