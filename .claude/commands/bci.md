---
description: "Parse a PDF or check a BioChemInsight task"
disable-model-invocation: true
argument-hint: '[PDF path | status <task-id>]'
---

Use the registered BioChemInsight Harness MCP server.

Input: $ARGUMENTS

- `status <task-id>`: Call `task_status` for that ID and report its status, progress, pending work, and result links when available.
- PDF path or a single PDF attachment: Call `upload_pdf`, then `start_full_pipeline` with the returned PDF ID. Use the default agent perception, or select `perception_provider=deployment` if the user requests unattended processing. Report the task ID as soon as it is available.
- If the input does not identify a PDF or a task, show the two usage forms and ask which to use.

For a new run, poll `task_status` and follow `next_action`. Answer pending perception requests with `perception_batch` and `perception_answers`, preserving panel numbers and recording unreadable evidence as unresolved. After a polling error, check the same task ID. On failure or cancellation, report the status and any error.

On completion, use `download_task_result` to save the ZIP in the current workspace and `open_review_workspace` with the original extraction task ID to get the review link. Report both along with any known coverage gaps.
