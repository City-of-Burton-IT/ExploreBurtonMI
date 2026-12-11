import hashlib
import json
import re
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
FULL_SHA = re.compile(r"^[0-9a-f]{40}$")
USES = re.compile(r"^\s*-?\s*uses:\s*[^\s@]+@([^\s#]+)", re.MULTILINE)
ANDROID_NS = "{http://schemas.android.com/apk/res/android}"


def test_every_action_is_pinned_to_an_immutable_commit():
    mutable = []
    for workflow in WORKFLOWS:
        for ref in USES.findall(workflow.read_text(encoding="utf-8")):
            if not FULL_SHA.fullmatch(ref):
                mutable.append(f"{workflow.name}: {ref}")
    assert mutable == []


def test_checkout_never_persists_credentials_in_the_worktree():
    missing = []
    for workflow in WORKFLOWS:
        lines = workflow.read_text(encoding="utf-8").splitlines()
        for index, line in enumerate(lines):
            if "uses: actions/checkout@" not in line:
                continue
            nearby = "\n".join(lines[index + 1 : index + 5])
            if "persist-credentials: false" not in nearby:
                missing.append(f"{workflow.name}:{index + 1}")
    assert missing == []


def test_shell_run_blocks_never_expand_secrets_as_template_source():
    unsafe = []
    for workflow in WORKFLOWS:
        lines = workflow.read_text(encoding="utf-8").splitlines()
        run_indent = None
        for index, line in enumerate(lines):
            indent = len(line) - len(line.lstrip())
            if run_indent is not None and line.strip() and indent <= run_indent:
                run_indent = None
            if re.match(r"^\s*run:\s*", line):
                run_indent = indent
                if "${{ secrets." in line:
                    unsafe.append(f"{workflow.name}:{index + 1}")
            elif run_indent is not None and "${{ secrets." in line:
                unsafe.append(f"{workflow.name}:{index + 1}")
    assert unsafe == []


def test_every_workflow_declares_explicit_root_permissions():
    missing = []
    for workflow in WORKFLOWS:
        text = workflow.read_text(encoding="utf-8")
        if not re.search(r"^permissions:\s*(?:\n|\{)", text, re.MULTILINE):
            missing.append(workflow.name)
    assert missing == []


def test_write_permissions_are_scoped_to_the_jobs_that_use_them():
    for name in (
        "apply-listing.yml",
        "deploy.yml",
        "apply-city-property.yml",
        "android-release.yml",
        "push-send.yml",
    ):
        workflow = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
        assert re.search(r"^permissions:\s*\{\}\s*$", workflow, re.MULTILINE)


