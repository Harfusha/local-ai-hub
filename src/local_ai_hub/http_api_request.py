from __future__ import annotations

from typing import Any

from .http_server_proxy import services_module
from .http_route_registry import is_desktop_monitor_get


class HttpRequestMixin:
    def end_headers(self) -> None:
        # Each handler serves one request. Advertise the actual socket lifetime
        # so HTTP/1.1 clients do not reuse a connection the server is closing.
        self._headers_buffer = [line for line in self._headers_buffer
                                if not line.lower().startswith(b"connection:")]
        self.send_header("Connection", "close")
        super().end_headers()
    def setup(self) -> None:
        super().setup()
        self._head_reader = None
        if isinstance(self.rfile, services_module.io.BufferedReader):
            self._head_reader = services_module.RequestHeadReader(self.rfile.detach(), self.connection)
            self.rfile = services_module.io.BufferedReader(self._head_reader)
        try:
            keepalive = float(services_module.APP.config.get("server", {}).get("keepalive_timeout_seconds", 5.0)) if services_module.APP is not None else 5.0
            self.connection.settimeout(max(1.0, keepalive))
        except Exception:
            pass

    def handle(self) -> None:
        """Handle exactly one request per thread and release socket immediately."""
        self.close_connection = True
        self.handle_one_request()

    def handle_one_request(self) -> None:
        """Handle a single HTTP request, releasing idle keep-alive sockets fast."""
        try:
            keepalive = float(services_module.APP.config.get("server", {}).get("keepalive_timeout_seconds", 5.0)) if services_module.APP is not None else 5.0
            request_timeout = float(services_module.APP.config.get("server", {}).get("request_timeout_seconds", 210.0)) if services_module.APP is not None else 210.0
            head_reader = getattr(self, "_head_reader", None)
            if head_reader is not None:
                head_reader.idle_timeout = max(1.0, keepalive)
                head_reader.deadline = services_module.time.monotonic() + max(1.0, min(keepalive, request_timeout))
            try:
                self.connection.settimeout(max(1.0, keepalive))
            except OSError:
                pass
            self.raw_requestline = self.rfile.readline(65537)
            if len(self.raw_requestline) > 65536:
                self.requestline = ''
                self.request_version = ''
                self.command = ''
                self.send_error(414)
                return
            if not self.raw_requestline:
                self.close_connection = True
                return
            try:
                self.connection.settimeout(max(1.0, request_timeout))
            except OSError:
                pass
            if not self.parse_request():
                self.close_connection = True
                return
            if head_reader is not None:
                head_reader.deadline = None
            mname = 'do_' + self.command
            if not hasattr(self, mname):
                self.send_error(501, f"Unsupported method ({self.command!r})")
                self.close_connection = True
                return
            method = getattr(self, mname)
            method()
            self.wfile.flush()
            # The hub does not pool request handlers. Closing every response
            # releases the handler socket immediately and prevents stale
            # keep-alive sockets from surviving shutdown or app replacement.
            self.close_connection = True
        except (services_module.socket.timeout, TimeoutError):
            self.close_connection = True
            return
        except OSError as exc:
            if services_module._is_client_disconnect(exc):
                self.close_connection = True
                return
            raise

    def _common_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        request_headers = getattr(self, "headers", None)
        if not hasattr(request_headers, "get"):
            request_headers = {}
        header = lambda name, default="": request_headers.get(name, default)
        request_origin = str(header("Origin", "") or "").strip()
        bridge_path = str(getattr(self, "path", "")).startswith("/api/browser/") or str(getattr(self, "path", "")) == "/api/task/vision"
        if request_origin and bridge_path and services_module.APP is not None and services_module.origin_allowed(services_module.APP.config, request_origin):
            services_module.apply_cors_headers(self, request_origin, methods="POST, OPTIONS")
    def _handle_db_query(self, db_name: str, sql_q: str) -> dict[str, Any]:
        sql_clean = sql_q.strip()
        def invalid_query(message: str) -> dict[str, Any]:
            return {"success": False, "error": message, "status_code": 400,
                    "terminal": True, "retryable": False}

        if not sql_clean.upper().startswith("SELECT"):
            return invalid_query("Only read-only SELECT queries are permitted.")
        forbidden = ("INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "CREATE", "REPLACE", "VACUUM", "ATTACH")
        tokens = [t.strip().upper() for t in services_module.re.split(r"[\s,()]+", sql_clean)]
        for f in forbidden:
            if f in tokens:
                return invalid_query(f"Forbidden keyword in query: {f}")
        if ";" in sql_clean.rstrip(";"):
            return invalid_query("Multi-statement queries are forbidden")

        if services_module.APP is None:
            return {"success": False, "error": "Hub app not initialized"}
        state_dir = services_module.Path(services_module.APP.config.get("server", {}).get("state_dir", "state")).resolve()
        db_map = {
            "agent_state": state_dir / "agent_state.sqlite",
            "cache": state_dir / "cache.sqlite",
            "telemetry": state_dir / "telemetry.sqlite3",
        }
        target_db = db_map.get(db_name.lower())
        if not target_db or not target_db.is_file():
            return {"success": False, "error": f"Database not found: {db_name}"}

        def _readonly_authorizer(action: int, *_args: str | None) -> int:
            """SQLite authorizer that permits only read operations."""
            _ALLOWED = {
                services_module.sqlite3.SQLITE_SELECT,  # SELECT statements
                services_module.sqlite3.SQLITE_READ,    # Reading a column
                services_module.sqlite3.SQLITE_FUNCTION,  # Calling a function
            }
            return services_module.sqlite3.SQLITE_OK if action in _ALLOWED else services_module.sqlite3.SQLITE_DENY

        work_limit_reached = False
        try:
            uri = f"{target_db.as_uri()}?mode=ro"
            con = services_module.connect_sqlite(uri, uri=True, timeout_seconds=3.0, read_only=True)
            try:
                con.setlimit(services_module.sqlite3.SQLITE_LIMIT_LENGTH, services_module._DB_QUERY_MAX_RESPONSE_BYTES)
                con.set_authorizer(_readonly_authorizer)
                progress_checks = 0

                def _limit_sqlite_work() -> int:
                    nonlocal progress_checks, work_limit_reached
                    progress_checks += 1
                    if progress_checks > 5000:
                        work_limit_reached = True
                        return 1
                    return 0

                con.set_progress_handler(_limit_sqlite_work, 1000)
                cur = con.cursor()
                cur.execute(sql_clean)
                col_names = [d[0] for d in cur.description] if cur.description else []
                clean_rows = []
                while len(clean_rows) < 100:
                    batch = cur.fetchmany(1)
                    if not batch:
                        break
                    clean_row = [str(item) if isinstance(item, (bytes, bytearray)) else item for item in batch[0]]
                    clean_rows.append(clean_row)
                    result = {
                        "success": True,
                        "db": db_name,
                        "columns": col_names,
                        "rows": clean_rows,
                        "count": len(clean_rows),
                    }
                    if len(services_module.json_dumps(result, separators=(",", ":")).encode("utf-8")) > services_module._DB_QUERY_MAX_RESPONSE_BYTES:
                        return {"success": False, "error": "query result exceeded byte limit"}
                return {
                    "success": True,
                    "db": db_name,
                    "columns": col_names,
                    "rows": clean_rows,
                    "count": len(clean_rows),
                    # Read at most one extra row to distinguish an exact page
                    # from a limited result without running a separate count.
                    "truncated": len(clean_rows) == 100 and cur.fetchone() is not None,
                }
            finally:
                con.close()
        except services_module.sqlite3.DatabaseError as exc:
            if getattr(exc, "sqlite_errorcode", None) == getattr(services_module.sqlite3, "SQLITE_TOOBIG", -1):
                return {"success": False, "error": "query result exceeded byte limit"}
            if work_limit_reached:
                return {"success": False, "error": "query execution exceeded work limit"}
            # Sanitize error to avoid leaking internal paths
            msg = str(exc)
            if state_dir.as_posix() in msg or str(state_dir) in msg:
                msg = "query execution failed"
            return {"success": False, "error": msg}
        except Exception:
            return {"success": False, "error": "query execution failed"}

    def log_message(self, fmt: str, *args: Any) -> None:
        if services_module.os.environ.get("LOCAL_AI_HTTP_LOG") == "1":
            super().log_message(fmt, *args)

    def _begin_trace(self, path: str) -> None:
        request_id = self.headers.get("X-LocalAI-Request-ID") or services_module.uuid.uuid4().hex
        trace_id = self.headers.get("X-LocalAI-Trace-ID") or request_id
        self._trace_request_id = request_id
        self._trace_id = trace_id
        self._request_path = path
        self._request_started = services_module.time.perf_counter()
        self._telemetry_finished = False
        self._trace_context_token = services_module.set_context(request_id=request_id, trace_id=trace_id, agent=self._agent())
        self._debug_trace_id = ""
        self._debug_trace_terminal_absent = False
        self._debug_observer_token = None
        try:
            if services_module.APP is not None:
                excluded = set(services_module.APP.config.get("observability", {}).get("exclude_http_paths", []))
                is_desktop_monitor_read = is_desktop_monitor_get(
                    getattr(self, "command", "GET"), path, getattr(self, "headers", None),
                )
                if (not is_desktop_monitor_read and path not in services_module.MONITOR_PATHS
                        and not path.startswith("/api/debug-traces/") and path not in excluded):
                    services_module.APP.telemetry.record_live(kind="request", event_type="request_start", agent=self._agent(), request_id=request_id, trace_id=trace_id, action=path, success=True)
                    trace_store = getattr(services_module.APP, "debug_traces", None)
                    if trace_store is not None and bool(getattr(trace_store, "enabled", True)):
                        self._debug_trace_id = trace_store.start(kind="api_request", agent=self._agent(), action=path, source="http", request_id=request_id, initial_event=("request_received", {
                                "method": self.command, "path": path, "request_id": request_id,
                            }))
                        if self._debug_trace_id:
                            self._debug_observer_token = services_module.set_observer(
                                services_module.DebugTraceObserver(trace_store, self._debug_trace_id)
                            )
        except Exception:
            pass

    def _ensure_trace_request_id(self) -> str:
        request_id = getattr(self, "_trace_request_id", None)
        if not request_id:
            request_id = self.headers.get("X-LocalAI-Request-ID") or services_module.uuid.uuid4().hex
            self._trace_request_id = request_id
        return request_id

    @classmethod
    def _safe_debug_trace_request(cls, payload: Any) -> Any:
        """Normalize content for explicitly enabled local debug traces."""
        return services_module._normalize_trace_content(payload)

    def _finish_debug_trace(self, status: int, data: Any, *, error: str = "") -> None:
        trace_id = str(getattr(self, "_debug_trace_id", "") or "")
        store = getattr(services_module.APP, "debug_traces", None) if services_module.APP is not None else None
        if (not trace_id or store is None or getattr(self, "_debug_trace_finished", False)
                or getattr(self, "_debug_trace_terminal_absent", False)):
            return
        try:
            server_write_status = None
            if isinstance(data, dict) and "server_write_status" in data:
                reported_status = data["server_write_status"]
                server_write_status = (
                    reported_status
                    if isinstance(reported_status, str)
                    and reported_status in {"completed", "partial", "interrupted", "failed", "not_attempted", "unknown"}
                    else "unknown"
                )
            failed = (
                status >= 400
                or (isinstance(data, dict) and data.get("success") is False)
                or server_write_status in {"partial", "interrupted", "failed", "not_attempted"}
            )
            if isinstance(data, dict):
                data = self._safe_debug_trace_request(data)
            else:
                data = {"output": self._safe_debug_trace_request({"output": data}).get("output", "")}
            trace_response = dict(data)
            if server_write_status is not None:
                trace_response["server_write_status"] = server_write_status
            if isinstance(status, int) and not isinstance(status, bool) and 100 <= status <= 599:
                trace_response["http_status_code"] = status
            # The exception argument may contain source text or a traceback.
            # Only the sanitized public response may be persisted.
            response_error = (data.get("error") or data.get("message")) if isinstance(data, dict) else None
            write_error = {
                "interrupted": "server response write interrupted",
                "failed": "server response write failed",
                "partial": "server response write incomplete",
                "not_attempted": "server response write not attempted",
            }.get(server_write_status)
            detail = ""
            if failed:
                if write_error:
                    detail = write_error
                elif isinstance(response_error, str) and response_error.strip():
                    detail = response_error[:512]
                else:
                    detail = "request failed"
            state = "failed" if failed else "outcome_unknown" if server_write_status == "unknown" else "done"
            update = getattr(store, "update", None)
            finish_receipt = getattr(store, "finish_receipt", None)

            def finish_once() -> str:
                fields: dict[str, Any] = {"state": state, "error": detail}
                if callable(update):
                    update(trace_id, response=trace_response)
                else:
                    fields["response"] = trace_response
                if callable(finish_receipt):
                    return finish_receipt(trace_id, **fields)
                # Retain the legacy boolean contract for older trace stores.
                return "retained" if store.finish(trace_id, **fields) else "unavailable"

            outcome = finish_once()
            if outcome not in ("retained", "absent_or_evicted"):
                # A concurrent event writer can briefly hold SQLite's write lock.
                # Retry transient failure once, never a definitive missing/evicted trace.
                services_module.time.sleep(0.02)
                outcome = finish_once()
            if outcome == "retained":
                self._debug_trace_finished = True
            elif outcome == "absent_or_evicted":
                self._debug_trace_terminal_absent = True
        except Exception:
            pass

    def _reconcile_debug_trace(self, trace: dict[str, Any]) -> dict[str, Any]:
        """Make a stale trace follow the request journal when it is terminal."""
        if not isinstance(trace, dict) or trace.get("state") not in {"queued", "running"}:
            return trace
        store = getattr(services_module.APP, "debug_traces", None) if services_module.APP is not None else None
        recovery = getattr(services_module.APP, "recovery", None) if services_module.APP is not None else None
        if store is None or recovery is None or not trace.get("request_id"):
            return trace
        try:
            journal = recovery.lookup_metadata(
                str(trace.get("request_id")),
                action=str(trace.get("action", "")),
            )
            journal_state = str((journal or {}).get("state", ""))
            if journal_state not in {"done", "failed"}:
                return trace
            error = "" if journal_state == "done" else str(trace.get("error") or "request journal finished with failure")
            store.reconcile_terminal(
                str(trace.get("trace_id", "")),
                state=journal_state,
                response=(journal or {}).get("response"),
                error=error,
            )
            trace["state"] = journal_state
            trace["error"] = error
            trace["finished_at"] = float((journal or {}).get("updated_at") or services_module.time.time())
            trace["updated_at"] = trace["finished_at"]
        except Exception:
            pass
        return trace

    def _close_trace_context(self) -> None:
        token = getattr(self, "_debug_observer_token", None)
        if token is not None:
            try:
                services_module.reset_observer(token)
            except Exception:
                pass
            self._debug_observer_token = None
        token = getattr(self, "_trace_context_token", None)
        if token is not None:
            try:
                services_module.reset_context(token)
            except Exception:
                pass
            self._trace_context_token = None

