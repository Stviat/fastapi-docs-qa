"""Optional release notices. Only the installed package selects the repository."""
import json
import re
import threading
import time

import httpx


def version(tag):
    if isinstance(tag, str) and re.fullmatch(r"v?[0-9]{1,9}(?:\.[0-9]{1,9}){2}", tag):
        return tuple(map(int, tag.lstrip("v").split(".")))
    return ()


class ReleaseCheck:
    def __init__(self, path):
        self.repo = None
        self.notice = None
        self.next_check = 0
        self.lock = threading.Lock()
        try:
            config = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return
        if not isinstance(config, dict):
            return
        self.installed = version(config.get("version"))
        repo = config.get("releaseRepo")
        if self.installed and isinstance(repo, str) and re.fullmatch(
            r"[A-Za-z0-9-]{1,39}/(?!\.{1,2}$)[A-Za-z0-9_.-]{1,100}", repo
        ):
            self.repo = repo

    def snapshot(self):
        if not self.repo:
            return None
        with self.lock:
            now = time.monotonic()
            if now >= self.next_check:
                self.next_check = now + 6 * 3600
                threading.Thread(target=self._refresh, daemon=True).start()
            return self.notice

    def _refresh(self):
        try:
            response = httpx.get(
                f"https://api.github.com/repos/{self.repo}/releases/latest",
                timeout=8, follow_redirects=False,
            )
            release = response.raise_for_status().json()
        except (httpx.HTTPError, ValueError, OSError):
            release = None
        notice = None
        if isinstance(release, dict) and not release.get("draft") and not release.get("prerelease"):
            tag = release.get("tag_name")
            if version(tag) > self.installed:
                notice = {"tag": tag, "url": f"https://github.com/{self.repo}/releases/tag/{tag}"}
        with self.lock:
            self.notice = notice
