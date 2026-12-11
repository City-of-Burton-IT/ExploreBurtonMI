#!/usr/bin/env python3
"""Input validation for the push-notification send path (push-send.yml).

Checks the title, body and deep-link URL before a message is built:
  - title, body and url must be non-empty after defaulting upstream
  - length ceilings: title <= 120, body <= 500, url <= 300 characters
  - url must be https on the site host, optionally followed by a path/query/fragment,
    with no whitespace or control characters

Reads TITLE, BODY_TEXT and URL from the environment (the workflow already passes
them that way). Exits 0 when valid; otherwise prints one GitHub Actions ::error::
line per problem and exits 1. Makes no network calls.
"""
import os
import re
import sys

SITE_HOST = "explore.burtonmi.gov"
MAX_TITLE = 120
MAX_BODY = 500
MAX_URL = 300

# fullmatch: https://<host> then nothing, or "/" followed by non-space, non-control chars.
_URL_RE = re.compile(r"https://" + re.escape(SITE_HOST) + r"(/[^\s\x00-\x1f\x7f]*)?")


def validate(title, body, url):
    """Return a list of error strings; empty when the payload is acceptable."""
    errors = []
    title = title or ""
    body = body or ""
    url = url or ""

    if not title:
        errors.append("title is required")
    elif len(title) > MAX_TITLE:
        errors.append(f"title is too long ({len(title)} > {MAX_TITLE} characters)")

    if not body:
        errors.append("body is required")
    elif len(body) > MAX_BODY:
        errors.append(f"body is too long ({len(body)} > {MAX_BODY} characters)")

    if not url:
        errors.append("url is required")
    elif len(url) > MAX_URL:
        errors.append(f"url is too long ({len(url)} > {MAX_URL} characters)")
    elif not _URL_RE.fullmatch(url):
        errors.append(
            f"url must be https://{SITE_HOST}/... with no whitespace or control characters"
        )
    return errors


def main():
    errors = validate(
        os.environ.get("TITLE"), os.environ.get("BODY_TEXT"), os.environ.get("URL")
    )
    for e in errors:
        print(f"::error::{e}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
