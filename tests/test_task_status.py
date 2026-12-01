"""What task_status reports while a task runs and once it completes."""
import json

import httpx
import pytest

from biocheminsight_harness import mcp_server


def _session(monkeypatch, get, post):
    transport = httpx.MockTransport(lambda request: get(request) if request.method == "GET" else post(request))

    def call(client_method, url, **kw):
        assert "auth" not in kw
        kw.pop("verify", None)
        return getattr(httpx.Client(transport=transport), client_method)(url, **kw)

    monkeypatch.setattr(httpx, "get", lambda url, **kw: call("get", url, **kw))
    monkeypatch.setattr(httpx, "post", lambda url, **kw: call("post", url, **kw))
    monkeypatch.setattr("biocheminsight_harness.config.biocheminsight_url",
                        lambda: "https://deploy.example")
    return mcp_server.create_server()._mcp_server


def _run(coro):
    import asyncio
    return asyncio.run(coro)


async def _call(server, name, arguments):
    from mcp.shared.memory import create_connected_server_and_client_session

    async with create_connected_server_and_client_session(server) as session:
        return await session.call_tool(name, arguments)


def _task(status="running", progress=0.2, **extra):
    return {"task_id": "t1", "type": "full_pipeline", "status": status, "progress": progress,
            "message": "Working", "error": None, "created_at": "2026-11-27T10:00:00",
            "updated_at": "2026-11-27T10:05:00", **extra}


def _handler(states):
    """GET /api/tasks/t1 answers each state in order; perception requests stay empty."""
    remaining = list(states)

    def get(request):
        if request.url.path == "/api/tasks/t1":
            return httpx.Response(200, json=remaining.pop(0))
        return httpx.Response(200, json={"requests": [], "pending": 0})

    return get


def _status(server, monkeypatch=None):
    out = _run(_call(server, "task_status", {"task_id": "t1"}))
    return json.loads(out.content[0].text)


def test_status_carries_the_deployments_timestamps_and_queue_position(monkeypatch):
    def get(request):
        if request.url.path == "/api/tasks/t1":
            return httpx.Response(200, json=_task(queue_position=2))
        return httpx.Response(200, json={"requests": [], "pending": 0})

    server = _session(monkeypatch, get, lambda request: httpx.Response(500))
    out = _status(server)

    assert out["created_at"] == "2026-11-27T10:00:00"
    assert out["updated_at"] == "2026-11-27T10:05:00"
    assert out["queue_position"] == 2
    assert out["task_id"] == "t1"
    assert out["next_action"] == "poll"
    assert out["progress_display"] == "██░░░░░░░░ 20%"


@pytest.mark.parametrize("tool, arguments", [
    ("start_full_pipeline", {"pdf_id": "pdf-1"}),
    ("start_sar_recovery", {"task_id": "task-1"}),
])
def test_mcp_rejects_deployment_perception(monkeypatch, tool, arguments):
    from unittest.mock import MagicMock

    client_factory = MagicMock()
    monkeypatch.setattr("biocheminsight_harness.client.BioChemInsightClient", client_factory)
    server = mcp_server.create_server()._mcp_server
    result = _run(_call(server, tool, {**arguments, "perception_provider": "deployment"}))
    assert result.isError
    client_factory.assert_not_called()
    client_factory.return_value.__enter__.return_value = client_factory.return_value
    client_factory.return_value.submit_full_pipeline.return_value = {
        "task_id": "new-task", "status": "pending", "execution": {"plan": ["Review document"]},
    }
    client_factory.return_value.start_sar_recovery.return_value = "new-task"
    result = _run(_call(server, tool, arguments))
    assert not result.isError


def test_status_reports_server_timing(monkeypatch):
    get = _handler([
        _task(status="pending", queue_position=1, queued_ahead=0, queue_size=3, estimated_start_seconds=50),
        _task(progress=0.5, elapsed_seconds=120, estimated_remaining_seconds=105),
        _task(status="awaiting_perception", progress=0.5, elapsed_seconds=130),
    ])
    server = _session(monkeypatch, get, lambda request: httpx.Response(500))

    queued = _status(server)
    assert queued["estimated_start_seconds"] == 50
    assert queued["queued_ahead"] == 0
    assert queued["queue_size"] == 3
    running = _status(server)
    assert running["elapsed_seconds"] == 120
    assert running["eta_seconds"] == 105
    waiting = _status(server)
    assert waiting["elapsed_seconds"] == 130
    assert "eta_seconds" not in waiting


def test_deployment_task_status_needs_no_perception_request(monkeypatch):
    def get(request):
        assert request.url.path == "/api/tasks/t1"
        return httpx.Response(200, json=_task(
            params={"perception_provider": "deployment"},
            last_progress_at="2026-12-01T03:42:01+00:00",
        ))

    server = _session(monkeypatch, get, lambda request: httpx.Response(500))
    out = _status(server)

    assert out["next_action"] == "poll"
    assert out["perception_provider"] == "deployment"
    assert out["last_progress_at"] == "2026-12-01T03:42:01+00:00"


def test_a_completed_task_returns_download_and_table_links(monkeypatch):
    def get(request):
        if request.url.path == "/api/tasks/t1":
            return httpx.Response(200, json=_task(progress=1.0, status="completed", message="Completed"))
        return httpx.Response(200, json={"requests": [], "pending": 0})

    server = _session(monkeypatch, get, lambda request: httpx.Response(500))
    out = _status(server)

    assert out["progress_display"] == "██████████ 100%"
    assert out["result"]["export_url"] == "https://deploy.example/api/tasks/t1/exports"
    assert sorted(out["result"]["tables"]) == ["assays", "sar", "structures"]
    assert out["result"]["tables"]["structures"] == "https://deploy.example/api/tasks/t1/structures"


