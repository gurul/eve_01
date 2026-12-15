//! The hooks' side of the daemon's socket. Port of the client half of `eve_bridge/core/ipc.py`: which socket, the
//! connect, and the JSON text as Python reads and writes it. The server half is the Python daemon's alone.
//!
//! Protocol: line-delimited JSON, one request → one response, then close.
//!
//! Transport is resolved by [`make_transport`]:
//! * macOS / Linux → Unix domain socket (`/tmp/eve-bridge.sock`)
//! * Windows      → TCP loopback (`127.0.0.1:48765`)
//!
//! Request shapes (`evt` field discriminates):
//! ```text
//!   {"evt":"session_start","session_id":"...","transcript_path":"...","cwd":"..."}
//!   {"evt":"session_end","session_id":"..."}
//!   {"evt":"turn_begin","session_id":"...","prompt":"..."}
//!   {"evt":"turn_end","session_id":"...","summary":"..."}
//!   {"evt":"pretooluse","session_id":"...","tool_use_id":"...","tool_name":"...","hint":"..."}  ← BLOCKS
//!   {"evt":"posttooluse","session_id":"...","tool_use_id":"..."}
//!   {"evt":"lesson","action":"open|start|ideas|hint|check|step|status|recap|end","mode":"learn|help","topic":"...","level":"...","text":"..."}
//! ```
//!
//! Response shapes:
//! ```text
//!   {"ok":true}
//!   {"ok":true,"decision":"allow"|"deny"}  (for pretooluse)
//!   {"ok":true,"action":"...","answer":"...",...}  (for lesson; a refusal adds "reason" next to "error")
//!   {"ok":false,"error":"..."}
//! ```
//!
//! Requests are written the way Python's `json.dumps(obj, ensure_ascii=False)`
//! writes them (`", "` and `": "` separators, raw non-ASCII, Python float
//! repr), so a Rust hook puts the same bytes on the socket as a Python one.

use std::io::{self, Read, Write};
use std::net::{SocketAddr, TcpStream, ToSocketAddrs};
use std::time::Duration;

use serde_json::Value;

mod printable;
pub mod pyjson;
pub use pyjson::LoadsError;

// Platform defaults.
pub const DEFAULT_UNIX_PATH: &str = "/tmp/eve-bridge.sock";
pub const DEFAULT_TCP_HOST: &str = "127.0.0.1";
pub const DEFAULT_TCP_PORT: u16 = 48765;

/// The environment variable [`make_transport`] reads when no spec is given.
pub const SOCK_ENV: &str = "EVE_BRIDGE_SOCK";

/// The `sys.platform` test the Python makes: Windows, or anything else.
/// Functions that branch on it take a `Platform` in their `_on` form so tests
/// can ask for the other platform's answer without patching globals.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Platform {
    Windows,
    Posix,
}

impl Platform {
    pub fn current() -> Self {
        if cfg!(windows) {
            Platform::Windows
        } else {
            Platform::Posix
        }
    }
}

/// A transport spec or constructor argument the Python refuses.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum SpecError {
    #[error("transport spec must be non-empty")]
    Empty,
    /// Carries the port as Python prints `int(port_s)`: digits, no leading zeros.
    #[error("port out of range: {0}")]
    PortOutOfRange(String),
    #[error("TCP IPC must bind to loopback only, got {}. Use '127.0.0.1:{port}' or ':{port}'.", py_str_repr(.host))]
    NotLoopback { host: String, port: u16 },
    #[error("Unix socket paths are not supported on Windows: {}. Use a TCP spec like '127.0.0.1:48765' or ':48765'.", py_str_repr(.0))]
    UnixPathOnWindows(String),
    #[error("UnixTransport is not supported on Windows. Use a TCP spec like '127.0.0.1:48765' instead.")]
    UnixUnsupported,
}

impl SpecError {
    /// The Python exception class this error is raised as.
    pub fn python_type(&self) -> &'static str {
        match self {
            SpecError::UnixUnsupported => "RuntimeError",
            _ => "ValueError",
        }
    }
}

