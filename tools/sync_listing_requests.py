"""Apply approved listing change requests (#3) to the committed data files.

Reads rows with Status=Approved from the "Explore Burton Listing Requests"
SharePoint list (the moderation queue behind the in-app "Suggest an edit"
form), converts each into the existing correction mechanism, and marks the
row Applied:

  Fix listing / Moved   -> an entry in pipeline/data/overrides.json
  Permanently closed    -> {"hidden": true} override
  Add my business       -> in a local Graph batch, an ignored CANDIDATE file for
                           manual vetting (dedup vs OSM/Overture, category,
                           in-city check) before facilities.geojson. In the public
                           repository_dispatch path, the request stays in the
                           private SharePoint review queue and no candidate is
                           written to the repository worktree.

PRIVACY: submitter contact details are deliberately NEVER copied into the
committed files -- the _why notes reference the queue row number only.

After a local batch: re-run the pipeline (python pipeline/run.py), review the
git diff, commit, push. Nothing is published by this tool directly.

Usage:
    python tools/sync_listing_requests.py            # apply + mark rows Applied
    python tools/sync_listing_requests.py --dry-run  # show what would happen

Auth: delegated Graph token via a local token store (refresh grant). The site,
list and token-store location are required environment variables
(EXPLORE_SP_SITE as "<host>:/sites/<name>", EXPLORE_SP_LIST, EXPLORE_TOKEN_STORE);
EXPLORE_MCP_ENV optionally names a KEY=VALUE file holding the client id. No
secrets or environment-specific values in this file.
Designed so the pure transforms can be reused by a future approval-triggered
GitHub Action that receives row fields in a repository_dispatch payload.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import date

# No environment-specific defaults: the site, list and token locations come from the
# environment and are checked by require_graph_config() before any Graph call.
SITE = os.environ.get("EXPLORE_SP_SITE", "")
LIST_ID = os.environ.get("EXPLORE_SP_LIST", "")
TOKEN_STORE = os.environ.get("EXPLORE_TOKEN_STORE", "")
MCP_ENV = os.environ.get("EXPLORE_MCP_ENV", "")


def require_graph_config() -> None:
    """Fail with a clear message when a required setting is not provided."""
    missing = [
        name
        for name, value in (
            ("EXPLORE_SP_SITE", SITE),
            ("EXPLORE_SP_LIST", LIST_ID),
            ("EXPLORE_TOKEN_STORE", TOKEN_STORE),
        )
        if not value
    ]
    if missing:
        sys.exit("FAIL: set these environment variables first: " + ", ".join(missing))

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "pipeline"))
from lib.iox import write_json  # noqa: E402
from lib.paths import pipeline_data_path  # noqa: E402
from src.emit import emit  # noqa: E402
from src.merge import apply_override  # noqa: E402
from src.validate import validate  # noqa: E402

OVERRIDES_PATH = pipeline_data_path("overrides.json")
CANDIDATES_PATH = os.path.join(HERE, "pending-additions.json")
PUBLIC_DATA_PATH = os.path.join(ROOT, "public", "data.geojson")
PIPELINE_CONFIG_PATH = os.path.join(ROOT, "pipeline", "config.json")

# SharePoint column -> feature property (only set when the submitter gave a value)
FIELD_MAP = [
    ("NewName", "name"),
    ("NewAddress", "address"),
    ("NewPhone", "phone"),
    ("NewWebsite", "website"),
    ("NewHours", "hours"),
    ("NewCategory", "category"),
]


# --- pure transforms (reused by the future repository_dispatch Action) -------

def parse_coordinates(text: str | None) -> list[float] | None:
    """Parse the form's "lat,lng" into GeoJSON [lng, lat]; None if absent/bad."""
    if not text or "," not in text:
        return None
    try:
        lat_s, lng_s = text.split(",", 1)
        lat, lng = float(lat_s.strip()), float(lng_s.strip())
    except ValueError:
        return None
    # sanity: Burton sits near (43.0, -83.6); reject obviously swapped/garbage pairs
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return None
    return [lng, lat]


def _why(row_id: str, change_type: str) -> str:
    return (
        f"Business-submitted change (queue row {row_id}, {change_type}), approved by IT "
        f"{date.today().isoformat()}; submitter contact verified on file (not published)."
    )


def row_to_override(fields: dict) -> tuple[str, dict] | None:
    """Convert an Approved queue row into an overrides.json (id, entry) pair.

    Returns None for rows this tool does not auto-apply (add-new, or rows
    missing a listing id).
    """
    change = fields.get("ChangeType", "")
    listing_id = (fields.get("ListingId") or "").strip()
    row_id = str(fields.get("id", "?"))
    if change == "Add my business" or not listing_id:
        return None

    entry: dict = {}
    if change == "Permanently closed":
        entry["hidden"] = True
        entry["_why"] = _why(row_id, change)
        return listing_id, entry

    for col, prop in FIELD_MAP:
        val = (fields.get(col) or "").strip()
        if val:
            entry[prop] = val
    coords = parse_coordinates(fields.get("NewCoordinates"))
    if coords:
        entry["coordinates"] = coords
    elif change == "Moved":
        # address changed but no pin: the pipeline does NOT re-geocode overridden
        # records, so flag for a manual coordinate before this is fully correct.
        entry["_todo"] = "NEEDS COORDINATES: moved without a pin -- geocode the new address."
    if not any(k for k in entry if not k.startswith("_")):
        return None  # nothing usable was submitted
    entry["_why"] = _why(row_id, change)
    return listing_id, entry


