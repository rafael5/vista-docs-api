"""Smoke tests against the live frontmatter.db.

These tests assume the vista-docs pipeline has been run and the DB at
~/data/vista-docs/state/frontmatter.db is populated. If it isn't, every
test is skipped.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from vista_docs_api import __version__
from vista_docs_api.app import app
from vista_docs_api.db import DEFAULT_DB

DB_PRESENT = DEFAULT_DB.exists() and DEFAULT_DB.stat().st_size > 0
needs_db = pytest.mark.skipif(not DB_PRESENT, reason="frontmatter.db not present")

client = TestClient(app)


def test_version() -> None:
    assert __version__ == "0.1.0"


@needs_db
def test_health_ok() -> None:
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


@needs_db
def test_stats_shape() -> None:
    r = client.get("/stats")
    assert r.status_code == 200
    js = r.json()
    assert js["n_docs"] > 0
    for key in ("n_latest", "n_apps", "n_sections", "n_files", "n_keys"):
        assert key in js


@needs_db
def test_packages_contains_kernel() -> None:
    r = client.get("/packages")
    assert r.status_code == 200
    codes = [p["app_code"] for p in r.json()]
    assert "XU" in codes  # Kernel should always be present


@needs_db
def test_package_detail_di() -> None:
    r = client.get("/packages/DI")
    assert r.status_code == 200
    js = r.json()
    assert js["app_code"] == "DI"
    assert js["n_latest_docs"] >= 1
    assert len(js["latest_docs"]) >= 1


@needs_db
def test_coverage_file_patient() -> None:
    r = client.get("/files/2")
    assert r.status_code == 200
    js = r.json()
    # File #2 PATIENT should appear in many docs
    assert js["n_docs"] > 50


@needs_db
def test_coverage_key_xuprogmode() -> None:
    r = client.get("/keys/XUPROGMODE")
    assert r.status_code == 200
    assert r.json()["n_docs"] > 0


@needs_db
def test_search_returns_results() -> None:
    r = client.get("/search", params={"q": "XUPROGMODE AND audit", "limit": 5})
    assert r.status_code == 200
    js = r.json()
    assert js["count"] > 0
    first = js["results"][0]
    assert "heading" in first and "snippet" in first


@needs_db
def test_doc_detail_roundtrip() -> None:
    # Grab one doc via /packages/XU → pick its first latest doc → get detail
    pkg = client.get("/packages/XU").json()
    doc_id = pkg["latest_docs"][0]["doc_id"]
    r = client.get(f"/docs/{doc_id}", params={"include_body": "false"})
    assert r.status_code == 200
    js = r.json()
    assert js["doc_id"] == doc_id
    assert isinstance(js["sections"], list)
    assert "files" in js and "keys" in js
