"""Script Guard: offline safety checks before anything runs (no internet, no AI).

Scripts copied from the internet or an AI chat are now a real way in: 2025-26 PyPI
attacks (LiteLLM, AdalFlow ...) stole browser passwords, Discord tokens and cloud keys,
and stayed on the machine with .pth files. This module:

  * scan_python(code)   - flags download-then-run, hidden code, password theft, sending
                          data to Discord/Telegram/paste sites, startup persistence ...
  * scan_vba(code)      - flags auto-run macros that call Shell / download files etc.
  * shadowing(folder)   - finds files like json.py / pandas.py that hijack real imports
  * check_package_name  - typo / look-alike check before "pip install" (offline)
  * redact(text)        - masks API keys, tokens, card numbers and IBANs in run logs
  * safe_env(env)       - removes PYTHON* variables that can inject code into a run
  * startup_hooks()     - lists .pth files with import lines and sitecustomize modules

Every finding has a level (high / medium / low) and a plain-English explanation.
It is a warning system, not a guarantee: a careful attacker can hide from any scanner.
"""
from __future__ import annotations

import ast
import hashlib
import math
import os
import re
import site
import sys
from dataclasses import dataclass, field
from pathlib import Path

HIGH, MEDIUM, LOW = "high", "medium", "low"
_ORDER = {HIGH: 0, MEDIUM: 1, LOW: 2}


@dataclass
class Finding:
    level: str
    rule: str
    message: str
    line: int = 0

    def __str__(self) -> str:
        where = f"line {self.line}: " if self.line else ""
        return f"[{self.level.upper()}] {where}{self.message}"


@dataclass
class ScanReport:
    findings: list = field(default_factory=list)
    sha256: str = ""

    @property
    def level(self) -> str:
        """Overall verdict: 'high', 'medium', 'low' or 'clean'."""
        if not self.findings:
            return "clean"
        return min((f.level for f in self.findings), key=_ORDER.get)

    @property
    def high(self) -> list:
        return [f for f in self.findings if f.level == HIGH]

    def summary(self) -> str:
        if not self.findings:
            return "Script Guard: no risky patterns found."
        counts = {lv: sum(f.level == lv for f in self.findings) for lv in (HIGH, MEDIUM, LOW)}
        head = ", ".join(f"{n} {lv}" for lv, n in counts.items() if n)
        return f"Script Guard: {head} finding(s)\n" + "\n".join(
            "  " + str(f) for f in sorted(self.findings, key=lambda f: (_ORDER[f.level], f.line)))


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# =============================================================================
#  PYTHON
# =============================================================================
_EXFIL = [
    (r"discord(?:app)?\.com/api/webhooks", "sends data to a Discord webhook (a common way stolen data leaves a PC)"),
    (r"api\.telegram\.org/bot", "sends data to a Telegram bot"),
    (r"pastebin\.com/raw|paste\.ee|hastebin|ghostbin|rentry\.co", "downloads or uploads text through a paste site"),
    (r"transfer\.sh|gofile\.io|anonfiles|file\.io\b|catbox\.moe", "uses an anonymous file-sharing site"),
    (r"[a-z0-9-]+\.workers\.dev|trycloudflare\.com|ngrok(?:-free)?\.(?:io|app)", "talks to a temporary tunnel / worker address"),
    (r"\b(?:ddns\.net|duckdns\.org|no-ip\.(?:com|org)|hopto\.org)", "talks to a dynamic-DNS address often used by malware"),
    (r"https?://(?:\d{1,3}\.){3}\d{1,3}", "connects to a raw IP address instead of a named website"),
]
_THEFT = [
    (r"Login Data|Web Data|Local State|\\\\?Cookies\b|logins\.json|key4\.db", "reads browser saved passwords or cookies"),
    (r"discord[\\/]+Local Storage|leveldb", "reads Discord login tokens"),
    (r"\b(?:Exodus|Electrum|MetaMask|Atomic Wallet|wallet\.dat)\b", "looks for crypto wallets"),
    (r"\.ssh[\\/]+id_|\.aws[\\/]+credentials|\.azure[\\/]|gcloud[\\/]+credentials", "reads SSH or cloud keys"),
    (r"CryptUnprotectData", "decrypts data protected by Windows (used to unlock saved browser passwords)"),
    (r"tdata\b|Telegram Desktop", "reads Telegram session files"),
    (r"FinprimesEngine|auth\.json|engine\.db", "touches PyBaFlow's own password / history files"),
]
_PERSIST = [
    (r"CurrentVersion\\{1,2}Run", "adds itself to Windows start-up (Run registry key)"),
    (r"Start Menu\\{1,2}Programs\\{1,2}Startup|shell:startup", "copies something into the Startup folder"),
    (r"schtasks(?:\.exe)?\s+/create", "creates a hidden Windows scheduled task"),
    (r"site-packages.*\.pth|\.pth['\"]|sitecustomize\.py|usercustomize\.py", "writes a Python start-up hook (.pth / sitecustomize) that runs in every Python program"),
]
_SHELL = [
    (r"powershell(?:\.exe)?[^\n]{0,80}(?:-e(?:nc(?:odedcommand)?)?\s|-w(?:indowstyle)?\s+hidden|iex\b|invoke-expression|downloadstring)",
     "runs hidden or encoded PowerShell"),
    (r"\b(?:mshta|rundll32|regsvr32|bitsadmin|wscript|cscript)(?:\.exe)?\b", "uses a Windows tool that malware often abuses"),
    (r"certutil(?:\.exe)?\s+[^\n]*-urlcache", "uses certutil to download a file"),
    (r"(?:curl|wget)[^\n|]*\|\s*(?:sh|bash|python|powershell)", "downloads something and runs it straight away"),
    (r"vssadmin\s+delete|bcdedit\s+/set|wevtutil\s+cl", "deletes backups or logs (ransomware behaviour)"),
]
_ANTI = [
    (r"IsDebuggerPresent|VBOX|VirtualBox|vmware|SbieDll|sandboxie", "checks whether it is being watched (anti-analysis)"),
]
_DECODERS = {"b64decode", "b32decode", "b85decode", "a85decode", "decompress", "loads", "fromhex",
             "unhexlify", "decode"}
