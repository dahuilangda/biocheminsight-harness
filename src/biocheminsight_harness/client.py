"""Client for a running BioChemInsight deployment (server mode)."""
from __future__ import annotations

from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic, sleep
from typing import Any, Literal
from urllib.parse import quote

import httpx

from .config import biocheminsight_url


class BioChemInsightClient:
    def __init__(self, base_url: str | None = None, timeout: float = 60.0,
                 http: httpx.Client | None = None):
        self.base_url = (base_url or biocheminsight_url()).rstrip("/")
        self.timeout = timeout
        self.http = http or httpx.Client(timeout=timeout, verify=False)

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
        response = self.http.post(f"{self.base_url}/api/tasks/{quote(task_id, safe='')}/retry")
        response.raise_for_status()
        return response.json()["task_id"]

    def start_full_pipeline(self, pdf_id: str,
                            structure_filter_strictness: str = "strict",
                            assemble_markush: bool = True,
                            lang: str = "en", *,
                            perception_provider: Literal["agent", "deployment"] = "agent") -> str:
        response = self.http.post(
            f"{self.base_url}/api/tasks/full-pipeline",
            json={"pdf_id": pdf_id,
                  "structure_filter_strictness": structure_filter_strictness,
                  "assemble_markush": assemble_markush,
                  "perception_provider": perception_provider,
                  "lang": lang},
        )
        response.raise_for_status()
        return response.json()["task_id"]



    def start_sar_recovery(self, task_id: str, max_actions: int = 8, *,
                           perception_provider: Literal["agent", "deployment"] = "agent") -> str:
        response = self.http.post(
            f"{self.base_url}/api/tasks/{task_id}/sar/recover",
            json={"max_actions": max_actions, "perception_provider": perception_provider},
        )
        response.raise_for_status()
        return response.json()["task_id"]

    def task(self, task_id: str) -> dict[str, Any]:
        response = self.http.get(f"{self.base_url}/api/tasks/{task_id}")
        response.raise_for_status()
        return response.json()


    def download_result(self, task_id: str, dest: str | Path) -> Path:
        queued = self.http.post(f"{self.base_url}/api/tasks/{task_id}/exports")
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
        return self._download(f"/api/tasks/{export_id}/download", dest)

    def _download(self, route: str, dest: str | Path) -> Path:
        dest = Path(dest)
        with self.http.stream("GET", f"{self.base_url}{route}", timeout=self.timeout * 4) as response:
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
