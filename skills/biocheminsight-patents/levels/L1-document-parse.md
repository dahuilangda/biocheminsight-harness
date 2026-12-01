# Document extraction

## Submit

Check the deployment with `deployment_status`. Use `upload_pdf` for a local source or `fetch_patent_pdf` to import by publication number. Poll an import to obtain its PDF ID. Use `download_pdf` when the user needs the original file locally.

Start the extraction with `start_full_pipeline` and agent perception. Select deployment perception only when the user requests server models. Enable assembly when the user needs complete structures from variable substitutions.

## Monitor

Keep the task ID and follow `task_status`. If the session disconnects or a status call times out, query the same task. Compare `last_progress_at` and `progress`, and handle pending perception before judging a task stalled. Report failed or canceled tasks before submitting another run.

While monitoring, post a short user-visible message on the first status, when the task state changes, and about once per minute during steady work. Show `progress_display` and the current phase. Include the queue position, pending perception count, or server ETA when relevant and available. If progress is unchanged, report what the task is waiting on when known. Keep polling as needed for the work and group routine polls into one update. Report the terminal state with result links or the error.

When `task_status` requests perception, load the pending batch. Read its images in the coding session and answer text questions from the supplied context. Follow the response contracts and preserve panel numbers when submitting answers. Use the contract's uncertainty fields for unreadable evidence. If the client cannot display an image, report the limitation and retain the task ID.

If measurement review is incomplete, call `retry_measurement_review` when the user wants the original provider to continue, and monitor the new task ID.

## Verify

For activity or ADME results, apply the [measurement evidence rules](../references/measurement-evidence.md). Inspect returned tables with `task_tables` and compare coverage with the requested pages and data. Check [compound identity evidence](../references/compound-identity.md) and assembly evidence before joining measurements. Use `open_review_workspace` to inspect disputed regions. For a local report, download and unpack the result before running `build_extraction_report`. Report gaps that affect the requested result.
