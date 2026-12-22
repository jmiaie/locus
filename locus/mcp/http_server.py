"""
Locus HTTP JSON-RPC server — alternative transport for MCP-style tool calls.

Exposes the same JSON-RPC request/response interface as the stdio MCP
server, but over HTTP POST so remote clients (other Jarv/Kai/Tai nodes,
web clients) can call Locus tools without a subprocess.

Endpoints:
  POST /rpc     — JSON-RPC 2.0 request → response (same as stdio)
  GET  /health  — {"ok": true, "version": "<locus version>"}
  GET  /tools   — list of available tools (convenience, non-MCP)

Security defaults:
  - binds 127.0.0.1 unless --host says otherwise
  - a bearer token (--token) is required for any non-loopback bind
  - no CORS headers unless --cors-origin names an allowed origin
  - without a token, only loopback Host headers are served (DNS-rebinding guard);
    a browser Origin must be loopback or the --cors-origin value
  - each connection is handled on its own thread, with a socket read timeout,
    so one idle client cannot freeze the others
  - at most a small number of requests run at once; a larger burst gets 503
  - request bodies larger than 1 MB are refused (413) and are not read
  - put a TLS-terminating reverse proxy with its own request timeouts in front
    of any non-loopback deployment

Tool profiles work as in the stdio server: ``core`` by default, every tool
with ``--profile full`` or ``LOCUS_MCP_PROFILE=full``.

``--read-only`` (or ``LOCUS_MCP_READ_ONLY=1``) also works as in the stdio
server. Here the engine carries it: a server built on a ``read_only`` engine
lists and runs only the tools that change nothing.

Zero external dependencies — uses stdlib http.server only.

Usage:
    locus --store /path/.locus serve --port 7391
    # or
    python3 -m locus.mcp.http_server --store /path/.locus --port 7391   # Windows: py -3 -m ...

Remote call example:
    curl -s -X POST http://localhost:7391/rpc \\
         -H "Content-Type: application/json" \\
         -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"locus_status","arguments":{}}}'
"""

import argparse
import hmac
import ipaddress
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from ..core import LocusEngine, ReadOnlyStoreError, __version__
from .tools import READ_ONLY_ENV, resolve_profile, resolve_read_only

logger = logging.getLogger(__name__)


DEFAULT_HOST = "127.0.0.1"
# One idle pre-auth socket used to block the only thread. Each connection now
# has its own thread, and a read that sits idle is closed after this many seconds.
SOCKET_TIMEOUT = 15
# Authenticated callers included. A larger body is refused before it is read.
MAX_BODY_BYTES = 1_048_576
# Caps how many request threads run at once. Further connections get 503.
MAX_CONCURRENT_REQUESTS = 16


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _strip_port(hostport: str) -> str:
    hostport = hostport.strip().lower()
    if hostport.startswith("["):  # [::1]:7391
        return hostport[1:].split("]", 1)[0]
    if hostport.count(":") == 1:
        return hostport.rsplit(":", 1)[0]
    return hostport


def _is_loopback_origin(origin: str) -> bool:
    scheme, sep, rest = origin.partition("://")
    if not sep or scheme not in ("http", "https"):
        return False
    return is_loopback(_strip_port(rest.split("/", 1)[0]))


