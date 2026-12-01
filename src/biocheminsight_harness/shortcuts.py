"""Install the Harness shortcuts for supported clients."""
from __future__ import annotations

import argparse
import sys
from collections.abc import Iterable
from pathlib import Path

_SHORTCUTS = {
    "workbuddy": (".codebuddy/commands/bci.md",),
    "claude": (".claude/commands/bci.md",),
    "codex": (".agents/skills/bci/SKILL.md", ".agents/skills/bci/agents/openai.yaml"),
}


def install_shortcuts(
    root: Path, clients: Iterable[str] = _SHORTCUTS, *, show_paths: bool = False, force: bool = False,
) -> int:
    """Install shortcuts under a home or workspace directory."""
    package = Path(__file__).resolve().parent
    errors = 0
    for client in clients:
        for relative in _SHORTCUTS[client]:
            source = package / "shortcuts" / relative
            if not source.is_file():
                source = package.parents[1] / relative
            target = root / relative
            try:
                content = source.read_bytes()
                target.parent.mkdir(parents=True, exist_ok=True)
                try:
                    with target.open("xb") as handle:
                        handle.write(content)
                except FileExistsError:
                    if target.read_bytes() != content:
                        if not force:
                            raise FileExistsError(f"Existing shortcut differs: {target}") from None
                        target.write_bytes(content)
            except OSError as exc:
                errors += 1
                print(f"BioChemInsight shortcut setup: {exc}", file=sys.stderr)
                break
            if show_paths:
                print(target)
    return errors


def main() -> None:
    parser = argparse.ArgumentParser(description="Install BioChemInsight shortcuts.")
    parser.add_argument("--workspace", type=Path, help="Install in this workspace instead of your home directory.")
    parser.add_argument("--client", choices=_SHORTCUTS, action="append", help="Install for this client. Defaults to all three.")
    parser.add_argument("--force", action="store_true", help="Replace existing BioChemInsight shortcut files.")
    args = parser.parse_args()
    if install_shortcuts(args.workspace or Path.home(), args.client or _SHORTCUTS, show_paths=True, force=args.force):
        parser.exit(1)
