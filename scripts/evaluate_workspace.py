"""Run the R9 synthetic workflow and check the local Hub with sandboxed Chromium."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from playwright.sync_api import sync_playwright
from amazonia.egin_runtime import verified_binary
from amazonia.home import Home
from amazonia.hub import create_server
from amazonia.storage import Store
from evaluate_execution import exercise


def inspect(home, model):
    server, url = create_server(home.store)
    thread = Thread(target=server.serve_forever)
    thread.start()
    try:
        with sync_playwright() as runtime, ThreadPoolExecutor(max_workers=1) as pool:
            browser = runtime.chromium.launch(executable_path=os.getenv("AMAZONIA_BROWSER_TEST_EXE"),
                                              chromium_sandbox=True)
            page = browser.new_page()
            page.set_default_timeout(9000)
            errors = []
            page.on("pageerror", lambda _: errors.append(True))
            page.goto(url)
            page.wait_for_selector("#connection[data-online=true]")
            page.click("[data-view=plan]")
            run = pool.submit(exercise, home, model)
            page.wait_for_selector(".task", timeout=110000)
            checks = run.result()
            page.reload()
            page.click("[data-view=plan]")
            page.locator(".task").first.wait_for()
            checks["stages"] = page.locator(".stage").count() == 2
            checks["progress"] = "3 of 3" in page.inner_text("#plan-summary")
            page.locator(".task").filter(has_text="join").click()
            checks["dependencies"] = page.locator(".dependency").count() == 2
            page.locator(".dependency").first.click()
            checks["navigate"] = page.inner_text("#inspector h3") == "left"
            page.get_by_text("Inspect evidence", exact=False).click()
            proposal, = home.store.items("proposals")
            proof = page.inner_text("#proof")
            checks["receipt"] = "/work " + proposal["id"] in proof
            checks["digest"] = proposal["parameters"]["evidence_digest"] in proof
            checks["browser"] = not errors
            browser.close()
            return checks
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model")
    parser.add_argument("--allow-external", action="store_true", required=True)
    args = parser.parse_args()
    installed = Store(Path.home() / ".amazonia")
    verified_binary(installed)
    with TemporaryDirectory() as directory:
        root = Path(directory)
        home = Home(root / "state", root / "vault")
        home.store.put("runtime", "egin", installed.get("runtime", "egin"))
        checks = inspect(home, args.model)
    for name, passed in checks.items():
        print(name, "pass" if passed else "fail")
    print(f"{sum(checks.values())}/{len(checks)} checks")
    return int(not all(checks.values()))


if __name__ == "__main__":
    raise SystemExit(main())