def _content_length(raw: str | None) -> int | None:
    """Parse Content-Length. Missing means 0. Non-integers are rejected (None)."""
    if raw is None or raw.strip() == "":
        return 0
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _build_handler(
    engine: LocusEngine,
    token: str | None = None,
    cors_origin: str | None = None,
    profile: str | None = None,
    timeout: float = SOCKET_TIMEOUT,
    max_body: int = MAX_BODY_BYTES,
) -> type:
    """Return a handler class closed over engine, token, CORS origin and profile."""

    class _Handler(BaseHTTPRequestHandler):
        _engine = engine
        _token = token
        _cors_origin = cors_origin
        _profile = profile

        def handle(self) -> None:
            sem = getattr(self.server, "request_semaphore", None)
            acquired = False
            if sem is not None:
                acquired = sem.acquire(blocking=False)
                if not acquired:
                    try:
                        # The request line has not been read yet. send_response logs it.
                        self.requestline = ""
                        self.request_version = "HTTP/1.0"
                        self.command = ""
                        self.close_connection = True
                        self._send_json({"error": "Too many requests"}, 503)
                    except (OSError, TimeoutError):
                        pass
                    return
            try:
                super().handle()
            finally:
                if acquired and sem is not None:
                    sem.release()

        # ----------------------------------------------------------------
        # Auth
        # ----------------------------------------------------------------

        def _authorized(self) -> bool:
            if not self._token:
                return True
            auth = self.headers.get("Authorization", "")
            return hmac.compare_digest(auth.encode(), f"Bearer {self._token}".encode())

        def _request_allowed(self) -> bool:
            """Block DNS-rebinding and cross-site requests.

            Without a token the server only trusts loopback ``Host`` headers, so a
            page on an attacker-controlled hostname that re-resolves to 127.0.0.1
            cannot reach the tools.  A browser ``Origin`` header, when present, must
            be the configured CORS origin or a loopback origin.
            """
            if not self._token:
                host = self.headers.get("Host", "")
                if not host or not is_loopback(_strip_port(host)):
                    return False
            origin = self.headers.get("Origin")
            if origin is not None:
                if self._cors_origin and origin == self._cors_origin:
                    return True
                return _is_loopback_origin(origin)
            return True

        def _send_cors(self) -> None:
            if self._cors_origin:
                self.send_header("Access-Control-Allow-Origin", self._cors_origin)
                self.send_header("Vary", "Origin")

        def _send_json(self, data: dict, status: int = 200) -> None:
            body = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self._send_cors()
            self.end_headers()
            self.wfile.write(body)

        # ----------------------------------------------------------------
        # Routes
        # ----------------------------------------------------------------

        def do_OPTIONS(self) -> None:
            self.send_response(204)
            if self._cors_origin:
                self._send_cors()
                self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
            self.end_headers()

        def do_GET(self) -> None:
            if self.path == "/health":
                self._send_json({"ok": True, "version": __version__})
            elif self.path == "/tools":
                if not self._request_allowed():
                    self._send_json({"error": "Forbidden host or origin"}, 403)
                    return
                if not self._authorized():
                    self._send_json({"error": "Unauthorized"}, 401)
                    return
                from .server import _list_tools
                self._send_json({
                    "tools": [
                        {"name": t["name"], "description": t["description"]}
                        for t in _list_tools(self._profile, self._engine.read_only)["tools"]
                    ]
                })
            else:
                self._send_json({"error": "Not found"}, 404)

        def do_POST(self) -> None:
            if not self._request_allowed():
                self._send_json({"error": "Forbidden host or origin"}, 403)
                return
            if not self._authorized():
                self._send_json({"error": "Unauthorized"}, 401)
                return

            if self.path != "/rpc":
                self._send_json({"error": "Not found"}, 404)
                return

            # A JSON content type forces a CORS preflight for cross-site browser
            # requests, so pages on other origins cannot fire blind tool calls.
            ctype = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if ctype != "application/json":
                self._send_json({"error": "Content-Type must be application/json"}, 415)
                return

            length = _content_length(self.headers.get("Content-Length"))
            if length is None:
                self._send_json({"error": "Bad Content-Length"}, 400)
                return
            if length < 0 or length > self.max_body:
                self._send_json({"error": "Payload too large"}, 413)
                return
            body = self.rfile.read(length) if length else b""
            try:
                request = json.loads(body)
            except json.JSONDecodeError:
                self._send_json(
                    {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}},
                    400,
                )
                return

            response = _dispatch(request, self._engine, profile=self._profile)
            self._send_json(response)

        def log_message(self, fmt, *args) -> None:  # silence default access log
            logger.debug(fmt, *args)

    # Set on the class after it is built. Assigning `timeout = timeout` inside
    # the class body looks the name up on the class, not in this function.
    # StreamRequestHandler.setup applies timeout to the socket before the
    # request line is read, so an idle client is dropped.
    _Handler.timeout = timeout
    _Handler.max_body = max_body
    return _Handler


def _dispatch(request: dict, engine: LocusEngine, profile: str | None = None) -> dict:
    """Handle a single JSON-RPC request and return a response dict.

    ``profile=None`` serves every tool (no gating); servers built with
    make_server() always pass a resolved profile.
    """
    from .server import (
        _call_tool,
        _handle_resources_list,
        _handle_resources_read,
        _list_tools,
        _tool_response,
    )
    from .prompts import list_prompts, render_prompt

    req_id = request.get("id")
    method = request.get("method", "")
    params = request.get("params", {})

    try:
        if method == "initialize":
            result = {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}, "resources": {}, "prompts": {}},
                "serverInfo": {"name": "locus-http", "version": __version__},
            }
        elif method == "tools/list":
            result = _list_tools(profile, engine.read_only)
        elif method == "tools/call":
            tool_result = _call_tool(
                params.get("name", ""), params.get("arguments", {}), engine=engine, profile=profile
            )
            result = _tool_response(tool_result)
        elif method == "resources/list":
            result = _handle_resources_list(engine)
        elif method == "resources/read":
            result = _handle_resources_read(params.get("uri", ""), engine)
        elif method == "prompts/list":
            result = {"prompts": list_prompts()}
        elif method == "prompts/get":
            messages = render_prompt(params.get("name", ""), params.get("arguments", {}), engine)
            result = {"messages": messages}
        elif method == "ping":
            result = {}
        else:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            }
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    except Exception as e:
        logger.exception("RPC dispatch error for %s", method)
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32603, "message": type(e).__name__},
        }


