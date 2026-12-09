# OpenEdit

OpenEdit is a local command-line video editing engine under development. See [build status](docs/BUILD_STATUS.md) for verified features.

## Development

Install Python 3.11 or newer, uv, and FFmpeg with ffprobe, libx264 and libass on PATH.

```sh
uv sync --locked
uv run openedit doctor --json
uv run pytest
uv run ruff check src tests
uv run ruff format --check src tests
uv run mypy
```

See the [Stage 0 report](docs/FEASIBILITY_RESULTS.md) to reproduce the synthetic media experiments.


## Try the session engine

Generate a source fixture in a directory that does not already exist.

```sh
uv run python spikes/feasibility.py --fixtures .stage0-fixtures
uv run openedit --session .openedit init .stage0-fixtures/delivery.mp4 --copy --json
uv run openedit --session .openedit analyze probe --json
uv run openedit --session .openedit export --json
uv run openedit --session .openedit show --json
uv run openedit --session .openedit checkpoint set original --json
uv run openedit schema --op zoom --json
```

Change a canvas field in .openedit/edit.json to exercise the recipe workflow.
Run `uv run openedit validate --json` to detect drift, `uv run openedit recipe adopt --json` to validate and commit the change, and `uv run openedit undo --json` to restore the previous recipe.

Export writes final.mp4, manifest.json, edit.json, and edit.lock.json under the session exports directory. The JSON response lists each artifact and its SHA-256. Add --verbose to receive frame progress on stderr. See the [input and timing policies](docs/ADR/0003-ingest-timeline-export.md) for supported media and canvas behavior.

## Edit and export a project

Generate and run a small edited project with the quick-start script. It needs an unused output directory and FFmpeg on PATH.

```sh
uv run python examples/quickstart.py demo
```

The sample stages a cut, zoom, flash and imported captions, writes a preview and contact sheet, and produces a strict-verified export. See the [agent guide](docs/AGENT_GUIDE.md) for the command sequence and [release decisions](docs/ADR/0004-release-editing-and-qa.md) for supported inputs and caption scope.

To reproduce the 60-second preview and export benchmark on your computer, run `uv run python spikes/benchmark_release.py benchmark` with a new directory.
