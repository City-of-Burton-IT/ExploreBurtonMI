from io import BytesIO

import pytest
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Response

import app as pin_app


MAX_UPLOAD_BYTES = 10 * 1024 * 1024


def _authorized_client():
    pin_app.app.config.update(TESTING=True)
    client = pin_app.app.test_client()
    with client.session_transaction() as session:
        session["csrf_token"] = "test-token"
    return client


def test_import_rejects_workbook_over_size_limit():
    client = _authorized_client()

    response = client.post(
        "/api/import",
        data={"file": (BytesIO(b"x" * (MAX_UPLOAD_BYTES + 1)), "pins.xlsx")},
        headers={"X-CSRF-Token": "test-token"},
    )

    assert response.status_code == 413
    assert response.get_json() == {"ok": False, "error": "Workbook is too large."}


def test_import_does_not_return_parser_exception_details():
    client = _authorized_client()

    response = client.post(
        "/api/import",
        data={"file": (BytesIO(b"not an xlsx"), "pins.xlsx")},
        headers={"X-CSRF-Token": "test-token"},
    )

    assert response.status_code == 400
    assert response.get_json() == {"ok": False, "error": "Could not read that workbook."}


@pytest.mark.parametrize("host", [
    "pins.local", "localhost", "127.0.0.1", "[::1]", "pins.local:8080",
    "[::1]:8080", "LOCALHOST:65535",
])
def test_editor_accepts_documented_local_hosts(host):
    response = pin_app.app.test_client().get("/", base_url=f"http://{host}")

    assert response.status_code == 200
    assert b'csrf-token' in response.data


@pytest.mark.parametrize("host", [
    "untrusted.example", "pins.local.untrusted.example", "localhost.untrusted.example",
    "127.0.0.1.untrusted.example", "[2001:db8::1]", "[::2]", "[::ffff:127.0.0.1]",
    "[::1].untrusted.example", "[::1%lo]", "localhost:0", "localhost:65536",
    "localhost:abc", "localhost:80:90", "localhost@untrusted.example",
    "localhost/path", "localhost?query", "localhost#fragment", "localhost.",
    "p\u0131ns.local", "localho\u017ft",
])
def test_unknown_host_is_rejected_before_session_or_api_side_effects(host, monkeypatch):
    calls = []
    monkeypatch.setattr(pin_app.store, "git_publish", lambda *_: calls.append("publish"))

    def request(path, method):
        # Send the raw WSGI authority without the test client's cookie URL
        # parser rejecting malformed ports before the application's guard.
        environ = EnvironBuilder(path=path, method=method).get_environ()
        environ["HTTP_HOST"] = host
        environ["HTTP_X_CSRF_TOKEN"] = "irrelevant"
        return Response.from_app(pin_app.app, environ)

    page = request("/", "GET")
    mutation = request("/api/publish", "POST")

    assert page.status_code == mutation.status_code == 400
    assert "Set-Cookie" not in page.headers
    assert b'csrf-token' not in page.data
    assert calls == []


def test_trusted_host_still_requires_csrf(monkeypatch):
    calls = []
    monkeypatch.setattr(pin_app.store, "git_publish", lambda *_: calls.append("publish"))

    response = pin_app.app.test_client().post("/api/publish", json={})

    assert response.status_code == 403
    assert calls == []


def test_save_returns_assigned_ids_and_routes_later_edits_to_saved_adds(monkeypatch):
    saved = []
    monkeypatch.setattr(pin_app.store, "load_facilities", lambda: {
        "type": "FeatureCollection", "features": [],
    })
    monkeypatch.setattr(pin_app.store, "load_overrides", lambda: {})
    monkeypatch.setattr(pin_app.store, "save_sources", lambda *args: saved.append(args))
    client = _authorized_client()

    response = client.post("/api/save", json={"edits": [
        {"op": "add", "id": "new:1", "name": "Cafe", "category": "Dining",
         "coordinates": [-83.62, 42.99]},
        {"op": "add", "id": "new:2", "name": "Cafe", "category": "Dining",
         "coordinates": [-83.63, 42.98]},
        {"op": "edit", "id": "new:2", "fields": {"name": "Renamed Cafe"}},
    ]}, headers={"X-CSRF-Token": "test-token"})

    assert response.status_code == 200
    assert response.get_json() == {"ok": True, "applied": 3, "addIds": {
        "new:1": "manual:cafe", "new:2": "manual:cafe-2",
    }}
    assert [f["id"] for f in saved[0][0]["features"]] == ["manual:cafe", "manual:cafe-2"]
    assert saved[0][0]["features"][1]["properties"]["name"] == "Renamed Cafe"
    assert saved[0][1] == {}


def test_save_keeps_deleted_ids_reserved_for_the_entire_batch(monkeypatch):
    saved = []
    monkeypatch.setattr(pin_app.store, "load_facilities", lambda: {
        "type": "FeatureCollection", "features": [{
            "type": "Feature", "id": "manual:cafe", "properties": {"name": "Cafe"},
        }],
    })
    monkeypatch.setattr(pin_app.store, "load_overrides", lambda: {})
    monkeypatch.setattr(pin_app.store, "save_sources", lambda *args: saved.append(args))

    response = _authorized_client().post("/api/save", json={"edits": [
        {"op": "delete", "id": "manual:cafe"},
        {"op": "add", "id": "new:1", "name": "Cafe", "category": "Dining",
         "coordinates": [-83.62, 42.99]},
        {"op": "edit", "id": "new:1", "fields": {"name": "Replacement Cafe"}},
    ]}, headers={"X-CSRF-Token": "test-token"})

    assert response.status_code == 200
    assert response.get_json()["addIds"] == {"new:1": "manual:cafe-2"}
    assert len(saved[0][0]["features"]) == 1
    assert saved[0][0]["features"][0]["id"] == "manual:cafe-2"
    assert saved[0][0]["features"][0]["properties"]["name"] == "Replacement Cafe"
    assert saved[0][1] == {}