_DOWNLOADERS = {"urlopen", "get", "post", "request", "urlretrieve", "read"}
_EXEC_NAMES = {"exec", "eval", "compile", "__import__"}


def _entropy(s: str) -> float:
    if not s:
        return 0.0
    counts = {}
    for ch in s:
        counts[ch] = counts.get(ch, 0) + 1
    return -sum(c / len(s) * math.log2(c / len(s)) for c in counts.values())


def _call_name(node) -> str:
    f = node.func
    if isinstance(f, ast.Name):
        return f.id
    if isinstance(f, ast.Attribute):
        return f.attr
    return ""


def _dotted(node) -> str:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def _inner_calls(node) -> set:
    return {_call_name(n) for n in ast.walk(node) if isinstance(n, ast.Call)}


def _regex_rules(code: str, rules, level, rule_name, out, seen):
    for pat, msg in rules:
        for m in re.finditer(pat, code, re.I):
            line = code.count("\n", 0, m.start()) + 1
            key = (rule_name, msg)
            if key in seen:
                break
            seen.add(key)
            out.append(Finding(level, rule_name, f"It {msg}.", line))
            break


def scan_python(code: str) -> ScanReport:
    rep = ScanReport(sha256=sha256_text(code))
    out, seen = rep.findings, set()
    _regex_rules(code, _EXFIL, HIGH, "exfiltration", out, seen)
    _regex_rules(code, _THEFT, HIGH, "credential-theft", out, seen)
    _regex_rules(code, _PERSIST, HIGH, "persistence", out, seen)
    _regex_rules(code, _SHELL, HIGH, "dangerous-shell", out, seen)
    _regex_rules(code, _ANTI, MEDIUM, "anti-analysis", out, seen)
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        out.append(Finding(LOW, "syntax", f"Could not fully check the script: syntax error ({exc.msg}).",
                           exc.lineno or 0))
        tree = None
    if tree is not None:
        _ast_rules(tree, out, seen)
    # obfuscation: long, random-looking text blobs and very long lines
    for m in re.finditer(r"""(['"])([A-Za-z0-9+/=_\-\\x]{200,})\1""", code):
        blob = m.group(2)
        if _entropy(blob) > 4.5 and ("obfuscation", "blob") not in seen:
            seen.add(("obfuscation", "blob"))
            out.append(Finding(MEDIUM, "obfuscation", "It contains a long scrambled-looking text blob "
                               "(often hidden code).", code.count("\n", 0, m.start()) + 1))
    for no, line in enumerate(code.splitlines(), 1):
        if len(line) > 1000 and ("obfuscation", "line") not in seen:
            seen.add(("obfuscation", "line"))
            out.append(Finding(MEDIUM, "obfuscation", "It has an extremely long line (often packed or hidden code).", no))
    if re.search(r"\b_0x[0-9a-f]{4,}|\b[O0]{6,}\b|\b[lI1]{6,}\b|pyarmor|__pyarmor__", code):
        out.append(Finding(MEDIUM, "obfuscation", "Variable names look deliberately scrambled (obfuscation tool)."))
    return rep


