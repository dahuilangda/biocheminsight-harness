# biocheminsight-harness

Extract structures, peptide and antibody sequences, and measurements from research PDFs through a coding agent. The Harness connects the agent to BioChemInsight over MCP. In agent-driven runs, the current coding session answers questions about the source pages.

## Quick start

1. Give your coding agent [this repository](https://github.com/dahuilangda/biocheminsight-harness) and ask it to install and register `biocheminsight-harness` as an MCP server.
2. Ask the agent to connect to `https://www.biocheminsight.top` or your own deployment and verify the connection with `deployment_status`.
3. Give the agent a PDF path and describe what you want extracted. Ask for the results archive, source page references and the workbench review link.

Keep the coding session active while the job runs. The agent uses `task_status` to check progress, `perception_batch` to read pending questions and `perception_answers` to submit its answers. Questions may include a page image or crop. Jobs waiting for answers resume once those answers arrive.

See the [online guide](https://www.biocheminsight.top/docs#harness) for setup and job status, or [WORKFLOW.md](WORKFLOW.md) for the tool sequence.

### Shortcuts

Connect the Harness MCP and open this repository as a workspace in your client.

| Client | Parse a PDF | Check a task | Copy to the same path in another workspace |
|---|---|---|---|
| WorkBuddy | `/bci "./sample.pdf"` | `/bci status <task-id>` | [`.codebuddy/commands/bci.md`](.codebuddy/commands/bci.md) |
| Claude Code | `/bci "./sample.pdf"` | `/bci status <task-id>` | [`.claude/commands/bci.md`](.claude/commands/bci.md) |
| Codex | `$bci "./sample.pdf"` | `$bci status <task-id>` | [`.agents/skills/bci/`](.agents/skills/bci/) |

#### Install or upgrade

Harness 0.1.1 installs the three shortcuts in your home directory when its MCP server starts. Upgrade the Harness in the Python environment used by your MCP connector, reload the connector, and open a new client session.

```sh
python -m pip install --upgrade "git+https://github.com/dahuilangda/biocheminsight-harness.git"
```

To register the command immediately in a specific workspace, run the bundled installer from the same environment:

```sh
biocheminsight-install-shortcuts --workspace "/path/to/workspace"
```

Omit `--workspace` to install for your user account. Use `--client workbuddy`, `--client claude`, or `--client codex` to install for one client. Existing files are preserved, and differences are reported as conflicts.

You can also attach a single PDF and send `/bci`. The parse shortcut tracks the extraction, saves the ZIP in the workspace, and returns the Workbench review link. The status shortcut checks the supplied task ID.

### Manual install (optional)

```bash
git clone https://github.com/dahuilangda/biocheminsight-harness.git
cd biocheminsight-harness
pip install -e ".[dev]"
export BIOCHEMINSIGHT_URL=http://your-server:8000
```

MCP config (if your agent requires explicit registration):

```json
{ "mcpServers": { "biocheminsight-harness": { "command": "biocheminsight-harness" } } }
```

## How it works

BioChemInsight runs the extraction and prepares source pages and crops. The Harness sends those materials to the calling agent in batches. The agent reads the printed evidence, and the deployment validates and links the answers to the extracted records. The workbench and archive retain page references and identify unresolved evidence.

## Peptide packages

BioChemInsight maintains [peptidecore and cyclopeptide2d](https://github.com/dahuilangda/BioChemInsight/tree/markush/packages).
Use `assemble_peptide` or `decompose_peptide` for a residue graph and HELM.
Pass cyclic peptide SMILES to `render_structure` for the same validated layout
used in Workbench. For small molecules, supply a Molfile to preserve the source
pose through local geometry refinement. Keep the molecular graph and
source sequence together when reviewing a result.

## Tools

| tool | purpose |
|---|---|
| `configure_deployment` | connect to a BioChemInsight server |
| `deployment_status` | check connectivity |
| `assemble_peptide` / `decompose_peptide` | assemble or recover a residue graph and HELM with peptidecore |
| `render_structure` | draw with the Workbench renderer, with `preserve_source_pose` for source Molfile coordinates |
| `parse_peptide_notation` | notation to tokens |
| `resolve_peptide_notation` | evidence ladder + mass arbitration |
| `peptide_fragment_forms` | backbone / cap forms |
| `mass_arbitration` | dual-convention mass check |
| `render_pages` / `render_page` | contact sheets / single pages (local mode; the deployment renders otherwise) |
| `extract_page_images` | native chart crops for vision reading |
| `route_pages` | Text extraction and visual review routing |
| `record_structure_detection` | validated page decisions |
| `record_measurement_discovery` | assay pages and names |
| `record_assay_reconciliation` | assay-name merge/drop/rename |
| `verify_extraction` | cross-check independent readings |
| `record_monomer_dictionary` | document-scoped residue codebook (your vision OCSR) |
| `verify_dual_source` | InChIKey agreement for structure second-source |
| `perception_batch` / `perception_answers` | answer a batch of pipeline perception requests |
| `fetch_perception_sheet` | download one perception sheet image |
| `task_tables` | read structures/assays/merged/sar inline |
| `cancel_task` | cancel a running pipeline |
| `parse_sequence` / `smiles_to_sequence` | sequence chemistry via deployment |
| `verify_structure` | visual verification of a decode vs its crop |
| `detect_structures_on_page` | MolDetv2 bounding boxes on a rendered page |
| `recognize_region` | Structure recognition of a boxed region |
| `measurement_review_start` / `measurement_review_submit` | measurement review session |
| `task_artifact_urls` | browser URLs for finished tables |
| `batch_fail` | release a failed batch for another worker |
| `ocr_pages` | Page text as Markdown |
| `upload_pdf` / `start_full_pipeline` / `task_status` / `task_list` / `download_task_result` | server pipeline; `task_status` carries elapsed/eta while running and the download and table links once completed |
| `build_extraction_report` | markdown report |
| `batch_partition` / `batch_claim` / `batch_complete` / `batch_merge` | parallel coordination |
| `sar_build` / `sar_analysis` | SAR table and potency ranking |
| `open_review_workspace` | frontend review URL |

## Perception routing

`start_full_pipeline` and `start_sar_recovery` accept `perception_provider`. The default, `agent`, sends image and text requests to the coding session. Select `deployment` to run with the server's models and keep processing after the coding session closes. Record the returned task ID to check the same run from another MCP session.

In agent mode, the pipeline waits at
`awaiting_perception` for its answer and goes on by itself once every
answer has landed. `perception_batch` returns the pending requests as
bounded batches (`BIOCHEMINSIGHT_PERCEPTION_BATCH`, default 8), each
with its sheet as image content, and `perception_answers` submits a
batch. Images asked the same question come several to one sheet, each
under a band with its number, and are answered with one JSON object
keyed by the number. The single-request tools
(`pipeline_perception_requests`, `fetch_perception_sheet`,
`pipeline_perception_answer`) remain for agents that prefer them.
`task_status` passes the deployment's timestamps and queue position,
adds `elapsed_seconds` and `eta_seconds` while the task runs (the
estimate learns its pace and leaves the perception waits out), and on
completion returns a `result` block with the download URL and the
per-table URLs. `task_list` shows the deployment's recent tasks.

## Configuration

| variable | default | purpose |
|---|---|---|
| `BIOCHEMINSIGHT_URL` | `http://127.0.0.1:8000` | pipeline API |
| `BIOCHEMINSIGHT_HARNESS_URL` | Deployment URL for remote servers, `http://127.0.0.1:8011` for local work | chemistry endpoints |
| `OCR_URL` | `http://127.0.0.1:8010` for local work | Optional direct OCR endpoint |
| `BIOCHEMINSIGHT_PERCEPTION_BATCH` | `8` | pending perception requests surfaced per poll |

For a remote deployment, `deployment_status` reports direct OCR as unconfigured unless you supply an OCR URL. The pipeline handles its own OCR.

Persisted in `~/.biocheminsight/config.json` via `configure_deployment`;
environment variables override.

When the harness runs on the deployment's own host, point the two URLs at
a local address. A public name that resolves to a relay costs 1-5 s per call
and turns a 2 MB upload into many seconds; `deployment_status` reports the
round-trip time of each endpoint and says so.
