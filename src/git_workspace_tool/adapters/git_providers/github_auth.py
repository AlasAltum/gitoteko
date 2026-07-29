from __future__ import annotations

"""GitHub authentication resolution for CLI-driven environments."""

import subprocess
from typing import Callable


def resolve_github_token(
    configured_token: str | None,
    *,
    gh_executable: str = "gh",
    timeout_seconds: float = 15.0,
    run_fn: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> str:
    """Resolve API credentials without coupling discovery to the GitHub CLI.

    An explicit environment token supports automated execution. Falling back to
    the authenticated ``gh`` credential store keeps local use convenient while
    the repository adapter itself continues to call GitHub's REST API directly.
    """
    if configured_token and configured_token.strip():
        return configured_token.strip()

    command = [gh_executable, "auth", "token"]
    try:
        result = run_fn(
            command,
            check=True,
            text=True,
            capture_output=True,
            timeout=timeout_seconds,
        )
    except FileNotFoundError as error:
        raise RuntimeError(
            "GitHub authentication requires GITHUB_TOKEN or an authenticated gh CLI"
        ) from error
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(
            f"GitHub CLI token lookup timed out after {timeout_seconds}s"
        ) from error
    except subprocess.CalledProcessError as error:
        details = (error.stderr or "").strip()
        suffix = f": {details}" if details else ""
        raise RuntimeError(
            "Unable to obtain GitHub credentials. Set GITHUB_TOKEN or run "
            f"'gh auth login'{suffix}"
        ) from error

    token = (result.stdout or "").strip()
    if not token:
        raise RuntimeError(
            "GitHub CLI returned an empty token. Set GITHUB_TOKEN or run 'gh auth login'"
        )

    return token
