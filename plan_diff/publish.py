"""Privileged entry point. Standard library only. All GitHub addresses come from trusted context."""

import json
import os
import re
import subprocess
import time
from pathlib import Path

from .report import COMMENT_LIMIT, MARKER, require

BOT_ID = 41898282
BOT_LOGIN = "github-actions[bot]"
# Pauses before the second and third attempt of a request that may safely be repeated.
RETRY_DELAYS = (2, 5)
STATUS = re.compile(rb"\(HTTP ([0-9]{3})\)")


class ApiError(Exception):
    """A failed GitHub API call. Holds only the method and HTTP status, never response text."""

    def __init__(self, method, status):
        super().__init__(f"GitHub API {method} failed with HTTP {status or 'no response'}")
        self.method, self.status = method, status

    @property
    def retryable(self):
        # Network errors, timeouts, rate limits and server errors may succeed on a later try.
        return self.status is None or self.status == 429 or self.status >= 500


def context():
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    repo = os.environ["GITHUB_REPOSITORY"]
    pr = event["pull_request"]
    require(os.environ["GITHUB_EVENT_NAME"] == "pull_request")
    require(re.fullmatch(r"[\w.-]+/[\w.-]+", repo) and pr["base"]["repo"]["full_name"] == repo)
    require(pr["number"] == event["number"] and type(pr["number"]) is int and pr["number"] > 0)
    require(re.fullmatch(r"[0-9a-f]{40}", pr["head"]["sha"]))
    return {
        "repo": repo,
        "pr": pr["number"],
        "head": pr["head"]["sha"],
        "fork": (pr["head"]["repo"] or {}).get("full_name") != repo,
    }


def call_gh(path, method, body):
    cmd = ["gh", "api", "--method", method, path]
    if body is not None:
        cmd.extend(["--input", "-"])
    try:
        return subprocess.run(
            cmd,
            input=json.dumps(body).encode() if body is not None else None,
            capture_output=True,
            timeout=90,
            check=True,
        ).stdout
    except subprocess.CalledProcessError as exc:
        # gh's stderr can quote response text, so only the status code is kept.
        match = STATUS.search(exc.stderr or b"")
        raise ApiError(method, int(match[1]) if match else None) from None
    except subprocess.TimeoutExpired:
        raise ApiError(method, None) from None


def api(path, method="GET", body=None):
    # A POST is never repeated here: a lost response may hide a comment that was created.
    for delay in (*RETRY_DELAYS, None) if method != "POST" else (None,):
        try:
            out = call_gh(path, method, body)
            break
        except ApiError as exc:
            if delay is None or not exc.retryable:
                raise
            time.sleep(delay)
    return json.loads(out) if out else None


def owned_comments(endpoint, request):
    owned = []
    page = 1
    while True:
        comments = request(f"{endpoint}?per_page=100&page={page}")
        owned.extend(
            c
            for c in comments
            if c["user"]["id"] == BOT_ID
            and c["user"]["login"] == BOT_LOGIN
            and c["body"].startswith(MARKER + "\n")
        )
        if len(comments) < 100:
            return owned
        page += 1


def post_comment(endpoint, body, request):
    try:
        request(endpoint, "POST", {"body": body})
    except ApiError as exc:
        # The comment may exist although its response was lost; check before posting again.
        if any(c["body"] == body for c in owned_comments(endpoint, request)):
            return
        if not exc.retryable:
            raise
        time.sleep(RETRY_DELAYS[0])
        request(endpoint, "POST", {"body": body})


def publish(ctx, body, request=api):
    require(body.startswith(MARKER + "\n") and len(body) <= COMMENT_LIMIT)
    if ctx["fork"]:
        return "Skipped a pull request from a fork."
    prefix = "repos/" + ctx["repo"]
    pr = ctx["pr"]
    current = request(f"{prefix}/pulls/{pr}")
    if current["state"] != "open" or current["head"]["sha"] != ctx["head"]:
        return "Skipped superseded or closed pull request."
    endpoint = f"{prefix}/issues/{pr}/comments"
    owned = owned_comments(endpoint, request)
    if not owned:
        post_comment(endpoint, body, request)
        return "Review comment created."
    first, *duplicates = sorted(owned, key=lambda c: c["id"])
    if first["body"] != body:
        request(f"{prefix}/issues/comments/{first['id']}", "PATCH", {"body": body})
    for duplicate in duplicates:
        request(f"{prefix}/issues/comments/{duplicate['id']}", "DELETE")
    return "Review comment updated."
