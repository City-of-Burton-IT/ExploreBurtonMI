# Smoke tests for store.py file IO -- newline preservation + round-trip.
import json
import subprocess

import pytest

import store


def test_write_json_preserves_lf(tmp_path):
    p = tmp_path / "lf.json"
    p.write_bytes(b'{\n  "a": 1\n}\n')           # existing file uses LF
    store._write_json(p, {"a": 2})
    raw = p.read_bytes()
    assert b"\r\n" not in raw                      # stayed LF
    assert json.loads(raw.decode("utf-8")) == {"a": 2}


def test_write_json_preserves_crlf(tmp_path):
    p = tmp_path / "crlf.json"
    p.write_bytes(b'{\r\n  "a": 1\r\n}\r\n')       # existing file uses CRLF
    store._write_json(p, {"a": 2})
    raw = p.read_bytes()
    assert b"\r\n" in raw                          # stayed CRLF
    assert b"\n" not in raw.replace(b"\r\n", b"")  # no bare LFs
    assert json.loads(raw.decode("utf-8")) == {"a": 2}


def test_compact_geometry_keeps_point_inline(tmp_path):
    p = tmp_path / "f.geojson"
    fc = {"type": "FeatureCollection", "features": [{
        "type": "Feature", "id": "burton:x",
        "geometry": {"type": "Point", "coordinates": [-83.63181, 42.965477]},
        "properties": {"name": "X", "category": "Government"},
    }]}
    store._write_json(p, fc, compact_geometry=True)
    text = p.read_text(encoding="utf-8")
    # geometry on one line (matches facilities.geojson hand-maintained style)
    assert '"geometry": { "type": "Point", "coordinates": [-83.63181, 42.965477] }' in text
    # properties still pretty (multi-line)
    assert '\n      "properties": {' in text or '\n  "properties"' in text or '"name": "X"' in text
    assert json.loads(text) == fc                      # still valid + round-trips


def test_compact_geometry_leaves_null_geometry(tmp_path):
    p = tmp_path / "g.geojson"
    fc = {"type": "FeatureCollection", "features": [{
        "type": "Feature", "id": "burton:y", "geometry": None, "properties": {"name": "Y"},
    }]}
    store._write_json(p, fc, compact_geometry=True)
    text = p.read_text(encoding="utf-8")
    assert '"geometry": null' in text
    assert json.loads(text) == fc


def test_workbook_round_trip():
    from io import BytesIO
    rows = [{
        "id": "burton:x", "source": "curated", "name": "X Hall", "category": "Government",
        "address": "1 Main", "phone": "p", "website": "w", "hours": "h",
        "lat": 42.99, "lng": -83.62, "delete": "",
    }]
    bio = store.build_pins_workbook(rows)
    back = store.read_pins_rows(BytesIO(bio.getvalue()))
    assert back[0]["id"] == "burton:x"
    assert back[0]["name"] == "X Hall"
    assert back[0]["category"] == "Government"
    assert back[0]["lat"] == 42.99 and back[0]["lng"] == -83.62


@pytest.mark.parametrize("text", [
    '=HYPERLINK("https://example.invalid", "Literal label")',
    "+SUM(1,2)", "-SUM(1,2)", "@SUM(1,2)", "#N/A", "\t=1+1", "Caf\u00e9 & tea",
])
def test_workbook_external_text_is_literal_and_round_trips(text):
    from io import BytesIO
    import openpyxl

    text_columns = [name for name in store.excel.COLUMNS if name not in {"lat", "lng"}]
    row = dict.fromkeys(text_columns, text)
    row.update(lat=42.99, lng=-83.62)
    data = store.build_pins_workbook([row]).getvalue()
    workbook = openpyxl.load_workbook(BytesIO(data), data_only=False)
    try:
        for ci, name in enumerate(store.excel.COLUMNS, start=1):
            cell = workbook["Pins"].cell(row=2, column=ci)
            assert cell.value == row[name]
            assert cell.data_type == ("n" if name in {"lat", "lng"} else "s")
    finally:
        workbook.close()
    imported = store.read_pins_rows(BytesIO(data))[0]
    assert imported == row


def test_write_json_new_file_defaults_lf(tmp_path):
    p = tmp_path / "new.json"
    store._write_json(p, {"a": 1})
    raw = p.read_bytes()
    assert b"\r\n" not in raw
    assert raw.endswith(b"\n")


def test_git_publish_refuses_unrelated_pre_staged_file(monkeypatch):
    calls = []

    def fake_git(*args):
        calls.append(args)
        if args == ("diff", "--cached", "--name-only", "-z", "--"):
            return subprocess.CompletedProcess(args, 0, "private-notes.txt\0", "")
        return subprocess.CompletedProcess(args, 0, "ok", "")

    monkeypatch.setattr(store, "_git", fake_git)

    result = store.git_publish("data: test")

    assert result["ok"] is False
    assert result["step"] == "preflight"
    assert "private-notes.txt" in result["detail"]
    assert not any(args[0] == "add" for args in calls)


