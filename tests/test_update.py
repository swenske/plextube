import httpx
import respx

from plextube.config import Settings
from plextube.services import update
from plextube.services.update import RegistryClient, UpdateInfo, check_for_update, parse_image

REG = "https://registry.example:8443"
CHALLENGE = 'Bearer realm="https://gitlab.example/jwt/auth",service="container_registry"'


def test_parse_image():
    assert parse_image("registry.example:8443/swenske/plextube:latest") == (REG, "swenske/plextube", "latest")
    assert parse_image("registry.example/a/b") == ("https://registry.example", "a/b", "latest")
    assert parse_image("localhost:5000/x:1")[0] == "http://localhost:5000"


def _mock_registry(label="915"):
    def manifests(request):
        if "Authorization" not in request.headers:
            return httpx.Response(401, headers={"WWW-Authenticate": CHALLENGE})
        if request.url.path.endswith("/manifests/latest"):
            return httpx.Response(
                200,
                json={
                    "manifests": [
                        {"digest": "sha256:arm", "platform": {"architecture": "arm64", "os": "linux"}},
                        {"digest": "sha256:amd", "platform": {"architecture": "amd64", "os": "linux"}},
                    ]
                },
            )
        if request.url.path.endswith("/manifests/sha256:amd"):
            return httpx.Response(200, json={"config": {"digest": "sha256:cfg"}})
        return httpx.Response(404)

    respx.get(url__regex=rf"{REG}/v2/swenske/plextube/manifests/.*").mock(side_effect=manifests)
    respx.get(f"{REG}/v2/swenske/plextube/blobs/sha256:cfg").mock(
        return_value=httpx.Response(
            200, json={"config": {"Labels": {"org.opencontainers.image.version": label}}}
        )
    )


@respx.mock
def test_latest_version_with_token_and_index():
    _mock_registry()
    token = respx.get("https://gitlab.example/jwt/auth").mock(
        return_value=httpx.Response(200, json={"token": "t"})
    )
    c = RegistryClient("registry.example:8443/swenske/plextube:latest", "user", "pw")
    assert c.latest_version() == "915"
    assert token.calls.last.request.headers["Authorization"].startswith("Basic ")
    assert token.calls.last.request.url.params["scope"] == "repository:swenske/plextube:pull"


@respx.mock
def test_check_for_update_reports_and_handles_refusal(monkeypatch):
    monkeypatch.setattr(update, "current_build", lambda: "912")
    _mock_registry()
    respx.get("https://gitlab.example/jwt/auth").mock(return_value=httpx.Response(200, json={"token": "t"}))
    settings = Settings(
        image="registry.example:8443/swenske/plextube:latest", registry_user="u", registry_password="p"
    )
    info = check_for_update(settings, None, None)
    assert info.latest == "915" and info.available and info.error is None
    assert not UpdateInfo(current="915", latest="915").available
    assert not UpdateInfo(current="dev", latest="915").available
    respx.get("https://gitlab.example/jwt/auth").mock(return_value=httpx.Response(403))
    info = check_for_update(settings, None, None)
    assert info.error and "credentials" in info.error and not info.available
