"""`ponte update`: fast-forward the editable git checkout from its upstream."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

GIT_TIMEOUT_SECONDS = 120

_NOT_A_CHECKOUT = (
    "Ponte bir git klonundan çalışmıyor. `ponte update` yalnızca klondan yapılan "
    "editable kurulumlarda kullanılabilir (`git clone` + `pipx install --editable .` "
    "veya `uv tool install --editable .`)."
)


class UpdateError(Exception):
    """A user-actionable reason the checkout could not be updated."""


@dataclass(frozen=True)
class UpdateResult:
    """Outcome of a successful comparison, with or without a fast-forward."""

    # "updated", "up-to-date", or "local-ahead"
    status: str
    root: Path
    branch: str
    upstream: str
    before: str
    after: str
    ahead: int
    behind: int
    dependencies_changed: bool = False


def _is_checkout(root: Path) -> bool:
    return (root / ".git").exists()


def default_checkout() -> Path:
    """Return the git clone that contains this Ponte package."""
    root = Path(__file__).resolve().parents[2]
    if not _is_checkout(root):
        raise UpdateError(_NOT_A_CHECKOUT)
    return root


def _git_error(completed: subprocess.CompletedProcess[str]) -> str:
    detail = (completed.stderr or completed.stdout or "").strip()
    if not detail:
        return f"çıkış kodu {completed.returncode}"
    return detail.splitlines()[-1][:500]


def _git(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    # Never let git wait for credentials on a terminal that may not be there.
    env["GIT_TERMINAL_PROMPT"] = "0"
    try:
        completed = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=GIT_TIMEOUT_SECONDS,
            env=env,
            check=False,
        )
    except FileNotFoundError as exc:
        raise UpdateError("Git bulunamadı; `ponte update` için git gerekli.") from exc
    except subprocess.TimeoutExpired as exc:
        raise UpdateError(f"`git {args[0]}` {GIT_TIMEOUT_SECONDS} saniyede tamamlanmadı.") from exc
    if check and completed.returncode != 0:
        raise UpdateError(f"`git {args[0]}` başarısız oldu: {_git_error(completed)}")
    return completed


def _current_branch(root: Path) -> str:
    branch_result = _git(root, "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
    branch = branch_result.stdout.strip()
    if branch_result.returncode != 0 or not branch:
        raise UpdateError(
            "HEAD bir dala işaret etmiyor (detached HEAD); otomatik güncelleme "
            "yapılmadı. Bir dala geçip yeniden deneyin."
        )
    return branch


def _upstream_and_remote(root: Path, branch: str) -> tuple[str, str]:
    upstream_result = _git(
        root,
        "rev-parse",
        "--abbrev-ref",
        "--symbolic-full-name",
        "@{u}",
        check=False,
    )
    upstream = upstream_result.stdout.strip()
    if upstream_result.returncode == 0 and upstream:
        remote_result = _git(root, "config", "--get", f"branch.{branch}.remote", check=False)
        remote = remote_result.stdout.strip() or upstream.split("/", 1)[0]
        return remote, upstream

    remote = "origin"
    origin_result = _git(root, "remote", "get-url", remote, check=False)
    if origin_result.returncode != 0:
        raise UpdateError(
            f"'{branch}' dalı için upstream tanımlı değil ve '{remote}' remote'u yok. "
            "Önce bir uzak depo ekleyip upstream tanımlayın."
        )
    return remote, f"{remote}/{branch}"


def update_checkout(root: Path | None = None) -> UpdateResult:
    """Fetch the upstream and fast-forward to it when the checkout is behind.

    Local commits, a diverged history, or changes that would be overwritten
    are never discarded: these cases raise UpdateError instead.
    """
    if root is None:
        root = default_checkout()
    if not _is_checkout(root):
        raise UpdateError(_NOT_A_CHECKOUT)

    branch = _current_branch(root)
    remote, upstream = _upstream_and_remote(root, branch)

    fetch_result = _git(root, "fetch", remote, check=False)
    if fetch_result.returncode != 0:
        raise UpdateError(f"Uzak depo getirilemedi ({remote}): {_git_error(fetch_result)}")

    remote_commit_result = _git(
        root, "rev-parse", "--verify", f"{upstream}^{{commit}}", check=False
    )
    remote_commit = remote_commit_result.stdout.strip()
    if remote_commit_result.returncode != 0 or not remote_commit:
        raise UpdateError(
            f"'{branch}' dalının uzak karşılığı '{upstream}' bulunamadı. "
            "Upstream'i `git branch --set-upstream-to=origin/<dal>` ile tanımlayın."
        )

    before = _git(root, "rev-parse", "HEAD").stdout.strip()
    counts = _git(root, "rev-list", "--left-right", "--count", f"HEAD...{upstream}").stdout.split()
    ahead, behind = int(counts[0]), int(counts[1])

    if behind == 0:
        return UpdateResult(
            status="up-to-date" if ahead == 0 else "local-ahead",
            root=root,
            branch=branch,
            upstream=upstream,
            before=before,
            after=before,
            ahead=ahead,
            behind=0,
        )

    if ahead > 0:
        raise UpdateError(
            f"Yerel '{branch}' dalı '{upstream}' ile ayrışmış "
            f"({ahead} yerel, {behind} uzak commit). Otomatik güncelleme yapılmadı; "
            "değişikliklerinizi kontrol edip elle birleştirin."
        )

    merge_result = _git(root, "merge", "--ff-only", upstream, check=False)
    if merge_result.returncode != 0:
        raise UpdateError(
            "Güncelleme uygulanamadı (yerel değişiklikler çakışıyor olabilir): "
            f"{_git_error(merge_result)} Yerel değişiklikleri commit edin veya "
            "stash'leyip yeniden deneyin."
        )

    after = _git(root, "rev-parse", "HEAD").stdout.strip()
    if after != remote_commit:
        raise UpdateError("Güncelleme doğrulanamadı: yerel HEAD beklenen uzak commit'e eşit değil.")

    diff_result = _git(
        root,
        "diff",
        "--name-only",
        before,
        after,
        "--",
        "pyproject.toml",
        check=False,
    )
    dependencies_changed = (
        diff_result.returncode == 0 and diff_result.stdout.strip() == "pyproject.toml"
    )
    return UpdateResult(
        status="updated",
        root=root,
        branch=branch,
        upstream=upstream,
        before=before,
        after=after,
        ahead=0,
        behind=behind,
        dependencies_changed=dependencies_changed,
    )
