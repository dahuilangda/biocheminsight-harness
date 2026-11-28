# Agent perception

Use [page taxonomy](../references/page-taxonomy.md) to choose source pages. A page may support several extraction stages. Read manageable sheets with `render_pages`. Record page-level structure and measurement decisions with `record_structure_detection` and `record_measurement_discovery`.

Use text extraction for selected pages and render the relevant regions when reading the layout matters. Use `detect_structures_on_page` to propose boxes and review them in page context. Use `recognize_region` for confirmed regions. Render the candidate with `render_structure` and compare it with the source drawing, including ring closures, attachments, and stereochemistry. Pass the visual verdict to `verify_structure`, using uncertainty if the comparison cannot be resolved.

For compound IDs and names, follow [compound identity evidence](../references/compound-identity.md). Check that attachment symbols are drawn within the source region before treating them as open sites. Record uncertainty where page context, OCR, and a crop disagree.

When a page contains activity or ADME results, use the [measurement evidence rules](../references/measurement-evidence.md) to read the result region.
