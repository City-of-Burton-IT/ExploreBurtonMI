"""Tests for validate_push_payload.py (pure validation, no network)."""
import pytest

import validate_push_payload as v

GOOD_URL = "https://explore.burtonmi.gov/#finances"


def ok(title="Road closure", body="Main St closed Friday", url=GOOD_URL):
    return v.validate(title, body, url)


def test_good_payload_passes():
    assert ok() == []


@pytest.mark.parametrize(
    "url",
    [
        "https://explore.burtonmi.gov",
        "https://explore.burtonmi.gov/",
        "https://explore.burtonmi.gov/?a=1#guide/x",
    ],
)
def test_good_urls(url):
    assert ok(url=url) == []


@pytest.mark.parametrize(
    "url",
    [
        "http://explore.burtonmi.gov/",  # not https
        "https://example.com/",  # wrong host
        "https://explore.burtonmi.gov.example.com/",  # host suffix
        "https://explore.burtonmi.gov@example.com/",  # userinfo
        "https://explore.burtonmi.gov:8443/",  # port
        "https://explore.burtonmi.gov?x=1",  # no path separator
        "javascript:alert(1)",
        "https://explore.burtonmi.gov/a b",  # whitespace
        "https://explore.burtonmi.gov/a\tb",  # control char
        "https://explore.burtonmi.gov/a\nb",  # newline
        "https://explore.burtonmi.gov/\n",  # trailing newline
        " https://explore.burtonmi.gov/",  # leading space
    ],
)
def test_bad_urls(url):
    assert ok(url=url) != []


def test_length_limits_boundaries():
    assert ok(title="t" * v.MAX_TITLE) == []
    assert ok(title="t" * (v.MAX_TITLE + 1)) != []
    assert ok(body="b" * v.MAX_BODY) == []
    assert ok(body="b" * (v.MAX_BODY + 1)) != []
    pad = v.MAX_URL - len("https://explore.burtonmi.gov/")
    assert ok(url="https://explore.burtonmi.gov/" + "a" * pad) == []
    assert ok(url="https://explore.burtonmi.gov/" + "a" * (pad + 1)) != []


def test_empty_fields_rejected():
    assert len(v.validate("", "", "")) == 3
    assert len(v.validate(None, None, None)) == 3


def test_main_exit_codes(monkeypatch, capsys):
    monkeypatch.setenv("TITLE", "Hi")
    monkeypatch.setenv("BODY_TEXT", "There")
    monkeypatch.setenv("URL", GOOD_URL)
    assert v.main() == 0
    monkeypatch.setenv("URL", "https://example.com/")
    assert v.main() == 1
    assert "::error::" in capsys.readouterr().out