def _ast_rules(tree, out, seen):
    def add(level, rule, msg, node):
        key = (rule, msg)
        if key not in seen:
            seen.add(key)
            out.append(Finding(level, rule, msg, getattr(node, "lineno", 0)))

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = _call_name(node)
        dotted = _dotted(node.func)
        args = list(node.args) + [k.value for k in node.keywords]
        literal_only = all(isinstance(a, ast.Constant) for a in node.args)
        if name in _EXEC_NAMES and dotted in _EXEC_NAMES | {"builtins.exec", "builtins.eval"} and not literal_only:
            inner = set().union(*(_inner_calls(a) for a in args)) if args else set()
            if inner & _DECODERS:
                add(HIGH, "hidden-code", f"It decodes hidden text and runs it as code ({name}).", node)
            elif inner & _DOWNLOADERS:
                add(HIGH, "download-exec", f"It downloads code from the internet and runs it ({name}).", node)
            else:
                add(MEDIUM, "dynamic-code", f"It builds code at run time and runs it with {name}().", node)
        elif dotted in ("pickle.loads", "marshal.loads", "dill.loads"):
            add(MEDIUM, "unsafe-load", f"It loads {dotted.split('.')[0]} data, which can run code.", node)
        elif dotted in ("os.system", "os.popen") or (dotted.startswith("subprocess.") and any(
                k.arg == "shell" and isinstance(k.value, ast.Constant) and k.value.value is True
                for k in node.keywords)):
            add(LOW, "shell", "It runs a command through the Windows shell; check what it runs.", node)
        elif dotted.startswith("ctypes.windll") or dotted.startswith("windll."):
            add(MEDIUM, "native-calls", "It calls Windows system functions directly (ctypes).", node)
        elif name in ("SetValueEx", "SetValue", "CreateKey") and "winreg" in dotted:
            add(MEDIUM, "registry", "It changes the Windows registry.", node)
        elif dotted in ("shutil.rmtree",) or (name in ("remove", "unlink", "rmdir") and dotted.startswith("os.")):
            add(LOW, "deletes-files", "It deletes files or folders; make sure it points at the right place.", node)
        elif name == "urlretrieve" or (name in ("get", "urlopen") and any(
                isinstance(a, ast.Constant) and isinstance(a.value, str) and re.search(r"\.(exe|dll|scr|bat|ps1|vbs|msi)\b", a.value, re.I)
                for a in args)):
            add(MEDIUM, "downloads-program", "It downloads a file from the internet (check what and from where).", node)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _call_name(node) == "getattr" and node.args and \
                isinstance(node.args[0], ast.Call) and _call_name(node.args[0]) == "__import__":
            add(MEDIUM, "obfuscation", "It hides which module it uses (getattr(__import__(...))).", node)


