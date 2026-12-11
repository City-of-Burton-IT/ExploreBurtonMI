"""Publish recovery against real, isolated Git repositories and local remotes."""
import subprocess

import pytest

import store


@pytest.fixture
def publish_repo(tmp_path, monkeypatch):
    repo = tmp_path / "work"
    remote = tmp_path / "remote.git"
    repo.mkdir()

    def git(*args):
        return subprocess.run(
            ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True,
        ).stdout.strip()

    git("init", "-b", "review")
    git("config", "user.name", "Test Operator")
    git("config", "user.email", "operator@example.invalid")
    git("config", "core.hooksPath", str(tmp_path / "no-hooks"))
    data = repo / "public.json"
    data.write_text('{"name": "Original"}\n', encoding="utf-8")
    git("add", "public.json")
    git("commit", "-m", "test: baseline")
    git("init", "--bare", str(remote))
    git("remote", "add", "origin", str(remote))
    git("push", "--set-upstream", "origin", "review")
    monkeypatch.setattr(store, "REPO_ROOT", repo)
    monkeypatch.setattr(store, "PUBLISH_PATHS", [data])
    monkeypatch.setattr(store, "_pending_publish", None)
    monkeypatch.setattr(store, "_scan_staged_for_secrets", lambda: {"ok": True})
    data.write_text('{"name": "Edited"}\n', encoding="utf-8")
    return git, data


def _fail_push(monkeypatch, *, reached_remote=False):
    real_git = store._git
    push_calls = []

    def git(*args):
        if args[0] == "push":
            push_calls.append(args)
            if len(push_calls) == 1:
                if reached_remote:
                    assert real_git(*args).returncode == 0
                return subprocess.CompletedProcess(args, 1, "", "simulated lost connection")
        return real_git(*args)

    monkeypatch.setattr(store, "_git", git)
    return push_calls


def test_failed_push_retry_publishes_exact_commit_without_another_commit(publish_repo, monkeypatch):
    git, _ = publish_repo
    pushes = _fail_push(monkeypatch)

    first = store.git_publish("data: pin editor")
    committed = git("rev-parse", "HEAD")
    retry = store.git_publish("data: pin editor")

    assert first["ok"] is False and first["committed"] is True
    assert retry["ok"] is True
    assert git("rev-parse", "HEAD") == committed
    assert git("ls-remote", "--heads", "origin", "refs/heads/review").split()[0] == committed
    assert len(pushes) == 2
    assert pushes[0] == pushes[1] == (
        "push", "--", git("remote", "get-url", "--push", "origin"), f"{committed}:refs/heads/review",
    )
    assert store._pending_publish is None


def test_lost_success_response_is_reconciled_without_repeating_push(publish_repo, monkeypatch):
    git, _ = publish_repo
    pushes = _fail_push(monkeypatch, reached_remote=True)

    first = store.git_publish("data: pin editor")
    committed = git("rev-parse", "HEAD")
    retry = store.git_publish("data: pin editor")

    assert first["ok"] is False and first["committed"] is True
    assert retry["ok"] is True
    assert "already" in retry["detail"]
    assert git("rev-parse", "HEAD") == committed
    assert len(pushes) == 1


def test_pending_push_refuses_changed_head(publish_repo, monkeypatch):
    git, data = publish_repo
    pushes = _fail_push(monkeypatch)
    assert store.git_publish("data: pin editor")["committed"] is True
    data.write_text('{"name": "Other change"}\n', encoding="utf-8")
    git("add", "public.json")
    git("commit", "-m", "test: unrelated later commit")

    result = store.git_publish("data: pin editor")

    assert result["ok"] is False and "changed" in result["detail"]
    assert len(pushes) == 1


@pytest.mark.parametrize("staged", [False, True])
def test_pending_retry_does_not_hide_newer_edits(publish_repo, monkeypatch, staged):
    git, data = publish_repo
    pushes = _fail_push(monkeypatch)
    assert store.git_publish("data: pin editor")["committed"] is True
    data.write_text('{"name": "Newer unsent edit"}\n', encoding="utf-8")
    if staged:
        git("add", "public.json")

    result = store.git_publish("data: pin editor")

    assert result["ok"] is False and result["committed"] is True
    assert "New source or generated changes" in result["detail"]
    assert len(pushes) == 1


def test_pending_push_refuses_changed_upstream(publish_repo, monkeypatch):
    git, _ = publish_repo
    pushes = _fail_push(monkeypatch)
    assert store.git_publish("data: pin editor")["committed"] is True
    git("config", "branch.review.merge", "refs/heads/other")

    result = store.git_publish("data: pin editor")

    assert result["ok"] is False and result["step"] == "preflight"
    assert len(pushes) == 1


def test_pending_push_refuses_a_changed_remote_tip(publish_repo, monkeypatch):
    git, _ = publish_repo
    pushes = _fail_push(monkeypatch)
    assert store.git_publish("data: pin editor")["committed"] is True
    # A concurrent writer advances the local bare remote without moving this
    # checkout's HEAD. No network or production repository participates.
    other = git("commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "test: concurrent writer")
    git("push", "origin", f"{other}:refs/heads/review")

    result = store.git_publish("data: pin editor")

    assert result["ok"] is False and "remote branch changed" in result["detail"]
    assert len(pushes) == 1


def test_pending_push_refuses_changed_destination_even_with_same_base(publish_repo, monkeypatch, tmp_path):
    git, _ = publish_repo
    pushes = _fail_push(monkeypatch)
    assert store.git_publish("data: pin editor")["committed"] is True
    old_remote = git("remote", "get-url", "origin")
    new_remote = tmp_path / "different.git"
    git("clone", "--bare", old_remote, str(new_remote))
    git("remote", "set-url", "origin", str(new_remote))

    result = store.git_publish("data: pin editor")

    assert result["ok"] is False and "changed" in result["detail"]
    assert len(pushes) == 1


def test_distinct_push_destination_is_rejected_before_commit(publish_repo):
    git, _ = publish_repo
    before = git("rev-parse", "HEAD")
    git("config", "remote.origin.pushurl", "https://example.invalid/different.git")

    result = store.git_publish("data: pin editor")

    assert result["ok"] is False and result["step"] == "preflight"
    assert "matching fetch and push" in result["detail"]
    assert "https://" not in result["detail"]
    assert git("rev-parse", "HEAD") == before


def test_new_publish_refuses_existing_unpushed_commit(publish_repo):
    git, _ = publish_repo
    git("add", "public.json")
    git("commit", "-m", "test: unrelated ahead commit")

    result = store.git_publish("data: pin editor")

    assert result["ok"] is False and result["step"] == "preflight"
    assert "tips differ" in result["detail"]


def test_after_restart_unpushed_commit_requires_manual_reconciliation(publish_repo, monkeypatch):
    _fail_push(monkeypatch)
    assert store.git_publish("data: pin editor")["committed"] is True
    monkeypatch.setattr(store, "_pending_publish", None)

    result = store.git_publish("data: pin editor")

    assert result["ok"] is False and result["step"] == "preflight"
    assert "Reconcile" in result["detail"]


def test_missing_upstream_does_not_create_a_commit(publish_repo):
    git, _ = publish_repo
    before = git("rev-parse", "HEAD")
    git("branch", "--unset-upstream")

    result = store.git_publish("data: pin editor")

    assert result["ok"] is False and result["step"] == "preflight"
    assert git("rev-parse", "HEAD") == before
