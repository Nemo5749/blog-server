# Reusable Git project template

Create independent repositories with Python 3.11, uv, Hindsight MCP, and pre-commit.
The template has no application dependencies and does not include thesis governance or data.

## Create a project

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and Git, then run in PowerShell:

```powershell
Set-Location 'D:\Master thesis\git-project-template'
uv run --no-project --python 3.11 scripts/init_project.py --name my-project --target 'D:\Projects\my-project'
```

The target must be new or empty and outside this template directory. Names containing spaces
are normalized to hyphens. The script creates a Git repository on `main`, updates the lockfile
for its name, installs `.venv`, and installs the pre-commit Git hook. It leaves files unstaged
and creates no commits or remotes. Keep the template folder as your reusable source; do not
copy its virtual environment into projects.

Optional Hindsight overrides:

```powershell
uv run --no-project --python 3.11 scripts/init_project.py --name my-project --target 'D:\Projects\my-project' --bank-id my-project-2026 --hindsight-url http://127.0.0.1:8888
```

Use distinct bank IDs for unrelated projects. Project names `global` or `thesis` require a
different `--bank-id`. This configures an existing Hindsight server; it does not deploy one.

## Work in a generated project

```powershell
Set-Location 'D:\Projects\my-project'
uv add <package>
uv add --dev <tool>
uv run python your_script.py
git add .
uv run pre-commit run --all-files
```

Review formatter changes, stage them again, then commit when ready. The hooks also run on
`git commit`. On a fresh clone run `uv sync --locked` and `uv run pre-commit install` once.
Keep uv on PATH when committing from a terminal or GUI. Dependencies and hook tools share
`uv.lock`; local hooks use the project's environment rather than separate hook environments.

Hooks check whitespace, final newlines, JSON/YAML/TOML syntax, merge markers, added files over
1 MiB, Python lint and formatting. Configure `.pre-commit-config.yaml` for project needs.
Update tool versions with `uv lock --upgrade` followed by `uv sync` and a full hook run;
`pre-commit autoupdate` does not update these local hooks.

## MCP setup

Generated projects include `.mcp.json` and `.codex/config.toml` with a project bank and a
shared `global` bank. Loading is client-specific; see [Hindsight MCP](docs/hindsight-mcp.md).
The initializer does not change user-global client settings or write memories.

## Maintain this template

```powershell
uv sync --locked
uv run ruff check scripts
uv run ruff format --check scripts
```

The template itself does not need a Git repository. The initializer copies an explicit list
of starter files; its own source and [verification evidence](docs/verification.md) remain here.
If initialization fails after creating a target, inspect that directory and follow the printed
command to resume manually. The initializer will not overwrite a partial project on rerun.

References: [uv lock and sync](https://docs.astral.sh/uv/concepts/projects/sync/),
[pre-commit](https://pre-commit.com/).
