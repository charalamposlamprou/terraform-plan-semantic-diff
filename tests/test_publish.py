import json
import subprocess

import pytest

from plan_diff import publish as pub
from plan_diff.cli import main
from plan_diff.report import MARKER

REPO = "acme/infra"
HEAD = "a" * 40
BODY = MARKER + "\n### Terraform plan review\n\nbody"
CTX = {"repo": REPO, "pr": 7, "head": HEAD, "fork": False}


def comment(cid, body, login="github-actions[bot]", uid=pub.BOT_ID):
    return {"id": cid, "body": body, "user": {"login": login, "id": uid}}


class FakeGitHub:
    def __init__(self, comments=(), state="open", head=HEAD, fail=None):
        self.comments = list(comments)
        self.state, self.head, self.fail = state, head, fail or {}
        self.calls = []

    def __call__(self, path, method="GET", body=None):
        self.calls.append((method, path))
        failure = self.fail.get(method)
        if failure:
            self.fail[method] = failure[1:]
            if failure[0]:
                raise pub.ApiError(method, failure[0])
        if path.endswith("/pulls/7"):
            return {"state": self.state, "head": {"sha": self.head}}
        if "/issues/7/comments" in path:
            if method == "POST":
                self.comments.append(comment(100 + len(self.comments), body["body"]))
                return {}
            return self.comments
        if method == "PATCH":
            cid = int(path.rsplit("/", 1)[1])
            next(c for c in self.comments if c["id"] == cid)["body"] = body["body"]
        if method == "DELETE":
            cid = int(path.rsplit("/", 1)[1])
            self.comments = [c for c in self.comments if c["id"] != cid]
        return None

    def writes(self):
        return [call for call in self.calls if call[0] != "GET"]


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(pub.time, "sleep", lambda _: None)


def test_creates_the_comment():
    gh = FakeGitHub()
    assert pub.publish(CTX, BODY, gh) == "Review comment created."
    assert gh.writes() == [("POST", f"repos/{REPO}/issues/7/comments")]


def test_updates_our_comment_in_place_and_leaves_lookalikes():
    old = MARKER + "\nold"
    gh = FakeGitHub([comment(1, old, login="mallory", uid=5), comment(2, old), comment(3, old)])
    assert pub.publish(CTX, BODY, gh) == "Review comment updated."
    assert gh.writes() == [
        ("PATCH", f"repos/{REPO}/issues/comments/2"),
        ("DELETE", f"repos/{REPO}/issues/comments/3"),
    ]
    assert gh.comments[0]["body"] == old


def test_identical_body_needs_no_write():
    gh = FakeGitHub([comment(2, BODY)])
    pub.publish(CTX, BODY, gh)
    assert gh.writes() == []


def test_marker_must_start_the_comment():
    gh = FakeGitHub([comment(2, "quote:\n" + MARKER + "\nold")])
    pub.publish(CTX, BODY, gh)
    assert gh.writes()[0][0] == "POST"


@pytest.mark.parametrize("state,head", [("closed", HEAD), ("open", "b" * 40)])
def test_skips_closed_or_superseded_pull_requests(state, head):
    gh = FakeGitHub(state=state, head=head)
    assert pub.publish(CTX, BODY, gh).startswith("Skipped")
    assert gh.writes() == []


def test_skips_forks_without_calling_github():
    gh = FakeGitHub()
    assert pub.publish({**CTX, "fork": True}, BODY, gh) == "Skipped a pull request from a fork."
    assert gh.calls == []


@pytest.mark.parametrize("body", ["no marker", MARKER + "\n" + "x" * 70_000])
def test_rejects_bodies_we_did_not_render(body):
    with pytest.raises(ValueError):
        pub.publish(CTX, body, FakeGitHub())


def test_lost_post_response_is_not_posted_twice():
    gh = FakeGitHub(fail={"POST": [502]})

    def lossy(path, method="GET", body=None):
        if method == "POST" and gh.fail.get("POST"):
            gh.comments.append(comment(9, body["body"]))
        return gh(path, method, body)

    pub.publish(CTX, BODY, lossy)
    assert [c["id"] for c in gh.comments] == [9]


def test_failed_post_is_retried_once_when_nothing_was_created():
    gh = FakeGitHub(fail={"POST": [503]})
    pub.publish(CTX, BODY, gh)
    assert [m for m, _ in gh.writes()] == ["POST", "POST"] and len(gh.comments) == 1


def test_client_errors_are_not_retried():
    gh = FakeGitHub(fail={"POST": [403]})
    with pytest.raises(pub.ApiError):
        pub.publish(CTX, BODY, gh)


def completed(stdout=b"{}"):
    return subprocess.CompletedProcess([], 0, stdout, b"")


def test_api_retries_rate_limits_and_server_errors(monkeypatch):
    attempts = []

    def run(cmd, **kwargs):
        attempts.append(cmd)
        if len(attempts) < 3:
            raise subprocess.CalledProcessError(1, cmd, b"", b"gh: secret body (HTTP 429)")
        return completed(b'{"ok": true}')

    monkeypatch.setattr(pub.subprocess, "run", run)
    assert pub.api("repos/x/pulls/1") == {"ok": True} and len(attempts) == 3


def test_api_errors_hold_only_the_status(monkeypatch, capsys, tmp_path):
    def run(cmd, **kwargs):
        raise subprocess.CalledProcessError(1, cmd, b"", b"token ghp_leak in response (HTTP 500)")

    monkeypatch.setattr(pub.subprocess, "run", run)
    with pytest.raises(pub.ApiError) as raised:
        pub.api("repos/x", "PATCH", {"body": "b"})
    assert str(raised.value) == "GitHub API PATCH failed with HTTP 500"

    event = tmp_path / "event.json"
    pr = {
        "number": 7,
        "base": {"repo": {"full_name": REPO}},
        "head": {"sha": HEAD, "repo": {"full_name": REPO}},
    }
    event.write_text(json.dumps({"number": 7, "pull_request": pr}))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    body = tmp_path / "comment.md"
    body.write_text(BODY + "\n")
    assert main(["publish", str(body)]) == 1
    err = capsys.readouterr().err
    assert "HTTP 500" in err and "ghp_leak" not in err


def test_context_reads_the_pull_request_event(monkeypatch, tmp_path):
    event = tmp_path / "event.json"
    pr = {
        "number": 7,
        "base": {"repo": {"full_name": REPO}},
        "head": {"sha": HEAD, "repo": {"full_name": "someone/fork"}},
    }
    event.write_text(json.dumps({"number": 7, "pull_request": pr}))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    assert pub.context() == {**CTX, "fork": True}
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request_target")
    with pytest.raises(ValueError):
        pub.context()
