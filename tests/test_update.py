import httpx
import respx

from plextube.config import Settings
from plextube.services import update
from plextube.services.update import (
    BUILD_LABEL,
    VERSION_LABEL,
    YTDLP_LABEL,
    RegistryClient,
    UpdateInfo,
    check_for_update,
    parse_image,
)

REG = "https://registry.example"
REALM = "https://gitlab.example/jwt/auth"
CHALLENGE = f'Bearer realm="{REALM}",service="container_registry"'
IMAGE = "registry.example/swenske/plextube:latest"


def test_parse_image():
    assert parse_image("registry.example:8443/swenske/plextube:latest") == (
        "https://registry.example:8443",
        "swenske/plextube",
        "latest",
    )
    assert parse_image("registry.example/a/b") == ("https://registry.example", "a/b", "latest")
    assert parse_image("localhost:5000/x:1")[0] == "http://localhost:5000"


def _labels(version="1.3.0", build="915", ytdlp="2026.09.01"):
    return {VERSION_LABEL: version, BUILD_LABEL: build, YTDLP_LABEL: ytdlp}


def _mock_registry(index_annotations=None, labels=None, attestation=False):
    """A registry needing a token; :latest is an index (annotated or not) -> amd64 manifest -> config."""
    labels = labels or _labels()

    def manifests(request):
        if "Authorization" not in request.headers:
            return httpx.Response(401, headers={"WWW-Authenticate": CHALLENGE})
        if request.url.path.endswith("/manifests/latest"):
            entries = [
                {"digest": "sha256:arm", "platform": {"architecture": "arm64", "os": "linux"}},
                {"digest": "sha256:amd", "platform": {"architecture": "amd64", "os": "linux"}},
            ]
            if attestation:
                entries.insert(
                    0,
                    {
                        "digest": "sha256:att",
                        "platform": {"architecture": "unknown", "os": "unknown"},
                        "annotations": {"vnd.docker.reference.type": "attestation-manifest"},
                    },
                )
            body = {"manifests": entries}
            if index_annotations:
                body["annotations"] = index_annotations
            return httpx.Response(200, json=body)
        if request.url.path.endswith("/manifests/sha256:amd"):
            return httpx.Response(200, json={"config": {"digest": "sha256:cfg"}})
        return httpx.Response(404)

    respx.get(url__regex=rf"{REG}/v2/swenske/plextube/manifests/.*").mock(side_effect=manifests)
    respx.get(f"{REG}/v2/swenske/plextube/blobs/sha256:cfg").mock(
        return_value=httpx.Response(200, json={"config": {"Labels": labels}})
    )
    return respx.get(REALM).mock(return_value=httpx.Response(200, json={"token": "t"}))


@respx.mock
def test_labels_from_platform_manifest_anonymous(monkeypatch):
    monkeypatch.setattr(update.platform, "machine", lambda: "x86_64")
    token = _mock_registry(attestation=True)
    c = RegistryClient(IMAGE, None, None)
    assert c.latest_labels()[VERSION_LABEL] == "1.3.0"
    assert "Authorization" not in token.calls.last.request.headers  # anonymous token request
    assert token.calls.last.request.url.params["scope"] == "repository:swenske/plextube:pull"


@respx.mock
def test_labels_from_index_annotations_with_credentials():
    token = _mock_registry(index_annotations=_labels(version="2.0.0"))
    c = RegistryClient(IMAGE, "user", "pw")
    assert c.latest_labels()[VERSION_LABEL] == "2.0.0"
    assert token.calls.last.request.headers["Authorization"].startswith("Basic ")


def _running(monkeypatch, version="1.2.3", build="900", ytdlp="2026.08.19"):
    monkeypatch.setattr(update, "current_version", lambda: version)
    monkeypatch.setattr(update, "current_build", lambda: build)
    monkeypatch.setattr(update, "current_ytdlp", lambda: ytdlp)


@respx.mock
def test_new_release_detected(monkeypatch):
    _running(monkeypatch)
    _mock_registry(labels=_labels(version="1.3.0"))
    info = check_for_update(Settings(image=IMAGE), None, None)
    assert info.kind == "version" and info.latest == "1.3.0" and info.error is None


@respx.mock
def test_ytdlp_refresh_detected(monkeypatch):
    _running(monkeypatch)
    _mock_registry(labels=_labels(version="1.2.3", build="950", ytdlp="2026.10.01"))
    info = check_for_update(Settings(image=IMAGE), None, None)
    assert info.kind == "ytdlp" and not info.available and info.latest_ytdlp == "2026.10.01"


@respx.mock
def test_up_to_date_and_ordering(monkeypatch):
    _running(monkeypatch, version="1.10.0", ytdlp="2026.08.19")
    _mock_registry(labels=_labels(version="1.9.9", ytdlp="2026.8.19"))  # PyPI-normalized label
    info = check_for_update(Settings(image=IMAGE), None, None)
    assert info.kind == "ok" and not info.available and not info.ytdlp_refreshed
    assert not UpdateInfo(current="0.0.0", build="dev", latest="9.9.9").available


@respx.mock
def test_errors_are_reported_not_raised(monkeypatch):
    _running(monkeypatch)
    _mock_registry()
    respx.get(REALM).mock(return_value=httpx.Response(403))
    info = check_for_update(Settings(image=IMAGE), None, None)
    assert info.kind == "error" and "anonymous" in info.error
    respx.get(REALM).mock(return_value=httpx.Response(503))
    info = check_for_update(Settings(image=IMAGE), None, None)
    assert "unavailable" in info.error
    respx.get(REALM).mock(side_effect=httpx.ConnectTimeout("slow"))
    info = check_for_update(Settings(image=IMAGE), None, None)
    assert info.error and info.kind == "error"
    assert check_for_update(Settings(image=""), None, None).error.startswith("no image")
