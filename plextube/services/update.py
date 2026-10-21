"""Detect a newer plextube image in the container registry.

The image carries its CI build id in the OCI label ``org.opencontainers.image.version`` (and in
``/app/BUILD_RELEASE`` inside the container). The check fetches the manifest of the configured tag
with the registry v2 API (token auth, a read_registry deploy token is enough) and compares labels.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import httpx

from ..config import Settings
from ..settings_store import AppSettings
from .notify import ntfy

log = logging.getLogger("plextube.update")

VERSION_LABEL = "org.opencontainers.image.version"
BUILD_FILE = Path("/app/BUILD_RELEASE")
MANIFEST_TYPES = ", ".join(
    [
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    ]
)


class UpdateError(Exception):
    pass


@dataclass
class UpdateInfo:
    current: str
    latest: str | None = None
    checked_at: datetime | None = None
    error: str | None = None

    @property
    def available(self) -> bool:
        return bool(self.latest) and self.current != "dev" and self.latest != self.current


def current_build() -> str:
    try:
        return BUILD_FILE.read_text().strip() or "dev"
    except OSError:
        return "dev"


def parse_image(image: str) -> tuple[str, str, str]:
    """'registry.example:8443/group/name:tag' -> ('https://registry.example:8443', 'group/name', 'tag')."""
    host, _, rest = image.partition("/")
    if not rest:
        raise UpdateError(f"not a registry image reference: {image}")
    path, sep, tag = rest.rpartition(":")
    if not sep or "/" in tag:
        path, tag = rest, "latest"
    scheme = "http" if host.startswith(("localhost", "127.")) else "https"
    return f"{scheme}://{host}", path, tag


class RegistryClient:
    def __init__(self, image: str, user: str | None, password: str | None, timeout: float = 15.0):
        self.base, self.repo, self.tag = parse_image(image)
        self.auth = (user, password) if user else None
        self._client = httpx.Client(timeout=timeout, follow_redirects=True)
        self._token: str | None = None

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": MANIFEST_TYPES}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    def _get(self, path: str) -> httpx.Response:
        resp = self._client.get(self.base + path, headers=self._headers())
        if resp.status_code == 401 and self._token is None:
            self._token = self._fetch_token(resp.headers.get("www-authenticate", ""))
            resp = self._client.get(self.base + path, headers=self._headers())
        if resp.status_code == 401:
            raise UpdateError("registry refused the credentials (PLEXTUBE_REGISTRY_USER / _PASSWORD)")
        if resp.status_code == 404:
            raise UpdateError(f"{self.repo}:{self.tag} not found in the registry")
        resp.raise_for_status()
        return resp

    def _fetch_token(self, challenge: str) -> str:
        params = dict(re.findall(r'(\w+)="([^"]*)"', challenge))
        realm = params.get("realm")
        if not realm:
            raise UpdateError("the registry did not offer a token endpoint")
        query = {"service": params.get("service", ""), "scope": f"repository:{self.repo}:pull"}
        resp = self._client.get(realm, params=query, auth=self.auth)
        if resp.status_code in (401, 403):
            raise UpdateError("registry refused the credentials (PLEXTUBE_REGISTRY_USER / _PASSWORD)")
        resp.raise_for_status()
        data = resp.json()
        token = data.get("token") or data.get("access_token")
        if not token:
            raise UpdateError("no token in the registry's answer")
        return token

    def latest_version(self) -> str | None:
        """The build id (version label) of the image the configured tag points to."""
        manifest = self._get(f"/v2/{self.repo}/manifests/{self.tag}").json()
        if "manifests" in manifest:  # multi-arch index: pick linux/amd64
            entries = manifest["manifests"]
            chosen = next(
                (
                    m
                    for m in entries
                    if (m.get("platform") or {}).get("architecture") == "amd64"
                    and (m.get("platform") or {}).get("os") == "linux"
                ),
                entries[0],
            )
            manifest = self._get(f"/v2/{self.repo}/manifests/{chosen['digest']}").json()
        config = self._get(f"/v2/{self.repo}/blobs/{manifest['config']['digest']}").json()
        labels = (config.get("config") or {}).get("Labels") or {}
        return labels.get(VERSION_LABEL)


def check_for_update(settings: Settings, app: AppSettings | None, previous: UpdateInfo | None) -> UpdateInfo:
    info = UpdateInfo(current=current_build())
    if not settings.image:
        info.error = "no image configured (PLEXTUBE_IMAGE)"
    else:
        try:
            info.latest = RegistryClient(
                settings.image, settings.registry_user, settings.registry_password
            ).latest_version()
            if info.latest is None:
                info.error = f"the image in the registry has no {VERSION_LABEL} label"
        except (httpx.HTTPError, UpdateError, KeyError, ValueError) as exc:
            info.error = str(exc)[:300]
    info.checked_at = datetime.now()
    if info.error:
        log.warning("update check failed: %s", info.error)
    elif info.available:
        log.info("update available: build %s (running %s)", info.latest, info.current)
        new_for_us = previous is None or previous.latest != info.latest
        if app is not None and app.ntfy_on_update and new_for_us:
            ntfy(
                app,
                "plextube: update available",
                f"Build {info.latest} is in the registry (running {info.current}).\n"
                "docker compose pull && docker compose up -d",
                tags="arrow_up",
                click=settings.base_url or None,
            )
    return info


def run_update_check() -> None:
    """Scheduler entry point: refresh the cached result."""
    from ..db.base import session_scope
    from ..runtime import rt
    from ..settings_store import load_settings

    with session_scope() as s:
        app = load_settings(s)
    rt.update = check_for_update(rt.settings, app, rt.update)
