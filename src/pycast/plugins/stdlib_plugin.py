"""Built-in Python standard library plugin mapping common stdlib modules to native Rust."""


class StdlibPlugin:
    """Maps logging, json, re, os, pathlib, time, math, unicodedata, collections to Rust."""

    @property
    def name(self) -> str:
        """Return plugin name."""
        return "stdlib"

    @property
    def handled_modules(self) -> frozenset[str]:
        """Unlock common Python standard library modules."""
        return frozenset(
            {
                "logging",
                "json",
                "re",
                "collections",
                "pathlib",
                "urllib",
                "os",
                "time",
                "math",
                "unicodedata",
                "hashlib",
                "base64",
                "hmac",
                "functools",
                "itertools",
                "abc",
            }
        )

    def cargo_dependencies(self) -> dict[str, str]:
        """Return lightweight Rust crates for tracing, regex, and unicode normalization."""
        return {
            "tracing": '"0.1"',
            "regex": '"1"',
            "unicode-normalization": '"0.1"',
        }

    def rust_imports(self) -> tuple[str, ...]:
        """Import UnicodeNormalization trait."""
        return ("use unicode_normalization::UnicodeNormalization;",)

    def rust_helpers(self) -> str:
        """No extra global helpers required."""
        return ""

    def map_type(self, type_name: str) -> str | None:
        """Map Path and deque to native Rust stdlib types."""
        if type_name == "Path":
            return "std::path::PathBuf"
        if type_name == "deque":
            return "std::collections::VecDeque<String>"
        return None

    def map_call(self, callee: str, args: list[str]) -> str | None:
        """Translate common Python stdlib calls to native Rust expressions."""
        if callee == "logging.info" and args:
            return f'tracing::info!("{{}}", {args[0]})'
        if callee == "logging.warning" and args:
            return f'tracing::warn!("{{}}", {args[0]})'
        if callee == "logging.error" and args:
            return f'tracing::error!("{{}}", {args[0]})'
        if callee == "logging.debug" and args:
            return f'tracing::debug!("{{}}", {args[0]})'
        if callee == "json.dumps" and len(args) == 1:
            return f"serde_json::to_string(&{args[0]}).unwrap_or_default()"
        if callee == "json.loads" and len(args) == 1:
            return (
                f"serde_json::from_str::<serde_json::Value>(&{args[0]})"
                ".unwrap_or(serde_json::Value::Null)"
            )
        if callee == "os.getenv" and len(args) >= 1:
            default = args[1] if len(args) > 1 else '"".to_string()'
            return f"std::env::var(&{args[0]}).unwrap_or_else(|_| {default})"
        if callee == "pathlib.Path" and len(args) == 1:
            return f"std::path::PathBuf::from({args[0]})"
        if callee == "time.time" and not args:
            return (
                "std::time::SystemTime::now()"
                ".duration_since(std::time::UNIX_EPOCH)"
                ".unwrap_or_default().as_secs_f64()"
            )
        if callee == "math.sqrt" and len(args) == 1:
            return f"({args[0]} as f64).sqrt()"
        if callee == "math.floor" and len(args) == 1:
            return f"(({args[0]} as f64).floor() as i64)"
        if callee == "math.ceil" and len(args) == 1:
            return f"(({args[0]} as f64).ceil() as i64)"
        if callee == "re.search" and len(args) == 2:
            return f"regex::Regex::new(&{args[0]}).map(|r| r.is_match(&{args[1]})).unwrap_or(false)"
        if callee == "re.sub" and len(args) == 3:
            return (
                f"regex::Regex::new(&{args[0]})"
                f".map(|r| r.replace_all(&{args[2]}, {args[1]}.as_str()).to_string())"
                f".unwrap_or_else(|_| {args[2]}.clone())"
            )
        if callee == "unicodedata.normalize" and len(args) == 2:
            return f"{args[1]}.nfc().collect::<String>()"
        return None

    def map_method_call(
        self,
        receiver: str,
        receiver_type: str | None,
        method: str,
        args: list[str],
    ) -> str | None:
        """No receiver-specific overrides required."""
        return None
