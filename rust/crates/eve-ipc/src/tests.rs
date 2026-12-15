use super::*;
use serde_json::json;

// ---------------------------------------------------------------------------
// bridge/tests/test_ipc_transport.py

#[test]
fn test_parse_tcp_loopback_spec() {
    let transport = parse_spec("127.0.0.1:48765").unwrap();
    assert!(matches!(transport, Transport::Tcp(_)));
    assert_eq!(transport.address(), "127.0.0.1:48765");
}

#[test]
fn test_parse_tcp_empty_host_uses_loopback() {
    let transport = parse_spec(":48765").unwrap();
    assert!(matches!(transport, Transport::Tcp(_)));
    assert_eq!(transport.address(), "127.0.0.1:48765");
}

#[test]
fn test_parse_tcp_rejects_non_loopback_host() {
    let err = parse_spec("0.0.0.0:48765").unwrap_err();
    assert!(err.to_string().contains("loopback"));
    assert_eq!(err.python_type(), "ValueError");
    assert_eq!(
        err.to_string(),
        "TCP IPC must bind to loopback only, got '0.0.0.0'. Use '127.0.0.1:48765' or ':48765'."
    );
}

#[test]
fn test_windows_default_is_tcp() {
    assert_eq!(default_spec_on(Platform::Windows), "127.0.0.1:48765");
}

#[test]
fn test_windows_rejects_path_spec() {
    let err = parse_spec_on(r"C:\tmp\eve-bridge.sock", Platform::Windows).unwrap_err();
    assert!(err.to_string().contains("Unix socket paths"));
    assert_eq!(
        err.to_string(),
        r"Unix socket paths are not supported on Windows: 'C:\\tmp\\eve-bridge.sock'. Use a TCP spec like '127.0.0.1:48765' or ':48765'."
    );
}

#[test]
fn test_make_transport_honors_env() {
    let transport = make_transport_from(None, Some(":48766"), Platform::Posix).unwrap();
    assert!(matches!(transport, Transport::Tcp(_)));
    assert_eq!(transport.address(), "127.0.0.1:48766");
}

#[test]
fn test_posix_default_is_unix_socket() {
    assert_eq!(default_spec_on(Platform::Posix), "/tmp/eve-bridge.sock");
}

/// The hook client's `post` returns None when `make_transport` raises; the
/// part this crate owns is that the spec is refused.
#[test]
fn test_hook_post_returns_none_for_invalid_transport_spec() {
    assert!(make_transport(Some("0.0.0.0:48765")).is_err());
}

// ---------------------------------------------------------------------------
// Spec parsing, beyond the Python tests

#[test]
fn test_spec_edge_cases_follow_the_python_branches() {
    assert_eq!(parse_spec_on("", Platform::Posix).unwrap_err(), SpecError::Empty);
    assert_eq!(parse_spec_on(":0", Platform::Posix).unwrap_err().to_string(), "port out of range: 0");
    assert_eq!(parse_spec_on(":65536", Platform::Posix).unwrap_err().to_string(), "port out of range: 65536");
    assert_eq!(
        parse_spec_on(":00099999999999999999999", Platform::Posix).unwrap_err().to_string(),
        "port out of range: 99999999999999999999"
    );
    assert_eq!(parse_spec_on(":080", Platform::Posix).unwrap().address(), "127.0.0.1:80");
    assert_eq!(parse_spec_on("localhost:9", Platform::Posix).unwrap().address(), "localhost:9");
    // A path, not TCP: slash in the host, a non-numeric port, a backslash anywhere, a drive letter.
    for spec in ["/tmp/a:80", "/tmp/eve-bridge.sock", "host:12ab", "C:/x/y.sock", "host:"] {
        match parse_spec_on(spec, Platform::Posix).unwrap() {
            Transport::Unix(t) => assert_eq!(t.path, spec),
            other => panic!("{spec} parsed as {other:?}"),
        }
    }
    assert!(matches!(parse_spec_on("a\\b:80", Platform::Posix).unwrap(), Transport::Unix(_)));
    assert!(matches!(parse_spec_on("[::1]:80", Platform::Posix), Err(SpecError::NotLoopback { .. })));
    assert!(matches!(parse_spec_on(":48765", Platform::Windows).unwrap(), Transport::Tcp(_)));
}

