"""Suite s07: Agent MCP token budget, word recall, and 3-app replay suite.

Drives real `odin mcp` over stdio JSON-RPC 2.0 against the deterministic
offline fixtures in `harness/fixtures/agent_pages.py` (20 pages, 10 clicks,
3 buggy SPA replay apps).
"""
from __future__ import annotations

import functools
import http.server
import json
import os
import pathlib
import re
import subprocess
import tempfile
import threading
import time

from harness.fixtures.agent_pages import build_20_pages, build_replay_apps
from harness.ratchet import compare_metric, load_baseline, promote_metric_baseline
from harness.registry import BugRecord, RunContext, SuiteResult, SuiteSpec

BASELINE_NAME = "agent_mcp"
TOKEN_RE = re.compile(r"[A-Za-z0-9_]+|[^\sA-Za-z0-9_]")
WORD_RE = re.compile(r"[A-Za-z0-9\u00C0-\u024F]{2,}")


def count_tokens_v1(text: str) -> int:
    """Deterministic offline token estimate (stable across machines and versions)."""
    return len(TOKEN_RE.findall(text))


def word_recall_pct(page_text: str, snapshot_text: str) -> float:
    want = set(WORD_RE.findall(page_text.lower()))
    if not want:
        return 100.0
    got = set(WORD_RE.findall(snapshot_text.lower()))
    return round(100.0 * sum(1 for w in want if w in got) / len(want), 2)


def _odin_env(tmp: pathlib.Path) -> dict[str, str]:
    env = dict(os.environ)
    for k, sub in (("XDG_RUNTIME_DIR", "run"), ("XDG_DATA_HOME", "data"), ("XDG_CACHE_HOME", "cache"), ("XDG_CONFIG_HOME", "config")):
        p = tmp / sub
        p.mkdir(parents=True, exist_ok=True)
        p.chmod(0o700)
        env[k] = str(p)
    return env


def _start_server(directory: pathlib.Path):
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            pass

    class Srv(http.server.ThreadingHTTPServer):
        def handle_error(self, request, client_address):
            pass

    srv = Srv(("127.0.0.1", 0), functools.partial(Quiet, directory=str(directory)))
    port = int(srv.server_address[1])
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, port


