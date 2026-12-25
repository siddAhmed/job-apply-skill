"""Connect to the persistent, visible local Chrome over CDP (port 9222).

The Chrome instance is launched by <skill_dir>/scripts/browser_start.sh and keeps running between
commands, so logged-in sessions (LinkedIn, Gmail, job portals) and user-completed
CAPTCHAs persist. The user can watch the window and interact with it.

Usage in scripts:
    from browser import Browser
    with Browser() as b:
        b.page.goto("https://example.com")
        ...
"""
import os
from playwright.sync_api import sync_playwright

CDP_URL = os.environ.get("CDP_URL", "http://127.0.0.1:9222")


class Browser:
    def __init__(self, cdp_url: str = CDP_URL):
        self.cdp_url = cdp_url
        self._pw = None
        self.browser = None
        self.context = None
        self.page = None

    def __enter__(self):
        self._pw = sync_playwright().start()
        self.browser = self._pw.chromium.connect_over_cdp(self.cdp_url)
        self.context = self.browser.contexts[0]
        self.page = self.context.pages[0] if self.context.pages else self.context.new_page()
        return self

    def new_tab(self, url: str = "about:blank"):
        page = self.context.new_page()
        if url != "about:blank":
            page.goto(url, wait_until="domcontentloaded")
        return page

    def __exit__(self, *exc):
        # Never close the browser: the user's session must stay alive between commands.
        if self._pw:
            self._pw.stop()


def human_wait(page, seconds: int, message: str = ""):
    """Wait for the user to act in the visible browser (e.g. solve a CAPTCHA / log in)."""
    import time
    if message:
        print(f"[waiting for user] {message} ({seconds}s)", flush=True)
    time.sleep(seconds)