def row_to_candidate(fields: dict) -> dict:
    """Convert an Approved add-new row into a facilities.geojson candidate
    feature (geometry null -> the pipeline geocodes the address)."""
    row_id = str(fields.get("id", "?"))
    name = (fields.get("Title") or "").strip()
    slug = "".join(c if c.isalnum() else "-" for c in name.lower()).strip("-")
    props = {"name": name}
    for col, prop in FIELD_MAP:
        val = (fields.get(col) or "").strip()
        if val and prop != "name":
            props[prop] = val
    coords = parse_coordinates(fields.get("NewCoordinates"))
    return {
        "type": "Feature",
        "id": f"burton:{slug}",
        "geometry": {"type": "Point", "coordinates": coords} if coords else None,
        "properties": props,
        "_review": (
            f"Queue row {row_id}: VET BEFORE PASTING into facilities.geojson -- "
            "dedup against existing OSM/Overture records, confirm the category is one "
            "the app knows, confirm the address is inside the city. Delete this _review key."
        ),
    }


def apply_rows(rows: list[dict], overrides: dict) -> dict:
    """Fold Approved rows into the overrides dict (mutates + returns a report)."""
    report = {"applied": [], "candidates": [], "skipped": []}
    for row in rows:
        fields = row.get("fields", row)
        change = fields.get("ChangeType", "")
        if change == "Add my business":
            report["candidates"].append(row_to_candidate(fields))
            continue
        result = row_to_override(fields)
        if result is None:
            report["skipped"].append(
                f"row {fields.get('id', '?')}: no listing id or no usable fields"
            )
            continue
        listing_id, entry = result
        if listing_id in overrides:
            overrides[listing_id].update(entry)
        else:
            overrides[listing_id] = entry
        report["applied"].append(f"row {fields.get('id', '?')} -> {listing_id}")
    return report


# --- file writers (shared by the on-demand + payload paths) ------------------

def _write_overrides(overrides: dict) -> None:
    write_json(OVERRIDES_PATH, overrides)


def _write_public_data(overrides: dict) -> int:
    """Apply committed overrides to the committed public output without fetching."""
    with open(PUBLIC_DATA_PATH, encoding="utf-8") as f:
        public_data = json.load(f)
    with open(PIPELINE_CONFIG_PATH, encoding="utf-8") as f:
        config = json.load(f)

    features = []
    for feature in public_data.get("features", []):
        override = overrides.get(feature.get("id"))
        if override is not None:
            feature = apply_override(feature, override)
            if feature is None:
                continue
        features.append(feature)

    clean = validate(features, config["overpass"]["bbox"])
    return emit(clean, PUBLIC_DATA_PATH)


def _merge_candidates(new_cands: list[dict]) -> None:
    """Merge add-new candidates into pending-additions.json, dedup by id. The
    payload path applies one row at a time, so it must MERGE (not overwrite like
    the batch on-demand run) to preserve candidates awaiting manual vetting."""
    existing: dict = {"candidates": []}
    if os.path.exists(CANDIDATES_PATH):
        try:
            with open(CANDIDATES_PATH, encoding="utf-8") as f:
                existing = json.load(f)
        except (OSError, ValueError):
            existing = {"candidates": []}
    by_id = {c.get("id"): c for c in existing.get("candidates", [])}
    for c in new_cands:
        by_id[c.get("id")] = c
    write_json(CANDIDATES_PATH, {"candidates": list(by_id.values())})


def run_from_payload(payload: dict) -> int:
    """Apply ONE approved row delivered via a repository_dispatch client_payload
    (the approval-triggered Action path, #66). Reuses the same pure transforms as
    the on-demand run; NO Graph token. Add-new fields are intentionally not written
    because this checkout belongs to a public repository."""
    if "id" not in payload:
        payload["id"] = payload.get("ID", "dispatch")
    with open(OVERRIDES_PATH, encoding="utf-8") as f:
        overrides = json.load(f)
    report = apply_rows([payload], overrides)
    for line in report["applied"]:
        print(f"  apply   {line}")
    if report["candidates"]:
        print("  defer   add-new request remains in the private review queue")
    for line in report["skipped"]:
        print(f"  skipped {line}")
    if report["applied"]:
        _write_overrides(overrides)
        print(f"Wrote {OVERRIDES_PATH}")
        count = _write_public_data(overrides)
        print(f"Wrote {count} features -> {PUBLIC_DATA_PATH}")
    # The repository_dispatch path runs in a PUBLIC repository. Add-new candidate
    # fields therefore stay in SharePoint for private vetting; writing them here
    # would disclose them in the worktree, Action logs/artifacts, or Git history.
    if not report["applied"] and not report["candidates"]:
        print("No change applied (no usable fields / no listing id).")
    return 0