def test_dependabot_updates_github_actions_pins():
    config = (ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8")
    assert 'package-ecosystem: "github-actions"' in config


def test_listing_workflow_never_tracks_unvetted_candidates():
    workflow = (ROOT / ".github" / "workflows" / "apply-listing.yml").read_text(
        encoding="utf-8"
    )
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "pending-additions.json" not in workflow
    assert "tools/pending-additions.json" in gitignore


def test_listing_pr_does_not_depend_on_the_repository_github_token():
    workflow = (ROOT / ".github" / "workflows" / "apply-listing.yml").read_text(
        encoding="utf-8"
    )
    assert "secrets.LISTING_PR_TOKEN" in workflow
    pr_step = workflow.split(
        "- name: Open the review pull request when scoped automation is configured", 1
    )[1]
    assert "GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}" not in pr_step


def test_listing_dispatch_rebuilds_from_committed_data_without_network_fetches():
    workflow = (ROOT / ".github" / "workflows" / "apply-listing.yml").read_text(
        encoding="utf-8"
    )
    assert "python pipeline/run.py" not in workflow
    assert "python tools/sync_listing_requests.py --payload-file payload.json" in workflow


def test_android_backup_is_disabled():
    root = ET.parse(ROOT / "android" / "app" / "src" / "main" / "AndroidManifest.xml")
    application = root.getroot().find("application")
    assert application is not None
    assert application.get(ANDROID_NS + "allowBackup") == "false"


# --- Environment-specific values must not be tracked in this public repository ---
#
# Only SHA-256 digests of the lowercased values are stored here, so this file does not
# itself repeat them. Each tracked text file is split into tokens on anything outside
# [A-Za-z0-9_.$-]; every token (and its hyphen / dot parts, and its last two dot labels)
# is lowercased, hashed and compared with these sets.
ENVIRONMENT_TOKEN_HASHES = frozenset(
    {
        "9f3c1d68ba96f424ca5b98d34ca15f950c24ff46e5062a1e0061b71bec207909",
        "88f936f68ee4ee67c13ced935c2422665f57ed0b3d87f488bb3acd51cc810865",
        "beb2bef5b3b88833df56389bb0764e551eae9fbc026bac0e19348f9802c75f24",
        "b2c2fe4701427902fa344d3ec997a52978994d38e6b61381f110e1fa1200b48d",
        "26d4851d138070f3566226ce70e4909a2913445729e56b314c979493328105f1",
        "135973298da51033e4fd6e80a5c55c63d9dc2e98176782b37c0a1b8419b37c2d",
        "c5370c18ff39d2d3b558586194945dd807b21900a172b5b471cc524cd54847f9",
        "aad7527833cfa26d210112b72e7821dd47a0be051a1ef71e1e8d1b82520c4a39",
        "5ab0d9b2332a3792fadae788996ba34abbfbd4007e5a602d601e0bf6e9274362",
        "c4c2e34c5165a8a256d81970dc275fb5b989d47873f668a9ea0357bc429ad77d",
        "5b84b3e288067c168ea7905c7ca2ba6f896a1551d4c9662b6a03ee974b69ff6c",
        "c0a17da11424259e0cc62dc95ed54e9a1b623f96ce3e7ac755949b38c3243100",
        "bf9c1dea0467c40d79749f18a4aff3e0008ece0e726df55dfdb6913d2ca97c2d",
        "e5fda2951c25ba4fe1c6a5e80a206bee1de467ec257853921a1c5c2efa7b8455",
        "ac8c85b73ca4f1fef155c2d2323bb9f9d847f4a257e017af5c8d7a8bcec57c6d",
        "d3692736383febf2a35db7611f745bcb82b38d9d09128eac95b1ed11f00c22d0",
        "290234f06eaf883206f1f526403d193002b63bde6aa6dfefeef7f9651a9f9870",
        "1ce55da40416573a151bd4f890c7ef8b3a384b2afd3c6f4e7e038cf2cdc0dc87",
        "e972fe80e059cffc36e09d0d04931942dcb01f8f7e570cf3da9a3b8db95bdd2f",
        "31ecd9a3de78b42954b31c01e373a611da68e69317c0c670f717eea37c26b583",
        "f99f9fb97c6b56cb39cdabbe440b3a51cb85f14ffdfa0fb8b3993de0d2facdcf",
        "bbaab71ad8372cb9e7ff0f12bf85dfee3615d210ce303fecfd7628b94e2d4230",
        "c4e241e53319644b6981c20d84864ee41892fa4d9181dec203445e90dd82d7b8",
        "67ed134849ed6fcbfebba4c0e7fc7faab9e932d99e4d5100d90339b113e89a29",
        "1d4ab9748b40e9aef68cae7c51052ec570e491b29af3f6853834c8045106b9d0",
        "d43ca4ef0acc7125a4a9adef09e04654db18ce4fad0c8d1439d56f28767d495c",
        "176e41910e20e1f4529713980b7b1c3c58aaa94b3679baa61371e352126ead8e",
        "4f5b1ee00be03921207090a43da5089047c26b7f0bfb9db547e94c72230a993d",
        "5a6c926a08e3ad580192a9b92c0f6db84e219528079015a0f3d914bc635ae663",
        "35c0e7ed4d1e15b645eaf930ffb3046b3c87c9822e9eea0e71acb51cf7dcabc6",
        "d642389b8aca5b079a103c40dfd19ff4ac43e4edade9f1dd7c5135e376539517",
        "caa7abfdaaba133f88ca4f6acd43994ad0ac1caea521305b6e0565621e2487a7",
        "36fed338f5fc9142f5423cfc030bb7e9352b059af822ea463ddbf1e4ef294f13",
        "c66926b5011bd74495cfa36c0ca7b56ce74df3e2ea3e3952021575aa6e6d1085",
        "5e69ca8208ac3ce5ca7c4ca44c91828f86622dd24bc0e59da6f6959716fa0a20",
        "6cbf63f4739edb6d5d5d279a9c5b5eaceabdaeb1a8e7ee651f6cf78c3c40cd74",
        "dddc791fbb30bdce27e103a47db7c17bf8973ca6e212704308f21c16b5c93115",
        "f537f64e211666da8c9e88aaaeb63305fc1099600b68a1234a4a0e8a0130138b",
        "94ec3f31a07a76f020c6f432047eaeaa01f441ca8316e5fdf5c01a5931fce09e",
        "66a1cb8dbb0b6c7201718f94a89cba9ad0405fea98cf066184dfbfe963639434",
        "fd8014451da3b64751a60302f43d94a8ac5b0bbf966a524481142f08d2dfcc7e",
        "aea16f255ae3ab63555636ff29786961f89d7abd42a4d482c91b3ae7bb239629",
        "68475bd96025e8dfcd76ac17845b1a84589ea017446d26ce174cfa6ace837f0d",
        "5a1c7bf0eb606f6178ee987c2c5963d3842cc8a7ed41e813e0d6fb04c24305b1",
        "c94f7f130c9b0df2d033321737f9354322c7930e4d16366313a62f21ee31a246",
        "1667b72bd88e3c4916cd3529a0410775e34b83388e5dca32596f23a71001fe3f",
        "60bb0f1d4879b1e6284dae6b40a0dd5a393023fd97cadb11ad81d0669c14077d",
        "a426197e69cc16b895334dfab176b8eb0056fe98108556234c1aa8bce41730e3",
        "05ce0c90c4c8b93e718d5b35460a021f61bf1ee41b087018773d80d5b076132f",
        "1baeb01c2bbb937975fa52355531e454cd53e1d8c751783d5575da834a824ffa",
        "28461d11647282003f80132f4022ba7f0fab62fe1e314d5c8a611cb35b199f98",
        "b67cc1473417fcc086affb99bb44a66dba5c96bc8d79172fdaddd7cad6eba815",
        "a4687a648416ddb7eb7d986bc2b0325e64caaeef68ab7e33bc127dc9423b16c8",
        "f71253198e24557ad2d369b45503948f5b5b68fc4772f92f9188e764429dd469",
    }
)
# Digest of an internal domain suffix: a token that is, or ends in, that suffix is a hit.
ENVIRONMENT_SUFFIX_HASHES = frozenset(
    {"657564ea73ed51e145665af58e3413edcfdef63734406b52561f9d614ef23bbe"}
)
TOKEN_SPLIT = re.compile(r"[^A-Za-z0-9_.$-]+")


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _candidates(token: str):
    """Yield the lowercased forms of one token that are compared against the digests."""
    token = token.lower()
    for form in {token, token.strip(".-")}:
        if not form:
            continue
        yield form
        yield from (part for part in form.split("-") if part)
        labels = [part for part in form.split(".") if part]
        yield from labels
        if len(labels) >= 2:
            yield ".".join(labels[-2:])


def find_environment_tokens(text: str, token_hashes=None, suffix_hashes=None) -> int:
    """Count tokens in text that match a disallowed digest (never returns the token)."""
    token_hashes = ENVIRONMENT_TOKEN_HASHES if token_hashes is None else token_hashes
    suffix_hashes = ENVIRONMENT_SUFFIX_HASHES if suffix_hashes is None else suffix_hashes
    hits = 0
    for raw in TOKEN_SPLIT.split(text):
        if not raw:
            continue
        digests = {_sha256(candidate) for candidate in _candidates(raw)}
        if digests & token_hashes or digests & suffix_hashes:
            hits += 1
    return hits


def _tracked_files():
    out = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "-z"],
        check=True,
        capture_output=True,
    ).stdout
    return [name for name in out.decode("utf-8").split("\0") if name]


