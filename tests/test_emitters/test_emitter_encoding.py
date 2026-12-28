"""Cross-target encoding tests for emitter file I/O (issue #110).

`Path.write_text()` and `Path.read_text()` without an explicit `encoding=`
inherit the host locale. Emitted projects and bundled `clio/runtime/*.py`
files contain non-ASCII characters (em-dashes, section signs, arrows, and
anything from `.clio` descriptions/prompts), which fail with
`UnicodeEncodeError`/`UnicodeDecodeError` under non-UTF-8 locales such as
cp932 (Windows-JP).

Because CI hosts typically run with a UTF-8 locale, asserting on the bytes
written would pass with or without the fix. These tests spy on the `encoding`
argument passed to `Path.write_text()` / `Path.read_text()` during emission
and statically check every call site in `clio/emitters/`.
"""

import ast
from pathlib import Path

import pytest

from clio.emitters.claude_cli import ClaudeCLIEmitter
from clio.emitters.claude_skill import ClaudeSkillEmitter
from clio.emitters.go import GoEmitter
from clio.emitters.langgraph import LangGraphEmitter
from clio.emitters.mcp_server import MCPServerEmitter
from clio.emitters.python import PythonEmitter
from clio.emitters.swift import SwiftEmitter
from clio.ir.builder import build_ir
from clio.parser.parser import parse

_EMITTERS_DIR = Path(__file__).resolve().parents[2] / "clio" / "emitters"

_EMITTER_CASES = [
    ("claude-cli", ClaudeCLIEmitter),
    ("python", PythonEmitter),
    ("mcp-server", MCPServerEmitter),
    ("langgraph", LangGraphEmitter),
    ("claude-skill", ClaudeSkillEmitter),
    ("go", GoEmitter),
    ("swift", SwiftEmitter),
]

_SOURCE = (
    "CONTRACT Summary\n"
    "  SHAPE: {text: str}\n"
    "\n"
    "STEP summarize\n"
    "  TAKES: raw: str\n"
    "  GIVES: out: Summary\n"
    "  MODE: judgment\n"
    '  DESCRIPTION: "Résume — voir §1"\n'
    "  CACHE: on\n"
    "\n"
    "EXPOSE FLOW main\n"
    '  DESCRIPTION: "Pipeline avec caractères non-ASCII — §1"\n'
    "  TAKES: raw: str\n"
    "  GIVES: out: Summary\n"
    "  summarize(raw=raw)\n"
)


@pytest.mark.parametrize(("target", "emitter_cls"), _EMITTER_CASES)
def test_emitter_pins_utf8_for_all_file_io(tmp_path, monkeypatch, target, emitter_cls):
    graph = build_ir(parse(_SOURCE))
    out_dir = tmp_path / target

    writes: list[tuple[str, str | None]] = []
    reads: list[tuple[str, str | None]] = []
    real_write_text = Path.write_text
    real_read_text = Path.read_text

    def spy_write(self, data, encoding=None, errors=None, newline=None):
        writes.append((self.name, encoding))
        return real_write_text(
            self, data, encoding=encoding, errors=errors, newline=newline
        )

    def spy_read(self, encoding=None, errors=None, **kwargs):
        reads.append((self.name, encoding))
        return real_read_text(self, encoding=encoding, errors=errors, **kwargs)

    monkeypatch.setattr(Path, "write_text", spy_write)
    monkeypatch.setattr(Path, "read_text", spy_read)

    emitter_cls().emit(graph, out_dir)

    assert writes, f"{target}: no files written — spy never fired"
    bad_writes = [(name, enc) for name, enc in writes if enc != "utf-8"]
    assert not bad_writes, f"{target}: write_text without encoding='utf-8': {bad_writes}"

    bad_reads = [(name, enc) for name, enc in reads if enc != "utf-8"]
    assert not bad_reads, f"{target}: read_text without encoding='utf-8': {bad_reads}"


def test_no_emitter_calls_write_text_or_read_text_without_utf8():
    violations: list[str] = []
    for path in sorted(_EMITTERS_DIR.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in {"write_text", "read_text"}
            ):
                enc_kw = next((kw for kw in node.keywords if kw.arg == "encoding"), None)
                if (
                    enc_kw is None
                    or not isinstance(enc_kw.value, ast.Constant)
                    or enc_kw.value.value != "utf-8"
                ):
                    violations.append(f"{path.name}:{node.lineno} ({node.func.attr})")

    assert not violations, (
        "All write_text()/read_text() calls in clio/emitters/ must pass "
        f'encoding="utf-8": {violations}'
    )
