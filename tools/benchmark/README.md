# GridPonder benchmark

Use Python 3.10 or newer. A Python 3.12 virtual environment is recommended.

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r tools/benchmark/requirements.txt
.venv/bin/python tools/benchmark/preflight.py \
  --output tools/benchmark/results/preflight/public.json
```

## Observation interval

Use `bench.py --mode single --runner python --observation-interval 2` to
compare against the default interval of 1. Both runs request one action per
model call. Interval 2 shows the initial board and refreshes it after every
two submissions, including rejected actions. Between refreshes, the model
gets the last observed state and the actions it submitted since then. Current
legal actions and action outcomes are withheld until the refresh. Wins and
losses are reported immediately, and a reset starts with a fresh observation.
Delayed runs record the interval in their result metadata.

## Attempt allowance

`--max-attempts N` lets a lost attempt reset the board until N attempts are
used. A `give_up` still resets for free; only the total budget ends the run.
Add `--give-up-uses-attempt` (Python runner) to count a `give_up` against the
allowance as well: giving up on the last attempt ends the run as a loss, and
the prompt states how many attempts the level allows.

## Randomized board legend

Use `--board-legend shown` and `--board-legend hidden` with the same
`--legend-seed` to compare symbol identification with and without a legend.
Both conditions use the Python text runner, with identical randomized boards,
named rules and goals, action formats and legal actions. Symbols stay fixed
within a level and across retries. The avatar, blank background, and geometric
markers keep their usual glyphs. Named board annotations and authored failure
messages are omitted in both conditions to avoid revealing the mapping.
Engine numeric board values remain visible. Rule and goal text use the
original vocabulary and a separate symbol alphabet.
Add `--legend-quiz` for a separate model call after gameplay. It shows the
opening prompt and the agent's final notes, then asks for the names of the
opening grid and multi-cell object symbols. The quiz result leaves gameplay
scoring intact.

## Anonymous controls

`--anon` assigns one label to each concrete move for the entire level, including
resets. Each prompt lists the moves available on the current board. A submitted
batch keeps its labels and each move is checked when it executes. Use
`--anon-stable-labels` to request this default explicitly. Rebuild an older Dart
runner with `make benchmark-build` or select `--runner python`.

For a separate condition, `--anon --anon-action-schema` shows action
types and parameter aliases instead of the legal move list. Rejected probes
are recorded. Result metadata distinguishes `stable`, `schema`, and historical
per-turn labels for resume and aggregation.

Anonymous observations preserve coordinates, counts, move limits and numeric
targets. Entity fields and categorical values use stable aliases that also
appear in target descriptions. The named board-legend experiment keeps its
readout labels in both legend conditions.

A game loss normally ends the run. Use `--max-attempts 3` to allow learning
across attempts under the configured action budget. An explicit `give_up`
uses an attempt when `--give-up-uses-attempt` is set (Python runner).
A model reply with no parseable action leaves the board untouched. Set
`GRIDPONDER_PARSE_RETRIES=1` to request one more reply on the same observation.
Exhausted retries count as a failed level with `failure_reason: unparseable_reply`.
The result preserves call and token counts and is treated as completed by
`--resume`.

To verify a public reference solution offline with both engines:

```bash
make benchmark-build
python3.11 tools/benchmark/check_prompt_parity.py --packs-dir packs \
  --pack carrot_quest --level fw_001 --modes named,anon \
  --dart-runner tools/benchmark/runner/runner --scenarios no
```

### Play an anonymous level in the terminal

From the repository root, open the game and level menu with Python 3.11 or later.
The playtest uses the anonymous benchmark runner and needs no model or API key.

```bash
python3.11 tools/benchmark/play_anonymous.py
```

Choose a game and level by number, or press Enter at the level menu to start
the first level. After playing, the tool returns to the game menu. Use
`--packs-dir /path/to/packs` to browse a different directory on your computer.

To launch a specific level directly, pass the game and level IDs.

```bash
python3.11 tools/benchmark/play_anonymous.py carrot_quest fw_001
```

Enter an action label from the list. Use `d` to see the full model prompt,
`give_up` to restart within the action budget, or `q` to leave the level.

## Model connectors

Models use LiteLLM unless their registry entry sets `connector`. Additional
connectors are machine-local modules:

```text
tools/benchmark/connectors.local/<connector>.py
```

The directory is gitignored. It can be overridden with
`GRIDPONDER_CONNECTOR_DIR`. A module exposes an object named `connector` with:

```python
def complete(request: CompletionRequest) -> CompletionResult:
    ...