# =============================================================================
#  VBA
# =============================================================================
_VBA_AUTO = r"^\s*(?:Public\s+|Private\s+)?Sub\s+(AutoOpen|Auto_Open|AutoExec|AutoClose|Auto_Close|Document_Open|Workbook_Open|Workbook_Activate|Workbook_BeforeClose)\b"
_VBA_RULES = [
    (HIGH, r"URLDownloadToFile|MSXML2\.XMLHTTP|WinHttp\.WinHttpRequest|Microsoft\.XMLHTTP|ServerXMLHTTP", "downloads from the internet"),
    (HIGH, r"powershell|mshta|certutil|regsvr32|rundll32|bitsadmin", "starts a Windows tool that malware often abuses"),
    (HIGH, r"CurrentVersion\\Run|RegWrite", "writes to the registry (possibly start-up persistence)"),
    (HIGH, r"ADODB\.Stream[\s\S]{0,400}SaveToFile", "saves downloaded data to disk"),
    (HIGH, r"Win32_Process|winmgmts:", "starts programs through WMI"),
    (MEDIUM, r"\bShell\s*\(|WScript\.Shell|Shell\.Application|\.ShellExecute", "runs other programs"),
    (MEDIUM, r"Declare\s+(?:PtrSafe\s+)?(?:Function|Sub)[^\n]*Lib\s+\"(?:kernel32|urlmon|shell32|ntdll|user32)", "calls Windows system functions directly"),
    (MEDIUM, r"VBProject\.VBComponents|CodeModule", "changes VBA code inside workbooks (can spread)"),
    (MEDIUM, r"ExecuteExcel4Macro|CallByName", "runs hidden or indirect commands"),
    (MEDIUM, r"Environ\s*\(\s*\"(?:TEMP|TMP|APPDATA)\"", "uses the TEMP/APPDATA folder (common for dropped files)"),
    (LOW, r"\bKill\s+|DeleteFile|RmDir", "deletes files"),
    (LOW, r"Scripting\.FileSystemObject", "reads and writes files"),
]


def scan_vba(code: str) -> ScanReport:
    rep = ScanReport(sha256=sha256_text(code))
    out = rep.findings
    auto = re.search(_VBA_AUTO, code, re.I | re.M)
    hits = []
    for level, pat, msg in _VBA_RULES:
        m = re.search(pat, code, re.I)
        if m:
            hits.append(Finding(level, "vba", f"It {msg}.", code.count("\n", 0, m.start()) + 1))
    if auto:
        lvl = HIGH if any(h.level in (HIGH, MEDIUM) for h in hits) else LOW
        msg = (f"It runs by itself when the workbook opens ({auto.group(1)})"
               + (" AND does risky things - the classic macro-virus pattern." if lvl == HIGH else "."))
        out.append(Finding(lvl, "vba-autorun", msg, code.count("\n", 0, auto.start()) + 1))
    out.extend(hits)
    chr_count = len(re.findall(r"\bChrW?\s*\(", code, re.I))
    if chr_count >= 15 or re.search(r"StrReverse", code, re.I):
        out.append(Finding(MEDIUM, "vba-obfuscation", "Text is built from many Chr() pieces or reversed (hiding what it does)."))
    return rep


def scan_file(path) -> ScanReport:
    p = Path(path)
    code = p.read_text(encoding="utf-8", errors="replace")
    rep = scan_vba(code) if p.suffix.lower() in (".bas", ".cls", ".vba", ".frm") else scan_python(code)
    if p.suffix.lower() == ".py":
        for name in shadowing(p.parent, exclude=p.name):
            if name.endswith(".pth") or name in ("sitecustomize.py", "usercustomize.py"):
                msg = f"'{name}' (a Python start-up hook file) sits in the script's folder; it should not be there."
            else:
                msg = (f"'{name}' sits in the same folder and will replace the real '{Path(name.rstrip(os.sep)).stem}' "
                       "module if the script imports it. Rename it unless you made it on purpose.")
            rep.findings.append(Finding(MEDIUM, "shadowing", msg))
    motw = mark_of_the_web(p)
    if motw:
        rep.findings.append(Finding(LOW, "downloaded", f"This file was downloaded from the internet ({motw}). "
                                    "Only run it if you trust where it came from."))
    return rep


# =============================================================================
#  ENVIRONMENT
# =============================================================================
_COMMON_SHADOWS = {"pandas", "numpy", "openpyxl", "requests", "xlrd", "xlsxwriter", "PIL", "docx", "pptx",
                   "win32com", "customtkinter", "matplotlib", "pyodbc", "sqlalchemy", "bs4", "selenium"}


def shadowing(folder, exclude: str = "") -> list:
    """Files in `folder` named like stdlib or popular modules (json.py, pandas.py ...) plus .pth hooks."""
    stdlib = set(getattr(sys, "stdlib_module_names", ())) | _COMMON_SHADOWS
    found = []
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return found
    for e in entries:
        if e.name == exclude:
            continue
        stem = Path(e.name).stem
        if e.is_file() and e.name.endswith(".py") and stem in stdlib and stem != "__init__":
            found.append(e.name)
        elif e.is_dir() and e.name in stdlib and os.path.isfile(os.path.join(e.path, "__init__.py")):
            found.append(e.name + os.sep)
        elif e.is_file() and (e.name.endswith(".pth") or e.name in ("sitecustomize.py", "usercustomize.py")):
            found.append(e.name)
    return sorted(found)


