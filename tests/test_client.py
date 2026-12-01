"""REST client behavior against a mock transport."""
import json

import httpx
import pytest

from biocheminsight_harness.client import BioChemInsightClient


@pytest.fixture(autouse=True)
def connection_header(monkeypatch):
    monkeypatch.setattr("biocheminsight_harness.client.connection_headers",
                        lambda base, *, issuer=None: {"Authorization": "Bearer fixture"})


def _client(routes: dict[str, dict]) -> BioChemInsightClient:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path in routes:
            return httpx.Response(200, json=routes[path])
        return httpx.Response(404, json={"detail": "not found"})

    transport = httpx.MockTransport(handler)
    return BioChemInsightClient(base_url="https://mock",
                                http=httpx.Client(transport=transport))


def test_upload_returns_pdf_id(tmp_path):
    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(b"%PDF-1.4\n")
    client = _client({"/api/pdfs": {"pdf_id": "abc123", "total_pages": 9}})
    assert client.upload_pdf(pdf) == "abc123"


def test_start_full_pipeline_and_status():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tasks/full-pipeline":
            assert request.method == "POST"
            assert json.loads(request.content) == {
                "pdf_id": "abc123",
                "structure_filter_strictness": "strict",
                "assemble_markush": True,
                "perception_provider": "agent",
                "lang": "en",
            }
            return httpx.Response(200, json={"task_id": "t1"})
        assert request.url.path == "/api/tasks/t1"
        return httpx.Response(200, json={"task_id": "t1", "status": "running", "progress": 0.5})

    client = BioChemInsightClient(base_url="https://mock",
                                 http=httpx.Client(transport=httpx.MockTransport(handler)))
    task_id = client.start_full_pipeline("abc123")
    assert task_id == "t1"
    assert client.task(task_id)["status"] == "running"





def test_recovery_keeps_perception_in_the_calling_session():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/tasks/source/sar/recover"
        assert json.loads(request.content) == {"max_actions": 4, "perception_provider": "agent"}
        return httpx.Response(200, json={"task_id": "recovery"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        client = BioChemInsightClient(base_url="https://mock", http=http)
        assert client.start_sar_recovery("source", 4) == "recovery"


def test_fetch_and_download_patent_pdf(tmp_path):
    def handler(request):
        if request.method == "POST":
            assert request.url.path == "/api/patents/fetch"
            assert json.loads(request.content) == {"number": "WO2024163691A1"}
            return httpx.Response(202, json={"task_id": "import"})
        assert request.url.path == "/api/pdfs/example/file"
        return httpx.Response(200, content=b"%PDF-1.4")

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        client = BioChemInsightClient(base_url="https://mock", http=http)
        assert client.fetch_patent_pdf("WO2024163691A1") == "import"
        dest = client.download_pdf("example", tmp_path / "source.pdf")
        assert dest.read_bytes() == b"%PDF-1.4"


@pytest.mark.parametrize("provider", ["agent", "deployment"])
def test_retry_measurement_review_requires_agent_perception(provider):
    def handler(request):
        if request.method == "GET":
            assert request.url.path == "/api/tasks/original"
            return httpx.Response(200, json={"params": {"perception_provider": provider}})
        assert provider == "agent"
        assert request.url.path == "/api/tasks/original/retry"
        return httpx.Response(202, json={"task_id": "retry"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        client = BioChemInsightClient(base_url="https://mock", http=http)
        if provider == "agent":
            assert client.retry_measurement_review("original") == "retry"
        else:
            with pytest.raises(ValueError, match="only tasks that used agent perception"):
                client.retry_measurement_review("original")


def test_task_connection_is_issued_once(tmp_path, monkeypatch):
    from biocheminsight_harness import task_connection

    monkeypatch.setattr(task_connection, "_KEY_ROOT", tmp_path)
    issued = []
    token = "ab" * 32

    def handler(request):
        issued.append(request.url.path)
        return httpx.Response(201, json={"key": token})

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        assert task_connection.connection_headers("https://fixture") == {}
        headers = task_connection.connection_headers("https://fixture", issuer=http)
        assert headers == {"Authorization": "Bearer " + token}
        assert task_connection.connection_headers("https://fixture", issuer=http) == headers
        assert task_connection.connection_headers("https://other") == {}
        with pytest.raises(ValueError, match="require HTTPS"):
            task_connection.connection_headers("http://fixture", issuer=http)
    assert issued == ["/api/task-connections"]
    assert next(tmp_path.iterdir()).stat().st_mode & 0o077 == 0


def test_transfer_workspace_preserves_archive_and_uses_task_connection(tmp_path):
    def handler(request):
        assert request.method == "POST"
        assert request.headers["authorization"] == "Bearer fixture"
        if request.url.path == "/api/tasks/t1/workspace":
            assert json.loads(request.content) == {"include_source": True}
            return httpx.Response(200, content=b"workspace contents")
        assert request.url.path == "/api/workspaces/import"
        body = request.read()
        assert b"original-pdf" in body and b"workspace contents" in body
        return httpx.Response(201, json={"task": {"task_id": "imported"}})

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        client = BioChemInsightClient(base_url="https://mock", http=http)
        archive = client.download_workspace("t1", tmp_path / "task.bci", include_source=True)
        assert archive.read_bytes() == b"workspace contents"
        assert client.import_workspace(archive, pdf_id="original-pdf")["task"]["task_id"] == "imported"