/// AF_UNIX SOCK_STREAM transport for macOS/Linux.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct UnixTransport {
    pub path: String,
}

impl UnixTransport {
    pub fn new(path: impl Into<String>) -> Result<Self, SpecError> {
        Self::new_on(path, Platform::current())
    }

    pub fn new_on(path: impl Into<String>, platform: Platform) -> Result<Self, SpecError> {
        if platform == Platform::Windows {
            return Err(SpecError::UnixUnsupported);
        }
        Ok(UnixTransport { path: path.into() })
    }

    pub fn address(&self) -> String {
        self.path.clone()
    }

    /// Open a blocking client socket; `timeout` caps the connect and then every
    /// read and write, as Python's `settimeout` does.
    pub fn sync_connect(&self, timeout: Duration) -> io::Result<SyncStream> {
        #[cfg(unix)]
        {
            let stream = connect_unix(&self.path, timeout)?;
            let stream = SyncStream::Unix(stream);
            stream.set_timeout(timeout)?;
            Ok(stream)
        }
        #[cfg(not(unix))]
        {
            let _ = timeout;
            Err(io::Error::new(io::ErrorKind::Unsupported, SpecError::UnixUnsupported.to_string()))
        }
    }
}

/// AF_INET SOCK_STREAM transport restricted to localhost.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct TcpLoopbackTransport {
    pub host: String,
    pub port: u16,
}

const ALLOWED_HOSTS: [&str; 2] = ["127.0.0.1", "localhost"];

impl TcpLoopbackTransport {
    /// An empty `host` means [`DEFAULT_TCP_HOST`].
    pub fn new(host: &str, port: u16) -> Result<Self, SpecError> {
        let host = if host.is_empty() { DEFAULT_TCP_HOST } else { host };
        if !ALLOWED_HOSTS.contains(&host) {
            return Err(SpecError::NotLoopback { host: host.to_string(), port });
        }
        Ok(TcpLoopbackTransport { host: host.to_string(), port })
    }

    pub fn address(&self) -> String {
        format!("{}:{}", self.host, self.port)
    }

    /// Open a blocking client socket. An AF_INET socket, so only IPv4
    /// addresses of the host are tried, the first one only.
    pub fn sync_connect(&self, timeout: Duration) -> io::Result<SyncStream> {
        let addr = self.ipv4_addr()?;
        let stream: TcpStream = connect_socket(socket2::Domain::IPV4, &addr.into(), timeout)?.into();
        let stream = SyncStream::Tcp(stream);
        stream.set_timeout(timeout)?;
        Ok(stream)
    }

    fn ipv4_addr(&self) -> io::Result<SocketAddr> {
        (self.host.as_str(), self.port)
            .to_socket_addrs()?
            .find(|a| a.is_ipv4())
            .ok_or_else(|| io::Error::new(io::ErrorKind::NotFound, format!("no IPv4 address for {}", self.host)))
    }
}

/// Where the daemon listens.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Transport {
    Unix(UnixTransport),
    Tcp(TcpLoopbackTransport),
}

impl Transport {
    /// Human-readable address for logs and CLI hints.
    pub fn address(&self) -> String {
        match self {
            Transport::Unix(t) => t.address(),
            Transport::Tcp(t) => t.address(),
        }
    }

    /// Open a blocking client socket.
    pub fn sync_connect(&self, timeout: Duration) -> io::Result<SyncStream> {
        match self {
            Transport::Unix(t) => t.sync_connect(timeout),
            Transport::Tcp(t) => t.sync_connect(timeout),
        }
    }
}

/// Parse a local IPC transport spec.
///
/// `host:port` and `:port` mean TCP loopback. Anything else is a Unix socket
/// path, which is unsupported on Windows.
pub fn parse_spec(spec: &str) -> Result<Transport, SpecError> {
    parse_spec_on(spec, Platform::current())
}