def test_no_tracked_file_matches_the_ignore_rules():
    out = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "-ci", "--exclude-standard"],
        check=True,
        capture_output=True,
    ).stdout.decode("utf-8")
    assert out.strip() == ""


def test_environment_digest_sets_are_populated():
    assert len(ENVIRONMENT_TOKEN_HASHES) >= 40
    assert ENVIRONMENT_SUFFIX_HASHES
    for digest in ENVIRONMENT_TOKEN_HASHES | ENVIRONMENT_SUFFIX_HASHES:
        assert re.fullmatch(r"[0-9a-f]{64}", digest)


def test_environment_token_scan_catches_a_synthetic_token():
    # The fixture values below are made up; their digests are added for this test only.
    token_hashes = ENVIRONMENT_TOKEN_HASHES | {_sha256("zz-fixture-host-01")}
    suffix_hashes = ENVIRONMENT_SUFFIX_HASHES | {_sha256("fixture.invalid")}
    assert find_environment_tokens("see ZZ-Fixture-Host-01 here", token_hashes, suffix_hashes) == 1
    assert find_environment_tokens("\\\\zz-fixture-host-01\\share", token_hashes, suffix_hashes) == 1
    assert find_environment_tokens("https://app.fixture.invalid/x", token_hashes, suffix_hashes) == 1
    assert find_environment_tokens("an ordinary line of text", token_hashes, suffix_hashes) == 0


