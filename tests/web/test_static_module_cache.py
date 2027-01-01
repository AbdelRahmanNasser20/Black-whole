"""Cache headers on static JS (the response-headers middleware in automation/web/app.py).

The templates load an entry module with `?v=<asset_v>`; the modules it imports have relative, unversioned
URLs. A browser that keeps an unversioned module after a deploy runs new and old modules together: one
import of a name the old file does not export stops the whole module graph (2026-12-19, /admin?tab=crm
stayed on the skeleton rows). So an unversioned script is checked against the server on every load.
"""
from fastapi.testclient import TestClient

from automation.web.app import app

client = TestClient(app, base_url="https://testserver")


def test_unversioned_module_is_revalidated_on_every_load():
    r = client.get("/static/admin/sales_ui.js")
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-cache"
    assert r.headers.get("etag")                       # the revalidation is a cheap 304


def test_unversioned_module_answers_304_to_its_etag():
    etag = client.get("/static/admin/sales_ui.js").headers["etag"]
    assert client.get("/static/admin/sales_ui.js", headers={"If-None-Match": etag}).status_code == 304


def test_versioned_script_stays_immutable():
    r = client.get("/static/admin/shell.js?v=1")
    assert r.headers["cache-control"] == "public, max-age=31536000, immutable"


def test_unversioned_stylesheet_keeps_the_short_cache():
    r = client.get("/static/app.css")
    assert r.headers["cache-control"] == "public, max-age=300"
