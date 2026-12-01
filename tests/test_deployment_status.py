"""The deployment probe: connectivity, round-trip times and the slow-path note."""
import httpx
import pytest

from biocheminsight_harness import mcp_server


@pytest.fixture
def deployment(monkeypatch):
    """A transport that advances a fake clock by a configured number of
    seconds per host, so the probe measures exactly that delay."""
    latency = {}
    failing = set()
    clock = [0.0]

    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        clock[0] += latency.get(host, 0.02)
        if host in failing:
            return httpx.Response(500)
        return httpx.Response(200, json={})

    transport = httpx.MockTransport(handler)

    def get(url, **kw):
        assert "auth" not in kw
        kw.pop("verify", None)
        return httpx.Client(transport=transport).get(url, **kw)

    monkeypatch.setattr(mcp_server.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr(mcp_server, "biocheminsight_url",
                        lambda: "https://deploy.example")
    monkeypatch.setattr("biocheminsight_harness.config.harness_url",
                        lambda: "https://chem.example")
    monkeypatch.setattr("biocheminsight_harness.config.deployment_ocr_url",
                        lambda _base: "https://ocr.example")
    tools = {tool.name: tool.fn for tool in mcp_server.create_server()._tool_manager.list_tools()}
    return tools["deployment_status"], latency, failing


def test_reports_connectivity_and_roundtrip_for_every_endpoint(deployment):
    status, _latency, failing = deployment
    failing.add("chem.example")
    out = status()
    assert (out["pipeline"], out["harness_chemistry"], out["ocr_service"]) == (True, False, True)
    assert out["connected"] is True
    assert out["roundtrip_ms"] == {"pipeline": 20, "harness_chemistry": 20, "ocr_service": 20}
    assert "note" not in out


def test_warns_when_the_deployment_answers_slowly(deployment):
    status, latency, _failing = deployment
    latency["deploy.example"] = 1.5
    latency["chem.example"] = 2.25
    out = status()
    assert out["roundtrip_ms"] == {"pipeline": 1500, "harness_chemistry": 2250, "ocr_service": 20}
    assert "BIOCHEMINSIGHT_URL" in out["note"]
    assert out["connected"] is True


def test_a_slow_ocr_service_alone_does_not_trigger_the_note(deployment):
    status, latency, _failing = deployment
    latency["ocr.example"] = 3.0
    assert "note" not in status()


def test_remote_pipeline_skips_unconfigured_direct_ocr(deployment, monkeypatch):
    status, _latency, _failing = deployment
    monkeypatch.setattr("biocheminsight_harness.config.deployment_ocr_url", lambda _base: None)
    out = status()
    assert out["connected"] is True
    assert out["ocr_service"] is None
    assert out["ocr_service_state"] == "not_configured"
    assert "ocr_service" not in out["roundtrip_ms"]


def test_direct_ocr_defaults_apply_only_to_local_deployments(monkeypatch):
    from biocheminsight_harness.config import deployment_ocr_url

    monkeypatch.setattr("biocheminsight_harness.config._config", lambda: {})
    monkeypatch.delenv("OCR_URL", raising=False)
    monkeypatch.delenv("PADDLEOCR_URL", raising=False)
    assert deployment_ocr_url("https://deploy.example") is None
    assert deployment_ocr_url("http://127.0.0.1:8000") == "http://127.0.0.1:8010"
    monkeypatch.setenv("OCR_URL", "http://127.0.0.1:9090")
    assert deployment_ocr_url("https://deploy.example") == "http://127.0.0.1:9090"