# --- Graph I/O ---------------------------------------------------------------

def _load_env(path: str) -> dict:
    """Minimal .env parser (KEY=VALUE lines); values never printed."""
    out: dict = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    out[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return out


def save_tokens(tokens: dict) -> None:
    """Rewrite TOKEN_STORE via a temp file in the same directory + os.replace, so an
    interrupted write can never leave a truncated token file."""
    tmp = TOKEN_STORE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(tokens, f, indent=2)
        os.replace(tmp, TOKEN_STORE)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def get_graph_token() -> str:
    require_graph_config()
    env = {**(_load_env(MCP_ENV) if MCP_ENV else {}), **os.environ}
    client_id = env.get("MS_CLIENT_ID") or env.get("OUTLOOK_CLIENT_ID")
    if not client_id:
        sys.exit("FAIL: no MS_CLIENT_ID (set it, or point EXPLORE_MCP_ENV at a file that has it)")
    with open(TOKEN_STORE, encoding="utf-8") as f:
        tokens = json.load(f)
    if not tokens.get("refresh_token"):
        sys.exit("FAIL: no refresh token in the token store -- sign in first")
    body = {
        "grant_type": "refresh_token",
        "client_id": client_id,
        "refresh_token": tokens["refresh_token"],
        "scope": "https://graph.microsoft.com/.default offline_access",
    }
    if env.get("MS_CLIENT_SECRET"):
        body["client_secret"] = env["MS_CLIENT_SECRET"]
    tenant = env.get("MS_TENANT_ID", "common")
    req = urllib.request.Request(
        f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
        data=urllib.parse.urlencode(body).encode(),
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        parsed = json.load(resp)
    if parsed.get("refresh_token"):
        tokens["refresh_token"] = parsed["refresh_token"]
        save_tokens(tokens)
    return parsed["access_token"]


def graph(token: str, method: str, path: str, payload: dict | None = None) -> dict:
    req = urllib.request.Request(
        f"https://graph.microsoft.com/v1.0{path}",
        data=json.dumps(payload).encode() if payload else None,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Prefer": "HonorNonIndexedQueriesWarningMayFailRandomly",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        text = resp.read().decode()
    return json.loads(text) if text else {}


def fetch_approved(token: str) -> list[dict]:
    path = (
        f"/sites/{SITE}:/lists/{LIST_ID}/items"
        "?$expand=fields&$top=200&$filter=" + urllib.parse.quote("fields/Status eq 'Approved'")
    )
    items = graph(token, "GET", path).get("value", [])
    # carry the SharePoint item id into fields for _why provenance
    for it in items:
        it.setdefault("fields", {})["id"] = it.get("id")
    return items


def mark_applied(token: str, item_id: str) -> None:
    graph(
        token,
        "PATCH",
        f"/sites/{SITE}:/lists/{LIST_ID}/items/{item_id}/fields",
        {"Status": "Applied", "AppliedDate": date.today().isoformat()},
    )


def main() -> int:
    if "--payload-file" in sys.argv:
        # Approval-triggered Action path (#66): apply one row from a dispatch payload.
        path = sys.argv[sys.argv.index("--payload-file") + 1]
        with open(path, encoding="utf-8") as f:
            payload = json.load(f)
        return run_from_payload(payload)

    dry = "--dry-run" in sys.argv
    token = get_graph_token()
    rows = fetch_approved(token)
    if not rows:
        print("Nothing to apply: no rows with Status=Approved.")
        return 0

    with open(OVERRIDES_PATH, encoding="utf-8") as f:
        overrides = json.load(f)
    report = apply_rows(rows, overrides)

    print(f"{len(rows)} approved row(s):")
    for line in report["applied"]:
        print(f"  apply   {line}")
    for cand in report["candidates"]:
        print(f"  vet     add-new candidate {cand['id']} -> {CANDIDATES_PATH}")
    for line in report["skipped"]:
        print(f"  skipped {line}")

    if dry:
        print("\nDRY RUN: no files written, no rows marked Applied.")
        return 0

    if report["applied"]:
        _write_overrides(overrides)
        print(f"\nWrote {OVERRIDES_PATH}")
    if report["candidates"]:
        write_json(CANDIDATES_PATH, {"candidates": report["candidates"]})
        print(f"Wrote {CANDIDATES_PATH} -- vet + paste into facilities.geojson by hand")

    for row in rows:
        fields = row.get("fields", {})
        # candidates stay Approved until manually pasted; applied/skipped-with-no-data
        # rows are closed out so they do not re-apply forever.
        if fields.get("ChangeType") != "Add my business":
            mark_applied(token, row["id"])
    print("Rows marked Applied (add-new candidates stay Approved until vetted).")
    print("\nNEXT: python pipeline/run.py  ->  review the git diff  ->  commit + push.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
