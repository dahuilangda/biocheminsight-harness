"""Client for a running BioChemInsight deployment (server mode)."""
from __future__ import annotations

from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic, sleep
from typing import Any
from urllib.parse import quote

import httpx

from .config import _canonical_url, biocheminsight_url
from .task_connection import connection_headers


class BioChemInsightClient:
    def __init__(self, base_url: str | None = None, timeout: float = 60.0,
                 http: httpx.Client | None = None):
        self.base_url = _canonical_url(base_url) if base_url is not None else biocheminsight_url()
        self.timeout = timeout
        self.http = http or httpx.Client(timeout=timeout)

    def upload_pdf(self, path: str | Path) -> str:
        with open(path, "rb") as handle:
            response = self.http.post(f"{self.base_url}/api/pdfs",
                                      files={"file": handle},
                                      timeout=self.timeout * 4)
        response.raise_for_status()
        return response.json()["pdf_id"]

    def fetch_patent_pdf(self, number: str) -> str:
        response = self.http.post(f"{self.base_url}/api/patents/fetch", json={"number": number})
        response.raise_for_status()
        return response.json()["task_id"]

    def download_pdf(self, pdf_id: str, dest: str | Path) -> Path:
        return self._download(f"/api/pdfs/{quote(pdf_id, safe='')}/file", dest)

    def retry_measurement_review(self, task_id: str) -> str:
        task_id = quote(task_id, safe="")
        if (self.task(task_id).get("params") or {}).get("perception_provider") != "agent":
            raise ValueError("Harness can retry only tasks that used agent perception")
        response = self.http.post(f"{self.base_url}/api/tasks/{task_id}/retry", headers=connection_headers(self.base_url))
        response.raise_for_status()
        return response.json()["task_id"]

    def resume_task(self, task_id: str) -> dict[str, Any]:
        response = self.http.post(f"{self.base_url}/api/tasks/{quote(task_id, safe='')}/resume",
                                  headers=connection_headers(self.base_url))
        response.raise_for_status()
        return response.json()

    def start_full_pipeline(
        self, pdf_id: str, structure_filter_strictness: str = "strict",
        assemble_markush: bool = True, lang: str = "en", *,
        previous_task_id: str | None = None,
    ) -> str:
        return self.submit_full_pipeline(
            pdf_id, structure_filter_strictness, assemble_markush, lang, previous_task_id=previous_task_id,
        )["task_id"]

    def submit_full_pipeline(
        self, pdf_id: str, structure_filter_strictness: str = "strict",
        assemble_markush: bool = True, lang: str = "en", *,
        previous_task_id: str | None = None,
    ) -> dict[str, Any]:
        payload = {
            "pdf_id": pdf_id,
            "structure_filter_strictness": structure_filter_strictness,
            "assemble_markush": assemble_markush,
            "perception_provider": "agent",
            "lang": lang,
        }
        if previous_task_id is not None:
            payload["previous_task_id"] = previous_task_id
        response = self.http.post(
            f"{self.base_url}/api/tasks/full-pipeline", json=payload,
            headers=connection_headers(self.base_url, issuer=self.http),
        )
        if response.status_code == 409:
            detail = response.json().get("detail")
            if isinstance(detail, dict):
                raise ValueError(f'{detail["message"]}. Continue task {detail["task_id"]}.')
            raise ValueError(detail or "Extraction submission conflicts with the current task")
        response.raise_for_status()
        return response.json()

    def start_sar_recovery(self, task_id: str, max_actions: int = 8) -> str:
        response = self.http.post(
            f"{self.base_url}/api/tasks/{task_id}/sar/recover",
            json={"max_actions": max_actions, "perception_provider": "agent"},
            headers=connection_headers(self.base_url, issuer=self.http),
        )
        response.raise_for_status()
        return response.json()["task_id"]

    def task(self, task_id: str) -> dict[str, Any]:
        response = self.http.get(f"{self.base_url}/api/tasks/{task_id}", headers=connection_headers(self.base_url))
        response.raise_for_status()
        return response.json()


    def download_result(self, task_id: str, dest: str | Path) -> Path:
        queued = self.http.post(f"{self.base_url}/api/tasks/{task_id}/exports", headers=connection_headers(self.base_url))
        queued.raise_for_status()
        task = queued.json()
        export_id = task["task_id"]
        deadline = monotonic() + self.timeout * 4
        while task["status"] in {"pending", "running"}:
            if monotonic() >= deadline:
                raise TimeoutError(f"Export {export_id} is still {task['status']}")
            sleep(2)
            task = self.task(export_id)
        if task["status"] != "completed":
            raise RuntimeError(task.get("error") or task.get("message") or task["status"])
        return self._download(f"/api/tasks/{export_id}/download", dest, headers=connection_headers(self.base_url))

    def download_workspace(self, task_id: str, dest: str | Path, *, include_source: bool = False) -> Path:
        return self._download(
            f"/api/tasks/{quote(task_id, safe='')}/workspace", dest, method="POST",
            json={"include_source": include_source}, headers=connection_headers(self.base_url),
        )

    def import_workspace(self, path: str | Path, *, pdf_id: str | None = None) -> dict[str, Any]:
        form = {"pdf_id": pdf_id} if pdf_id else {}
        with Path(path).open("rb") as source:
            response = self.http.post(
                f"{self.base_url}/api/workspaces/import", files={"file": source}, data=form,
                timeout=self.timeout * 4, headers=connection_headers(self.base_url, issuer=self.http),
            )
        response.raise_for_status()
        return response.json()

    def _download(self, route: str, dest: str | Path, *, method: str = "GET",
                  json: dict[str, Any] | None = None, headers: dict[str, str] | None = None) -> Path:
        dest = Path(dest)
        with self.http.stream(method, f"{self.base_url}{route}", json=json, timeout=self.timeout * 4, headers=headers) as response:
            response.raise_for_status()
            dest.parent.mkdir(parents=True, exist_ok=True)
            handle = NamedTemporaryFile(dir=dest.parent, delete=False)
            temporary = Path(handle.name)
            try:
                with handle:
                    for chunk in response.iter_bytes():
                        handle.write(chunk)
                temporary.replace(dest)
            finally:
                temporary.unlink(missing_ok=True)
        return dest
