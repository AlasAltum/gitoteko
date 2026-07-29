from __future__ import annotations

import json
import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from git_workspace_tool.adapters.git_providers.github_auth import resolve_github_token
from git_workspace_tool.adapters.git_providers.github_cloud import GitHubCloudGitProviderAdapter
from git_workspace_tool.cli.config import load_config


class _FakeResponse:
    def __init__(self, payload) -> None:
        self._content = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._content

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        return None


class _QueuedUrlOpen:
    def __init__(self, payloads: list[list[dict]]) -> None:
        self._payloads = iter(payloads)
        self.calls = []

    def __call__(self, request, *, timeout: float):
        self.calls.append((request, timeout))
        return _FakeResponse(next(self._payloads))


def _project(index: int) -> dict:
    return {
        "name": f"repo-{index}",
        "full_name": f"revi-cl/repo-{index}",
        "clone_url": f"https://github.com/revi-cl/repo-{index}.git",
        "ssh_url": f"git@github.com:revi-cl/repo-{index}.git",
        "private": index % 2 == 0,
        "archived": index % 3 == 0,
        "fork": index % 5 == 0,
    }


class GitHubCloudGitProviderAdapterTests(unittest.TestCase):
    def test_lists_every_visible_repository_across_pages_using_https(self) -> None:
        first_page = [_project(index) for index in range(100)]
        second_page = [_project(100)]
        urlopen_fn = _QueuedUrlOpen([first_page, second_page])
        adapter = GitHubCloudGitProviderAdapter(
            token="secret-token",
            clone_protocol="https",
            urlopen_fn=urlopen_fn,
        )

        repositories = adapter.list_repositories("revi-cl")

        self.assertEqual(101, len(repositories))
        self.assertEqual("revi-cl/repo-0", repositories[0].name)
        self.assertEqual("repo-0", repositories[0].slug)
        self.assertEqual(
            "https://github.com/revi-cl/repo-0.git",
            repositories[0].clone_url,
        )
        self.assertEqual(2, len(urlopen_fn.calls))
        self.assertIn("page=1", urlopen_fn.calls[0][0].full_url)
        self.assertIn("page=2", urlopen_fn.calls[1][0].full_url)
        self.assertEqual(
            "Bearer secret-token",
            urlopen_fn.calls[0][0].get_header("Authorization"),
        )

    def test_uses_ssh_url_when_ssh_protocol_is_selected(self) -> None:
        urlopen_fn = _QueuedUrlOpen([[_project(1)]])
        adapter = GitHubCloudGitProviderAdapter(
            token="secret-token",
            clone_protocol="ssh",
            urlopen_fn=urlopen_fn,
        )

        repository = adapter.list_repositories("revi-cl")[0]

        self.assertEqual("git@github.com:revi-cl/repo-1.git", repository.clone_url)

    def test_url_encodes_the_organization_name(self) -> None:
        urlopen_fn = _QueuedUrlOpen([[]])
        adapter = GitHubCloudGitProviderAdapter(
            token="secret-token",
            urlopen_fn=urlopen_fn,
        )

        adapter.list_repositories("example organization")

        self.assertIn("/orgs/example%20organization/repos", urlopen_fn.calls[0][0].full_url)

    def test_rejects_unknown_clone_protocol(self) -> None:
        with self.assertRaisesRegex(ValueError, "https, ssh"):
            GitHubCloudGitProviderAdapter(token="secret-token", clone_protocol="git")


class GitHubAuthenticationTests(unittest.TestCase):
    def test_explicit_token_wins_without_invoking_gh(self) -> None:
        run_fn = Mock()

        token = resolve_github_token(" configured-token ", run_fn=run_fn)

        self.assertEqual("configured-token", token)
        run_fn.assert_not_called()

    def test_falls_back_to_authenticated_gh_token(self) -> None:
        run_fn = Mock(
            return_value=subprocess.CompletedProcess(
                args=["gh", "auth", "token"],
                returncode=0,
                stdout="gh-token\n",
                stderr="",
            )
        )

        token = resolve_github_token(None, run_fn=run_fn)

        self.assertEqual("gh-token", token)
        run_fn.assert_called_once_with(
            ["gh", "auth", "token"],
            check=True,
            text=True,
            capture_output=True,
            timeout=15.0,
        )

    def test_reports_missing_gh_authentication(self) -> None:
        run_fn = Mock(
            side_effect=subprocess.CalledProcessError(
                returncode=1,
                cmd=["gh", "auth", "token"],
                stderr="not logged in",
            )
        )

        with self.assertRaisesRegex(RuntimeError, "gh auth login"):
            resolve_github_token(None, run_fn=run_fn)


class GitHubConfigurationTests(unittest.TestCase):
    def _args(self):
        return SimpleNamespace(
            provider=None,
            workspace=None,
            base_dir=None,
            repo_slug=None,
            max_repos=None,
            repo_selection=None,
            random_seed=None,
            dry_run=True,
        )

    def test_github_defaults_to_https_and_standard_api(self) -> None:
        config = load_config(
            self._args(),
            {
                "GIT_PROVIDER": "github",
                "GIT_WORKSPACE": "revi-cl",
                "BASE_DIR": "/tmp/revi-cl",
            },
        )

        self.assertIsNone(config.github_token)
        self.assertEqual("https://api.github.com", config.github_api_base_url)
        self.assertEqual(30.0, config.github_timeout_seconds)
        self.assertEqual("https", config.github_clone_protocol)

    def test_github_configuration_accepts_token_and_ssh(self) -> None:
        config = load_config(
            self._args(),
            {
                "GIT_PROVIDER": "github",
                "GIT_WORKSPACE": "revi-cl",
                "BASE_DIR": "/tmp/revi-cl",
                "GITHUB_TOKEN": "env-token",
                "GITHUB_API_BASE_URL": "https://github.example/api/v3/",
                "GITHUB_TIMEOUT_SECONDS": "12.5",
                "GITHUB_CLONE_PROTOCOL": "SSH",
            },
        )

        self.assertEqual("env-token", config.github_token)
        self.assertEqual("https://github.example/api/v3/", config.github_api_base_url)
        self.assertEqual(12.5, config.github_timeout_seconds)
        self.assertEqual("ssh", config.github_clone_protocol)

    def test_rejects_invalid_clone_protocol(self) -> None:
        with self.assertRaisesRegex(ValueError, "GITHUB_CLONE_PROTOCOL"):
            load_config(
                self._args(),
                {
                    "GIT_PROVIDER": "github",
                    "GIT_WORKSPACE": "revi-cl",
                    "BASE_DIR": "/tmp/revi-cl",
                    "GITHUB_CLONE_PROTOCOL": "git",
                },
            )


if __name__ == "__main__":
    unittest.main()
