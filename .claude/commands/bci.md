---
description: "Parse a PDF or check a BioChemInsight task"
disable-model-invocation: true
argument-hint: '[PDF path | status <task-id> | retry <task-id> | download <pdf-id> <path>]'
---

Input: $ARGUMENTS

Use the registered BioChemInsight Harness.

- Status request: use `task_status` and report progress and the next action.
- Retry request: use the resume action returned by `task_status` for the same task when the user requests it.
- Download request: use `download_pdf` for the source or `download_task_result` for an extraction archive.
- Extraction request: use `upload_pdf` for a local PDF or `fetch_patent_pdf` for a publication number. Start the extraction with `start_full_pipeline`.

Report the task ID and the execution plan returned at submission. Keep monitoring that task ID through waits, timeouts and reconnections. Show changes in progress, completed steps, and observed output while monitoring. Include elapsed time, estimates and usage when available. When it requests perception, read the images in the coding session and answer the pending vision or text questions using the returned contracts. If the client cannot display an image, report the limitation with the task ID.

On completion, save the archive and return the workbench link with any coverage gaps.