pub fn parse_spec_on(spec: &str, platform: Platform) -> Result<Transport, SpecError> {
    if spec.is_empty() {
        return Err(SpecError::Empty);
    }

    if let Some(i) = spec.rfind(':') {
        let (host, port_s) = (&spec[..i], &spec[i + 1..]);
        let mut host_chars = host.chars();
        let is_drive_letter = matches!((host_chars.next(), host_chars.next()), (Some(c), None) if c.is_alphabetic())
            && (port_s.starts_with('\\') || port_s.starts_with('/'));
        let is_digits = !port_s.is_empty() && port_s.bytes().all(|b| b.is_ascii_digit());
        if !is_drive_letter && is_digits && !spec.contains('\\') && !host.contains('/') {
            let trimmed = port_s.trim_start_matches('0');
            let shown = if trimmed.is_empty() { "0" } else { trimmed };
            let port = match shown.parse::<u32>() {
                Ok(p) if p > 0 && p < 65536 => p as u16,
                _ => return Err(SpecError::PortOutOfRange(shown.to_string())),
            };
            let host = if host.is_empty() { DEFAULT_TCP_HOST } else { host };
            return TcpLoopbackTransport::new(host, port).map(Transport::Tcp);
        }
    }

    if platform == Platform::Windows {
        return Err(SpecError::UnixPathOnWindows(spec.to_string()));
    }
    Ok(Transport::Unix(UnixTransport { path: spec.to_string() }))
}

/// Platform-appropriate default transport spec.
pub fn default_spec() -> String {
    default_spec_on(Platform::current())
}

pub fn default_spec_on(platform: Platform) -> String {
    match platform {
        Platform::Windows => format!("{DEFAULT_TCP_HOST}:{DEFAULT_TCP_PORT}"),
        Platform::Posix => DEFAULT_UNIX_PATH.to_string(),
    }
}

/// Resolve a Transport from explicit CLI spec, env var, or platform default.
/// An empty spec or an empty `EVE_BRIDGE_SOCK` counts as unset.
pub fn make_transport(spec: Option<&str>) -> Result<Transport, SpecError> {
    let env = std::env::var(SOCK_ENV).ok();
    make_transport_from(spec, env.as_deref(), Platform::current())
}

/// [`make_transport`] with the environment value and platform passed in.
pub fn make_transport_from(spec: Option<&str>, env: Option<&str>, platform: Platform) -> Result<Transport, SpecError> {
    let chosen = match (spec.filter(|s| !s.is_empty()), env.filter(|s| !s.is_empty())) {
        (Some(s), _) => s.to_string(),
        (None, Some(e)) => e.to_string(),
        (None, None) => default_spec_on(platform),
    };
    parse_spec_on(&chosen, platform)
}

// ---------------------------------------------------------------------------
// Sockets

/// `settimeout(timeout)` then `connect(addr)`: a zero timeout is a
/// non-blocking connect, which may fail with `EINPROGRESS` / `EAGAIN`.
fn connect_socket(domain: socket2::Domain, addr: &socket2::SockAddr, timeout: Duration) -> io::Result<socket2::Socket> {
    use socket2::{Socket, Type};
    let socket = Socket::new(domain, Type::STREAM, None)?;
    if timeout.is_zero() {
        socket.set_nonblocking(true)?;
        socket.connect(addr)?;
    } else {
        socket.connect_timeout(addr, timeout)?;
    }
    Ok(socket)
}

#[cfg(unix)]
fn connect_unix(path: &str, timeout: Duration) -> io::Result<std::os::unix::net::UnixStream> {
    let addr = socket2::SockAddr::unix(path)?;
    Ok(connect_socket(socket2::Domain::UNIX, &addr, timeout)?.into())
}

/// A blocking client connection from [`Transport::sync_connect`].
#[derive(Debug)]
pub enum SyncStream {
    #[cfg(unix)]
    Unix(std::os::unix::net::UnixStream),
    Tcp(TcpStream),
}