_UNSAFE_ENV = ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "PYTHONINSPECT", "PYTHONUSERBASE",
               "PYTHONEXECUTABLE", "PYTHONBREAKPOINT", "PYTHONWARNINGS", "PYTHONDEBUG")


def safe_env(env: dict) -> dict:
    """Copy of env without variables that can inject code into a Python run."""
    return {k: v for k, v in env.items() if k.upper() not in _UNSAFE_ENV}


def startup_hooks(dirs=None) -> list:
    """[(path, sha256)] for .pth files that run code, and sitecustomize/usercustomize modules."""
    if dirs is None:
        dirs = []
        try:
            dirs += site.getsitepackages()
        except Exception:  # noqa: BLE001
            pass
        try:
            dirs.append(site.getusersitepackages())
        except Exception:  # noqa: BLE001
            pass
    hooks = []
    for d in dict.fromkeys(dirs):
        p = Path(d)
        if not p.is_dir():
            continue
        for f in sorted(p.glob("*.pth")):
            try:
                text = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if any(line.lstrip().startswith(("import ", "import\t")) for line in text.splitlines()):
                hooks.append((str(f), sha256_text(text)))
        for name in ("sitecustomize.py", "usercustomize.py"):
            f = p / name
            if f.is_file():
                hooks.append((str(f), sha256_file(f)))
    return hooks


def compare_hooks(baseline: list, current: list) -> list:
    """New or changed start-up hooks since the baseline: [(path, 'new'|'changed')]."""
    old = dict(baseline)
    return [(p, "new" if p not in old else "changed") for p, h in current if old.get(p) != h]


