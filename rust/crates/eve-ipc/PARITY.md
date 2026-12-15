# eve-ipc
Status: the client half. The server half of `ipc.py` runs in the Python daemon only; its Rust port went with the
full port (tag `rust-port-full`), and was removed here on 2026-12-15 because no hook used it.

## Modules
| Python | Rust |
|---|---|
| `bridge/src/eve_bridge/core/ipc.py` (the transports' client side) | `src/lib.rs`, plus `src/pyjson.rs` for the `json.loads` it calls and `src/printable.rs` for `str.isprintable()` (tests in `src/tests.rs`) |

## API
| Python | Rust | Notes |
|---|---|---|
| `DEFAULT_UNIX_PATH` | `DEFAULT_UNIX_PATH` | `/tmp/eve-bridge.sock` |
| `DEFAULT_TCP_HOST` | `DEFAULT_TCP_HOST` | `127.0.0.1` |
| `DEFAULT_TCP_PORT` | `DEFAULT_TCP_PORT` | `48765` (`u16`) |
| `os.environ.get("EVE_BRIDGE_SOCK")` | `SOCK_ENV` | env name as a constant |
| `Transport` (Protocol) | `enum Transport { Unix, Tcp }` | `address`, `sync_connect` |
| `Transport.sync_connect` | `Transport::sync_connect(Duration)` → `SyncStream` | connect capped by the timeout, then the same timeout on every read and write (`settimeout`); a zero timeout is non-blocking, as `settimeout(0.0)`; `SyncStream::set_timeout` is the client's later `s.settimeout(timeout)` |
| `UnixTransport` | `UnixTransport` | `new` raises the same RuntimeError text on Windows (`SpecError::UnixUnsupported`); `new_on(path, Platform)` for tests |
| `UnixTransport.address` | `UnixTransport::address` | the path |
| `UnixTransport.sync_connect` | `UnixTransport::sync_connect` | `socket2` connect with timeout |
| `TcpLoopbackTransport` | `TcpLoopbackTransport` | `new(host, port)`: empty host → `127.0.0.1`; host must be `127.0.0.1` or `localhost`, same ValueError text |
| `TcpLoopbackTransport._ALLOWED_HOSTS` | private `ALLOWED_HOSTS` | same two hosts |
| `TcpLoopbackTransport.address` | `TcpLoopbackTransport::address` | `host:port` |
| `TcpLoopbackTransport.sync_connect` | `TcpLoopbackTransport::sync_connect` | AF_INET: first IPv4 address of the host |
| `parse_spec` | `parse_spec` / `parse_spec_on(spec, Platform)` | same `rpartition(":")`, drive-letter, digit, backslash and slash rules; `port out of range: N` prints the int (leading zeros dropped) |
| `default_spec` | `default_spec` / `default_spec_on(Platform)` | |
| `make_transport` | `make_transport(Option<&str>)` / `make_transport_from(spec, env, Platform)` | spec, then non-empty `EVE_BRIDGE_SOCK`, then the default; empty strings count as unset (Python `or`) |
| `sys.platform == "win32"` | `Platform::{Windows, Posix}`, `Platform::current()` | seam for the tests that monkeypatched `sys.platform` |
| ValueError / RuntimeError | `SpecError` | `python_type()` names the Python class; messages verbatim, `{x!r}` through `py_str_repr` |
| `json.loads` | `pyjson::loads` | an iterative port of CPython 3.13's C scanner: same messages, character positions and `line L column C (char P)` format, BOM refusal, `Extra data`, `Illegal trailing comma`, surrogate-pair joining, the 4300-digit int limit; checked against 4,479 cases recorded from CPython (`tests/data/pyjson_cases.jsonl`, written by `tests/data/gen_pyjson_cases.py`) |
| `json.dumps(..., ensure_ascii=False)` | `dumps` | `", "`/`": "` separators, raw non-ASCII, Python float repr (`py_float_repr`: shortest round-trip digits, a tie between two shortest forms going to the even digit as dtoa does; checked against 30,000 CPython reprs) |
| `repr(...)` | `py_repr`, `py_str_repr`, `py_float_repr` | for log lines and messages that show `%r`; `py_str_repr` escapes exactly what CPython 3.13's `str.isprintable()` refuses (`src/printable.rs`, generated from it) |

## Tests
| Python file | Python tests | Rust tests | Not ported (why) |
|---|---|---|---|
| `bridge/tests/test_ipc_transport.py` | `test_parse_tcp_loopback_spec`, `test_parse_tcp_empty_host_uses_loopback`, `test_parse_tcp_rejects_non_loopback_host`, `test_windows_default_is_tcp`, `test_windows_rejects_path_spec`, `test_make_transport_honors_env`, `test_posix_default_is_unix_socket`, `test_hook_post_returns_none_for_invalid_transport_spec` | same names in `src/tests.rs` (platform and env passed in, not patched) | `test_hook_post_returns_none_for_invalid_transport_spec`: only the half this crate owns (the spec is refused); `post` itself belongs to the hooks crate |
| (new) | | `test_spec_edge_cases_follow_the_python_branches`, `test_make_transport_order_is_spec_then_env_then_default`, `test_unix_transport_refused_on_windows`, `test_dumps_matches_python_json_dumps`, `test_py_float_repr`, `test_py_repr`, `test_loads_matches_cpython_on_recorded_cases`, `test_bad_json_is_refused_with_pythons_text`, `test_loads_keeps_what_python_keeps`, `test_deep_nesting_is_a_recursion_error` | |

## Boundaries
None

## Differences
- A `serde_json::Value` cannot hold everything `json.loads` returns. A lone surrogate escape (`"\ud800"`) becomes U+FFFD; Python keeps the surrogate. An integer past 64 bits becomes the nearest float, as serde_json does. `NaN`, `Infinity`, `-Infinity`, a float literal that overflows to infinity, and an integer too large for a float are refused once the rest of the line has parsed (so a syntax error elsewhere still reads as Python's): `Out of range float values are not JSON compliant: nan` (Python's own text for that value, from `json.dumps(allow_nan=False)`); Python accepts them.
- Nesting: CPython 3.13 raises `RecursionError` near 9,994 levels; the port raises it at 1,001 (`pyjson::MAX_DEPTH`), because a deeper `Value` would overflow a 2 MiB thread stack when cloned, printed or dropped.
- `parse_spec` takes ASCII digits as a port; Python's `str.isdigit` also accepts other Unicode digits (and then `int()` either reads them or raises).
