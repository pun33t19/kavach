"""Settings helpers."""

import os

from kavach.config import Settings, use_vertex_ai

VARS = ("GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_CLOUD_PROJECT", "GOOGLE_CLOUD_LOCATION")


def test_vertex_ai_is_set_from_the_project(monkeypatch):
    """`uv run kavach` on a laptop calls Gemini on Vertex AI, as Docker and Cloud Run do."""
    for name in VARS:
        monkeypatch.delenv(name, raising=False)
    use_vertex_ai(Settings(gcp_project="demo-project", gcp_location="global"))
    assert os.environ["GOOGLE_GENAI_USE_VERTEXAI"] == "TRUE"
    assert os.environ["GOOGLE_CLOUD_PROJECT"] == "demo-project"
    assert os.environ["GOOGLE_CLOUD_LOCATION"] == "global"


def test_vertex_ai_keeps_what_the_environment_says(monkeypatch):
    for name in VARS:  # registered, so pytest restores them all afterwards
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "from-env")
    use_vertex_ai(Settings(gcp_project="demo-project"))
    assert os.environ["GOOGLE_CLOUD_PROJECT"] == "from-env"


def test_no_project_changes_nothing(monkeypatch):
    for name in VARS:
        monkeypatch.delenv(name, raising=False)
    use_vertex_ai(Settings(gcp_project=""))
    assert not any(name in os.environ for name in VARS)
