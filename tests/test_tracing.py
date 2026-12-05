"""Ticket 11: tracing. A voice check is one span carrying ids and the outcome, never the customer's
words; setting tracing up keeps message content off ADK's spans."""

import json
import os
import time

import a2a.plugins
import google.adk.telemetry.setup as adk_setup
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from test_voice import high, install_fake_session, registered_phone, ring

from kavach import risk_client
from kavach.config import Settings
from kavach.tracing import setup_tracing
from kavach.voice import gateway

SECRET_WORDS = "CBI officer ne bola paise bhejo"


def test_a_voice_check_is_one_span_with_ids_and_outcome_only(app, monkeypatch):
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(gateway, "tracer", provider.get_tracer("test"))

    async def fake_assess(request, settings):
        return high()

    monkeypatch.setattr(risk_client, "assess", fake_assess)
    install_fake_session(
        app,
        [
            ("kavach", "Namaste, kya main kuch sawaal poochhun?"),
            ("customer", "Haan, poochiye"),
            ("tool", "record_consent", {"customer_agreed": True}),
            ("customer", SECRET_WORDS),
            ("wait", 0.2),
            ("kavach", "Dhanyavaad."),
        ],
    )
    phone = registered_phone(app)
    _, call_id = ring(phone)
    cookie = phone.cookies["kavach_device"]
    with TestClient(app).websocket_connect(
        f"/api/voice/{call_id}", headers={"cookie": f"kavach_device={cookie}"}
    ) as ws:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            message = ws.receive()
            if message.get("text") and json.loads(message["text"])["type"] == "ended":
                break

    (span,) = [s for s in exporter.get_finished_spans() if s.name == "voice_check"]
    attributes = dict(span.attributes)
    assert attributes["kavach.channel"] == "phone"
    assert attributes["kavach.language"] == "hinglish"
    assert attributes["kavach.outcome"] == "escalated"
    assert attributes["kavach.check_id"]
    assert not any(SECRET_WORDS in str(value) for value in attributes.values())


def test_tracing_off_sets_nothing_up(monkeypatch):
    calls = []
    monkeypatch.setattr(adk_setup, "maybe_set_otel_providers", lambda *a, **k: calls.append(a))
    setup_tracing(Settings(tracing=""), "kavach-app")
    assert calls == []


def test_tracing_on_keeps_message_content_off_spans(monkeypatch):
    """ADK puts prompts and replies on its spans by default; ours never asks for that."""
    monkeypatch.setenv("ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS", "true")  # restored afterwards
    monkeypatch.delenv("OTEL_SERVICE_NAME", raising=False)
    installed, plugins = [], []
    monkeypatch.setattr(
        adk_setup, "maybe_set_otel_providers", lambda hooks, **k: installed.extend(hooks)
    )
    monkeypatch.setattr(a2a.plugins, "set_global", plugins.append)
    setup_tracing(Settings(tracing="console"), "kavach-app")
    assert os.environ["ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS"] == "false"
    assert os.environ["OTEL_SERVICE_NAME"] == "kavach-app"
    assert len(installed) == 1 and len(installed[0].span_processors) == 1
    assert len(plugins) == 1  # the A2A plugin joins the app's and the Risk Specialist's spans
