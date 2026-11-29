import os
import tempfile

_tmp = tempfile.mkdtemp(prefix="kestrel-test-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["KESTREL_DISABLE_SCHEDULER"] = "true"
os.environ["KESTREL_SEED_DEMO"] = "true"
os.environ["KESTREL_OWNER_EMAIL"] = "owner@test.local"
os.environ["KESTREL_OWNER_PASSWORD"] = "owner-password-123"
os.environ["KESTREL_DEMO_PASSWORD"] = "demo-password-123"
os.environ["KESTREL_SECRET_KEY"] = "test-secret-key-not-for-production"
for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY", "GEMINI_API_KEY", "OLLAMA_URL"):
    os.environ[k] = ""

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c


def login(c, email, pw):
    c.cookies.clear()
    r = c.post("/api/auth/login", json={"email": email, "password": pw})
    assert r.status_code == 200, r.text
    return {"x-csrf-token": r.json()["csrf"]}