def resolve_token(token: str | None = None, token_file: str | None = None) -> str | None:
    """Return the bearer token from *token* or the first line of *token_file*.

    A token file (e.g. a Docker/Compose secret mounted at ``/run/secrets/...``)
    keeps the token out of the process list and the image.  Giving both, or an
    empty file, is an error.
    """
    if token and token_file:
        raise ValueError("Pass either a token or a token file, not both")
    if token_file:
        try:
            with open(token_file, encoding="utf-8") as fh:
                value = fh.readline().strip()
        except OSError as e:
            raise ValueError(f"Cannot read token file {token_file!r}: {e.strerror}") from None
        if not value:
            raise ValueError(f"Token file {token_file!r} is empty")
        return value
    return token or None


def make_server(
    engine: LocusEngine,
    host: str = DEFAULT_HOST,
    port: int = 7391,
    token: str | None = None,
    cors_origin: str | None = None,
    profile: str | None = None,
    timeout: float = SOCKET_TIMEOUT,
    max_body: int = MAX_BODY_BYTES,
    max_concurrent: int = MAX_CONCURRENT_REQUESTS,
) -> ThreadingHTTPServer:
    """Build (but do not start) the HTTP server, enforcing the bind policy.

    ``profile`` is ``"core"`` or ``"full"``; ``None`` reads ``LOCUS_MCP_PROFILE``
    and falls back to ``core``. An unknown name raises ValueError.

    The server is a ``ThreadingHTTPServer``: one connection cannot stall the
    rest. Each socket read times out after ``timeout`` seconds, bodies larger
    than ``max_body`` bytes are refused, and at most ``max_concurrent``
    requests run at once.

    A read-only server is one built on ``LocusEngine(read_only=True)``. With
    ``LOCUS_MCP_READ_ONLY`` set, a writable engine raises ValueError.
    """
    profile = resolve_profile(profile)
    if resolve_read_only() and not engine.read_only:
        raise ValueError(f"{READ_ONLY_ENV} is set, but the engine was opened writable; pass read_only=True to it")
    if not is_loopback(host) and not token:
        raise ValueError(
            f"Refusing to bind {host!r} without a token: pass --token for any "
            "non-loopback host, or bind 127.0.0.1"
        )
    if cors_origin == "*":
        raise ValueError("Wildcard CORS is not allowed; pass an explicit origin")
    handler = _build_handler(
        engine, token=token, cors_origin=cors_origin, profile=profile,
        timeout=timeout, max_body=max_body,
    )
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    server.request_semaphore = threading.BoundedSemaphore(max(1, max_concurrent))
    server.locus_profile = profile
    return server


def _raise_interrupt(signum, frame):  # pragma: no cover - exercised via the container smoke test
    raise KeyboardInterrupt


def _stop_on_sigterm() -> None:
    """Treat SIGTERM like Ctrl-C so `docker stop` shuts down cleanly.

    As PID 1 in a container the interpreter ignores SIGTERM unless a handler is
    installed, which makes `docker stop` wait for its timeout and SIGKILL.
    """
    import signal
    import threading
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, _raise_interrupt)


def serve(
    engine: LocusEngine,
    host: str = DEFAULT_HOST,
    port: int = 7391,
    token: str | None = None,
    cors_origin: str | None = None,
    profile: str | None = None,
) -> None:
    """Start the HTTP server (blocking)."""
    from .server import profile_startup_hint, read_only_startup_hint
    server = make_server(
        engine, host=host, port=port, token=token, cors_origin=cors_origin, profile=profile
    )
    _stop_on_sigterm()
    logger.info("Locus HTTP server at http://%s:%d", host, port)
    hint = profile_startup_hint(server.locus_profile)
    if hint:
        logger.info(hint)
    if engine.read_only:
        logger.info(read_only_startup_hint(server.locus_profile))
    if token:
        logger.info("Auth enabled — Bearer token required")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("HTTP server stopped")
    finally:
        server.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Locus HTTP server")
    parser.add_argument("--store", default=".locus")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=7391)
    parser.add_argument("--token", default=None, help="Bearer token (required for non-loopback hosts)")
    parser.add_argument("--cors-origin", default=None, help="Allowed browser origin (CORS off by default)")
    from .rerank import make_reranker, resolve_rerank, set_mode, startup_hint
    from .server import add_profile_argument, add_read_only_argument, add_rerank_argument
    add_profile_argument(parser)
    add_rerank_argument(parser)
    add_read_only_argument(parser)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    try:
        set_mode(resolve_rerank(args.rerank))
        read_only = resolve_read_only(args.read_only)
    except (ValueError, RuntimeError) as e:
        parser.exit(2, f"error: {e}\n")
    try:
        if startup_hint():
            logger.info(startup_hint())
        serve(
            LocusEngine(store_path=args.store, reranker=make_reranker(), read_only=read_only),
            host=args.host,
            port=args.port,
            token=args.token,
            cors_origin=args.cors_origin,
            profile=args.profile,
        )
    except (ValueError, ReadOnlyStoreError) as e:
        parser.exit(2, f"error: {e}\n")