def mark_of_the_web(path) -> str:
    """Windows 'downloaded from the internet' marker (Zone.Identifier stream). '' if none / not Windows."""
    if os.name != "nt":
        return ""
    try:
        with open(str(path) + ":Zone.Identifier", encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return ""
    m = re.search(r"ZoneId=(\d)", text)
    if not m or int(m.group(1)) < 3:
        return ""
    url = re.search(r"(?:HostUrl|ReferrerUrl)=(\S+)", text)
    return url.group(1)[:120] if url else "internet zone"


# =============================================================================
#  PACKAGE INSTALL GUARD
# =============================================================================
# Packages small-business automation scripts really use (import name -> pip name is in engine).
KNOWN_PACKAGES = {
    "pandas", "numpy", "openpyxl", "xlrd", "xlwt", "xlsxwriter", "xlwings", "pyxlsb", "odfpy", "requests",
    "httpx", "beautifulsoup4", "lxml", "html5lib", "pillow", "matplotlib", "seaborn", "plotly", "scipy",
    "scikit-learn", "statsmodels", "python-docx", "python-pptx", "pypdf", "pypdf2", "pdfplumber", "pymupdf",
    "reportlab", "fpdf2", "tabula-py", "camelot-py", "pytesseract", "opencv-python", "easyocr", "pywin32",
    "pyodbc", "sqlalchemy", "psycopg2-binary", "pymysql", "mysql-connector-python", "python-dateutil", "pytz",
    "tzdata", "holidays", "babel", "pyyaml", "python-dotenv", "tqdm", "rich", "click", "typer", "schedule",
    "watchdog", "pyautogui", "pywinauto", "keyboard", "pynput", "selenium", "playwright", "customtkinter",
    "tkinterdnd2", "pystray", "plyer", "send2trash", "ruff", "pyflakes", "black", "pytest", "jinja2",
    "markdown", "chardet", "charset-normalizer", "unidecode", "rapidfuzz", "thefuzz", "num2words",
    "forex-python", "yfinance", "gspread", "google-api-python-client", "o365", "exchangelib", "msal",
    "smtplib2", "twilio", "boto3", "azure-storage-blob", "pyperclip", "qrcode", "python-barcode", "faker",
    "polars", "pyarrow", "duckdb", "tabulate", "prettytable", "attrs", "pydantic", "cryptography", "keyring",
    "psutil", "pikepdf", "img2pdf", "docx2pdf", "comtypes", "win10toast", "arrow", "pendulum", "dateparser",
    "pdf2image", "pandas-ta", "ta", "tallypy", "zeep", "suds-community", "paramiko", "pysftp", "ftputil",
}
_NAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,98}[A-Za-z0-9])?$")


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _distance(a: str, b: str, limit: int = 3) -> int:
    """Damerau-Levenshtein distance (with early exit)."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev2, prev = None, list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
            if prev2 is not None and i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        prev2, prev = prev, cur
    return prev[-1]


def check_package_name(name: str) -> tuple:
    """Offline check before pip install. Returns (verdict, message).

    verdict: 'ok' (well-known package), 'invalid' (refuse), 'lookalike' (probably a typo-squat, refuse
    unless the user insists) or 'unknown' (allowed after a warning).
    """
    raw = name.strip()
    if not _NAME_RE.match(raw):
        return "invalid", f"'{raw}' is not a valid package name."
    n = _norm(raw)
    known = {_norm(k) for k in KNOWN_PACKAGES}
    if n in known:
        return "ok", f"{raw} is a well-known package."
    best = min(known, key=lambda k: _distance(n, k))
    d = _distance(n, best)
    stripped = re.sub(r"[-.]?(?:py|python|lib|dev|tools?|utils?|core|common|runtime|sdk)$|^(?:py|python)[-.]?", "", n)
    if (d <= 2 and len(n) >= 5) or (d == 1 and len(n) >= 3) or (stripped != n and stripped in known):
        return "lookalike", (f"'{raw}' looks very similar to the popular package '{best}'. "
                             f"Fake look-alike packages are a common way to spread malware. Did you mean '{best}'?")
    return "unknown", (f"'{raw}' is not on PyBaFlow's list of common packages. Check it on pypi.org first: "
                       "a real project page, a GitHub link and a long history. AI chats sometimes invent "
                       "package names that attackers then register.")


def pip_install_args(packages: list, cooldown_days: int = 7) -> list:
    """Safer pip arguments: validated names, no options smuggled in, skip releases younger than N days."""
    from datetime import datetime, timedelta, timezone
    safe = []
    for p in packages:
        if not _NAME_RE.match(p.strip()):
            raise ValueError(f"refusing to install '{p}': not a valid package name")
        safe.append(p.strip())
    args = ["install", "--disable-pip-version-check", "--no-input"]
    if cooldown_days > 0:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=cooldown_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        args += ["--uploaded-prior-to", cutoff]
    return args + ["--", *safe]


# =============================================================================
#  SECRET REDACTION (run logs are stored on disk)
# =============================================================================
_SECRET_PATTERNS = [
    (re.compile(r"sk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}"), "[API-KEY]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[AWS-KEY]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b|\bgithub_pat_[A-Za-z0-9_]{40,}\b"), "[GITHUB-TOKEN]"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"), "[SLACK-TOKEN]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"), "[GOOGLE-KEY]"),
    (re.compile(r"\b\d{8,10}:AA[0-9A-Za-z_-]{30,}\b"), "[TELEGRAM-TOKEN]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"), "[JWT]"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]+?-----END [A-Z ]*PRIVATE KEY-----"), "[PRIVATE-KEY]"),
    (re.compile(r"(?i)\b(password|passwd|pwd|secret|api[_-]?key|token|access[_-]?key)(\s*[=:]\s*)(['\"]?)[^\s'\";,]{4,}\3"),
     r"\1\2\3[REDACTED]\3"),
    (re.compile(r"(?i)(://[^:/\s@]+:)[^@\s/]{3,}@"), r"\1[REDACTED]@"),
    (re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}(?: ?[A-Z0-9]{1,3})?\b"), "[IBAN]"),
]
_CARD_RE = re.compile(r"\b\d(?:[ -]?\d){12,18}\b")


def _luhn_ok(digits: str) -> bool:
    total, alt = 0, False
    for d in reversed(digits):
        n = int(d)
        if alt:
            n = n * 2 - 9 if n > 4 else n * 2
        total += n
        alt = not alt
    return total % 10 == 0


def redact(text: str) -> str:
    """Mask secrets and card numbers before a log is saved or shown in history."""
    if not text:
        return text
    for pat, repl in _SECRET_PATTERNS:
        text = pat.sub(repl, text)

    def card(m):
        digits = re.sub(r"\D", "", m.group(0))
        if 13 <= len(digits) <= 19 and _luhn_ok(digits) and digits[0] in "3456":
            return "[CARD-" + digits[-4:] + "]"
        return m.group(0)
    return _CARD_RE.sub(card, text)
