"""
Verify documentation consistency across README.md and docs/*.md:
1. Every CLI command and --flag referenced exists in llm_inspector.cli --help.
2. Every Python symbol/module `llm_inspector.<name>` exists and Python snippets parse cleanly.
3. Every relative link target exists and every #anchor matches a heading in the target markdown file.

Run:
    python scripts/check_docs.py
"""

from __future__ import annotations

import ast
import importlib
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _slugify_heading(text: str) -> str:
    """Approximate GitHub Markdown heading anchor slugification."""
    # Strip inline markdown formatting like backticks/links
    cleaned = re.sub(r"`([^`]*)`", r"\1", text)
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cleaned)
    cleaned = cleaned.strip().lower()
    cleaned = re.sub(r"[^\w\s-]", "", cleaned)
    cleaned = re.sub(r"\s+", "-", cleaned)
    return cleaned


def _extract_headings(md_text: str) -> set[str]:
    anchors: set[str] = set()
    seen_counts: dict[str, int] = {}
    in_fence = False
    for line in md_text.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = re.match(r"^#{1,6}\s+(.+?)\s*$", line)
        if m:
            slug = _slugify_heading(m.group(1))
            if not slug:
                continue
            count = seen_counts.get(slug, 0)
            seen_counts[slug] = count + 1
            anchors.add(slug if count == 0 else f"{slug}-{count}")
    return anchors


def _get_cli_help_spec() -> tuple[set[str], dict[str, set[str]]]:
    """Run `--help` on root CLI and each discovered subcommand to extract real commands and flags."""
    res = subprocess.run(
        [sys.executable, "-m", "llm_inspector.cli", "--help"],
        capture_output=True,
        text=True,
        check=True,
    )
    root_flags = set(re.findall(r"(?<!\w)--[a-z0-9][a-z0-9-]*", res.stdout))
    sub_match = re.search(r"\{([a-z0-9_,]+)\}", res.stdout)
    commands = set(sub_match.group(1).split(",")) if sub_match else set()

    cmd_flags: dict[str, set[str]] = {}
    for cmd in sorted(commands):
        sub_res = subprocess.run(
            [sys.executable, "-m", "llm_inspector.cli", cmd, "--help"],
            capture_output=True,
            text=True,
            check=True,
        )
        flags = set(re.findall(r"(?<!\w)(?:--[a-z0-9][a-z0-9-]*|-[a-zA-Z])(?![a-zA-Z0-9-])", sub_res.stdout))
        cmd_flags[cmd] = flags
    return root_flags, cmd_flags


def _extract_code_blocks(md_text: str) -> list[tuple[str, str]]:
    """Return list of (lang, code) for fenced code blocks."""
    blocks: list[tuple[str, str]] = []
    pattern = re.compile(r"```([a-zA-Z0-9_-]*)\r?\n(.*?)```", re.DOTALL)
    for m in pattern.finditer(md_text):
        blocks.append((m.group(1).strip().lower(), m.group(2)))
    return blocks


def check_cli_references(files: list[Path]) -> list[str]:
    errors: list[str] = []
    root_flags, cmd_flags = _get_cli_help_spec()
    known_cmds = set(cmd_flags.keys())

    # Scan fenced bash/sh/text blocks AND inline `llm-inspector ...` backtick snippets
    for path in files:
        text = path.read_text(encoding="utf-8")
        snippets: list[str] = []
        for lang, code in _extract_code_blocks(text):
            if lang in ("", "bash", "sh", "shell", "console"):
                snippets.extend(code.splitlines())
        stripped_fences = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
        for inline in re.findall(r"`([^`\n]+)`", stripped_fences):
            if "llm-inspector" in inline:
                snippets.append(inline)

        for raw_line in snippets:
            line = raw_line.split("#", 1)[0].strip()
            if not line or "llm-inspector" not in line:
                continue
            m = re.search(r"(?:^|\s)llm-inspector\s+(.+)$", line)
            if not m:
                continue
            rest = m.group(1)
            # Strip metasyntax brackets/placeholders before token inspection
            cleaned = re.sub(r"<[^>]+>", " ", rest)
            cleaned = re.sub(r"\[(?:options|flags)\]", " ", cleaned)
            tokens = cleaned.replace("[", " ").replace("]", " ").replace("{", " ").replace("}", " ").replace("|", " ").split()
            cmd: str | None = None
            seen_flags: list[str] = []
            for tok in tokens:
                if tok.startswith("-"):
                    seen_flags.append(tok.split("=", 1)[0])
                elif cmd is None and not tok.isupper() and tok not in ("PATH", "HOST", "PORT", "TOKEN", "NAME", "N", "DAYS", "ID"):
                    cmd = tok

            if cmd is not None:
                if cmd not in known_cmds:
                    errors.append(f"{path.name}: unknown CLI subcommand `{cmd}` in: {raw_line.strip()}")
                    continue
                allowed_flags = cmd_flags[cmd] | root_flags
            else:
                allowed_flags = root_flags

            for flag in seen_flags:
                if flag not in allowed_flags:
                    errors.append(f"{path.name}: unknown CLI flag `{flag}` for `{cmd or 'root'}` in: {raw_line.strip()}")
    return errors


