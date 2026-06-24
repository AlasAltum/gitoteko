from __future__ import annotations

"""GitLab Cloud provider adapter.

Implements GitProviderPort for GitLab.com (or self-hosted) using the REST API v4.
Lists all immediate projects within a group and extracts SSH clone URLs.
"""

import json
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from git_workspace_tool.domain.entities import Repository, WorkspaceId
from git_workspace_tool.domain.ports import GitProviderPort


class GitLabCloudGitProviderAdapter(GitProviderPort):
    """Adapter that discovers repositories from a GitLab group via REST API v4.

    Why: enables the workspace scanner to operate on GitLab groups the same way
    it operates on Bitbucket workspaces, keeping the core use case provider-agnostic.
    """

    def __init__(
        self,
        *,
        api_base_url: str = "https://gitlab.com",
        token: str | None = None,
        timeout_seconds: float = 30.0,
        urlopen_fn: Callable[..., Any] = urlopen,
    ) -> None:
        self._api_base_url = api_base_url.rstrip("/")
        self._token = token
        self._timeout_seconds = timeout_seconds
        self._urlopen_fn = urlopen_fn

    def list_repositories(self, workspace: WorkspaceId) -> list[Repository]:
        """List all immediate projects in the given GitLab group.

        Uses paginated GET /api/v4/groups/:id/projects with per_page=100.
        """
        encoded_group = quote(workspace, safe="")
        base_url = f"{self._api_base_url}/api/v4/groups/{encoded_group}/projects"

        repositories: list[Repository] = []
        page = 1

        while True:
            url = f"{base_url}?per_page=100&page={page}&include_subgroups=false"
            items = self._request_json_list(url)

            if not items:
                break

            for item in items:
                if not isinstance(item, dict):
                    continue
                repository = self._map_repository(item)
                if repository is not None:
                    repositories.append(repository)

            if len(items) < 100:
                break

            page += 1

        return repositories

    def get_clone_url(self, repository: Repository) -> str:
        """Return the SSH clone URL stored in the repository entity."""
        return repository.clone_url

    def _request_json_list(self, url: str) -> list[Any]:
        """Execute GET request and parse JSON array response."""
        request = Request(url, headers=self._build_headers())
        try:
            with self._urlopen_fn(request, timeout=self._timeout_seconds) as response:
                content = response.read()
        except HTTPError as error:
            raise RuntimeError(
                f"GitLab API request failed with HTTP {error.code} for URL: {url}"
            ) from error
        except URLError as error:
            raise RuntimeError(
                f"GitLab API request failed for URL: {url}: {error.reason}"
            ) from error

        try:
            parsed = json.loads(content)
        except json.JSONDecodeError as error:
            raise RuntimeError(
                f"Invalid JSON received from GitLab API for URL: {url}"
            ) from error

        if not isinstance(parsed, list):
            raise RuntimeError(
                "Unexpected GitLab API payload: top-level object must be a JSON array"
            )

        return parsed

    def _build_headers(self) -> dict[str, str]:
        """Build request headers with token authentication."""
        headers: dict[str, str] = {"Accept": "application/json"}

        if self._token:
            headers["PRIVATE-TOKEN"] = self._token

        return headers

    def _map_repository(self, payload: dict[str, Any]) -> Repository | None:
        """Map a GitLab project JSON object to a domain Repository entity."""
        path = payload.get("path")
        name = payload.get("name")
        ssh_url = payload.get("ssh_url_to_repo")

        if not isinstance(path, str) or not path.strip():
            return None

        repo_slug = path.strip()
        repo_name = name.strip() if isinstance(name, str) and name.strip() else repo_slug

        if not isinstance(ssh_url, str) or not ssh_url.strip():
            return None

        return Repository(name=repo_name, slug=repo_slug, clone_url=ssh_url.strip())