#[test]
fn test_make_transport_order_is_spec_then_env_then_default() {
    let t = make_transport_from(Some("/tmp/x.sock"), Some(":48766"), Platform::Posix).unwrap();
    assert_eq!(t.address(), "/tmp/x.sock");
    let t = make_transport_from(Some(""), Some(":48766"), Platform::Posix).unwrap();
    assert_eq!(t.address(), "127.0.0.1:48766");
    let t = make_transport_from(None, Some(""), Platform::Posix).unwrap();
    assert_eq!(t.address(), DEFAULT_UNIX_PATH);
    let t = make_transport_from(None, None, Platform::Windows).unwrap();
    assert_eq!(t.address(), "127.0.0.1:48765");
}

#[test]
fn test_unix_transport_refused_on_windows() {
    let err = UnixTransport::new_on("/tmp/x", Platform::Windows).unwrap_err();
    assert_eq!(err.python_type(), "RuntimeError");
    assert_eq!(
        err.to_string(),
        "UnixTransport is not supported on Windows. Use a TCP spec like '127.0.0.1:48765' instead."
    );
    assert!(TcpLoopbackTransport::new("", 5).unwrap().address() == "127.0.0.1:5");
}

// ---------------------------------------------------------------------------
// Python-compatible text

#[test]
fn test_dumps_matches_python_json_dumps() {
    let v = json!({"ok": true, "a": [1, 2.5, null], "s": "héllo \"q\"\n\u{1}", "e": {}, "l": []});
    assert_eq!(dumps(&v), r#"{"ok": true, "a": [1, 2.5, null], "s": "héllo \"q\"\n\u0001", "e": {}, "l": []}"#);
    assert_eq!(dumps(&json!([1.0, 1e16, 1e-5, 123456.789, 0.0001, -2.0])), "[1.0, 1e+16, 1e-05, 123456.789, 0.0001, -2.0]");
}

#[test]
#[allow(clippy::excessive_precision)]
fn test_py_float_repr() {
    for (f, want) in [
        (1.0, "1.0"),
        (0.1, "0.1"),
        (1e22, "1e+22"),
        (1.5e-7, "1.5e-07"),
        (9999999999999998.0, "9999999999999998.0"),
        (123.0, "123.0"),
        (-0.0, "-0.0"),
        (1.2345e-4, "0.00012345"),
        (2.5e300, "2.5e+300"),
        // Ties between two shortest forms go to the even digit, as dtoa does.
        (1449045000000000.25, "1449045000000000.2"),
        (-13707474961670.3125, "-13707474961670.312"),
        (0.125, "0.125"),
        (5e-324, "5e-324"),
        (1.7976931348623157e308, "1.7976931348623157e+308"),
    ] {
        assert_eq!(py_float_repr(f), want, "{f}");
    }
}

#[test]
fn test_py_repr() {
    assert_eq!(py_repr(&json!({"evt": "nope", "n": [1, true, null]})), "{'evt': 'nope', 'n': [1, True, None]}");
    assert_eq!(py_str_repr("it's"), "\"it's\"");
    assert_eq!(py_str_repr("a\\b\t\u{7f}\u{a0}é"), "'a\\\\b\\t\\x7f\\xa0é'");
    // Format characters, unassigned code points and private use are escaped;
    // a variation selector and an emoji are not (CPython 3.13).
    assert_eq!(
        py_str_repr("\u{600}\u{378}\u{e0100}\u{2028}\u{1f600}x\u{e000}"),
        "'\\u0600\\u0378\u{e0100}\\u2028\u{1f600}x\\ue000'"
    );
}

// ---------------------------------------------------------------------------
// json.loads: differential cases recorded from CPython 3.13
// (tests/data/gen_pyjson_cases.py writes them)

#[test]
fn test_loads_matches_cpython_on_recorded_cases() {
    let data = include_str!("../tests/data/pyjson_cases.jsonl");
    let mut checked = 0;
    for line in data.lines() {
        let case: Value = serde_json::from_str(line).unwrap();
        let input = case["in"].as_str().unwrap();
        let got = pyjson::loads(input);
        if let Some(want) = case.get("ok") {
            let v = got.unwrap_or_else(|e| panic!("{input:?}: Python parsed it, Rust said {e}"));
            assert_eq!(dumps(&v), want.as_str().unwrap(), "{input:?}");
        } else if let Some(want) = case.get("err") {
            match got {
                Err(LoadsError::Value(msg)) => assert_eq!(msg, want.as_str().unwrap(), "{input:?}"),
                other => panic!("{input:?}: want {want}, got {other:?}"),
            }
        } else {
            assert!(matches!(got, Err(LoadsError::Recursion(_))), "{input:?}");
        }
        checked += 1;
    }
    assert!(checked > 4000, "{checked}");
}

#[test]
fn test_bad_json_is_refused_with_pythons_text() {
    let msg = |b: &[u8]| match pyjson::loads(std::str::from_utf8(b).unwrap()) {
        Err(LoadsError::Value(m)) => m,
        other => panic!("{b:?} was not refused: {other:?}"),
    };
    assert_eq!(msg(b"{\"ok\": tr\n"), "Expecting value: line 1 column 8 (char 7)");
    assert_eq!(msg(b"{\"a\":1,}\n"), "Illegal trailing comma before end of object: line 1 column 7 (char 6)");
    assert_eq!(msg("{\"é\" 1}\n".as_bytes()), "Expecting ':' delimiter: line 1 column 6 (char 5)");
    assert_eq!(msg(b"{}\n{}\n"), "Extra data: line 2 column 1 (char 3)");
    assert_eq!(msg(b"[NaN]\n"), "Out of range float values are not JSON compliant: nan");
}

#[test]
fn test_loads_keeps_what_python_keeps() {
    // Duplicate keys: the last value wins, in the first key's place.
    assert_eq!(dumps(&pyjson::loads(r#"{"a":1,"b":2,"a":3}"#).unwrap()), r#"{"a": 3, "b": 2}"#);
    // A surrogate pair is one character; a lone surrogate becomes U+FFFD.
    assert_eq!(pyjson::loads(r#""😀""#).unwrap(), json!("😀"));
    assert_eq!(pyjson::loads(r#""\ud800x\udc00""#).unwrap(), json!("\u{fffd}x\u{fffd}"));
    assert_eq!(pyjson::loads("-0").unwrap(), json!(0));
    assert_eq!(pyjson::loads("18446744073709551615").unwrap(), json!(18446744073709551615u64));
    assert_eq!(pyjson::loads("18446744073709551616").unwrap(), json!(18446744073709551616.0));
    // The int-digits limit is a ValueError of its own.
    let long = "9".repeat(4301);
    assert_eq!(
        pyjson::loads(&long).unwrap_err().to_string(),
        "Exceeds the limit (4300 digits) for integer string conversion: value has 4301 digits; use sys.set_int_max_str_digits() to increase the limit"
    );
}

#[test]
fn test_deep_nesting_is_a_recursion_error() {
    let ok = format!("{}{}", "[".repeat(pyjson::MAX_DEPTH), "]".repeat(pyjson::MAX_DEPTH));
    let v = pyjson::loads(&ok).unwrap();
    // A value this deep is cloned, printed, written and dropped on a test
    // thread's 2 MiB stack without trouble.
    let copy = v.clone();
    assert_eq!(py_repr(&copy).len(), 2 * pyjson::MAX_DEPTH);
    assert_eq!(dumps(&copy), ok);
    drop(copy);
    let deep = format!("{}{}", "[".repeat(pyjson::MAX_DEPTH + 1), "]".repeat(pyjson::MAX_DEPTH + 1));
    assert_eq!(
        pyjson::loads(&deep).unwrap_err(),
        LoadsError::Recursion("maximum recursion depth exceeded while decoding a JSON array from a unicode string".into())
    );
    // Recursion is checked as each container opens, before what follows it.
    let deep_obj = format!("{}x", "{\"a\":".repeat(pyjson::MAX_DEPTH + 1));
    assert!(matches!(pyjson::loads(&deep_obj), Err(LoadsError::Recursion(m)) if m.contains("JSON object")));
}
