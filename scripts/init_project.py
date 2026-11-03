"""Create an independent Git repository from the adjacent starter files."""

import argparse
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import quote, urlsplit

FILES = (
    "pyproject.toml",
    "uv.lock",
    ".python-version",
    ".gitignore",
    ".gitattributes",
    ".editorconfig",
    ".pre-commit-config.yaml",
    ".mcp.json.example",
    "docs/hindsight-mcp.md",
)


def run(command: list[str], target: Path, env: dict[str, str]) -> None:
    print("+ " + subprocess.list2cmdline(command), flush=True)
    subprocess.run(command, cwd=target, env=env, check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", required=True, help="Project name; spaces become hyphens")
    parser.add_argument("--target", required=True, type=Path, help="New or empty directory")
    parser.add_argument("--bank-id", help="Hindsight bank ID; defaults to normalized project name")
    parser.add_argument("--hindsight-url", default="http://127.0.0.1:8888")
    args = parser.parse_args()

    name = re.sub(r"[-_.\s]+", "-", args.name.strip().lower())
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name):
        parser.error("Use an ASCII project name with letters, digits, spaces or hyphens.")
    bank = args.bank_id or name
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", bank) or bank.lower() in {
        "global",
        "thesis",
    }:
        parser.error(
            "Choose a project bank ID using letters/digits/_/-; global/thesis are reserved."
        )
    base = args.hindsight_url.rstrip("/")
    parsed = urlsplit(base)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.query
        or parsed.fragment
        or parsed.username
        or parsed.password
    ):
        parser.error("--hindsight-url must be an HTTP(S) base URL without credentials or query.")

    source = Path(__file__).resolve().parent.parent
    target = args.target.expanduser().resolve()
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        parser.error(f"Target must be a new or empty directory: {target}")
    if source == target or source in target.parents or target in source.parents:
        parser.error("Choose a target outside the template directory tree.")
    uv = shutil.which("uv")
    git = shutil.which("git")
    if not uv or not git:
        parser.error("Install uv and Git and make both available on PATH.")
    for relative in FILES:
        if not (source / relative).is_file():
            parser.error(f"Template file is missing: {relative}")

    target.mkdir(parents=True, exist_ok=True)
    for relative in FILES:
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / relative, destination)

    project_file = target / "pyproject.toml"
    project_file.write_text(
        project_file.read_text(encoding="utf-8").replace(
            'name = "project-template"', f'name = "{name}"', 1
        ),
        encoding="utf-8",
        newline="\n",
    )
    config = json.loads((target / ".mcp.json.example").read_text(encoding="utf-8"))
    endpoints = {
        "hindsight": f"{base}/mcp/{quote(bank, safe='')}/",
        "hindsight-global": f"{base}/mcp/global/",
    }
    for server, url in endpoints.items():
        config["mcpServers"][server]["url"] = url
    (target / ".mcp.json").write_text(
        json.dumps(config, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    codex = target / ".codex"
    codex.mkdir()
    (codex / "config.toml").write_text(
        "# Project-local MCP endpoints. Load only in a trusted project.\n"
        + "\n".join(
            f"[mcp_servers.{server}]\nurl = {json.dumps(url)}\n"
            for server, url in endpoints.items()
        ),
        encoding="utf-8",
        newline="\n",
    )
    (target / "README.md").write_text(
        f"# {name}\n\n"
        "Python 3.11 project managed with uv.\n\n"
        "## Setup\n\n```sh\nuv sync --locked\nuv run pre-commit install\n```\n\n"
        "## Development\n\n```sh\nuv add <package>\nuv add --dev <tool>\n"
        "uv run python your_script.py\nuv run pre-commit run --all-files\n```\n\n"
        f"Hindsight project bank: `{bank}`; shared bank: `global`. "
        "See [MCP setup](docs/hindsight-mcp.md) for client loading and service requirements.\n\n"
        "Commit `uv.lock`. After changing dependencies, run `uv sync` and commit both "
        "`pyproject.toml` and `uv.lock`. Ruff reports lint errors and formats Python files; "
        "review any edits and stage them again before committing.\n",
        encoding="utf-8",
        newline="\n",
    )

    # Never inherit the caller's virtual environment or redirected Git repository.
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("GIT_") and key not in {"VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT"}
    }
    env["PATH"] = str(Path(uv).parent) + os.pathsep + env.get("PATH", "")
    run([git, "init", "--initial-branch=main"], target, env)
    run([uv, "lock"], target, env)  # Update the root name while retaining dependency versions.
    run([uv, "sync", "--locked"], target, env)
    run([uv, "run", "--locked", "pre-commit", "install"], target, env)
    print(f"\nReady: {target}\nProject: {name}\nHindsight bank: {bank}")
    print("No files staged or committed. Open/trust the project in your MCP client to load it.")


if __name__ == "__main__":
    main()