impl SyncStream {
    /// Python's `settimeout`: one deadline for every read and write. Zero
    /// means non-blocking, as `settimeout(0.0)` does.
    pub fn set_timeout(&self, timeout: Duration) -> io::Result<()> {
        let nonblocking = timeout.is_zero();
        let t = if nonblocking { None } else { Some(timeout) };
        match self {
            #[cfg(unix)]
            SyncStream::Unix(s) => {
                s.set_nonblocking(nonblocking)?;
                s.set_read_timeout(t)?;
                s.set_write_timeout(t)
            }
            SyncStream::Tcp(s) => {
                s.set_nonblocking(nonblocking)?;
                s.set_read_timeout(t)?;
                s.set_write_timeout(t)
            }
        }
    }
}

impl Read for SyncStream {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        match self {
            #[cfg(unix)]
            SyncStream::Unix(s) => s.read(buf),
            SyncStream::Tcp(s) => s.read(buf),
        }
    }
}

impl Write for SyncStream {
    fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
        match self {
            #[cfg(unix)]
            SyncStream::Unix(s) => s.write(buf),
            SyncStream::Tcp(s) => s.write(buf),
        }
    }

    fn flush(&mut self) -> io::Result<()> {
        match self {
            #[cfg(unix)]
            SyncStream::Unix(s) => s.flush(),
            SyncStream::Tcp(s) => s.flush(),
        }
    }
}

// ---------------------------------------------------------------------------
// Python-compatible text

/// `json.dumps(obj, ensure_ascii=False)`: `", "` and `": "` separators,
/// non-ASCII written as is, floats as Python's `repr`.
pub fn dumps(value: &Value) -> String {
    let mut out = Vec::new();
    let mut ser = serde_json::Serializer::with_formatter(&mut out, PyFormatter);
    serde::Serialize::serialize(value, &mut ser).expect("serializing a JSON value into memory cannot fail");
    String::from_utf8(out).expect("serde_json writes UTF-8")
}

struct PyFormatter;

impl serde_json::ser::Formatter for PyFormatter {
    fn begin_array_value<W: ?Sized + Write>(&mut self, writer: &mut W, first: bool) -> io::Result<()> {
        if first {
            Ok(())
        } else {
            writer.write_all(b", ")
        }
    }

    fn begin_object_key<W: ?Sized + Write>(&mut self, writer: &mut W, first: bool) -> io::Result<()> {
        if first {
            Ok(())
        } else {
            writer.write_all(b", ")
        }
    }

    fn begin_object_value<W: ?Sized + Write>(&mut self, writer: &mut W) -> io::Result<()> {
        writer.write_all(b": ")
    }

    fn write_f64<W: ?Sized + Write>(&mut self, writer: &mut W, value: f64) -> io::Result<()> {
        let s = if value.is_nan() {
            "NaN".to_string()
        } else if value.is_infinite() {
            if value > 0.0 { "Infinity" } else { "-Infinity" }.to_string()
        } else {
            py_float_repr(value)
        };
        writer.write_all(s.as_bytes())
    }

    fn write_f32<W: ?Sized + Write>(&mut self, writer: &mut W, value: f32) -> io::Result<()> {
        self.write_f64(writer, value as f64)
    }
}