```

The request and result types are defined in `connector_api.py`. The interface
supports text and inline PNG input and does not assume a particular API,
authentication scheme, or model provider.

A local model entry can select the connector and retain a concurrency group
for transport metadata:

```yaml
- id: example-frontier
  display_name: "Example Frontier"
  connector: "frontier"
  model: "example-frontier"
  concurrency_group: "provider-a"
  local: false
  pricing:
    input_per_million: 2.00
    output_per_million: 8.00
  variants:
    - suffix: "-reasoning"
      reasoning: true
      params:
        reasoning_effort: "high"
```

`models.local.yaml` is also gitignored.

`pricing` is optional. If the connector does not report monetary cost, these
per-million-token rates produce an estimate. Output token usage is assumed to
include hidden reasoning tokens, as it does for the supported flagship
transports.

## Diagnostic protocol modes

`bench.py` has four optional switches for diagnosing why a model lost. They
need the Python runner and are off by default, so the standard prompts and
protocol stay unchanged.

| Flag | Effect |
| --- | --- |
| `--explain` | Every action object, `give_up` included, must carry a non-empty `"explanation"` string. The prompt states the rule and shows it in every example. An action without one is refused as a schema rejection, which costs no move. Explanations are logged per call in `llm_log[].explanations`. |
| `--min-moves-before-give-up K` | Removes the "give up early if stuck" advice and refuses `give_up` until K moves were made in the current attempt. A refused give-up costs nothing. |
| `--give-up-uses-attempt` | A voluntary `give_up` uses one of `--max-attempts`, so giving up on the last attempt ends the run as a loss. Without it a give-up resets for free and only the total action budget ends the run. |
| `--max-attempts N` | Attempts per level, passed through to the runner (runner default 1). |
| `--fresh-attempts` | Every attempt is an independent sample: memory is cleared on reset, the PREVIOUS ATTEMPT line is dropped, and the prompt reads as a first attempt. Results still count attempts. Python runner only. |
| `--trace` | Records every executed step in the level result (`result["trace"]`), with the grid cells it touched: the avatar or selected piece after the step, the cells the action named, and the cells whose contents changed. Prompts are unchanged. Python runner only. Feed the results to `heatmap.py`. |
| `--fresh-attempts` | Every attempt is an independent sample: memory is cleared on reset, the PREVIOUS ATTEMPT line is dropped, and the prompt reads as a first attempt. Results still count attempts. |

Result files get an `_explain` and/or `_minguK` suffix, and every result
records which modes were active. Requiring explanations can change how a
model plays, so keep explain-mode runs separate from standard results.

## Full queue

The eleven standard configurations are generated with:

```bash
.venv/bin/python tools/benchmark/run_queue.py --all \
  --modes single flex-n full \
  --anon-modes single flex-n \
  --input-modes text image text+image \
  --model MODEL_A --model MODEL_B \
  --workers-per-model 10 \
  --runner python \
  --action-timeout 1800
```

Every resolved model variant has its own executor. Slow or rate-limited work
for one model cannot occupy another model's worker threads. Use repeatable
`--model-workers MODEL=N` arguments when individual models need different
limits.

Each active level writes an atomic snapshot under `RUN_DIRECTORY/progress/`.
Inspect action counters, model-call age and the projected time to each action
limit while a run is active:

```bash
.venv/bin/python tools/benchmark/live_status.py \
  --results-dir tools/benchmark/results/run/RUN_DIRECTORY
```

The action-limit ETA uses observed wall-clock actions per second. It is a
conservative projection for runs that may solve before exhausting their limit.
Snapshots are telemetry only: write failures are reported but do not fail a
benchmark item.

`--all` follows each pack's `levelSequence`. Level files that are not referenced
by that sequence are intentionally outside the benchmark scope.

Always run `preflight.py` first and use a new `--run-dir`. Build the internal,
self-contained report from only that run:

```bash
.venv/bin/python tools/benchmark/private_report.py \
  --results-dir tools/benchmark/results/run/RUN_DIRECTORY
```

Connector-reported cost is recorded when available. When a transport only
returns token usage, reports show cost as `n/a` rather than treating it as
zero.

Before the full queue, run the same matrix on one short level:

```bash
.venv/bin/python tools/benchmark/run_queue.py --level PACK LEVEL \
  --modes single flex-n full \
  --anon-modes single flex-n \
  --input-modes text image text+image \
  --model MODEL_A --model MODEL_B \
  --workers-per-model 1 \
  --runner python \
  --action-timeout 1800 \
  --run-dir tools/benchmark/results/run/CANARY_DIRECTORY
