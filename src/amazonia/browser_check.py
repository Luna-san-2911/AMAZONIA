"""Local Chromium interaction checks on an approved, immutable set of static assets."""
from hashlib import sha256
from pathlib import Path
import os
import re
from urllib.parse import quote
from uuid import uuid4

from .storage import Blocked, ident
from .workspace_paths import verify_path_list, workspace_path

_TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css",
          ".png": "image/png", ".jpg": "image/jpeg", ".json": "application/json"}
_ORIGIN = "https://amazonia.invalid/"
_SIZES = ((1280, 900), (390, 844))


def _assets(store, project, names, worktree=None):
    root = store.get("projects", ident(project), {}).get("path")
    if not root:
        raise Blocked("Register the project before requesting a browser check")
    if worktree is not None:
        work = store.get("worktrees", ident(worktree), {})
        if work.get("project") != project:
            raise Blocked("Select a worktree belonging to the approved project")
        root = work["path"]
    files = {}
    remaining = 8_000_000
    for name in verify_path_list(names):
        path = workspace_path(root, name)
        if path.suffix.lower() not in _TYPES or not path.is_file() or name in files:
            raise Blocked("Select distinct ordinary HTML, CSS, JS, JSON, PNG or JPG files")
        with path.open("rb") as stream:
            data = stream.read(remaining + 1)
        remaining -= len(data)
        if remaining < 0:
            raise Blocked("Browser fixture exceeds 8 MB")
        files[name] = data
    return files


def prepare_browser(store, params):
    if set(params) - {"worktree"} != {"project", "files", "click", "observe", "expected"}:
        raise ValueError("Specify a static page, element IDs and expected text")
    for field in ("click", "observe"):
        if not isinstance(params[field], str) or not re.fullmatch(r"[a-zA-Z][\w-]{0,99}", params[field]):
            raise ValueError("Provide a simple element ID without #")
    expected = params["expected"]
    if not isinstance(expected, str) or not 1 <= len(expected.strip()) <= 400 or expected != expected.strip():
        raise ValueError("Supply bounded exact visible text")
    files = _assets(store, params["project"], params["files"], params.get("worktree"))
    if not files or not next(iter(files)).lower().endswith(".html"):
        raise ValueError("List the entry HTML first")
    return {**params, "hashes": {k: sha256(v).hexdigest() for k, v in files.items()}}


def _viewport(browser, assets, contract, size, output):
    width, height = size
    context = browser.new_context(viewport={"width": width, "height": height}, offline=True,
                                  service_workers="block", accept_downloads=False)
    faults = []
    def respond(route):
        name = assets.get(route.request.url)
        if name is None or route.request.method != "GET":
            faults.append("unexpected_request")
            route.abort()
            return
        mime, body = name
        route.fulfill(body=body, content_type=mime, headers={"Content-Security-Policy":
            "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
            "connect-src 'none'; frame-src 'none'; object-src 'none'; form-action 'none'; base-uri 'none'"})

    context.route("**/*", respond)
    page = context.new_page()
    page.set_default_timeout(4000)
    page.on("pageerror", lambda _: faults.append("page_error"))
    page.on("console", lambda msg: faults.append("console_error") if msg.type == "error" else None)
    context.on("page", lambda _: faults.append("popup"))
    url = _ORIGIN + quote(contract["files"][0])
    try:
        page.goto(url, wait_until="load")
        target = page.locator("#" + contract["observe"])
        initial = target.inner_text().strip() if target.is_visible() else None
        page.locator("#" + contract["click"]).click()
        page.wait_for_function("""([id,text]) => document.getElementById(id)?.innerText.trim() === text""",
                               arg=[contract["observe"], contract["expected"]])
        target.wait_for(state="visible")
        if initial == contract["expected"] or page.url != url:
            faults.append("no_confirmed_transition")
        if page.evaluate("document.documentElement.scrollWidth > innerWidth"):
            faults.append("horizontal_overflow")
        image = page.screenshot(path=str(output), animations="disabled", full_page=False)
        if not target.is_visible() or target.inner_text().strip() != contract["expected"]:
            faults.append("unstable_result")
        return {"width": width, "height": height, "passed": not faults, "issues": sorted(set(faults)),
                "screenshot": str(output), "sha256": sha256(image).hexdigest()}
    finally:
        context.close()


def current(store, contract, result):
    from .storage import checksum
    files = _assets(store, contract["project"], contract["files"], contract.get("worktree"))
    return ({k: sha256(v).hexdigest() for k, v in files.items()} == contract["hashes"]
            and all(checksum(Path(r["screenshot"])) == r["sha256"] for r in result["viewports"]))


def chromium_path():
    configured = os.environ.get("AMAZONIA_BROWSER_EXE") or os.environ.get("AMAZONIA_BROWSER_TEST_EXE")
    if configured:
        path = Path(configured)
        if not path.is_absolute() or not path.is_file():
            raise Blocked("Choose an absolute installed Chromium executable")
        return str(path)
    if os.name == "nt":
        for folder in ("ProgramFiles", "ProgramFiles(x86)"):
            if not os.environ.get(folder):
                continue
            for vendor in ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe"):
                path = Path(os.environ[folder]) / vendor
                if path.is_file():
                    return str(path)
    return None


def browser_runtime():
    """Import the optional browser runtime without starting it (also run in preflight)."""
    try:
        from playwright.sync_api import sync_playwright, Error
    except ImportError as exc:
        raise Blocked("Install the browser extra and Chromium for browser checks") from exc
    return sync_playwright, Error


def approved_files(store, contract):
    """Read the approved files and require their approved hashes (also run in preflight)."""
    files = _assets(store, contract["project"], contract["files"], contract.get("worktree"))
    if {k: sha256(v).hexdigest() for k, v in files.items()} != contract["hashes"]:
        raise Blocked("Approved browser files changed. Review a new proposal")
    return files


def run_browser(store, contract):
    sync_playwright, Error = browser_runtime()
    files = approved_files(store, contract)
    assets = {_ORIGIN + quote(k): (_TYPES[Path(k).suffix.lower()], v) for k, v in files.items()}
    root = store.root / "browser_checks" / uuid4().hex
    root.mkdir(parents=True)
    observations = []
    with sync_playwright() as runtime:
        try:
            browser = runtime.chromium.launch(executable_path=chromium_path(),
                                              chromium_sandbox=True, timeout=15000,
                                              args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND"])
        except Error as exc:
            raise Blocked("Sandboxed Chromium unavailable. Check the browser installation") from exc
        try:
            for size in _SIZES:
                try:
                    observations.append(_viewport(browser, assets, contract, size, root / f"{size[0]}.png"))
                except Error:
                    observations.append({"width": size[0], "height": size[1], "passed": False,
                                         "issues": ["render_or_interaction_failed"]})
        finally:
            browser.close()
    return {"viewports": observations, "hashes": contract["hashes"],
            "passed": all(r["passed"] for r in observations)}


def receipt_verification(store, record, result):
    """A stale-evidence verification for a passed check whose files changed; None if current."""
    from .outcomes import record as outcome_record
    try:
        fresh = current(store, record["parameters"], result)
    except (Blocked, KeyError, OSError, ValueError):
        fresh = False
    if fresh:
        return None
    return outcome_record("web", [("current browser evidence", True, False)],
                          next_step="Review the changed files and repeat the browser check.")