/// Python's `repr(float)`: shortest round-trip digits, fixed notation for
/// exponents in -4..16, otherwise `d.ddde+XX`.
pub fn py_float_repr(f: f64) -> String {
    if f.is_nan() {
        return "nan".to_string();
    }
    if f.is_infinite() {
        return if f > 0.0 { "inf" } else { "-inf" }.to_string();
    }
    if f == 0.0 {
        return if f.is_sign_negative() { "-0.0" } else { "0.0" }.to_string();
    }
    let sign = if f < 0.0 { "-" } else { "" };
    let mut sci = format!("{:e}", f.abs());
    // Rust's shortest form can end on either side of a tie (`…000.25` gives
    // `.3`); Python's dtoa takes the shortest length and then the digits
    // nearest the exact value, ties to even. Re-round the exact value to that
    // many digits (Rust's exact formatting rounds half to even) and keep it
    // when it still reads back as the same float.
    let n_digits = sci.split_once('e').map_or(sci.len(), |(m, _)| m.chars().filter(char::is_ascii_digit).count());
    if n_digits > 1 {
        let nearest = format!("{:.*e}", n_digits - 1, f.abs());
        if nearest.parse::<f64>().ok() == Some(f.abs()) {
            sci = nearest;
        }
    }
    let (mant, exp) = sci.split_once('e').unwrap_or((sci.as_str(), "0"));
    let exp: i32 = exp.parse().unwrap_or(0);
    let digits: String = mant.chars().filter(|c| *c != '.').collect();
    let body = if (-4..16).contains(&exp) {
        if exp >= 0 {
            let int_len = exp as usize + 1;
            if digits.len() <= int_len {
                format!("{digits}{}.0", "0".repeat(int_len - digits.len()))
            } else {
                format!("{}.{}", &digits[..int_len], &digits[int_len..])
            }
        } else {
            format!("0.{}{digits}", "0".repeat((-exp - 1) as usize))
        }
    } else {
        let m = if digits.len() == 1 { digits.clone() } else { format!("{}.{}", &digits[..1], &digits[1..]) };
        format!("{m}e{}{:02}", if exp < 0 { '-' } else { '+' }, exp.abs())
    };
    format!("{sign}{body}")
}

/// Python's `repr(str)`.
pub fn py_str_repr(s: &str) -> String {
    let quote = if s.contains('\'') && !s.contains('"') { '"' } else { '\'' };
    let mut out = String::with_capacity(s.len() + 2);
    out.push(quote);
    for c in s.chars() {
        match c {
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c == quote => {
                out.push('\\');
                out.push(c);
            }
            c if !py_printable(c) => {
                let cp = c as u32;
                if cp <= 0xff {
                    out.push_str(&format!("\\x{cp:02x}"));
                } else if cp <= 0xffff {
                    out.push_str(&format!("\\u{cp:04x}"));
                } else {
                    out.push_str(&format!("\\U{cp:08x}"));
                }
            }
            c => out.push(c),
        }
    }
    out.push(quote);
    out
}

/// `str.isprintable()` for one character, from CPython 3.13's own table.
fn py_printable(c: char) -> bool {
    let cp = c as u32;
    printable::NOT_PRINTABLE
        .binary_search_by(|&(lo, hi)| {
            if hi < cp {
                std::cmp::Ordering::Less
            } else if lo > cp {
                std::cmp::Ordering::Greater
            } else {
                std::cmp::Ordering::Equal
            }
        })
        .is_err()
}

/// Python's `repr()` of the value `json.loads` would have produced: dicts as
/// `{'k': v}`, `True`/`False`/`None`, floats as `repr(float)`.
pub fn py_repr(v: &Value) -> String {
    match v {
        Value::Null => "None".to_string(),
        Value::Bool(true) => "True".to_string(),
        Value::Bool(false) => "False".to_string(),
        Value::Number(n) => match (n.as_i64(), n.as_u64(), n.as_f64()) {
            (Some(i), _, _) => i.to_string(),
            (None, Some(u), _) => u.to_string(),
            (None, None, Some(f)) => py_float_repr(f),
            _ => n.to_string(),
        },
        Value::String(s) => py_str_repr(s),
        Value::Array(items) => format!("[{}]", items.iter().map(py_repr).collect::<Vec<_>>().join(", ")),
        Value::Object(map) => format!(
            "{{{}}}",
            map.iter().map(|(k, v)| format!("{}: {}", py_str_repr(k), py_repr(v))).collect::<Vec<_>>().join(", ")
        ),
    }
}

#[cfg(test)]
mod tests;
