"""Detect a newer plextube image in the container registry.

Every published image carries three labels (and, on multi-arch indexes, the same values as index
annotations): ``org.opencontainers.image.version`` (the release), ``io.plextube.build`` (CI pipeline)
and ``io.plextube.ytdlp`` (the yt-dlp version baked in; the weekly rebuild changes it without a new
release). The check reads them from the registry v2 API with the usual token flow: anonymous for a
public project, or with the optional PLEXTUBE_REGISTRY_USER / _PASSWORD credentials.
"""

from __future__ import annotations

import logging
import platform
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
BUILD_LABEL = "io.plextube.build"
YTDLP_LABEL = "io.plextube.ytdlp"
BUILD_FILE = Path("/app/BUILD_RELEASE")
MANIFEST_TYPES = ", ".join(
    [
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    ]
)
_ARCH = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}


class UpdateError(Exception):
    pass


def current_build() -> str:
    try:
        return BUILD_FILE.read_text().strip() or "dev"
    except OSError:
        return "dev"


def current_version() -> str:
    from .. import __version__

    return __version__


def current_ytdlp() -> str:
    from .youtube import YoutubeService

    return YoutubeService.version()


def _version_key(v: str) -> tuple:
    """Order 1.10.0 after 1.9.3; non-numeric parts compare as strings after the numbers."""
    parts = re.split(r"[.\-+]", v.lstrip("v"))
    key = []
    for p in parts:
        key.append((0, int(p), "") if p.isdigit() else (1, 0, p))
    return tuple(key)


@dataclass
class UpdateInfo:
    current: str  # version running (0.0.0 outside an installed package)
    build: str = "dev"
    ytdlp: str = ""
    latest: str | None = None
    latest_build: str | None = None
    latest_ytdlp: str | None = None
    checked_at: datetime | None = None
    error: str | None = None

    @property
    def available(self) -> bool:
        """A newer release is published."""
        if not self.latest or self.current in ("0.0.0", "dev") or self.build == "dev":
            return False
        return _version_key(self.latest) > _version_key(self.current)

    @property
    def ytdlp_refreshed(self) -> bool:
        """Same release, but the image was rebuilt with a newer yt-dlp (weekly rebuild)."""
        if self.available or not self.latest or self.build == "dev" or not self.latest_ytdlp:
            return False
        # PyPI normalizes 2026.08.19 to 2026.8.19 (the label), yt-dlp reports 2026.08.19: compare parts
        return self.latest == self.current and _version_key(self.latest_ytdlp) != _version_key(self.ytdlp)

    @property
    def kind(self) -> str | None:
        if self.error:
            return "error"
        if self.available:
            return "version"
        if self.ytdlp_refreshed:
            return "ytdlp"
        return "ok" if self.latest else None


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
            raise UpdateError(self._denied())
        if resp.status_code == 404:
            raise UpdateError(f"{self.repo}:{self.tag} not found in the registry")
        if resp.status_code == 429 or resp.status_code >= 500:
            raise UpdateError(f"registry unavailable (HTTP {resp.status_code})")
        resp.raise_for_status()
        return resp

    def _denied(self) -> str:
        if self.auth:
            return "registry refused the credentials (PLEXTUBE_REGISTRY_USER / _PASSWORD)"
        return "registry refused anonymous access (private project? set PLEXTUBE_REGISTRY_USER / _PASSWORD)"

    def _fetch_token(self, challenge: str) -> str:
        params = dict(re.findall(r'(\w+)="([^"]*)"', challenge))
        realm = params.get("realm")
        if not realm:
            raise UpdateError("the registry did not offer a token endpoint")
        query = {"service": params.get("service", ""), "scope": f"repository:{self.repo}:pull"}
        resp = self._client.get(realm, params=query, auth=self.auth)
        if resp.status_code in (401, 403):
            raise UpdateError(self._denied())
        if resp.status_code == 429 or resp.status_code >= 500:
            raise UpdateError(f"token endpoint unavailable (HTTP {resp.status_code})")
        resp.raise_for_status()
        data = resp.json()
        token = data.get("token") or data.get("access_token")
        if not token:
            raise UpdateError("no token in the registry's answer")
        return token

    def latest_labels(self) -> dict[str, str]:
        """Labels of the image the configured tag points to, for this machine's architecture."""
        manifest = self._get(f"/v2/{self.repo}/manifests/{self.tag}").json()
        if "manifests" in manifest:  # OCI index / manifest list
            annotations = manifest.get("annotations") or {}
            if VERSION_LABEL in annotations:
                return dict(annotations)
            entries = [
                m
                for m in manifest["manifests"]
                if (m.get("annotations") or {}).get("vnd.docker.reference.type") != "attestation-manifest"
                and (m.get("platform") or {}).get("os") != "unknown"
            ]
            if not entries:
                raise UpdateError("the index has no platform manifest")
            wanted = _ARCH.get(platform.machine().lower(), "amd64")
            chosen = next(
                (m for m in entries if (m.get("platform") or {}).get("architecture") == wanted), entries[0]
            )
            manifest = self._get(f"/v2/{self.repo}/manifests/{chosen['digest']}").json()
        config = self._get(f"/v2/{self.repo}/blobs/{manifest['config']['digest']}").json()
        return dict((config.get("config") or {}).get("Labels") or {})


def check_for_update(settings: Settings, app: AppSettings | None, previous: UpdateInfo | None) -> UpdateInfo:
    info = UpdateInfo(current=current_version(), build=current_build(), ytdlp=current_ytdlp())
    if not settings.image:
        info.error = "no image configured (PLEXTUBE_IMAGE)"
    else:
        try:
            labels = RegistryClient(
                settings.image, settings.registry_user, settings.registry_password
            ).latest_labels()
            info.latest = labels.get(VERSION_LABEL)
            info.latest_build = labels.get(BUILD_LABEL)
            info.latest_ytdlp = labels.get(YTDLP_LABEL)
            if info.latest is None:
                info.error = f"the image in the registry has no {VERSION_LABEL} label"
        except (httpx.HTTPError, UpdateError, KeyError, ValueError, TypeError) as exc:
            info.error = str(exc)[:300] or exc.__class__.__name__
    info.checked_at = datetime.now()
    if info.error:
        log.warning("update check failed: %s", info.error)
        return info
    if info.kind in ("version", "ytdlp"):
        log.info(
            "update available: %s %s (running %s, yt-dlp %s)",
            info.kind,
            info.latest if info.kind == "version" else info.latest_ytdlp,
            info.current,
            info.ytdlp,
        )
        seen_before = previous is not None and (previous.latest, previous.latest_ytdlp) == (
            info.latest,
            info.latest_ytdlp,
        )  # one notification per published image
        if app is not None and app.ntfy_on_update and not seen_before:
            if info.kind == "version":
                text = f"plextube {info.latest} is out (running {info.current})."
            else:
                text = f"The image was rebuilt with yt-dlp {info.latest_ytdlp} (running {info.ytdlp})."
            ntfy(
                app,
                "plextube: update available",
                text + "\ndocker compose pull && docker compose up -d",
                tags="arrow_up",
                click=settings.base_url or None,
            )
    return info


def run_update_check() -> None:
    """Scheduler entry point: refresh the cached result."""
    from ..db.base import session_scope
    from ..runtime import rt
    from ..settings_store import load_settings

    if not rt.settings.update_check:
        return
    with session_scope() as s:
        app = load_settings(s)
    rt.update = check_for_update(rt.settings, app, rt.update)
