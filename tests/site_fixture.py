"""A fixed GitHub payload for the site builder's tests.

`scripts/build-site.py --data` takes this shape instead of calling the API, so
the tests exercise the real builder without a network or a rate limit. The
version is deliberately not the one in `pyproject.toml`: a page that showed it
proved it came from the payload.
"""

from __future__ import annotations

VERSION = "1.2.3"
TAG = f"v{VERSION}"
DIGEST = "0123456789abcdef" * 4  # 64 hex characters, not a real artifact
RELEASE_URL = f"https://github.com/agniveshtm/flux/releases/tag/{TAG}"
DOWNLOAD_BASE = f"https://github.com/agniveshtm/flux/releases/download/{TAG}"

INSTALLER = f"flux-setup-{VERSION}.exe"
PORTABLE = "flux-windows-x64.zip"


def github_payload() -> dict:
    return {
        "releases": [
            {
                "tag_name": TAG,
                "name": f"Release {TAG}",
                "published_at": "2026-01-02T03:04:05Z",
                "html_url": RELEASE_URL,
                "draft": False,
                "prerelease": False,
                "body": (
                    "## What's Changed\n"
                    "- **Shiny** new thing by @someone in https://example.invalid/pull/1\n"
                    "- <script>alert('xss')</script>\n"
                ),
                "assets": [
                    {
                        "name": INSTALLER,
                        "size": 52_428_800,
                        "browser_download_url": f"{DOWNLOAD_BASE}/{INSTALLER}",
                    },
                    {
                        "name": f"{INSTALLER}.sha256",
                        "size": 88,
                        "browser_download_url": f"{DOWNLOAD_BASE}/{INSTALLER}.sha256",
                        "text": f"{DIGEST}  {INSTALLER}\n",
                    },
                    {
                        "name": PORTABLE,
                        "size": 33_554_432,
                        "browser_download_url": f"{DOWNLOAD_BASE}/{PORTABLE}",
                    },
                ],
            },
            {
                "tag_name": "v0.9.0",
                "name": "Release v0.9.0",
                "published_at": "2025-12-01T00:00:00Z",
                "html_url": "https://github.com/agniveshtm/flux/releases/tag/v0.9.0",
                "draft": False,
                "prerelease": False,
                "body": "- older release line\n",
                "assets": [],
            },
            {
                "tag_name": "v2.0.0",
                "name": "Draft that must never ship",
                "published_at": "2026-02-02T00:00:00Z",
                "html_url": "https://example.invalid/draft",
                "draft": True,
                "prerelease": False,
                "body": "- draft entry\n",
                "assets": [],
            },
            {
                "tag_name": "v2.0.1-rc1",
                "name": "Prerelease that must never ship",
                "published_at": "2026-02-03T00:00:00Z",
                "html_url": "https://example.invalid/rc",
                "draft": False,
                "prerelease": True,
                "body": "- rc entry\n",
                "assets": [],
            },
        ],
        "commits": [
            {
                "sha": "abcdef1234567890abcdef1234567890abcdef12",
                "html_url": "https://github.com/agniveshtm/flux/commit/abcdef1",
                "commit": {
                    "message": "feat(site): <b>bold</b> idea\n\nlonger body that must not show",
                    "author": {"date": "2026-01-02T03:04:05Z"},
                },
            },
            {
                "sha": "1234567890abcdef1234567890abcdef12345678",
                "html_url": "https://github.com/agniveshtm/flux/commit/1234567",
                "commit": {
                    "message": "docs(project): record the build\n",
                    "author": {"date": "2026-01-01T00:00:00Z"},
                },
            },
        ],
    }
