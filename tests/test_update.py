from __future__ import annotations

import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from ponte import cli
from ponte.update import UpdateError, UpdateResult, update_checkout


def _env() -> dict[str, str]:
    env = os.environ.copy()
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _run(args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=cwd,
        capture_output=True,
        text=True,
        env=_env(),
        check=True,
    )


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return _run(["git", "-C", str(repo), *args])


def _configure(repo: Path) -> None:
    _git(repo, "config", "user.name", "Ponte Test")
    _git(repo, "config", "user.email", "ponte@example.invalid")
    _git(repo, "config", "commit.gpgsign", "false")


def _commit(repo: Path, name: str, content: str, message: str) -> str:
    (repo / name).write_text(content, encoding="utf-8")
    _git(repo, "add", name)
    _git(repo, "commit", "-m", message)
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


@pytest.fixture
def repos(tmp_path: Path) -> SimpleNamespace:
    remote = tmp_path / "remote.git"
    _run(["git", "init", "--bare", "--initial-branch=main", str(remote)])

    seed = tmp_path / "seed"
    _run(["git", "clone", str(remote), str(seed)])
    _configure(seed)
    _commit(seed, "version.txt", "1\n", "initial")
    _git(seed, "push", "-u", "origin", "main")

    updater = tmp_path / "updater"
    _run(["git", "clone", str(remote), str(updater)])
    _configure(updater)
    return SimpleNamespace(remote=remote, seed=seed, updater=updater)


def _publish(repos: SimpleNamespace, name: str, content: str, message: str) -> str:
    commit = _commit(repos.seed, name, content, message)
    _git(repos.seed, "push")
    return commit


def test_update_fast_forwards_when_remote_is_ahead(repos: SimpleNamespace) -> None:
    new_commit = _publish(repos, "version.txt", "2\n", "release 2")
    old_commit = _git(repos.updater, "rev-parse", "HEAD").stdout.strip()

    result = update_checkout(repos.updater)

    assert result.status == "updated"
    assert result.root == repos.updater
    assert result.branch == "main"
    assert result.upstream == "origin/main"
    assert result.before == old_commit
    assert result.after == new_commit
    assert result.ahead == 0
    assert result.behind == 1
    assert result.dependencies_changed is False
    assert (repos.updater / "version.txt").read_text() == "2\n"
    assert _git(repos.updater, "rev-parse", "HEAD").stdout.strip() == new_commit


def test_update_reports_up_to_date(repos: SimpleNamespace) -> None:
    head = _git(repos.updater, "rev-parse", "HEAD").stdout.strip()

    result = update_checkout(repos.updater)

    assert result.status == "up-to-date"
    assert result.before == result.after == head
    assert result.ahead == 0
    assert result.behind == 0


def test_update_keeps_local_commits_ahead_of_remote(repos: SimpleNamespace) -> None:
    local_commit = _commit(repos.updater, "local.txt", "local work\n", "local work")

    result = update_checkout(repos.updater)

    assert result.status == "local-ahead"
    assert result.ahead == 1
    assert result.behind == 0
    assert result.before == result.after == local_commit
    assert (repos.updater / "local.txt").read_text() == "local work\n"


def test_update_refuses_diverged_history(repos: SimpleNamespace) -> None:
    _publish(repos, "version.txt", "2\n", "remote work")
    local_commit = _commit(repos.updater, "local.txt", "local work\n", "local work")

    with pytest.raises(UpdateError, match="ayrışmış"):
        update_checkout(repos.updater)

    assert _git(repos.updater, "rev-parse", "HEAD").stdout.strip() == local_commit
    assert (repos.updater / "version.txt").read_text() == "1\n"
    assert (repos.updater / "local.txt").read_text() == "local work\n"


def test_update_does_not_overwrite_dirty_changes(repos: SimpleNamespace) -> None:
    _publish(repos, "version.txt", "2\n", "remote update")
    old_commit = _git(repos.updater, "rev-parse", "HEAD").stdout.strip()
    (repos.updater / "version.txt").write_text("dirty local\n", encoding="utf-8")

    with pytest.raises(UpdateError, match="uygulanamadı"):
        update_checkout(repos.updater)

    assert (repos.updater / "version.txt").read_text() == "dirty local\n"
    assert _git(repos.updater, "rev-parse", "HEAD").stdout.strip() == old_commit
    assert not (repos.updater / ".git" / "MERGE_HEAD").exists()


def test_update_reports_dependency_file_change(repos: SimpleNamespace) -> None:
    _commit(repos.seed, "version.txt", "2\n", "release 2")
    _publish(repos, "pyproject.toml", '[project]\nname = "ponte"\n', "change deps")

    result = update_checkout(repos.updater)

    assert result.status == "updated"
    assert result.behind == 2
    assert result.dependencies_changed is True


def test_update_falls_back_to_origin_when_upstream_is_unset(
    repos: SimpleNamespace,
) -> None:
    _git(repos.updater, "branch", "--unset-upstream")
    new_commit = _publish(repos, "version.txt", "2\n", "release 2")

    result = update_checkout(repos.updater)

    assert result.status == "updated"
    assert result.upstream == "origin/main"
    assert result.after == new_commit


def test_update_rejects_detached_head(repos: SimpleNamespace) -> None:
    _git(repos.updater, "checkout", "--detach", "HEAD")
    old_commit = _git(repos.updater, "rev-parse", "HEAD").stdout.strip()

    with pytest.raises(UpdateError, match="detached HEAD"):
        update_checkout(repos.updater)

    assert _git(repos.updater, "rev-parse", "HEAD").stdout.strip() == old_commit


def test_update_requires_a_git_checkout(tmp_path: Path) -> None:
    with pytest.raises(UpdateError, match="git klonundan"):
        update_checkout(tmp_path)


def test_update_reports_fetch_failure(repos: SimpleNamespace) -> None:
    _git(repos.updater, "remote", "set-url", "origin", str(repos.remote) + "-missing")

    with pytest.raises(UpdateError, match="Uzak depo getirilemedi"):
        update_checkout(repos.updater)


def test_cli_update_prints_updated_commit_and_restart_hint(
    repos: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    old_commit = _git(repos.updater, "rev-parse", "HEAD").stdout.strip()
    new_commit = _publish(repos, "version.txt", "2\n", "release 2")
    monkeypatch.setattr(cli, "update_checkout", lambda: update_checkout(repos.updater))

    assert cli.main(["update"]) == 0

    out = capsys.readouterr().out
    assert f"{old_commit[:7]} → {new_commit[:7]}" in out
    assert "Ponte güncellendi" in out
    assert "ponte stop" in out


def test_cli_update_prints_up_to_date(
    repos: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(cli, "update_checkout", lambda: update_checkout(repos.updater))

    assert cli.main(["update"]) == 0
    assert "Ponte güncel" in capsys.readouterr().out


def test_cli_update_reports_error(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fail() -> UpdateResult:
        raise UpdateError("uzak depo yok")

    monkeypatch.setattr(cli, "update_checkout", fail)

    assert cli.main(["update"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Hata: uzak depo yok" in captured.err
