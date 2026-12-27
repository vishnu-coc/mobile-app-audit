"""Shared helpers: redaction, config, run folder, atomic JSON. Standard library only."""
import contextlib, json, os, re, sys, tempfile, time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

for _s in (sys.stdout, sys.stderr):  # Windows consoles default to a legacy code page
    with contextlib.suppress(Exception):
        _s.reconfigure(encoding="utf-8", errors="replace")

# (name, severity, regex). Group 1, when present, is the secret part.
SECRET_PATTERNS = [
    ("Private key block", "critical", r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY(?: BLOCK)?-----"),
    ("AWS access key id", "critical", r"\b((?:AKIA|ASIA)[0-9A-Z]{16})\b"),
    ("Stripe secret key", "critical", r"\b((?:sk|rk)_live_[0-9A-Za-z]{16,})\b"),
    ("Stripe test secret key", "medium", r"\b((?:sk|rk)_test_[0-9A-Za-z]{16,})\b"),
    ("RevenueCat secret key", "critical", r"(?<![A-Za-z0-9_])(sk_(?!live_|test_)[A-Za-z0-9]{20,})\b"),
    ("OpenAI or Anthropic key", "critical", r"\b(sk-(?:ant-|proj-)?[A-Za-z0-9_\-]{20,})"),
    ("GitHub token", "critical", r"\b((?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{40,})\b"),
    ("Slack token", "critical", r"\b(xox[abprs]-[A-Za-z0-9\-]{10,})"),
    ("SendGrid key", "critical", r"\b(SG\.[A-Za-z0-9_\-]{16,}\.[A-Za-z0-9_\-]{16,})"),
    ("Twilio key", "high", r"\b(SK[0-9a-f]{32})\b"),
    ("Supabase secret key", "critical", r"\b(sb_secret_[A-Za-z0-9_\-]{16,})"),
    ("Google OAuth client secret", "high", r"\b(GOCSPX-[A-Za-z0-9_\-]{20,})"),
    ("Firebase server key", "critical", r"\b(AAAA[A-Za-z0-9_\-]{7}:[A-Za-z0-9_\-]{100,})"),
    ("Google API key (check its restrictions)", "low", r"\b(AIza[0-9A-Za-z_\-]{35})"),
    ("JSON Web Token", "medium", r"\b(eyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,})"),
    ("Database URL with password", "critical", r"\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|amqps?)://[^\s:/@'\"]+:([^\s@'\"<>${}]{3,})@"),
    ("Hard-coded credential", "high",
     r"(?i)[\"']?\b[A-Za-z0-9_]*(?:password|passwd|secret|api_?key|access_?token|auth_?token|refresh_?token|private_?key|client_?secret|service_?role)[A-Za-z0-9_]*[\"']?\s*[:=]\s*[\"']([^\"'\s$<>{}]{8,})[\"']"),
]
COMPILED = [(n, s, re.compile(p)) for n, s, p in SECRET_PATTERNS]
_BEARER = re.compile(r"(?i)\b(bearer|basic)\s+([A-Za-z0-9._~+/=\-]{8,})")
_KV = re.compile(
    r"(?i)([\"']?\b[A-Za-z0-9_\-]*(?:password|passwd|secret|api[_-]?key|token|authorization|cookie|otp|passcode|"
    r"credential|private[_-]?key)[A-Za-z0-9_\-]*[\"']?\s*[:=]\s*)(\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*'|[^\s,;&}\]]+)")
_KEY_BLOCK = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY[A-Z ]*-----.*?(?:-----END [A-Z ]*PRIVATE KEY[A-Z ]*-----|\Z)", re.S)
_EMAIL = re.compile(r"\b([A-Za-z0-9._%+\-])[A-Za-z0-9._%+\-]*@([A-Za-z0-9.\-]+\.[A-Za-z]{2,})\b")
SENSITIVE_KEY = re.compile(r"(?i)(password|passwd|secret|api[_-]?key|token|authorization|cookie|\botp\b|_otp|otp_|passcode|credential|private[_-]?key|session[_-]?id)")
_PLAIN = {"true", "false", "null", "none", '""', "''", "undefined"}


def mask(value: str) -> str:
    v = str(value)
    return "[REDACTED]" if len(v) < 12 else f"{v[:4]}...[REDACTED {len(v)} chars]"


def redact(text, emails=True):
    """Remove credentials (and mask e-mail names) from any text that will be stored or printed."""
    if text is None:
        return ""
    t = _KEY_BLOCK.sub("[REDACTED PRIVATE KEY]", str(text))
    t = _BEARER.sub(lambda m: f"{m.group(1)} [REDACTED]", t)
    for name, _, rx in COMPILED[:-1]:
        t = rx.sub(lambda m: m.group(0).replace(m.group(1), mask(m.group(1))) if m.groups() else "[REDACTED]", t)

    def kv(m):
        raw = m.group(2)
        # numbers and booleans under keys such as "token_count" or "otp_length" are not secrets
        if raw.lower() in _PLAIN or "REDACTED" in raw or (raw.isdigit() and (len(raw) < 4 or not re.search(r"(?i)otp|pass", m.group(1)))):
            return m.group(0)
        q = raw[0] if raw[0] in "\"'" else ""
        return f"{m.group(1)}{q}[REDACTED]{q}"
    t = _KV.sub(kv, t)
    return _EMAIL.sub(r"\1***@\2", t) if emails else t


def redact_obj(o, key=""):
    """Redact parsed JSON: by key name, then by value pattern."""
    if isinstance(o, dict):
        return {k: redact_obj(v, k) for k, v in o.items()}
    if isinstance(o, list):
        return [redact_obj(v, key) for v in o]
    if key and SENSITIVE_KEY.search(key) and o not in (None, "", True, False) and not (
            isinstance(o, (int, float)) and not re.search(r"(?i)otp|pass", key)):
        return "[REDACTED]"
    return redact(o) if isinstance(o, str) else o


def now():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def die(msg, code=2):
    print(f"ERROR: {msg}", file=sys.stderr)
    raise SystemExit(code)


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
    for i in range(20):  # Windows refuses the swap while another process reads the file
        try:
            return os.replace(tmp, path)
        except PermissionError:
            time.sleep(0.05 * (i + 1))
    os.unlink(tmp)
    die(f"could not write {path}, another program holds it open")


@contextlib.contextmanager
def lock(folder, wait=30):
    """Folder lock so parallel agents can write the same ledger."""
    p, t0 = Path(folder) / ".lock", time.time()
    while True:
        try:
            os.close(os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            break
        except (FileExistsError, PermissionError):
            with contextlib.suppress(OSError):
                if time.time() - p.stat().st_mtime > 120:
                    p.unlink()
                    continue
            if time.time() - t0 > wait:
                die(f"ledger is locked by another process ({p})")
            time.sleep(0.1)
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            p.unlink()


def find_run(explicit=None):
    """Run folder: --run, then AUDIT_RUN, then the pointer 'init' leaves in ./audit_output/LATEST."""
    c = explicit or os.environ.get("AUDIT_RUN")
    if not c:
        for d in [Path.cwd(), *Path.cwd().parents]:
            ptr = d / "audit_output" / "LATEST"
            if ptr.is_file():
                c = d / "audit_output" / ptr.read_text(encoding="utf-8").strip()
                break
    if not c or not (Path(c) / "ledger.json").is_file():
        die("no audit run found. Start one with: python audit.py init --config audit.config.json")
    return Path(c).resolve()


def load_config(run):
    f = Path(run) / "config.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}


def host_allowed(url, cfg):
    """Active tests may only touch hosts the owner listed. Exact host match, never a suffix match."""
    u = urlsplit(url)
    host = (u.hostname or "").lower()
    hosts = {str(h).lower() for h in cfg.get("test_hosts", [])}
    blocked = {str(h).lower() for h in cfg.get("production_hosts", [])}
    if u.scheme not in ("http", "https", "ws", "wss") or not host:
        return False, "not an http(s) URL"
    if host in blocked:
        return False, f"{host} is listed under production_hosts"
    if host not in hosts:
        return False, f"{host} is not listed under test_hosts in the audit config"
    return True, host


def expand_env(value):
    """'$env:NAME' -> the environment value, so secrets never sit in a file or on a command line."""
    def sub(m):
        v = os.environ.get(m.group(1))
        if v is None:
            die(f"environment variable {m.group(1)} is not set")
        return v
    return re.sub(r"\$env:([A-Za-z_][A-Za-z0-9_]*)", sub, value) if isinstance(value, str) else value