class _McpClient:
    def __init__(self, odin: pathlib.Path, session: str, env: dict[str, str]):
        self.proc = subprocess.Popen(
            [str(odin), "--session", session, "mcp"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, env=env,
        )
        self._id = 0

    def _send(self, obj: dict) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(obj) + "\n")
        self.proc.stdin.flush()

    def _recv(self) -> dict:
        assert self.proc.stdout is not None
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError("odin mcp stdout closed unexpectedly")
        return json.loads(line)

    def handshake(self) -> str:
        self._id += 1
        self._send({"jsonrpc": "2.0", "id": self._id, "method": "initialize",
                    "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "s07", "version": "1"}}})
        self._recv()
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self._id += 1
        self._send({"jsonrpc": "2.0", "id": self._id, "method": "tools/list", "params": {}})
        tools = self._recv().get("result", {}).get("tools", [])
        return json.dumps(tools)

    def call(self, name: str, args: dict) -> str:
        self._id += 1
        cid = self._id
        self._send({"jsonrpc": "2.0", "id": cid, "method": "tools/call", "params": {"name": name, "arguments": args}})
        while True:
            msg = self._recv()
            if msg.get("id") == cid:
                if "error" in msg:
                    return str(msg["error"].get("message", ""))
                return "\n".join(c.get("text", "") for c in msg.get("result", {}).get("content", []))

    def close(self) -> int:
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
            return self.proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            return self.proc.wait(timeout=5)


def evaluate_agent_metrics(
    actual: dict[str, float],
    baseline: dict | None,
    *,
    init_baseline: bool = False,
    ratchet: bool = False,
) -> tuple[str, str, list[str], list[str], list[BugRecord]]:
    specs = [
        ("mcp_tool_schema_tokens", "lower_is_better", 5.0),
        ("mcp_tool_schema_bytes", "lower_is_better", 5.0),
        ("look_20_pages_tokens", "lower_is_better", 8.0),
        ("look_20_pages_bytes", "lower_is_better", 8.0),
        ("look_uncapped_tokens", "lower_is_better", 8.0),
        ("click_10_diff_tokens", "lower_is_better", 10.0),
        ("click_10_diff_bytes", "lower_is_better", 10.0),
        ("word_recall_pct", "higher_is_better", 2.0),
        ("replay_total_tokens", "lower_is_better", 10.0),
        ("replay_total_bytes", "lower_is_better", 10.0),
        ("replay_recall_pct", "higher_is_better", 0.0),
    ]
    base_metrics = (baseline or {}).get("metrics", {})
    checks = [compare_metric(name, actual[name], float(base_metrics[name]["value"]) if name in base_metrics else None, direction=d, tol_pct=t, promote_margin_pct=2.0) for name, d, t in specs]
    details = [f"{c.status:<8} {c.name}={c.actual} (baseline={c.baseline}, {c.detail})" for c in checks]
    improvements: list[str] = []
    bugs: list[BugRecord] = []

    if actual.get("replay_recall_pct", 0.0) < 100.0:
        bugs.append(BugRecord(
            id="AGENT-REPLAY-RECALL",
            title=f"MCP replay suite missed expected bug quotes ({actual['replay_recall_pct']}%)",
            severity="High",
            subsystem="agent-mcp",
            file_ref="harness/suites/s07_agent_mcp.py",
            repro="python3 harness/verify.py --suite s07_agent_mcp",
            observed=f"replay_recall_pct={actual['replay_recall_pct']}%",
            expected="100% of scripted bug quotes present in MCP answers",
        ))
        return ("FAIL", f"MCP replay recall dropped to {actual['replay_recall_pct']}%", details, improvements, bugs)

    if baseline is None:
        if init_baseline:
            promote_metric_baseline(BASELINE_NAME, checks)
            improvements.append("Created harness/baselines/agent_mcp.json")
            return ("PASS", f"Initialized agent_mcp baseline (20p={int(actual['look_20_pages_tokens'])} tok, recall={actual['word_recall_pct']}%)", details, improvements, bugs)
        return ("FAIL", "Missing harness/baselines/agent_mcp.json (run with --init-baseline)", details, improvements, bugs)

    fails = [c for c in checks if c.status == "FAIL"]
    imps = [c for c in checks if c.status == "IMPROVED"]
    for c in fails:
        bugs.append(BugRecord(
            id=f"AGENT-REGR-{c.name.upper()}",
            title=f"Agent MCP efficiency/recall regression in {c.name}",
            severity="High",
            subsystem="agent-mcp",
            file_ref="harness/baselines/agent_mcp.json",
            repro="python3 harness/verify.py --suite s07_agent_mcp",
            observed=f"{c.actual} vs baseline {c.baseline} ({c.detail})",
            expected=f"Within {c.tol_pct}% of baseline",
        ))
    for c in imps:
        improvements.append(f"{c.name}: {c.baseline} -> {c.actual} ({c.detail})")

    if fails:
        return ("FAIL", f"{len(fails)} MCP metric regression(s): {', '.join(c.name for c in fails)}", details, improvements, bugs)
    if imps and ratchet:
        promote_metric_baseline(BASELINE_NAME, checks)
        improvements.append("Ratcheted harness/baselines/agent_mcp.json")
    return ("PASS", f"20p={int(actual['look_20_pages_tokens'])} tok, clicks={int(actual['click_10_diff_tokens'])} tok, recall={actual['word_recall_pct']}%, replay=100%", details, improvements, bugs)


def run(ctx: RunContext) -> SuiteResult:
    t0 = time.monotonic()
    odin = ctx.odin_bin
    if not odin.exists():
        return SuiteResult("s07_agent_mcp", "FAIL", 0.0, f"Binary not found: {odin}")

    pages = build_20_pages()
    with tempfile.TemporaryDirectory(prefix="odin-mcp-bench-") as td:
        tmp = pathlib.Path(td)
        site = tmp / "site"
        (site / "pages").mkdir(parents=True)
        (site / "apps").mkdir(parents=True)
        for p in pages:
            (site / "pages" / f"{p.slug}.html").write_text(p.html, encoding="utf-8")
        srv, port = _start_server(site)
        base_url = f"http://127.0.0.1:{port}/"
        apps = build_replay_apps(base_url)
        for app in apps:
            (site / "apps" / f"{app.slug}.html").write_text(app.html, encoding="utf-8")
        env = _odin_env(tmp)
        client = _McpClient(odin, f"s07-{os.getpid()}", env)
        try:
            tools_json = client.handshake()
            schema_tokens = count_tokens_v1(tools_json)
            schema_bytes = len(tools_json.encode("utf-8"))

            look_tokens = 0
            look_bytes = 0
            uncapped_tokens = 0
            click_tokens = 0
            click_bytes = 0
            recalls: list[float] = []
            extra_bugs: list[BugRecord] = []

            for p in pages:
                url = f"{base_url}pages/{p.slug}.html"
                snap = client.call("open", {"url": url})
                tok = count_tokens_v1(snap)
                look_tokens += tok
                look_bytes += len(snap.encode("utf-8"))
                if not p.expect_truncated:
                    uncapped_tokens += tok
                body_text_raw = client.call("eval", {"script": "document.body.innerText"})
                recalls.append(word_recall_pct(body_text_raw, snap))
                if p.click_target:
                    diff = client.call("do", {"steps": [["click", p.click_target]]})
                    click_tokens += count_tokens_v1(diff)
                    click_bytes += len(diff.encode("utf-8"))
                    if p.click_expect and p.click_expect not in diff:
                        extra_bugs.append(BugRecord(
                            id=f"AGENT-CLICK-{p.slug.upper()}",
                            title=f"MCP click diff on {p.slug} missed {p.click_expect!r}",
                            severity="Medium",
                            subsystem="agent-mcp",
                            file_ref="harness/fixtures/agent_pages.py",
                            repro="python3 harness/verify.py --suite s07_agent_mcp",
                            observed=diff[:200],
                            expected=f"Output contains {p.click_expect!r}",
                        ))

            # 3-app replay suite
            replay_tokens = 0
            replay_bytes = 0
            quotes_total = 0
            quotes_hit = 0
            for app in apps:
                combined = []
                for tool_name, args in app.steps:
                    out = client.call(tool_name, args)
                    replay_tokens += count_tokens_v1(out)
                    replay_bytes += len(out.encode("utf-8"))
                    combined.append(out)
                joined = "\n".join(combined)
                for q in app.expected_quotes:
                    quotes_total += 1
                    if q in joined:
                        quotes_hit += 1
            replay_recall = round(100.0 * quotes_hit / max(1, quotes_total), 2)
        finally:
            client.close()
            srv.shutdown()

    actual = {
        "mcp_tool_schema_tokens": float(schema_tokens),
        "mcp_tool_schema_bytes": float(schema_bytes),
        "look_20_pages_tokens": float(look_tokens),
        "look_20_pages_bytes": float(look_bytes),
        "look_uncapped_tokens": float(uncapped_tokens),
        "click_10_diff_tokens": float(click_tokens),
        "click_10_diff_bytes": float(click_bytes),
        "word_recall_pct": round(sum(recalls) / max(1, len(recalls)), 2),
        "replay_total_tokens": float(replay_tokens),
        "replay_total_bytes": float(replay_bytes),
        "replay_recall_pct": replay_recall,
    }
    status, summary, details, improvements, bugs = evaluate_agent_metrics(
        actual,
        load_baseline(BASELINE_NAME),
        init_baseline=ctx.init_baseline,
        ratchet=ctx.ratchet,
    )
    bugs.extend(extra_bugs)
    return SuiteResult("s07_agent_mcp", status, time.monotonic() - t0, summary, metrics=actual, improvements=improvements, bugs=bugs, details=details)


SUITE = SuiteSpec(
    id="s07_agent_mcp",
    name="Agent MCP token budget, word recall & 3-app replay",
    tiers=("B", "C", "D"),
    description="Measures offline `odin mcp` schema/snapshot/click tokens, word recall, and 3-app bug-quote replay recall.",
    run=run,
)