def check_python_api_references(files: list[Path]) -> list[str]:
    errors: list[str] = []
    import llm_inspector

    for path in files:
        text = path.read_text(encoding="utf-8")
        # 1. Verify Python fenced blocks parse as valid syntax
        for idx, (lang, code) in enumerate(_extract_code_blocks(text), start=1):
            if lang == "python":
                try:
                    ast.parse(code)
                except SyntaxError as exc:
                    errors.append(f"{path.name} python block #{idx}: SyntaxError: {exc}")

        # 2. Verify all llm_inspector.<attr> mentions resolve
        for sym in set(re.findall(r"\bllm_inspector\.([A-Za-z_][A-Za-z0-9_]*)", text)):
            if hasattr(llm_inspector, sym):
                continue
            try:
                importlib.import_module(f"llm_inspector.{sym}")
            except Exception:
                errors.append(f"{path.name}: `llm_inspector.{sym}` does not exist")
    return errors


def check_markdown_links(files: list[Path]) -> list[str]:
    errors: list[str] = []
    heading_cache: dict[Path, set[str]] = {}

    for path in files:
        text = path.read_text(encoding="utf-8")
        # Ignore fenced code blocks when checking markdown links
        stripped = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
        for target in re.findall(r"\[[^\]]+\]\(([^)]+)\)", stripped):
            target = target.strip()
            if not target or target.startswith(("http://", "https://", "mailto:", "file://")):
                continue
            if "#" in target:
                rel_part, anchor = target.split("#", 1)
            else:
                rel_part, anchor = target, ""

            if rel_part:
                resolved = (path.parent / rel_part).resolve()
                if not resolved.exists():
                    errors.append(f"{path.name}: broken relative link `{target}` -> {resolved} missing")
                    continue
            else:
                resolved = path.resolve()

            if anchor and resolved.suffix.lower() == ".md":
                if resolved not in heading_cache:
                    heading_cache[resolved] = _extract_headings(resolved.read_text(encoding="utf-8"))
                if anchor.lower() not in heading_cache[resolved]:
                    errors.append(
                        f"{path.name}: broken anchor `#{anchor}` in `{target}`"
                    )
    return errors


def run_all_checks() -> list[str]:
    primary_docs = [REPO_ROOT / "README.md"] + sorted((REPO_ROOT / "docs").glob("*.md"))
    all_markdown = primary_docs + [
        p
        for name in ("CHANGELOG.md", "CONTRIBUTING.md", "RELEASING.md", "SECURITY.md")
        if (p := REPO_ROOT / name).exists()
    ]

    errors: list[str] = []
    errors.extend(check_cli_references(primary_docs + [REPO_ROOT / "RELEASING.md", REPO_ROOT / "CHANGELOG.md"]))
    errors.extend(check_python_api_references(primary_docs + [REPO_ROOT / "RELEASING.md"]))
    errors.extend(check_markdown_links(all_markdown))
    return errors


def main() -> int:
    errors = run_all_checks()
    if errors:
        for err in errors:
            print(f"[check_docs] ERROR: {err}", file=sys.stderr)
        return 1
    print("check_docs PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
