"""Suite s04: Real-binary Linux end-to-end verification against compiled `./odin`.

Covers:
  1. CLI sanity (`--version`, `help`, HTML/CSS/JS click diff, `audit`, `styles`, `eval`, PNG `screenshot`, PDF `pdf`)
  2. Multi-process orphan reaping (`SIGKILL` browser parent -> `PR_SET_PDEATHSIG` kills hung `--page`)
  3. Live local HTTPS TLS 1.3 (untrusted MUST fail, trusted CA MUST pass) + TLS 1.2-only server handshake
  4. Real `odin mcp` stdio JSON-RPC 2.0 (4 tools, open/click/eval, clean teardown)
  5. Real `odin driver` HTTP WebDriver Classic (403 on evil Origin/Host, full session + click + screenshot)
     and WebDriver BiDi RFC 6455 masked WebSocket (`/session`: status, new, getTree, navigate, evaluate, screenshot, end)
  6. Linux X11 GUI smoke test under `Xvfb` (when installed)
"""
from __future__ import annotations

import base64
import functools
import hashlib
import http.server
import json
import os
import pathlib
import re
import shutil
import socket
import ssl
import struct
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request

from harness.registry import BugRecord, RunContext, SuiteResult, SuiteSpec

TEST_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Odin E2E App</title>
<style>
  body { font-family: sans-serif; padding: 24px; background: #141416; color: #f4f4f5; }
  button { padding: 8px 16px; background: #dc1f3a; color: #fff; border: none; border-radius: 6px; }
</style>
</head>
<body>
  <main>
    <h1>Odin E2E</h1>
    <p id="msg">Ready</p>
    <button id="go" onclick="document.getElementById('msg').textContent='Clicked OK'">Click me</button>
  </main>
</body>
</html>
"""

BUSY_HTML = """<!doctype html>
<title>Busy</title>
<script>setTimeout(() => { for (;;) {} }, 80)</script>
<p>Spinning</p>
"""

SCROLL_HTML = """<!doctype html>
<title>Scroll Test</title>
<style>body { margin: 0; width: 2000px; height: 2400px; }</style>
<p>Tall page</p>
"""

CANVAS_ONLY_HTML = """<!doctype html>
<title>Canvas Only</title>
<style>body { margin: 0; }</style>
<canvas id="c" width="480" height="300"></canvas>
<script>
const ctx = document.getElementById('c').getContext('2d');
ctx.fillStyle = '#0ea5e9';
ctx.fillRect(0, 0, 480, 300);
</script>
"""


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _start_http_server(directory: pathlib.Path, ssl_ctx: ssl.SSLContext | None = None):
    class QuietHandler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            pass

    handler = functools.partial(QuietHandler, directory=str(directory))
    class QuietServer(http.server.ThreadingHTTPServer):
        def handle_error(self, request, client_address):
            pass  # Expected BrokenPipe/SSLError when untrusted TLS certs are rejected.

    srv = QuietServer(("127.0.0.1", 0), handler)
    if ssl_ctx is not None:
        srv.socket = ssl_ctx.wrap_socket(srv.socket, server_side=True)
    port = int(srv.server_address[1])
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, port


def _make_ephemeral_certs(tmp: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path, pathlib.Path]:
    ca_key = tmp / "ca.key"
    ca_crt = tmp / "ca.crt"
    srv_key = tmp / "srv.key"
    srv_csr = tmp / "srv.csr"
    srv_crt = tmp / "srv.crt"
    ext = tmp / "srv.ext"
    ext.write_text("subjectAltName=IP:127.0.0.1,DNS:localhost\nbasicConstraints=CA:FALSE\nkeyUsage=digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\n")

    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                    "-days", "2", "-nodes", "-keyout", str(ca_key), "-out", str(ca_crt),
                    "-subj", "/CN=OdinTestCA"], check=True, capture_output=True)
    subprocess.run(["openssl", "req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                    "-nodes", "-keyout", str(srv_key), "-out", str(srv_csr),
                    "-subj", "/CN=127.0.0.1"], check=True, capture_output=True)
    subprocess.run(["openssl", "x509", "-req", "-in", str(srv_csr), "-CA", str(ca_crt), "-CAkey", str(ca_key),
                    "-CAcreateserial", "-out", str(srv_crt), "-days", "2", "-extfile", str(ext)],
                   check=True, capture_output=True)
    return ca_crt, srv_crt, srv_key


def _odin_env(tmp: pathlib.Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env["XDG_RUNTIME_DIR"] = str(tmp / "run")
    env["XDG_DATA_HOME"] = str(tmp / "data")
    env["XDG_CACHE_HOME"] = str(tmp / "cache")
    env["XDG_CONFIG_HOME"] = str(tmp / "config")
    for k in ("XDG_RUNTIME_DIR", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_CONFIG_HOME"):
        pathlib.Path(env[k]).mkdir(parents=True, exist_ok=True)
        pathlib.Path(env[k]).chmod(0o700)
    if extra:
        env.update(extra)
    return env


def _pids_matching(needle: str) -> list[int]:
    pids: list[int] = []
    proc_root = pathlib.Path("/proc")
    if not proc_root.exists():
        return pids
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            cmd = (entry / "cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
            if needle in cmd:
                pids.append(int(entry.name))
        except OSError:
            continue
    return pids


def _child_pids_of(parent_pid: int) -> list[int]:
    out: list[int] = []
    proc_root = pathlib.Path("/proc")
    if not proc_root.exists():
        return out
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat_txt = (entry / "stat").read_text(encoding="utf-8", errors="replace")
            after = stat_txt.rsplit(")", 1)[1].split()
            if int(after[1]) == parent_pid:
                out.append(int(entry.name))
        except (OSError, IndexError, ValueError):
            continue
    return out


def _pid_alive(pid: int) -> bool:
    stat_path = pathlib.Path(f"/proc/{pid}/stat")
    if not stat_path.exists():
        return False
    try:
        after = stat_path.read_text(encoding="utf-8", errors="replace").rsplit(")", 1)[1].split()
        return after[0] != "Z"
    except (OSError, IndexError):
        return False


def _http_raw(port: int, method: str, path: str, headers: dict[str, str], body: str = "") -> tuple[int, str]:
    data = body.encode("utf-8")
    hdrs = {"Host": f"127.0.0.1:{port}", "Connection": "close", **headers}
    if data:
        hdrs.setdefault("Content-Type", "application/json")
        hdrs["Content-Length"] = str(len(data))
    req = f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in hdrs.items()) + "\r\n"
    with socket.create_connection(("127.0.0.1", port), timeout=15) as sock:
        sock.sendall(req.encode("utf-8") + data)
        chunks: list[bytes] = []
        while True:
            b = sock.recv(65536)
            if not b:
                break
            chunks.append(b)
    raw = b"".join(chunks).decode("utf-8", "replace")
    head, _, rest = raw.partition("\r\n\r\n")
    status = int(head.splitlines()[0].split()[1])
    return status, rest


class _SimpleWS:
    """Minimal RFC 6455 masked client over stdlib socket."""

    def __init__(self, port: int, path: str):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=20)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        expected = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("WS handshake closed early")
            buf += chunk
        head, self.buf = buf.split(b"\r\n\r\n", 1)
        head_str = head.decode("ascii", "replace")
        if "101 Switching Protocols" not in head_str:
            raise RuntimeError(f"WS upgrade failed: {head_str}")
        if expected not in head_str:
            raise RuntimeError("WS Sec-WebSocket-Accept mismatch")
        self._id = 0

    def _recv_exact(self, n: int) -> bytes:
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError("WS socket closed unexpectedly")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send_json(self, method: str, params: dict | None = None) -> int:
        self._id += 1
        payload = json.dumps({"id": self._id, "method": method, "params": params or {}}).encode("utf-8")
        mask = os.urandom(4)
        header = bytearray([0x81])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)
        return self._id

    def recv_json(self) -> dict:
        while True:
            b0, b1 = self._recv_exact(2)
            opcode = b0 & 0x0F
            length = b1 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._recv_exact(8))[0]
            data = self._recv_exact(length)
            if opcode == 0x9:  # ping -> pong
                continue
            if opcode == 0x1:
                return json.loads(data.decode("utf-8"))
            if opcode == 0x8:
                raise RuntimeError("WS closed by server")

    def call(self, method: str, params: dict | None = None) -> dict:
        cid = self.send_json(method, params)
        while True:
            msg = self.recv_json()
            if msg.get("id") == cid:
                if msg.get("type") != "success":
                    raise RuntimeError(f"BiDi {method} failed: {msg}")
                return msg["result"]

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


def _package_version(repo_root: pathlib.Path) -> str:
    txt = (repo_root / "package.blood").read_text(encoding="utf-8")
    m = re.search(r'version:\s*"([^"]+)"', txt)
    return m.group(1) if m else ""


def run(ctx: RunContext) -> SuiteResult:
    t0 = time.monotonic()
    odin = ctx.odin_bin
    if not odin.exists():
        return SuiteResult("s04_linux_e2e", "FAIL", 0.0, f"Binary not found: {odin}", details=["Build it first: blood build odin.main -o ./odin"])

    details: list[str] = []
    bugs: list[BugRecord] = []
    metrics: dict[str, int] = {}
    checks_passed = 0
    checks_failed = 0

    def record_ok(label: str):
        nonlocal checks_passed
        checks_passed += 1
        details.append(f"OK   {label}")

    def record_fail(bug_id: str, label: str, observed: str, expected: str, repro: str, severity: str = "High"):
        nonlocal checks_failed
        checks_failed += 1
        details.append(f"FAIL {label}: {observed}")
        bugs.append(BugRecord(bug_id, label, severity, "e2e", "odin", repro, observed, expected))

    with tempfile.TemporaryDirectory(prefix="odin-e2e-") as td:
        tmp = pathlib.Path(td)
        site = tmp / "site"
        site.mkdir()
        (site / "index.html").write_text(TEST_HTML, encoding="utf-8")
        (site / "busy.html").write_text(BUSY_HTML, encoding="utf-8")
        (site / "scroll.html").write_text(SCROLL_HTML, encoding="utf-8")
        (site / "canvas.html").write_text(CANVAS_ONLY_HTML, encoding="utf-8")
        env = _odin_env(tmp)
        srv, port = _start_http_server(site)
        base_url = f"http://127.0.0.1:{port}/"
        try:
            # 1. CLI sanity + click diff + audit + styles + eval + screenshot + pdf
            ver = subprocess.run([str(odin), "--version"], capture_output=True, text=True, env=env, timeout=15)
            want_ver = f"odin {_package_version(ctx.repo_root)}"
            if ver.returncode == 0 and ver.stdout.strip() == want_ver:
                record_ok(f"--version == {want_ver}")
            else:
                record_fail("E2E-VERSION", "CLI --version matches package.blood", ver.stdout.strip() + ver.stderr.strip(), want_ver, f"{odin} --version")

            shot_path = tmp / "e2e.png"
            pdf_path = tmp / "e2e.pdf"
            once = subprocess.run(
                [
                    str(odin), "--once", "--size", "640x360",
                    "open", base_url,
                    "then", "click", 'button "Click me"',
                    "then", "eval", "document.getElementById('msg').textContent",
                    "then", "styles", "#go",
                    "then", "audit",
                    "then", "screenshot", str(shot_path),
                    "then", "pdf", str(pdf_path),
                ],
                capture_output=True, text=True, env=env, timeout=60,
            )
            out = once.stdout + once.stderr
            if once.returncode == 0 and "- Ready" in out and "+ Clicked OK" in out and '"Clicked OK"' in out:
                record_ok("CLI --once open/click/diff/eval/styles/audit")
            else:
                record_fail("E2E-CLI-FLOW", "CLI --once interactive flow", f"rc={once.returncode} out={out[-400:]}", "rc=0 with '- Ready', '+ Clicked OK', '\"Clicked OK\"'", f"{odin} --once open <url> then click ...")

            if shot_path.exists() and shot_path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n") and shot_path.stat().st_size > 1000:
                record_ok(f"PNG screenshot ({shot_path.stat().st_size} B)")
            else:
                record_fail("E2E-SCREENSHOT", "PNG screenshot valid header & size", f"exists={shot_path.exists()} size={shot_path.stat().st_size if shot_path.exists() else 0}", "Valid PNG > 1000 B", f"{odin} --once open <url> then screenshot out.png")

            if pdf_path.exists() and pdf_path.read_bytes().startswith(b"%PDF-1.") and pdf_path.stat().st_size > 1000:
                record_ok(f"PDF print output ({pdf_path.stat().st_size} B)")
            else:
                record_fail("E2E-PDF", "PDF output valid header & size", f"exists={pdf_path.exists()} size={pdf_path.stat().st_size if pdf_path.exists() else 0}", "Valid %PDF-1.* > 1000 B", f"{odin} --once open <url> then pdf out.pdf")

            # 1b. CLI `scroll down 300` distance argument (issue 35 / d1bd4ff6)
            sc = subprocess.run(
                [
                    str(odin), "--once", "--size", "640x360",
                    "open", base_url + "scroll.html",
                    "then", "scroll", "down", "300",
                    "then", "eval", "JSON.stringify([Math.round(window.scrollX), Math.round(window.scrollY)])",
                ],
                capture_output=True, text=True, env=env, timeout=30,
            )
            sc_out = sc.stdout + sc.stderr
            if sc.returncode == 0 and '"[0,300]"' in sc_out:
                record_ok("CLI scroll down 300 moves Y=300, X=0")
            else:
                record_fail("E2E-SCROLL-DIST", "CLI scroll down 300 distance", f"rc={sc.returncode} out={sc_out[-240:]}", "scrollX=0 and scrollY=300", f"{odin} --once open scroll.html then scroll down 300")

            # 1c. Canvas-only page reports "canvas" promptly without 5s wait (4661edd4)
            cv_t0 = time.monotonic()
            cv = subprocess.run(
                [str(odin), "--once", "--size", "640x360", "open", base_url + "canvas.html"],
                capture_output=True, text=True, env=env, timeout=15,
            )
            cv_dt = time.monotonic() - cv_t0
            if cv.returncode == 0 and "canvas" in cv.stdout.lower() and cv_dt < 2.5:
                record_ok(f"Canvas-only snapshot mentions canvas promptly ({cv_dt:.2f}s)")
            else:
                record_fail("E2E-CANVAS-SNAP", "Canvas-only page snapshot", f"rc={cv.returncode} dt={cv_dt:.2f}s out={cv.stdout[:200]}", "Contains 'canvas' in <2.5s", f"{odin} --once open canvas.html")

            # 2. Multi-process orphan reaping (PR_SET_PDEATHSIG) on SIGKILL of browser parent
            if pathlib.Path("/proc").exists():
                sess = f"e2e-orphan-{os.getpid()}"
                try:
                    subprocess.run([str(odin), "--session", sess, "open", base_url + "busy.html"],
                                   capture_output=True, text=True, env=env, timeout=10)
                except subprocess.TimeoutExpired:
                    pass
                time.sleep(0.5)
                serve_pids = _pids_matching(f"--serve {sess}")
                page_pids: list[int] = []
                for sp in serve_pids:
                    page_pids.extend(_child_pids_of(sp))
                if not serve_pids or not page_pids:
                    record_fail("E2E-ORPHAN-SETUP", "Hung --page child spawned under --serve", f"serve={serve_pids} pages={page_pids}", ">=1 --serve and >=1 --page child", f"{odin} --session {sess} open busy.html")
                else:
                    for sp in serve_pids:
                        try:
                            os.kill(sp, 9)
                        except OSError:
                            pass
                    deadline = time.monotonic() + 3.5
                    survivors = page_pids
                    while time.monotonic() < deadline and survivors:
                        survivors = [p for p in survivors if _pid_alive(p)]
                        if survivors:
                            time.sleep(0.1)
                    if not survivors:
                        record_ok(f"PR_SET_PDEATHSIG reaped {len(page_pids)} hung --page child(ren) after SIGKILL")
                    else:
                        for p in survivors:
                            try:
                                os.kill(p, 9)
                            except OSError:
                                pass
                        record_fail("E2E-ORPHAN-LEAK", "Hung --page survived SIGKILL of --serve", f"surviving PIDs: {survivors}", "All child --page processes exit when browser dies", f"SIGKILL --serve {sess}", severity="Critical")

            # 3. Live local HTTPS TLS 1.3 + TLS 1.2 + untrusted cert rejection
            if shutil.which("openssl"):
                ca_crt, srv_crt, srv_key = _make_ephemeral_certs(tmp)
                ctx13 = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                ctx13.minimum_version = ssl.TLSVersion.TLSv1_3
                ctx13.load_cert_chain(str(srv_crt), str(srv_key))
                srv13, port13 = _start_http_server(site, ctx13)

                ctx12 = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                ctx12.minimum_version = ssl.TLSVersion.TLSv1_2
                ctx12.maximum_version = ssl.TLSVersion.TLSv1_2
                ctx12.load_cert_chain(str(srv_crt), str(srv_key))
                srv12, port12 = _start_http_server(site, ctx12)
                try:
                    untrusted = subprocess.run([str(odin), "--once", "open", f"https://127.0.0.1:{port13}/"],
                                               capture_output=True, text=True, env=env, timeout=20)
                    if untrusted.returncode != 0:
                        record_ok("TLS untrusted self-signed cert rejected")
                    else:
                        record_fail("E2E-TLS-REJECT", "Untrusted local HTTPS cert was accepted", untrusted.stdout[:200], "Non-zero exit rejecting untrusted CA", f"{odin} --once open https://127.0.0.1:{port13}/", severity="Critical")

                    tls_env = _odin_env(tmp, {"SSL_CERT_FILE": str(ca_crt)})
                    ok13 = subprocess.run([str(odin), "--once", "open", f"https://127.0.0.1:{port13}/"],
                                          capture_output=True, text=True, env=tls_env, timeout=20)
                    if ok13.returncode == 0 and "Odin E2E" in ok13.stdout:
                        record_ok("Live HTTPS TLS 1.3 handshake + body")
                    else:
                        record_fail("E2E-TLS13", "Live HTTPS TLS 1.3 handshake failed", f"rc={ok13.returncode} {(ok13.stdout + ok13.stderr)[-300:]}", "rc=0 containing 'Odin E2E'", f"SSL_CERT_FILE=ca.crt {odin} --once open https://127.0.0.1:{port13}/")

                    ok12 = subprocess.run([str(odin), "--once", "open", f"https://127.0.0.1:{port12}/"],
                                          capture_output=True, text=True, env=tls_env, timeout=20)
                    if ok12.returncode == 0 and "Odin E2E" in ok12.stdout:
                        record_ok("Live HTTPS TLS 1.2-only handshake + body")
                    else:
                        record_fail("E2E-TLS12", "Live HTTPS TLS 1.2 handshake failed", f"rc={ok12.returncode} {(ok12.stdout + ok12.stderr)[-300:]}", "rc=0 containing 'Odin E2E'", f"SSL_CERT_FILE=ca.crt {odin} --once open https://127.0.0.1:{port12}/")
                finally:
                    srv13.shutdown()
                    srv12.shutdown()
            else:
                details.append("SKIP openssl missing — TLS live handshake skipped")

            # 4. Real `odin mcp` stdio JSON-RPC 2.0
            mcp_sess = f"e2e-mcp-{os.getpid()}"
            mcp_proc = subprocess.Popen(
                [str(odin), "--session", mcp_sess, "mcp"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, env=env,
            )
            try:
                assert mcp_proc.stdin is not None and mcp_proc.stdout is not None

                def mcp_send(obj: dict):
                    mcp_proc.stdin.write(json.dumps(obj) + "\n")
                    mcp_proc.stdin.flush()

                def mcp_recv() -> dict:
                    line = mcp_proc.stdout.readline()
                    if not line:
                        raise RuntimeError("MCP stdout closed unexpectedly")
                    return json.loads(line)

                mcp_send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                          "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "harness", "version": "1"}}})
                init_resp = mcp_recv()
                mcp_send({"jsonrpc": "2.0", "method": "notifications/initialized"})
                mcp_send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
                tools_resp = mcp_recv()
                tool_names = [t["name"] for t in tools_resp.get("result", {}).get("tools", [])]
                mcp_send({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "open", "arguments": {"url": base_url}}})
                open_resp = mcp_recv()
                mcp_send({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "do", "arguments": {"steps": [["click", 'button "Click me"']]}}})
                click_resp = mcp_recv()
                mcp_send({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "eval", "arguments": {"script": "document.getElementById('msg').textContent"}}})
                eval_resp = mcp_recv()
                mcp_proc.stdin.close()
                mcp_rc = mcp_proc.wait(timeout=15)
                click_text = "\n".join(c.get("text", "") for c in click_resp.get("result", {}).get("content", []))
                eval_text = "\n".join(c.get("text", "") for c in eval_resp.get("result", {}).get("content", []))
                open_text = "\n".join(c.get("text", "") for c in open_resp.get("result", {}).get("content", []))
                if (init_resp.get("result") and tool_names == ["open", "do", "look", "eval"]
                        and "Odin E2E" in open_text and "+ Clicked OK" in click_text
                        and "Clicked OK" in eval_text and mcp_rc == 0):
                    record_ok("MCP stdio JSON-RPC 2.0 (4 tools, open/do/eval, clean exit)")
                else:
                    record_fail("E2E-MCP", "MCP stdio flow failed", f"rc={mcp_rc} tools={tool_names} click={click_text[:120]} eval={eval_text[:120]}", "4 tools [open,do,look,eval], + Clicked OK, rc=0", f"{odin} mcp")
            except Exception as exc:
                mcp_proc.kill()
                mcp_proc.wait(timeout=5)
                record_fail("E2E-MCP-ERR", "MCP stdio exception", str(exc), "Clean MCP session", f"{odin} mcp")

            # 4b. Stateless MCP 2026-07-28 revision (no initialize handshake, 2e9074c4)
            mcp2_proc = subprocess.Popen(
                [str(odin), "--session", f"e2e-mcp26-{os.getpid()}", "mcp"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, env=env,
            )
            try:
                assert mcp2_proc.stdin is not None and mcp2_proc.stdout is not None

                def mcp2_rpc(obj: dict) -> dict:
                    mcp2_proc.stdin.write(json.dumps(obj) + "\n")
                    mcp2_proc.stdin.flush()
                    line = mcp2_proc.stdout.readline()
                    if not line:
                        raise RuntimeError("MCP 2026-07-28 stdout closed early")
                    return json.loads(line)

                meta_ok = {"io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientInfo": {"name": "harness"}, "io.modelcontextprotocol/clientCapabilities": {}}
                disc = mcp2_rpc({"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {"_meta": meta_ok}})
                tlist = mcp2_rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {"_meta": meta_ok}})
                meta_bad = {"io.modelcontextprotocol/protocolVersion": "1900-01-01", "io.modelcontextprotocol/clientInfo": {"name": "harness"}, "io.modelcontextprotocol/clientCapabilities": {}}
                badv = mcp2_rpc({"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {"_meta": meta_bad}})
                mcp2_proc.stdin.close()
                mcp2_rc = mcp2_proc.wait(timeout=15)
                dres = disc.get("result", {})
                tres = tlist.get("result", {})
                if (dres.get("resultType") == "complete" and "2026-07-28" in dres.get("supportedVersions", [])
                        and "ttlMs" in dres and "cacheScope" in dres
                        and tres.get("resultType") == "complete" and len(tres.get("tools", [])) == 4
                        and badv.get("error", {}).get("code") == -32022 and mcp2_rc == 0):
                    record_ok("MCP 2026-07-28 stateless discovery, tools/list, and -32022 version reject")
                else:
                    record_fail("E2E-MCP-2026", "MCP 2026-07-28 stateless protocol failed", f"rc={mcp2_rc} disc={str(disc)[:140]} badv={str(badv)[:140]}", "resultType=complete, 4 tools, error -32022", f"{odin} mcp")
            except Exception as exc:
                mcp2_proc.kill()
                mcp2_proc.wait(timeout=5)
                record_fail("E2E-MCP-2026-ERR", "MCP 2026-07-28 exception", str(exc), "Clean stateless MCP session", f"{odin} mcp")

            # 5. Real `odin driver` WebDriver Classic (HTTP) + BiDi (WebSocket) + origin/host security
            want_port = _free_port()
            drv_proc = subprocess.Popen(
                [str(odin), "driver", str(want_port)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
            )
            try:
                assert drv_proc.stdout is not None
                banner = drv_proc.stdout.readline().strip()
                m = re.search(r"http://127\.0\.0\.1:(\d+)", banner)
                if not m:
                    raise RuntimeError(f"Unexpected driver banner: {banner!r}")
                dport = int(m.group(1))

                # Security checks: evil Origin and evil Host must both be 403.
                st_orig, _ = _http_raw(dport, "GET", "/status", {"Origin": "https://evil.example"})
                st_host, _ = _http_raw(dport, "GET", "/status", {"Host": f"evil.example:{dport}"})
                if st_orig == 403 and st_host == 403:
                    record_ok("WebDriver rejects evil Origin & Host with 403")
                else:
                    record_fail("E2E-DRV-SEC", "WebDriver Origin/Host security check", f"Origin={st_orig}, Host={st_host}", "Both 403", f"{odin} driver", severity="Critical")

                # Classic flow
                st, body = _http_raw(dport, "GET", "/status", {})
                assert st == 200 and json.loads(body)["value"]["ready"] is True
                st, body = _http_raw(dport, "POST", "/session", {}, json.dumps({"capabilities": {"alwaysMatch": {"browserName": "odin"}}}))
                assert st == 200, f"New session status={st} body={body}"
                sid = json.loads(body)["value"]["sessionId"]
                try:
                    st, _ = _http_raw(dport, "POST", f"/session/{sid}/url", {}, json.dumps({"url": base_url}))
                    assert st == 200
                    st, body = _http_raw(dport, "GET", f"/session/{sid}/title", {})
                    assert st == 200 and json.loads(body)["value"] == "Odin E2E App"
                    st, body = _http_raw(dport, "POST", f"/session/{sid}/element", {}, json.dumps({"using": "css selector", "value": "#go"}))
                    assert st == 200
                    el_val = json.loads(body)["value"]
                    eid = next(iter(el_val.values()))
                    st, _ = _http_raw(dport, "POST", f"/session/{sid}/element/{eid}/click", {}, "{}")
                    assert st == 200
                    st, body = _http_raw(dport, "POST", f"/session/{sid}/execute/sync", {}, json.dumps({"script": "return document.getElementById('msg').textContent", "args": []}))
                    assert st == 200 and json.loads(body)["value"] == "Clicked OK"
                    st, body = _http_raw(dport, "GET", f"/session/{sid}/screenshot", {})
                    png = base64.b64decode(json.loads(body)["value"])
                    assert st == 200 and png.startswith(b"\x89PNG\r\n\x1a\n")
                    record_ok("WebDriver Classic HTTP (session, url, title, find, click, execute, screenshot)")
                finally:
                    _http_raw(dport, "DELETE", f"/session/{sid}", {})

                # BiDi WebSocket flow
                ws = _SimpleWS(dport, "/session")
                try:
                    s_res = ws.call("session.status")
                    assert s_res.get("ready") is True
                    n_res = ws.call("session.new", {"capabilities": {}})
                    assert n_res.get("sessionId")
                    tree = ws.call("browsingContext.getTree")
                    ctx_id = tree["contexts"][0]["context"]
                    ws.call("browsingContext.navigate", {"context": ctx_id, "url": base_url, "wait": "complete"})
                    ev = ws.call("script.evaluate", {"expression": "document.title", "target": {"context": ctx_id}, "awaitPromise": False})
                    assert ev["result"]["value"] == "Odin E2E App"
                    shot = ws.call("browsingContext.captureScreenshot", {"context": ctx_id})
                    assert base64.b64decode(shot["data"]).startswith(b"\x89PNG\r\n\x1a\n")
                    ws.call("session.end")
                    record_ok("WebDriver BiDi WebSocket (status, new, getTree, navigate, evaluate, screenshot, end)")
                finally:
                    ws.close()
            except Exception as exc:
                record_fail("E2E-DRV", "WebDriver Classic/BiDi E2E failed", str(exc), "Full Classic + BiDi flows succeed", f"{odin} driver")
            finally:
                drv_proc.terminate()
                try:
                    drv_proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    drv_proc.kill()
                    drv_proc.wait(timeout=5)

            # 6. Linux X11 GUI smoke test under Xvfb
            if shutil.which("Xvfb"):
                disp_num = 90 + (os.getpid() % 9)
                disp = f":{disp_num}"
                sock_path = pathlib.Path(f"/tmp/.X11-unix/X{disp_num}")
                xvfb = subprocess.Popen(["Xvfb", disp, "-screen", "0", "1024x768x24", "-nolisten", "tcp"],
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                x_sess = f"e2e-x11-{os.getpid()}"
                x_env = _odin_env(tmp, {"DISPLAY": disp, "ODIN_X11": "1"})
                x_env.pop("WAYLAND_DISPLAY", None)
                gui = None
                try:
                    x_deadline = time.monotonic() + 2.0
                    while time.monotonic() < x_deadline and not sock_path.exists() and xvfb.poll() is None:
                        time.sleep(0.1)
                    if not sock_path.exists():
                        details.append(f"SKIP Xvfb could not create {sock_path} in this environment")
                    else:
                        gui = subprocess.Popen([str(odin), "--session", x_sess, base_url],
                                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=x_env)
                        deadline = time.monotonic() + 12.0
                        title_ok = False
                        last_out = ""
                        while time.monotonic() < deadline:
                            if gui.poll() is not None:
                                last_out = f"gui exited early rc={gui.returncode}: {gui.stderr.read().decode('utf-8', 'replace')[:300]}"
                                break
                            chk = subprocess.run([str(odin), "--session", x_sess, "eval", "document.title"],
                                                 capture_output=True, text=True, env=x_env, timeout=10)
                            last_out = (chk.stdout + chk.stderr).strip()
                            if chk.returncode == 0 and "Odin E2E App" in last_out:
                                title_ok = True
                                break
                            time.sleep(0.4)
                        if title_ok:
                            q = subprocess.run([str(odin), "--session", x_sess, "quit"],
                                               capture_output=True, text=True, env=x_env, timeout=10)
                            gui.wait(timeout=10)
                            if q.returncode == 0:
                                record_ok(f"X11 GUI under Xvfb ({disp}) opened page, evaluated title, and quit cleanly")
                            else:
                                record_fail("E2E-X11-QUIT", "X11 GUI quit failed", q.stdout + q.stderr, "rc=0", f"DISPLAY={disp} ODIN_X11=1 {odin} --session {x_sess} quit")
                        else:
                            record_fail("E2E-X11", "X11 GUI under Xvfb failed to load page", last_out[:300], "document.title == 'Odin E2E App'", f"Xvfb {disp} && DISPLAY={disp} ODIN_X11=1 {odin} --session {x_sess} {base_url}")
                finally:
                    if gui is not None and gui.poll() is None:
                        gui.kill()
                        gui.wait(timeout=5)
                    xvfb.terminate()
                    try:
                        xvfb.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        xvfb.kill()
            else:
                details.append("SKIP Xvfb not installed — X11 GUI smoke skipped")
        finally:
            srv.shutdown()

    metrics["checks_passed"] = checks_passed
    metrics["checks_failed"] = checks_failed
    status = "PASS" if checks_failed == 0 else "FAIL"
    return SuiteResult("s04_linux_e2e", status, time.monotonic() - t0, f"{checks_passed} passed, {checks_failed} failed", metrics=metrics, bugs=bugs, details=details)


SUITE = SuiteSpec(
    id="s04_linux_e2e",
    name="Real-binary Linux E2E (CLI, orphan reap, TLS 1.3/1.2, MCP, WebDriver, Xvfb)",
    tiers=("B", "C", "D"),
    description="Exercises the compiled `./odin` binary with real `--page` children, live TLS servers, MCP, WebDriver Classic+BiDi, and Xvfb.",
    run=run,
)
