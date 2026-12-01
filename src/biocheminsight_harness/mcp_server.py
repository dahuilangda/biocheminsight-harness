"""MCP server: BioChemInsight tools for coding agents."""
from __future__ import annotations

import base64
import json
import re
import time
from datetime import datetime, timezone
from functools import partial, wraps
from pathlib import Path
from typing import Any, Literal

import httpx
from anyio import CapacityLimiter, to_thread

from . import chemistry
from . import coordination as coord
from . import decisions as decisions_mod
from . import ocr as ocr_mod
from . import pages as pages_mod
from . import report
from . import sar as sar_mod
from .config import biocheminsight_url, harness_url
from . import frontend
from . import identity
from .task_connection import connection_headers
from .shortcuts import install_shortcuts

_LONG_PERCEPTION_WAIT_SECONDS = 300

_IDLE_NOTES = {
    "awaiting_perception": "Perception answers received. Waiting to resume.",
    "pending": "Queued for a worker.",
}


def _perception_wait_seconds(task: dict) -> int | None:
    updated_at = task.get("updated_at")
    if task.get("status") != "awaiting_perception" or not updated_at:
        return None
    try:
        started = datetime.fromisoformat(updated_at)
    except ValueError:
        return None
    if started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    return max(0, int((datetime.now(timezone.utc) - started).total_seconds()))