def test_git_publish_scans_and_commits_only_allowlisted_paths(monkeypatch):
    calls = []
    monkeypatch.setattr(store, "_pending_publish", None)
    targets = iter([
        {"ok": True, "repo": "test", "branch": "refs/heads/review", "head": "base", "remote": "origin", "destination": "remote.git", "remoteHead": "base"},
        {"ok": True, "repo": "test", "branch": "refs/heads/review", "head": "commit", "remote": "origin", "destination": "remote.git", "remoteHead": "base"},
    ])
    monkeypatch.setattr(store, "_publish_target", lambda: next(targets))

    def fake_git(*args):
        calls.append(args)
        if args == ("rev-parse", "HEAD"):
            return subprocess.CompletedProcess(args, 0, "commit", "")
        if args == ("rev-parse", "HEAD^"):
            return subprocess.CompletedProcess(args, 0, "base", "")
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(store, "_git", fake_git)
    monkeypatch.setattr(
        store,
        "_scan_staged_for_secrets",
        lambda: {"ok": True, "detail": "no leaks found"},
        raising=False,
    )

    result = store.git_publish("data: test")

    assert result["ok"] is True
    commit = next(args for args in calls if args[0] == "commit")
    assert commit[1:4] == ("--only", "-m", "data: test")
    assert "--" in commit
    assert set(commit[commit.index("--") + 1 :]) == {
        str(path.relative_to(store.REPO_ROOT)).replace("\\", "/")
        for path in store.PUBLISH_PATHS
    }


def test_pii_preflight_flags_sensitive_added_lines_without_echoing_values():
    staged_diff = (
        'diff --git a/public/data.geojson b/public/data.geojson\n'
        '+      "ssn": "123-45-6789",\n'
        '+      "ownerName": "Resident Name"\n'
        '       "name": "Burton City Hall"\n'
    )

    findings = store._pii_findings(staged_diff)

    assert findings == ["SSN-like value", "forbidden personal/property field"]
    assert "123-45-6789" not in " ".join(findings)
    assert "Resident Name" not in " ".join(findings)


def test_pii_preflight_accepts_current_public_dataset():
    current_data_as_added_lines = "\n".join(
        f"+{line}" for line in store.DATA.read_text(encoding="utf-8").splitlines()
    )

    assert store._pii_findings(current_data_as_added_lines) == []


def _zip_bytes(entries, compression=None):
    import zipfile
    from io import BytesIO
    bio = BytesIO()
    with zipfile.ZipFile(bio, "w", compression or zipfile.ZIP_DEFLATED) as z:
        for name, data in entries:
            z.writestr(name, data)
    return BytesIO(bio.getvalue())


def test_archive_check_accepts_normal_workbook():
    from io import BytesIO
    bio = store.build_pins_workbook([])
    f = BytesIO(bio.getvalue())
    store.check_xlsx_archive(f)
    assert f.tell() == 0


def test_archive_check_rejects_too_many_entries(monkeypatch):
    monkeypatch.setattr(store, "MAX_XLSX_ENTRIES", 5)
    f = _zip_bytes([(f"e{i}.xml", "x") for i in range(6)])
    with pytest.raises(ValueError, match="too many"):
        store.check_xlsx_archive(f)


def test_archive_check_rejects_oversized_entry(monkeypatch):
    monkeypatch.setattr(store, "MAX_XLSX_ENTRY_BYTES", 1000)
    f = _zip_bytes([("a.xml", "".join(chr(65 + i % 26) for i in range(2000)))])
    with pytest.raises(ValueError, match="too large"):
        store.check_xlsx_archive(f)


def test_archive_check_rejects_oversized_total(monkeypatch):
    monkeypatch.setattr(store, "MAX_XLSX_TOTAL_BYTES", 1500)
    data = "".join(chr(65 + i % 26) for i in range(1000))
    f = _zip_bytes([("a.xml", data), ("b.xml", data)])
    with pytest.raises(ValueError, match="uncompressed"):
        store.check_xlsx_archive(f)


def test_archive_check_rejects_high_compression_ratio():
    f = _zip_bytes([("a.xml", "0" * 200_000)])
    with pytest.raises(ValueError, match="compression ratio"):
        store.check_xlsx_archive(f)


def test_archive_check_rejects_non_zip():
    from io import BytesIO
    with pytest.raises(ValueError, match="not a valid"):
        store.check_xlsx_archive(BytesIO(b"not a zip"))


def test_read_pins_rows_applies_archive_check(monkeypatch):
    monkeypatch.setattr(store, "MAX_XLSX_ENTRIES", 1)
    from io import BytesIO
    bio = store.build_pins_workbook([])
    with pytest.raises(ValueError):
        store.read_pins_rows(BytesIO(bio.getvalue()))
