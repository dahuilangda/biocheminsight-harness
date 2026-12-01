"""Chemistry client calls against the harness endpoints."""
import json

import httpx
import pytest

from biocheminsight_harness import chemistry
from biocheminsight_harness.config import harness_url


@pytest.fixture
def harness_http(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/harness/parse-notation":
            return httpx.Response(200, json={"tokens": ["ac", "I", "H", "Ogl"],
                                             "linear": True})
        if request.url.path == "/v1/harness/mass-arbitration":
            payload = json.loads(request.content.decode())
            return httpx.Response(200, json={"accepted": True,
                                             "convention": "exact",
                                             "delta": 0.0})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(httpx, "post",
                        lambda url, json=None, timeout=None, **kw:
                        httpx.Client(transport=transport).post(url, json=json,
                                                               timeout=timeout))


def test_parse_notation_calls_harness(harness_http):
    parsed = chemistry.parse_notation("ac-I-H-Ogl-T-I")
    assert parsed["tokens"][:2] == ["ac", "I"]


def test_mass_arbitration_round_trip(harness_http):
    verdict = chemistry.mass_arbitration("Cc1ccccc1", 92.063)
    assert verdict["accepted"] is True
    assert verdict["convention"] == "exact"


def test_default_url_points_at_deployment(monkeypatch):
    monkeypatch.delenv("BIOCHEMINSIGHT_HARNESS_URL", raising=False)
    monkeypatch.setattr("biocheminsight_harness.config._config", dict)
    monkeypatch.delenv("BIOCHEMINSIGHT_URL", raising=False)
    assert harness_url() == "https://www.biocheminsight.top"


def test_post_does_not_send_legacy_credentials(monkeypatch):
    monkeypatch.setenv("BIOCHEMINSIGHT_USER", "legacy-user")
    monkeypatch.setenv("BIOCHEMINSIGHT_PASS", "legacy-password")
    captured = {}

    class _Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {}

    def fake_post(url, **kw):
        captured.update(kw)
        return _Response()

    monkeypatch.setattr(httpx, "post", fake_post)
    chemistry._post("/v1/harness/parse-notation", {}, timeout=1.0)
    assert "auth" not in captured
    assert captured.get("verify", True) is True



def test_package_calls_use_the_workbench_and_chemistry_routes(monkeypatch):
    monkeypatch.setenv("BIOCHEMINSIGHT_URL", "https://workbench.example")
    monkeypatch.setenv("BIOCHEMINSIGHT_HARNESS_URL", "https://chemistry.example")
    calls = []

    def handle(request):
        calls.append((request.url.host, request.url.path, json.loads(request.content)))
        return httpx.Response(200, json={"image": "data:image/png;base64,AA=="})

    client = httpx.Client(transport=httpx.MockTransport(handle))
    monkeypatch.setattr(httpx, "post", lambda url, json, **_: client.post(url, json=json))

    chemistry.assemble_peptide("AGA", "sequence")
    chemistry.decompose_peptide("CCO")
    chemistry.render_structure("CCO", "source molfile", 420, 320)

    assert calls == [
        ("chemistry.example", "/v1/peptides/assemble", {"notation": "AGA", "format": "sequence"}),
        ("chemistry.example", "/v1/peptides/decompose", {"smiles": "CCO"}),
        ("workbench.example", "/api/chem/render", {"smiles": "CCO", "molblock": "source molfile", "width": 420, "height": 320, "image_format": "png"}),
    ]



def test_legacy_deployment_settings_use_public_origin(monkeypatch):
    from biocheminsight_harness.config import biocheminsight_url

    monkeypatch.setenv("BIOCHEMINSIGHT_URL", "https://cc.biocats.top:6066/")
    monkeypatch.setattr("biocheminsight_harness.config._config",
                        lambda: {"harness_url": "https://cc.biocats.top:6066"})
    assert biocheminsight_url() == harness_url() == "https://www.biocheminsight.top"
