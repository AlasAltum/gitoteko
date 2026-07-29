from __future__ import annotations

"""GitHub Cloud repository-discovery adapter."""

import json
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from git_workspace_tool.domain.entities import Repository, WorkspaceId
from git_workspace_tool.domain.ports import GitProviderPort


class GitHubCloudGitProviderAdapter(GitProviderPort):
    """Discover every repository visible in a GitHub organization.

    The adapter keeps GitHub-specific API, pagination, authentication, and clone
    transport details outside the provider-agnostic workspace scanner.
    """

    _SUPPORTED_CLONE_PROTOCOLS = {"https", "ssh"}

    def __init__(
        self,
        *,
        token: str,
        api_base_url: str = "https://api.github.com",
        clone_protocol: str = "https",
        timeout_seconds: float = 30.0,
        urlopen_fn: Callable[..., Any] = urlopen,
    ) -> None:
        normalized_protocol = clone_protocol.strip().lower()
        if normalized_protocol not in self._SUPPORTED_CLONE_PROTOCOLS:
            raise ValueError("GitHub clone protocol must be one of: https, ssh")

        self._token = token
        self._api_base_url = api_base_url.rstrip("/")
        self._clone_protocol = normalized_protocol
        self._timeout_seconds = timeout_seconds
        self._urlopen_fn = urlopen_fn

    def list_repositories(self, workspace: WorkspaceId) -> list[Repository]:
        """List all organization repositories visible to the authenticated user."""
        encoded_organization = quote(workspace, safe="")
        endpoint = f"{self._api_base_url}/orgs/{encoded_organization}/repos"
        repositories: list[Repository] = []
        page = 1

        while True:
            url = f"{endpoint}?type=all&per_page=100&page={page}"
            items = self._request_json_list(url)
            repositories.extend(self._map_repositories(items))

            if len(items) < 100:
                break
            page += 1

        return repositories

    def get_clone_url(self, repository: Repository) -> str:
        """Return the clone URL selected when the API payload was mapped."""
        return repository.clone_url

    def _request_json_list(self, url: str) -> list[Any]:
        request = Request(url, headers=self._build_headers())
        try:
            with self._urlopen_fn(request, timeout=self._timeout_seconds) as response:
                content = response.read()
        except HTTPError as error:
            raise RuntimeError(
                f"GitHub API request failed with HTTP {error.code} for URL: {url}"
            ) from error
        except URLError as error:
            raise RuntimeError(
                f"GitHub API request failed for URL: {url}: {error.reason}"
            ) from error

        try:
            parsed = json.loads(content)
        except json.JSONDecodeError as error:
            raise RuntimeError(
                f"Invalid JSON received from GitHub API for URL: {url}"
            ) from error

        if not isinstance(parsed, list):
            raise RuntimeError(
                "Unexpected GitHub API payload: top-level object must be a JSON array"
            )

        return parsed

    def _build_headers(self) -> dict[str, str]:
        return {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self._token}",
            "User-Agent": "gitoteko",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    def _map_repositories(self, items: list[Any]) -> list[Repository]:
        repositories: list[Repository] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            repository = self._map_repository(item)
            if repository is not None:
                repositories.append(repository)
        return repositories

    def _map_repository(self, payload: dict[str, Any]) -> Repository | None:
        slug = payload.get("name")
        full_name = payload.get("full_name")
        clone_url_key = "clone_url" if self._clone_protocol == "https" else "ssh_url"
        clone_url = payload.get(clone_url_key)

        if not isinstance(slug, str) or not slug.strip():
            return None
        if not isinstance(clone_url, str) or not clone_url.strip():
            return None

        repo_slug = slug.strip()
        repo_name = (
            full_name.strip()
            if isinstance(full_name, str) and full_name.strip()
            else repo_slug
        )
        return Repository(
            name=repo_name,
            slug=repo_slug,
            clone_url=clone_url.strip(),
        )