def test_environment_token_scan_catches_a_token_in_a_tracked_style_file(tmp_path):
    token_hashes = ENVIRONMENT_TOKEN_HASHES | {_sha256("zz-fixture-host-01")}
    sample = tmp_path / "sample.ps1"
    sample.write_text("$server = 'zz-fixture-host-01'\n", encoding="utf-8")
    assert find_environment_tokens(sample.read_text(encoding="utf-8"), token_hashes) == 1


def test_no_tracked_text_file_contains_an_environment_specific_value():
    offenders = []
    for name in _tracked_files():
        path = ROOT / name
        if not path.is_file():
            continue
        data = path.read_bytes()
        if b"\0" in data:
            continue
        text = data.decode("utf-8", errors="ignore")
        hits = find_environment_tokens(text)
        if hits:
            offenders.append(f"{name}: {hits}")
    assert offenders == []


def test_address_lookup_has_an_accepted_governance_adr_and_public_provenance():
    adr = ROOT / "docs" / "adr" / "ADR-0002-public-address-lookup.md"
    privacy = (ROOT / "public" / "privacy.html").read_text(encoding="utf-8")
    assert adr.exists()
    assert "**Status:** accepted" in adr.read_text(encoding="utf-8")
    assert "assessing situs addresses" in privacy.lower()


def test_public_address_lookup_schema_is_minimized_to_three_value_tuples():
    payload = json.loads((ROOT / "public" / "address-points.json").read_text(encoding="utf-8"))
    assert set(payload) == {"updated", "points"}
    assert payload["points"]
    assert all(
        isinstance(point, list)
        and len(point) == 3
        and isinstance(point[0], (int, float))
        and isinstance(point[1], (int, float))
        and isinstance(point[2], str)
        for point in payload["points"]
    )