```

Resume normally uses the same source SHA. A reviewed descendant commit limited
to the benchmark scheduler/report or state-key normalization can resume an
existing run with:

```bash
--allow-source-migration \
--source-migration-reason "make nested engine state keys hashable"
```

The launcher rejects dirty trees, changed packs or experiment settings, and
source diffs outside the reviewed migration paths. The run metadata and private
report retain source and scheduler histories. The previous
`--allow-scheduler-migration` option remains as a compatibility alias.

## Final nested-panel study

The paper study is intentionally not a full model x configuration Cartesian
product. `run_study.py` reads one immutable manifest, expands its predeclared
panels, and deduplicates controls that are byte-compatible across panels.
Complete games remain the sampling unit.

Start from:

```text
tools/benchmark/studies/final-study.template.yaml
tools/benchmark/studies/model-selection.template.json
tools/benchmark/studies/panel-selection.template.json
```

Save frozen private copies with `.local.yaml` / `.local.json` names. They are
gitignored. The selection-record contents are included in the resolved study
digest, so changing a model decision or diagnostic panel invalidates resume.

Each game may declare normalized categories in `manifest.json`:

```json
"tags": ["object-manipulation", "spatial-planning"]
```

The final study template requires at least one tag from
`studies/game-tag-taxonomy.yaml`. The taxonomy contents and each pack manifest
are frozen into study provenance. Extend or revise the taxonomy before model
canaries, not after inspecting final outcomes. Tags may overlap; reports retain
the exact games and episode denominators behind every tag-level row.

Validate engine behavior, every observation, authored instructions, panel
scope, and workload expansion:

```bash
.venv/bin/python tools/benchmark/preflight.py \
  --packs-dir /path/to/frozen/private-packs \
  --study-manifest tools/benchmark/studies/final-study.local.yaml \
  --output tools/benchmark/results/preflight/final-study.json

.venv/bin/python tools/benchmark/run_study.py \
  --packs-dir /path/to/frozen/private-packs \
  --manifest tools/benchmark/studies/final-study.local.yaml \
  --dry-run
```

Launch from clean public-engine and private-pack commits:

```bash
.venv/bin/python tools/benchmark/run_study.py \
  --packs-dir /path/to/frozen/private-packs \
  --manifest tools/benchmark/studies/final-study.local.yaml \
  --run-dir /path/to/study-results \
  --workers-per-model 20 \
  --action-timeout 1800 \
  --runner python
```

Every resolved model has an independent executor. Curriculum sessions are
ordered within model x configuration x game, while different sessions remain
parallel. Gameplay is atomically checkpointed before the short notebook
reflection call. A reflection failure therefore resumes from reflection rather
than repeating the paid gameplay episode.

The independent and curriculum conditions receive the same authored
instructions for a target level. The curriculum condition additionally receives
a bounded cross-level notebook derived from earlier gameplay. Anonymous cells
continue to use the legacy anonymised prompt and never receive semantic stories
or notebooks.

Notebook reflection (protocol `reflection-v2`, recorded in each session file):

- The reflection prompt states the 2,000-character limit. A longer note is sent
  back once for a shorter rewrite. If the rewrite is still too long or cannot
  be read, the longer note is cut at its last sentence end and the result
  records `reflection.truncated`, `reflection.chars_written` and
  `reflection.calls`.
- Curriculum gameplay runs with the runner's `--trace` flag, so reflection sees
  what happened in the level: each action, rejections with the reason the
  model was shown, losses, resets, give-ups and the outcome. The record is at
  most 6,000 characters, newest attempts first, and says what it left out.
  The trace needs the Python runner; it is stored as `trace` in the result.
- A session started under an older protocol refuses to resume.

Inspect live action counters with `live_status.py`. Generate a local matched
study analysis with:

```bash
.venv/bin/python tools/benchmark/study_report.py \
  --results-dir /path/to/study-results
```

The generated local report includes corpus identifiers and source metadata.
Keep it with the run evidence. The public website accepts only its reviewed,
checksum-pinned example-game report; it does not ingest local study reports.
See `docs/public-releases.md` for the release boundary.

## Move heatmaps

Run with `--trace`, then draw where the agent went on each level:

```bash
python tools/benchmark/bench.py --trace --runner python ... --run-dir results/run/my_run
python tools/benchmark/heatmap.py results/run/my_run --gold --out tmp/heatmaps
```

One PNG per model and level: the starting board, faded, with each cell
coloured and numbered by how often the agent's steps touched it. `--gold`
replays the level's gold path and draws it alongside on the same scale.

| Option | Effect |
|---|---|
| `--count focus,targets,changed` | What a step counts: `focus` = the avatar's (or selected piece's) cell after the step, `targets` = cells the action named, `changed` = cells whose contents changed. Default `focus,targets`; a level where that gives nothing falls back to `changed`. |
| `--level ID`, `--model TEXT` | Filter results (`--level` repeats). |
| `--attempt N` | Only steps of attempt N. |
| `--include-rejected` | Also count rejected steps. |
| `--merge-models` | One map per level across every model. |

Without `--out` only the text grids are printed.
