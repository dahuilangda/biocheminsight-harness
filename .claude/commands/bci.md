---
description: "Parse a PDF or check a BioChemInsight task"
disable-model-invocation: true
argument-hint: '[PDF path | status <task-id> | retry <task-id> | download <pdf-id> <path>]'
---

Input: $ARGUMENTS

Use the registered BioChemInsight Harness.

- Status request: use `task_status` and report progress and the next action.
- Retry request: use `retry_measurement_review` for a task with incomplete measurement review. Confirm the requested perception provider matches the original task before submitting the retry.
- Download request: use `download_pdf` for the source or `download_task_result` for an extraction archive.
- Extraction request: use `upload_pdf` for a local PDF or `fetch_patent_pdf` for a publication number. Start the extraction with `perception_provider="agent"`. Select `deployment` only when the user explicitly requests BioChemInsight's models.

Report the extraction task ID when it is available. Follow `task_status` as the job progresses. When it requests perception, read the images in the coding session and answer the pending vision or text questions using the returned contracts. If the client cannot display an image, report the limitation with the task ID.

On completion, save the archive and return the workbench link with any coverage gaps.