def test_task_list_trims_each_task_and_filters_by_status(monkeypatch):
    seen = {}

    def get(request):
        seen["query"] = dict(request.url.params)
        return httpx.Response(200, json={"tasks": [
            {"task_id": "t1", "type": "full_pipeline", "status": "completed", "progress": 1.0,
             "message": "Completed", "updated_at": "2026-11-27T09:00:00", "result_path": "/x", "params": {}},
            {"task_id": "t2", "type": "structures", "status": "running", "progress": 0.4,
             "message": "Working", "updated_at": "2026-11-27T09:30:00", "result_path": None, "params": {}},
        ]})

    server = _session(monkeypatch, get, lambda request: httpx.Response(500))
    out = json.loads(_run(_call(server, "task_list", {"status": "running"})).content[0].text)

    # the deployment filters on the status; the tool passes the query
    # through and trims each task to what a caller needs
    assert seen["query"]["status"] == "running"
    assert [task["task_id"] for task in out["tasks"]] == ["t1", "t2"]
    assert set(out["tasks"][0]) == {"task_id", "type", "status", "progress",
                                    "message", "updated_at"}


@pytest.mark.parametrize(("table", "key"), [
    ("structures", "records"),
    ("assays", "records"),
    ("merged", "records"),
    ("sar", "units"),
])
def test_task_tables_reads_deployment_records(monkeypatch, table, key):
    row = {"COMPOUND_ID": "A", "PAGE_NUM": 14}
    server = _session(monkeypatch, lambda request: httpx.Response(200, json={key: [row]}),
                      lambda request: httpx.Response(500))
    result = _run(_call(server, "task_tables", {"task_id": "t1", "table": table}))
    assert not result.isError
    assert json.loads(result.content[0].text) == row


@pytest.mark.parametrize(("task_type", "parameter"), [
    ("structure_extraction", "structureTask"),
    ("full_pipeline", "fullPipelineTask"),
])
def test_open_review_workspace_restores_pdf_and_task(monkeypatch, task_type, parameter):
    from urllib.parse import parse_qs, urlsplit

    task = _task(status="completed", pdf_id="pdf-1", type=task_type, progress=1)
    server = _session(monkeypatch, lambda request: httpx.Response(200, json=task),
                      lambda request: httpx.Response(500))
    result = _run(_call(server, "open_review_workspace", {"task_id": "t1"}))
    assert not result.isError
    url = urlsplit(json.loads(result.content[0].text)["url"])
    assert url.path == "/"
    assert parse_qs(url.query) == {"pdf": ["pdf-1"], parameter: ["t1"], "step": ["4"]}


def test_failed_recovery_reports_preserved_open_gaps(monkeypatch):
    get = _handler([_task(status="failed", progress=1, params={
        "sar_execution_status": "blocked_provider",
        "sar_open_gaps": 3,
    })])
    server = _session(monkeypatch, get, lambda request: httpx.Response(500))

    out = _status(server)
    assert out["recovery"] == {"status": "blocked_provider", "open_gaps": 3}
    assert "progress_display" not in out


def test_recovery_reports_gap_counts_by_field(monkeypatch):
    get = _handler([_task(status="completed", progress=1, params={
        "sar_execution_status": "partial",
        "sar_open_gaps": 3,
        "sar_gaps_by_field": {"independent_name": 1, "ownership": 2},
    })])
    server = _session(monkeypatch, get, lambda request: httpx.Response(500))

    assert _status(server)["recovery"]["gaps_by_field"] == {
        "independent_name": 1,
        "ownership": 2,
    }


@pytest.mark.parametrize(("state", "action"), [
    (_task("failed", retry_pages=[195], private=True, params={"perception_provider": "agent"}), "retry_measurement_review"),
    (_task("completed", type="patent_import", pdf_id="pdf", filename="patent.pdf"), "download_pdf"),
])
def test_status_surfaces_measurement_retry_and_patent_import(monkeypatch, state, action):
    server = _session(monkeypatch, _handler([state]), lambda request: httpx.Response(500))
    result = _status(server)
    assert result["next_action"] == action
    if action == "download_pdf":
        assert result["result"]["pdf_id"] == "pdf"
    else:
        assert result["retry_pages"] == [195]



def test_deployment_failure_offers_source_pdf_for_agent_extraction(monkeypatch):
    task = _task("failed", retry_pages=[195], pdf_id="pdf", params={"perception_provider": "deployment"})
    server = _session(monkeypatch, _handler([task]), lambda request: httpx.Response(500))
    status = _status(server)
    assert status["next_action"] == "stop"
    assert status["pdf_id"] == "pdf"


def test_status_exposes_execution_and_step_progress(monkeypatch):
    execution = {"plan": ["Review document"], "steps": [], "result_counts": {}, "usage": {"agent_tokens": None}}
    work = {"completed": 2, "total": 6, "unit": "pages", "estimated_remaining_seconds": 12}
    state = _task(execution=execution, work_progress=work, perception_pending=0)
    server = _session(monkeypatch, _handler([state]), lambda request: httpx.Response(500))
    result = _status(server)
    assert result["execution"] == execution
    assert result["work_progress"] == work
