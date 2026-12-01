# Document extraction

## Submit

Check the deployment with `deployment_status`. Use `upload_pdf` for a local source or `fetch_patent_pdf` to import by publication number. Poll an import to obtain its PDF ID. Use `download_pdf` when the user needs the original file locally.

Start the extraction with `start_full_pipeline`. Enable assembly when the user needs complete structures from variable substitutions.

## Monitor

Keep the original task ID and follow `task_status` until the task reaches a terminal state. If the session disconnects or a status call times out, query the same task. Compare `last_progress_at` and `progress`, and handle pending perception before judging a task stalled. Report terminal results before any new submission. Use the previous task ID only when the user explicitly asks for a new extraction.

On submission, show the task ID and the execution plan. Poll during execution. Update the user at stage changes, when new results are available, and at least once a minute while work or waiting continues. Show completed work and the current step's estimate when available. Include step durations, confirmed result counts and reported usage. If the coding session does not expose token usage, mark it unavailable. End with the result links or the terminal error.

When `task_status` requests perception, load the pending batch. Read its images in the coding session and answer text questions from the supplied context. Follow the response contracts and preserve panel numbers when submitting answers. Use the contract's uncertainty fields for unreadable evidence. Continue bounded batches until the task reaches a terminal state. After a connection failure, check the original task and retrieve its remaining batch. If the client cannot display an image, report the limitation and retain the task ID.

When a private task fails or is canceled, use the resume action only when the user asks to continue. Keep the same task ID.

## Verify

For activity or ADME results, apply the [measurement evidence rules](../references/measurement-evidence.md). Inspect returned tables with `task_tables` and compare coverage with the requested pages and data. Check [compound identity evidence](../references/compound-identity.md) and assembly evidence before joining measurements. Use `open_review_workspace` to inspect disputed regions. For a local report, download and unpack the result before running `build_extraction_report`. Report gaps that affect the requested result.

Use `download_task_workspace` to transfer a review workspace and `import_task_workspace` to open one. Include the source PDF for a transfer to a deployment without the original document.