def _write_measurement_prompt(session_id: str, out_dir: str, prompt: dict) -> Path:
    directory = Path(out_dir)
    directory.mkdir(parents=True, exist_ok=True)
    prefix = f"review_{session_id[:8]}_"
    indices = (
        int(match.group(1))
        for path in directory.glob(f"{prefix}*.txt")
        if (match := re.fullmatch(rf"{re.escape(prefix)}(\d+)\.txt", path.name))
    )
    index = max(indices, default=-1) + 1
    path = directory / f"{prefix}{index}.txt"
    path.write_text(json.dumps(prompt, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _task_state(task_id: str) -> dict:
    from .config import biocheminsight_url
    base = biocheminsight_url()
    response = httpx.get(f"{base}/api/tasks/{task_id}", timeout=30.0, headers=connection_headers(base))
    response.raise_for_status()
    return response.json()


def _result_links(task_id: str, task_type: str) -> dict:
    """Download links for a finished run."""
    from .config import biocheminsight_url
    base = biocheminsight_url().rstrip("/")
    return {"export_url": f"{base}/api/tasks/{task_id}/exports",
            "tables": frontend.task_table_urls(task_id, task_type)}


def _pending_perception(task_id: str) -> tuple[list[dict], int]:
    """Next bounded batch of the task's unanswered requests, and the true
    number still pending. A request about an image carries a `sheet_url`;
    one without it is a text question whose `prompt` is the whole request.
    The server's own file path is dropped because it is only meaningful
    on the server."""
    from .config import biocheminsight_url
    from .perception import batch_requests
    base = biocheminsight_url().rstrip("/")
    response = httpx.get(
        f"{base}/api/tasks/{task_id}/perception/requests", timeout=30.0, headers=connection_headers(base))
    response.raise_for_status()
    payload = response.json()
    requests = batch_requests(payload.get("requests", []))
    for request in requests:
        if request.pop("sheet", None):
            request["sheet_url"] = (
                f"{base}/api/tasks/{task_id}/perception/requests/"
                f"{request['request_id']}/sheet")
    return requests, int(payload.get("pending", 0) or 0)

def create_server():
    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP("biocheminsight-harness")

    transfer_capacity = CapacityLimiter(2)
    submission_capacity = CapacityLimiter(1)
    perception_capacity = CapacityLimiter(1)
    status_capacity = CapacityLimiter(4)

    def bounded_tool(capacity):
        def decorate(function):
            @wraps(function)
            async def execute(*args, **kwargs):
                return await to_thread.run_sync(partial(function, *args, **kwargs), limiter=capacity)

            return execute

        return decorate

    @mcp.tool()
    def configure_deployment(url: str, ocr_url: str = "",
                             harness_url_override: str = "") -> dict:
        """Save the deployment URLs used by subsequent tool calls."""
        from .config import save_deployment
        cfg = save_deployment(url, ocr_url or None,
                              harness_url_override or None)
        return {"configured": True,
                "biocheminsight_url": cfg.get("biocheminsight_url", url),
                "ocr_url": cfg.get("ocr_url", "")}

    @mcp.tool()
    def deployment_status() -> dict:
        """Check the pipeline, chemistry and any configured direct OCR endpoint."""
        from .config import deployment_ocr_url, harness_url

        def probe(url: str, *, json_response: bool = True) -> tuple[bool, int]:
            started = time.monotonic()
            try:
                response = httpx.get(url, timeout=5)
                content_type = response.headers.get("content-type", "").split(";", 1)[0]
                ok = response.is_success and (not json_response or content_type == "application/json")
            except httpx.HTTPError:
                ok = False
            return ok, round((time.monotonic() - started) * 1000)

        base = biocheminsight_url().rstrip("/")
        pipeline_ok, pipeline_ms = probe(f"{base}/api/capabilities")
        harness_ok, harness_ms = probe(f"{harness_url().rstrip('/')}/v1/skills")
        direct_ocr = deployment_ocr_url(base)
        ocr_ok, ocr_ms = probe(f"{direct_ocr.rstrip('/')}/healthz", json_response=False) if direct_ocr else (None, None)
        out = {"biocheminsight_url": base,
               "pipeline": pipeline_ok,
               "harness_chemistry": harness_ok,
               "ocr_service": ocr_ok,
               "connected": pipeline_ok,
               "roundtrip_ms": {"pipeline": pipeline_ms, "harness_chemistry": harness_ms}}
        if ocr_ms is None:
            out["ocr_service_state"] = "not_configured"
        else:
            out["roundtrip_ms"]["ocr_service"] = ocr_ms
        slow = [ms for ok, ms in ((pipeline_ok, pipeline_ms), (harness_ok, harness_ms))
                if ok and ms > 1000]
        if slow:
            out["note"] = ("The deployment answers in over a second per call. A parse "
                           "makes many small calls and uploads the PDF, so this adds up. "
                           "If the harness runs on the deployment's own host, set "
                           "BIOCHEMINSIGHT_URL to a local address.")
        return out

    @mcp.tool()
    def render_pages(pdf_path: str, page_numbers: list[int], out_path: str,
                     columns: int = 4, thumb_width: int = 320) -> str:
        """Render pages into one contact sheet, each panel captioned with
        its page number. Panels are small: enough to classify a page, not
        to read it. Pass page numbers in the order you want them laid out,
        left to right, top to bottom."""
        return str(pages_mod.render_contact_sheet(
            pdf_path, page_numbers, out_path, columns, thumb_width))

    @mcp.tool()
    def render_page(pdf_path: str, page: int, out_path: str,
                    dpi: int = 150) -> str:
        return str(pages_mod.render_page(pdf_path, page, out_path, dpi))

    @mcp.tool()
    def extract_page_images(pdf_path: str, pages: list[int],
                            out_dir: str) -> list[str]:
        """Extract embedded chart crops / structure plates at native
        resolution so you can read them with your own vision."""
        return [str(path) for path in pages_mod.extract_page_images(
            pdf_path, pages, out_dir)]

    @mcp.tool()
    def read_compound_labels(
        pdf_path: str, page: int, boxes: list[tuple[float, float, float, float]],
    ) -> dict:
        """Read numbered labels for structure boxes from the PDF text layer.

        Page numbers are one-based. Boxes use normalized left, top, right,
        bottom coordinates on the rendered page. Labels follow box order.
        """
        return identity.read_compound_labels(pdf_path, page, boxes)

    @mcp.tool()
    def record_structure_detection(out_path: str,
                                   decisions: list[dict]) -> dict:
        model = decisions_mod.record_structure_detection(
            out_path, {"decisions": decisions})
        return {"detected_pages": model.detected_pages(),
                "pages": len(model.decisions)}

    @mcp.tool()
    def record_measurement_discovery(out_path: str,
                                     decisions: list[dict]) -> dict:
        model = decisions_mod.record_measurement_discovery(
            out_path, {"decisions": decisions})
        return {"selected_pages": model.selected_pages(),
                "failed_pages": model.failed_pages(),
                "assay_names": model.assay_names()}

    @mcp.tool()
    def record_assay_reconciliation(out_path: str,
                                    decisions: list[dict]) -> dict:
        model = decisions_mod.record_assay_reconciliation(
            out_path, {"decisions": decisions})
        return {"decisions": len(model.decisions)}

    @mcp.tool()
    def pipeline_perception_requests(task_id: str) -> list[dict]:
        """Next bounded batch of the vision requests this task awaits
        (perception_batch_size, default 8). `task_status` already returns the
        same batch on every poll; call this only to pull the next batch
        without a status poll."""
        return _pending_perception(task_id)[0]

    @mcp.tool()
    def fetch_perception_sheet(task_id: str, request_id: str,
                               out_path: str) -> str:
        """Download the rendered sheet image for one pending perception
        request so you can read it with your vision."""
        from .config import biocheminsight_url
        url = (f"{biocheminsight_url().rstrip('/')}"
               f"/api/tasks/{task_id}/perception/requests/{request_id}/sheet")
        r = httpx.get(url, timeout=60.0, headers=connection_headers(biocheminsight_url()))
        r.raise_for_status()
        from pathlib import Path
        out = Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(r.content)
        return str(out)

    @mcp.tool()
    def pipeline_perception_answer(task_id: str, request_id: str,
                                   answer: str) -> dict:
        """Submit your answer for one pending pipeline perception request.
        The answer must satisfy the request's own output contract (return
        the JSON the prompt asks for, verbatim). The task resumes on its
        own after the last pending request is answered."""
        from .config import biocheminsight_url
        r = httpx.post(
            f"{biocheminsight_url().rstrip('/')}/api/tasks/{task_id}/perception/{request_id}/answer",
            json={"answer": answer}, timeout=30.0, headers=connection_headers(biocheminsight_url()))
        r.raise_for_status()
        return r.json()

    @mcp.tool()
    def record_monomer_dictionary(task_session_id: str, entries: list[dict],
                                  output_dir: str = "") -> dict:
        """Feed the document's own monomer definitions (code -> SMILES
        transcribed from its definition pages) into the session's
        codebook. Document-scoped: nothing crosses to another document;
        entries stay candidates until mass arbitration confirms them.
        Harvest this BEFORE run-chemistry whenever the document defines
        custom residues."""
        payload = {"entries": entries}
        if output_dir:
            payload["output_dir"] = output_dir
        from .config import harness_url
        r = httpx.post(
            f"{harness_url().rstrip('/')}/v1/agent-mode/{task_session_id}/monomer-dictionary",
            json=payload, timeout=60.0)
        r.raise_for_status()
        return r.json()

    @mcp.tool()
    def route_pages(pdf_path: str, pages: list[int],
                    page_types: dict[str, str] | None = None) -> dict:
        """Route pages to the deployment's OCR service or to your own
        vision, based on page type. Types in {rotated_table,
        compound_table, dense_layout} go to vision; the rest go to OCR
        with quality escalation back to you."""
        from .perception import PerceptionRouter
        types = {}
        for key, value in (page_types or {}).items():
            try:
                types[int(key)] = value
            except (TypeError, ValueError):
                raise ValueError(
                    f"page_types key {key!r} is not a page number") from None
        result = PerceptionRouter().route_pages(pdf_path, pages, types)
        return {"markdowns": {str(k): v for k, v in result["markdowns"].items()},
                "agent_pages": result["agent_pages"]}

    @mcp.tool()
    def ocr_pages(pdf_path: str, pages: list[int], out_path: str,
                  lang: str = "en") -> str:
        client = ocr_mod.OcrClient()
        markdowns = client.pages_markdown(pdf_path, pages, lang)
        out = Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(markdowns, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        return str(out)

    @mcp.tool(description="Assemble a peptide using the deployment's peptidecore library.")
    def assemble_peptide(notation: str, notation_format: Literal["helm", "biln", "fasta", "sequence"] = "helm") -> dict:
        return chemistry.assemble_peptide(notation, notation_format)

    @mcp.tool(description="Decompose a peptide structure into residue graphs and HELM using peptidecore.")
    def decompose_peptide(smiles: str) -> dict:
        return chemistry.decompose_peptide(smiles)

    @mcp.tool()
    def parse_peptide_notation(notation: str) -> dict:
        return chemistry.parse_notation(notation)

    @mcp.tool()
    def resolve_peptide_notation(notation: str,
                                 declared_mass: float | None = None,
                                 form: str = "", seq_id: str = "",
                                 smiles_reading: str = "",
                                 ion_mz: float | None = None,
                                 ion_charge: int | None = None) -> dict:
        return chemistry.resolve_notation(notation, declared_mass, form,
                                          seq_id, smiles_reading,
                                          ion_mz=ion_mz,
                                          ion_charge=ion_charge)

    @mcp.tool()
    def peptide_fragment_forms(smiles: str) -> dict:
        return chemistry.fragment_forms(smiles)

    @mcp.tool()
    def mass_arbitration(smiles: str, declared_mass: float | None = None,
                         tolerance: float = 0.8,
                         ion_mz: float | None = None,
                         ion_charge: int | None = None) -> dict:
        return chemistry.mass_arbitration(smiles, declared_mass, tolerance,
                                          ion_mz=ion_mz, ion_charge=ion_charge)

    @mcp.tool()
    @bounded_tool(transfer_capacity)
    def upload_pdf(path: str) -> str:
        from .client import BioChemInsightClient
        client = BioChemInsightClient()
        with client.http:
            return client.upload_pdf(path)

    @mcp.tool()
    @bounded_tool(submission_capacity)
    def fetch_patent_pdf(number: str) -> str:
        """Queue patent PDF import by publication number. Poll task_status for the PDF ID."""
        from .client import BioChemInsightClient
        client = BioChemInsightClient()
        with client.http:
            return client.fetch_patent_pdf(number)

    @mcp.tool()
    @bounded_tool(transfer_capacity)
    def download_pdf(pdf_id: str, dest_path: str) -> str:
        """Save the original server PDF to a local file path."""
        from .client import BioChemInsightClient
        client = BioChemInsightClient()
        with client.http:
            return str(client.download_pdf(pdf_id, dest_path))

    @mcp.tool()
    @bounded_tool(submission_capacity)
    def resume_task(task_id: str) -> dict:
        """Continue the same private task after interruption. Ask the user before
        resuming a failed or canceled task. Check task_status for pending answers."""
        from .client import BioChemInsightClient
        client = BioChemInsightClient()
        with client.http:
            task = client.resume_task(task_id)
        return {"task_id": task["task_id"], "status": task["status"], "message": task["message"]}

    @mcp.tool()
    @bounded_tool(submission_capacity)
    def retry_measurement_review(task_id: str) -> str:
        """Retry an agent task from its saved measurement reviews."""
        from .client import BioChemInsightClient
        client = BioChemInsightClient()
        with client.http:
            return client.retry_measurement_review(task_id)

    @mcp.tool()
    @bounded_tool(submission_capacity)
    def start_full_pipeline(pdf_id: str, strictness: str = "strict",
                            assemble_markush: bool = True,
                            perception_provider: Literal["agent"] = "agent",
                            previous_task_id: str | None = None) -> dict:
        """Start or attach to the current extraction of a PDF. Keep the returned task ID
        to monitor it and answer perception. Supply previous_task_id only when the user
        explicitly requests a new extraction after that task has ended."""
        from .client import BioChemInsightClient
        client = BioChemInsightClient()
        with client.http:
            task = client.submit_full_pipeline(
                pdf_id, structure_filter_strictness=strictness, assemble_markush=assemble_markush,
                previous_task_id=previous_task_id,
            )
        return {"task_id": task["task_id"], "status": task["status"],
                "plan": task["execution"]["plan"]}

    @mcp.tool()
    @bounded_tool(submission_capacity)
    def start_sar_recovery(task_id: str, max_actions: int = 8,
                           perception_provider: Literal["agent"] = "agent") -> str:
        """Start evidence recovery with perception answered in the coding session."""
        from .client import BioChemInsightClient
        client = BioChemInsightClient()
        with client.http:
            return client.start_sar_recovery(task_id, max_actions)

    @mcp.tool()
    @bounded_tool(status_capacity)
    def task_status(task_id: str) -> dict:
        """Check the current stage, progress, and next action. When
        next_action is perception_batch, load the requests with that tool
        and submit answers with perception_answers. Follow progress_display
        in user updates when the stage changes or at least once a minute.
        Read the plan after submission. The execution snapshot reports step durations,
        observed result counts, and reported usage. A work estimate applies to the
        current step. Completed extractions include result links."""
        task = _task_state(task_id)
        status = task.get("status")
        progress = float(task.get("progress") or 0.0)
        out = {"task_id": task_id, "status": status, "progress": progress,
               "message": task.get("message"), "error": task.get("error"),
               "created_at": task.get("created_at"), "updated_at": task.get("updated_at")}
        if status in {"pending", "running", "awaiting_perception", "completed"}:
            percent = 100 if status == "completed" else min(99, max(0, int(progress * 100)))
            filled = percent // 10
            out["progress_display"] = f"{'█' * filled}{'░' * (10 - filled)} {percent}%"
        for key in ("last_progress_at", "queue_position", "queued_ahead", "queue_size",
                    "elapsed_seconds", "estimated_start_seconds"):
            if task.get(key) is not None:
                out[key] = task[key]
        for key in ("execution", "work_progress"):
            if task.get(key) is not None:
                out[key] = task[key]
        if task.get("estimated_remaining_seconds") is not None:
            out["eta_seconds"] = task["estimated_remaining_seconds"]
        params = task.get("params") or {}
        if params.get("perception_provider"):
            out["perception_provider"] = params["perception_provider"]
        if params.get("sar_execution_status"):
            out["recovery"] = {
                "status": params["sar_execution_status"],
                "open_gaps": params.get("sar_open_gaps"),
            }
            if "sar_gaps_by_field" in params:
                out["recovery"]["gaps_by_field"] = params["sar_gaps_by_field"]
        if task.get("type") == "patent_import":
            if status == "completed":
                out["result"] = {key: task[key] for key in ("pdf_id", "filename") if task.get(key)}
                out["next_action"] = "download_pdf"
                return out
            if status in {"pending", "running"}:
                out["next_action"] = "poll"
                return out
        if status == "failed" and task.get("retry_pages"):
            out["retry_pages"] = task["retry_pages"]
            if out.get("perception_provider") == "agent" and task.get("private") is True:
                out["next_action"] = "retry_measurement_review"
            else:
                out["next_action"] = "stop"
                out["note"] = "To continue in the coding session, start an agent extraction with the source PDF ID."
                out["pdf_id"] = task.get("pdf_id")
            return out
        if status == "completed":
            out["result"] = _result_links(task_id, task.get("type", ""))
            coverage = {
                key: params[key]
                for key in ("detected_sequence_pages", "sequence_records_count", "sequence_records_incomplete",
                            "sequence_listing", "structure_evidence_gaps", "result_evidence_gaps", "measurement_review_gaps",
                            "failed_structure_pages", "unreviewed_structure_pages",
                            "failed_assay_pages", "missing_assay_names")
                if key in params
            }
            if coverage:
                out["result"]["coverage"] = coverage
        if status in {"failed", "canceled"} and task.get("private") and out.get("perception_provider") == "agent":
            out["next_action"] = "resume_task"
            return out
        if status in {"completed", "failed", "canceled"}:
            out["next_action"] = "download_task_result" if status == "completed" else "stop"
            return out
        if out.get("perception_provider") == "deployment":
            out["next_action"] = "poll"
            return out
        pending = task.get("perception_pending")
        requests = []
        if pending is None:
            requests, pending = _pending_perception(task_id)
        if requests or pending:
            out["awaiting_perception"] = {"pending": pending, "requests": requests}
            out.pop("eta_seconds", None)
            out["progress_display"] = f"Waiting for agent perception ({pending} pending)"
            out["next_action"] = "perception_batch"
            out["resume_hint"] = (
                f"In a new Harness session, call task_status with task_id={task_id} "
                "and follow next_action to continue the same task."
            )
            waited = _perception_wait_seconds(task)
            if waited is not None:
                out["perception_wait_seconds"] = waited
                if waited >= _LONG_PERCEPTION_WAIT_SECONDS:
                    out["note"] = (
                        "This stage has been waiting for at least 5 minutes. "
                        "If the agent session closed, continue in a new Harness session."
                    )
            return out
        if status in _IDLE_NOTES:
            out["note"] = _IDLE_NOTES[status]
            if status == "awaiting_perception":
                out["progress_display"] = "Waiting to resume"
        out["next_action"] = "poll"
        return out

    @mcp.tool()
    def task_list(status: str = "") -> dict:
        """Recent pipeline tasks of the deployment, latest first: each with
        id, type, status, progress, message, updated_at. `status` narrows
        to one status (running, awaiting_perception, completed, failed).
        Lists shared job status. Editing and perception require task ownership."""
        from .config import biocheminsight_url
        r = httpx.get(
            f"{biocheminsight_url().rstrip('/')}/api/tasks",
            params={"status": status or "all", "sort_by": "updated_at",
                    "sort_dir": "desc", "page_size": 20},
            timeout=30.0, headers=connection_headers(biocheminsight_url()))
        r.raise_for_status()
        return {"tasks": [{key: task.get(key) for key in ("task_id", "type", "status",
                                                          "progress", "message", "updated_at")}
                          for task in r.json().get("tasks") or []]}

    @mcp.tool()
    @bounded_tool(perception_capacity)
    def perception_batch(task_id: str, limit: int = 0) -> list:
        """Next batch of the task's unanswered requests, ready to answer: for
        each request a text block with its id, task name, prompt and any
        earlier answer of yours that was rejected, followed by its sheet image
        when it has one. A sheet that shows several numbered images takes
        one object keyed by the number. Read
        every block, answer the whole batch with perception_answers, then call
        again until nothing is pending. Pass a smaller `limit` when the sheets
        are large."""
        from mcp.types import ImageContent, TextContent
        from .config import biocheminsight_url
        headers = connection_headers(biocheminsight_url())
        requests, pending = _pending_perception(task_id)
        if limit > 0:
            requests = requests[:limit]
        blocks = []
        for index, request in enumerate(requests, 1):
            sheet_url = request.pop("sheet_url", None)
            blocks.append(TextContent(
                type="text",
                text=json.dumps({**request, "index": index, "batch": len(requests), "pending": pending},
                                ensure_ascii=False)))
            if sheet_url:
                try:
                    response = httpx.get(sheet_url, timeout=60.0, headers=headers)
                    response.raise_for_status()
                except httpx.HTTPStatusError as exc:
                    raise RuntimeError(
                        f"Review image {request['request_id']} returned HTTP {exc.response.status_code}. "
                        f"Check task {task_id} before submitting answers."
                    ) from exc
                except httpx.TransportError as exc:
                    raise RuntimeError(
                        f"Could not transfer review image {request['request_id']} for task {task_id}. "
                        f"Check the connection and continue the same task."
                    ) from exc
                media_type = response.headers.get("content-type", "").split(";", 1)[0]
                if media_type != "image/png":
                    raise RuntimeError(f"Review image {request['request_id']} for task {task_id} is not a PNG.")
                blocks.append(ImageContent(
                    type="image", mimeType="image/png",
                    data=base64.b64encode(response.content).decode("ascii")))
        if blocks:
            return blocks
        status = _task_state(task_id)
        return [TextContent(type="text", text=json.dumps({
            "pending": 0, "status": status.get("status"), "progress": status.get("progress"),
            "message": status.get("message"),
            "note": _IDLE_NOTES.get(status.get("status"), "Nothing to answer right now. Poll again."),
        }))]

    @mcp.tool()
    @bounded_tool(perception_capacity)
    def perception_answers(task_id: str, answers: str) -> dict:
        """Submit a batch answered from perception_batch. `answers` is a JSON
        list of {"request_id": ..., "answer": ...}, where an answer is the
        JSON the request's prompt asks for, as an object or as its text.
        Returns each request's outcome and how many requests remain."""
        from .config import biocheminsight_url
        base = biocheminsight_url().rstrip("/")
        items = json.loads(answers)
        if not isinstance(items, list) or not 1 <= len(items) <= 8:
            raise ValueError("Submit between 1 and 8 perception answers per call")
        payload = []
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get("request_id"), str) or "answer" not in item:
                raise ValueError("Each item requires a request_id and an answer")
            answer = item["answer"]
            payload.append({
                "request_id": item["request_id"],
                "answer": answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False),
            })
        try:
            response = httpx.post(
                f"{base}/api/tasks/{task_id}/perception/answers",
                json={"answers": payload}, headers=connection_headers(base), timeout=30.0,
            )
        except httpx.TransportError:
            return {"task_id": task_id, "next_action": "task_status",
                    "message": "Check the same task to see which answers remain."}
        response.raise_for_status()
        return response.json()

    @mcp.tool()
    @bounded_tool(transfer_capacity)
    def download_task_result(task_id: str, dest_dir: str) -> str:
        from .client import BioChemInsightClient
        client = BioChemInsightClient()
        with client.http:
            dest = client.download_result(task_id, Path(dest_dir) / f"{task_id}.zip")
        return str(dest)

    @mcp.tool(description="Download a review workspace as a .bci archive.")
    @bounded_tool(transfer_capacity)
    def download_task_workspace(task_id: str, dest_path: str, include_source: bool = False) -> str:
        from .client import BioChemInsightClient

        client = BioChemInsightClient()
        with client.http:
            return str(client.download_workspace(task_id, dest_path, include_source=include_source))

    @mcp.tool(description="Open a .bci archive as a new task. Supply the PDF ID if the archive points to a source unavailable on this deployment.")
    @bounded_tool(transfer_capacity)
    def import_task_workspace(path: str, pdf_id: str | None = None) -> dict:
        from .client import BioChemInsightClient

        client = BioChemInsightClient()
        with client.http:
            return client.import_workspace(path, pdf_id=pdf_id)

    @mcp.tool()
    def local_task_stats(root: str = ".") -> dict:
        """Inventory local tasks and result archives under the supplied workspace path."""
        from .task_stats import scan_tasks
        return scan_tasks(root)

    @mcp.tool()
    def build_extraction_report(task_dir: str, out_path: str,
                                title: str = "") -> str:
        return str(report.build_report(task_dir, out_path, title))

    @mcp.tool()
    def task_tables(task_id: str, table: str = "structures") -> list[dict]:
        """Read structure, assay, joined, or SAR records from a finished task."""
        import httpx as _httpx
        from .config import biocheminsight_url
        allowed = {"structures", "assays", "merged", "sar"}
        if table not in allowed:
            raise ValueError(f"table must be one of {sorted(allowed)}")
        r = _httpx.get(
            f"{biocheminsight_url().rstrip('/')}/api/tasks/{task_id}/{table}",
            timeout=60.0, headers=connection_headers(biocheminsight_url()))
        r.raise_for_status()
        payload = r.json()
        for key in ("records", "rows", "units" if table == "sar" else table, "results"):
            rows = payload.get(key)
            if isinstance(rows, list):
                return rows
        raise ValueError(f"Unexpected {table} response: missing records")

    @mcp.tool()
    def detect_structures_on_page(page_image_path: str,
                                  conf: float = 0.25,
                                  include_crops: bool = False,
                                  out_dir: str = "") -> dict:
        """Detect chemical structure bounding boxes on a rendered page
        image. Returns box coordinates and scores; optionally include the
        cropped images for verification."""
        from .config import harness_url
        with open(page_image_path, "rb") as handle:
            r = httpx.post(
                f"{harness_url().rstrip('/')}/v1/structures/detect",
                params={"conf": conf, "include_crops": include_crops},
                files={"file": handle}, timeout=120.0)
        r.raise_for_status()
        result = r.json()
        if out_dir and include_crops:
            from pathlib import Path
            import base64 as _b64
            out = Path(out_dir)
            out.mkdir(parents=True, exist_ok=True)
            for index, structure in enumerate(result.get("structures", [])):
                crop = (structure.get("crop_png_base64") or structure.get("crop_png_b64")
                        or structure.get("crop"))
                if crop:
                    (out / f"box_{index}.png").write_bytes(
                        _b64.b64decode(crop))
        return result

    @mcp.tool()
    def recognize_region(page_image_path: str,
                         x: int, y: int, w: int, h: int) -> dict:
        """Decode one boxed region (pixel coordinates) of a rendered page
        into SMILES. Crops the region before recognition."""
        from PIL import Image
        import io as _io
        img = Image.open(page_image_path)
        region = img.crop((x, y, x + w, y + h))
        buf = _io.BytesIO()
        region.save(buf, format="PNG")
        buf.seek(0)
        from .config import harness_url
        r = httpx.post(
            f"{harness_url().rstrip('/')}/v1/structures/recognize",
            files={"file": ("region.png", buf, "image/png")},
            timeout=180.0)
        r.raise_for_status()
        return r.json()

    @mcp.tool()
    def parse_sequence(document_id: str, notation: str) -> dict:
        """Document-aware sequence parse: routes antibody/enzyme chains to
        the numbering skill and HGVS strings to the variant-site skill,
        filed under the document ledger."""
        from .config import harness_url
        r = httpx.post(f"{harness_url().rstrip('/')}/v1/harness/parse-sequence",
                       json={"document_id": document_id, "notation": notation},
                       timeout=120.0)
        if r.status_code == 422:
            return {"error": (r.json().get("detail") or r.text[:200])}
        r.raise_for_status()
        return r.json()

    @mcp.tool()
    def smiles_to_sequence(smiles: str) -> dict:
        """Deterministic cyclic-peptide SMILES to ordered residue list via
        the deployment vocabulary (incl. 4Pal, Trp7Cl, aMeS, ACPC, Nle,
        PipOH, Hyp, NMeG, 7azaTrp, Sbridge, pseudoproline)."""
        from .config import harness_url
        r = httpx.post(
            f"{harness_url().rstrip('/')}/v1/peptides/smiles-to-sequence",
            files={"file": ("smiles.txt", smiles.encode())}, timeout=120.0)
        r.raise_for_status()
        return r.json()

    @mcp.tool(description="Draw a structure to a PNG or SVG file. Set preserve_source_pose for a drawing that must retain its supplied Molfile coordinates.")
    def render_structure(
        smiles: str, out_path: str, molblock: str = "", structure_type: str = "",
        preserve_source_pose: bool = False,
    ) -> str:
        path = Path(out_path)
        image_format = "svg" if path.suffix.lower() == ".svg" else "png"
        options = {}
        if structure_type:
            options["structure_type"] = structure_type
        if preserve_source_pose:
            options["preserve_source_pose"] = True
        image = chemistry.render_structure(smiles, molblock, image_format=image_format, **options)["image"]
        header, encoded = image.split(",", 1)
        mime = "image/svg+xml" if image_format == "svg" else "image/png"
        if header != f"data:{mime};base64":
            raise ValueError(f"Deployment did not return {image_format.upper()}.")
        path.write_bytes(base64.b64decode(encoded, validate=True))
        return str(path)

    @mcp.tool()
    def verify_structure(smiles: str, image_path: str,
                         visual_review: Literal["matches", "differs", "uncertain"]) -> dict:
        """Check a candidate graph against source evidence using the agent's visual review."""
        with open(image_path, "rb") as handle:
            response = httpx.post(
                f"{harness_url().rstrip('/')}/v1/harness/verify-structure",
                files={"file": handle},
                data={"smiles": smiles, "visual_review": visual_review},
                timeout=180.0,
            )
        response.raise_for_status()
        return response.json()

    @mcp.tool()
    def open_review_workspace(task_id: str) -> dict:
        """Open a task in Workbench. Viewers can read and download its results."""
        task = _task_state(task_id)
        url = frontend.review_workspace_url(task_id, task.get("pdf_id", ""), task.get("type", ""),
                                            step=4 if task["status"] == "completed" else 2)
        return {"url": url, "task_id": task_id}

    @mcp.tool()
    def task_artifact_urls(task_id: str) -> dict:
        """Browser URLs for the tables provided by this task."""
        task = _task_state(task_id)
        return {"task_id": task_id, **frontend.task_table_urls(task_id, task.get("type", ""))}

    @mcp.tool()
    def batch_partition(run_dir: str, total_pages: int,
                        pages_per_batch: int = 12) -> dict:
        ledger = coord.BatchLedger.partition(run_dir, total_pages,
                                             pages_per_batch)
        return {"batches": len(ledger.batches)}

    @mcp.tool()
    def batch_claim(run_dir: str, worker: str, count: int = 1) -> list[dict]:
        ledger = coord.BatchLedger(run_dir)
        return ledger.claim(worker, count)

    @mcp.tool()
    def batch_complete(run_dir: str, worker: str, batch_id: str,
                       result_path: str) -> None:
        ledger = coord.BatchLedger(run_dir)
        ledger.complete(worker, batch_id, result_path)

    @mcp.tool()
    def batch_fail(run_dir: str, worker: str, batch_id: str,
                   reason: str) -> None:
        """Record the failure and release the claim so another worker can
        take the batch."""
        ledger = coord.BatchLedger(run_dir)
        ledger.fail(worker, batch_id, reason)

    @mcp.tool()
    def batch_merge(results_dir: str) -> dict:
        return coord.merge_decision_files(results_dir)

    @mcp.tool()
    def sar_build(structures: list[dict],
                  measurements: list[dict]) -> dict:
        return sar_mod.build_sar_table(structures, measurements)

    @mcp.tool()
    def sar_analysis(sar_rows: list[dict],
                     higher_is_better: dict[str, bool] | None = None) -> dict:
        return sar_mod.sar_summary(sar_rows, higher_is_better)

    @mcp.tool()
    def verify_extraction(readings: list[dict],
                          key_fields: list[str]) -> dict:
        """Cross-check independent readings of the same source (OCR vs
        your own vision vs chart transcription) on key fields."""
        from .verification import cross_check
        return cross_check(readings, key_fields)

    @mcp.tool()
    def verify_dual_source(notation_smiles: str, ocsr_smiles: str) -> dict:
        """Second-source acceptance for a structure: the notation-derived
        SMILES and the OCSR crop SMILES must agree on InChIKey."""
        from .verification import dual_source_consistency
        return dual_source_consistency(notation_smiles, ocsr_smiles)

    @mcp.tool()
    def measurement_review_start(source: str, out_dir: str,
                                 max_revisions: int = 1) -> dict:
        """Start a measurement review session. Returns the first prompt.
        Answer it as the model would, then submit via
        measurement_review_submit."""
        base = f"{harness_url().rstrip('/')}/v1/harness/measurement-review"
        response = httpx.post(f"{base}/start",
                              json={"source": source,
                                    "max_revisions": max_revisions},
                              timeout=60.0)
        response.raise_for_status()
        payload = response.json()
        session_id = payload["session_id"]
        if payload["done"]:
            return {"session_id": session_id, "done": True, "result": payload.get("result")}
        path = _write_measurement_prompt(session_id, out_dir, payload["prompt"])
        return {"session_id": session_id, "done": False, "prompt_file": str(path)}

    @mcp.tool()
    def measurement_review_submit(session_id: str, answer_file: str,
                                  out_dir: str) -> dict:
        """Submit an answered prompt file. Returns the next prompt or the
        final result."""
        answer = Path(answer_file).read_text(encoding="utf-8")
        base = f"{harness_url().rstrip('/')}/v1/harness/measurement-review"
        response = httpx.post(f"{base}/{session_id}/submit",
                              json={"answer": answer}, timeout=120.0)
        response.raise_for_status()
        payload = response.json()
        if payload["done"]:
            return {"session_id": session_id, "done": True, "result": payload.get("result")}
        path = _write_measurement_prompt(session_id, out_dir, payload["prompt"])
        return {"session_id": session_id, "done": False, "next_prompt_file": str(path)}

    return mcp

def main():
    install_shortcuts(Path.home())
    create_server().run()

if __name__ == "__main__":
    main()
