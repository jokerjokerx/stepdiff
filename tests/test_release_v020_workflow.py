"""Exercise the one-shot publication policy without contacting GitHub."""

import json
from urllib.parse import parse_qs, urlsplit

import pytest
import yaml


@pytest.fixture()
def step(project_root):
    path = project_root / ".github/workflows/release-v0.2.0-once.yml"
    workflow = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    assert set(workflow["on"]) == {"push", "pull_request"}
    assert workflow["jobs"]["build"]["permissions"] == {"contents": "read"}
    assert "github.event.before ==" in workflow["jobs"]["build"]["if"]
    job = workflow["jobs"]["publish"]
    assert job["permissions"] == {"contents": "write"} and job["needs"] == "build"
    assert "github.event_name == 'push'" in job["if"] and "pull_request" not in job["if"]
    assert all("checkout" not in cmd.get("uses", "") for cmd in job["steps"])
    scope = {"__name__": "release_test"}
    script = job["steps"][-1]["run"].split("\n", 1)[1].removesuffix("PY\n")
    exec(compile(script, str(path), "exec"), scope)
    return scope


@pytest.fixture()
def service(step):
    class Fixture:
        def __init__(self):
            self.bundle = {name: name.encode() for name in step["NAMES"]}
            self.assets = {}
            self.tag_sha = None
            self.public = False
            self.writes = []
            self.change = {}
            self.reject_upload = False
            self.notes = "Approved bilingual notes"

        def record(self):
            s = step
            return {
                "id": s["RELEASE_ID"], "name": s["TITLE"], "tag_name": s["TAG"],
                "target_commitish": s["SOURCE"], "author": {"id": s["OWNER_ID"]},
                "url": s["RELEASE"], "upload_url": s["UPLOAD"] + "{?name,label}",
                "draft": not self.public, "prerelease": False, "body": self.notes,
                "html_url": s["HTML"] + (s["TAG"] if self.public else "untagged-151dd61f28619e776db9"),
                **self.change,
            }

        def put_asset(self, name, payload):
            self.assets[name] = {
                "name": name, "state": "uploaded", "size": len(payload),
                "digest": "sha256:" + step["digest"](payload),
            }

        def request(self, method, url, *, body=None, content_type=None, missing=False):
            s = step
            if method == "GET":
                if url == s["PUBLIC"]:
                    return self.record() if self.public else None
                if url == s["RELEASE"]:
                    return self.record()
                if url == s["REF"]:
                    if self.tag_sha:
                        return {"ref": "refs/tags/" + s["TAG"], "object": {"type": "commit", "sha": self.tag_sha}}
                    return None
                if url == s["ASSETS"]:
                    return list(self.assets.values())
            self.writes.append((method, url))
            if method == "POST" and url.startswith(s["UPLOAD"] + "?"):
                if self.reject_upload:
                    raise s["Refuse"]("mock uncertain upload")
                name = parse_qs(urlsplit(url).query)["name"][0]
                assert name in self.bundle and name not in self.assets
                assert content_type == "application/octet-stream" and body == self.bundle[name]
                self.put_asset(name, body)
                return self.assets[name]
            if method == "POST" and url == s["CREATE_REF"]:
                assert json.loads(body) == {"ref": "refs/tags/" + s["TAG"], "sha": s["SOURCE"]}
                assert set(self.assets) == set(s["NAMES"]) and self.tag_sha is None
                self.tag_sha = s["SOURCE"]
                return {"ref": "refs/tags/" + s["TAG"]}
            if method == "PATCH" and url == s["RELEASE"]:
                assert set(self.assets) == set(s["NAMES"]) and not self.public and self.tag_sha == s["SOURCE"]
                assert json.loads(body) == {"tag_name": s["TAG"], "target_commitish": s["SOURCE"], "draft": False}
                self.public = True
                self.tag_sha = s["SOURCE"]
                return self.record()
            raise AssertionError((method, url))

    return Fixture()


def test_publish_only_after_all_assets_then_idempotent(step, service):
    assert step["publish"](service.request, service.bundle).startswith("Published")
    assert [m for m, _ in service.writes] == ["POST", "POST", "POST", "POST", "PATCH"]
    service.writes.clear()
    assert "no writes" in step["publish"](service.request, service.bundle)
    assert not service.writes


@pytest.mark.parametrize("field,value", [("id", 1), ("target_commitish", "main"), ("html_url", "https://github.com/")])
def test_wrong_draft_refuses_without_writes(step, service, field, value):
    service.change[field] = value
    with pytest.raises(step["Refuse"], match="identity"):
        step["publish"](service.request, service.bundle)
    assert not service.writes


def test_existing_tag_or_asset_conflict_refuses_without_writes(step, service):
    service.tag_sha = "f" * 40
    with pytest.raises(step["Refuse"], match="different commit"):
        step["publish"](service.request, service.bundle)
    service.tag_sha = None
    service.put_asset(step["WHEEL"], b"different")
    with pytest.raises(step["Refuse"], match="Remote asset mismatch"):
        step["publish"](service.request, service.bundle)
    assert not service.writes


def test_uncertain_upload_never_retries_or_publishes(step, service):
    service.reject_upload = True
    with pytest.raises(step["Refuse"], match="uncertain upload"):
        step["publish"](service.request, service.bundle)
    assert [m for m, _ in service.writes] == ["POST"] and not service.public


def test_owner_identity_and_first_subject_line_are_required(step):
    env = {"GITHUB_EVENT_NAME": "push", "GITHUB_REPOSITORY": step["REPO"],
           "GITHUB_REF": "refs/heads/main", "GITHUB_SHA": "a" * 40,
           "GITHUB_ACTOR": step["ACTOR"], "GITHUB_TRIGGERING_ACTOR": step["ACTOR"]}
    event = {"repository": {"full_name": step["REPO"], "id": step["REPO_ID"],
                            "owner": {"id": step["OWNER_ID"]}, "private": False},
             "sender": {"id": step["OWNER_ID"], "login": step["ACTOR"]},
             "ref": "refs/heads/main", "before": step["SOURCE"], "after": env["GITHUB_SHA"],
             "forced": False, "deleted": False, "head_commit": {"message": step["MARKER"] + " Publish"}}
    step["guard"](env, event)
    for key in ("GITHUB_ACTOR", "GITHUB_TRIGGERING_ACTOR"):
        with pytest.raises(step["Refuse"], match="authorized"):
            step["guard"]({**env, key: "someone-else"}, event)
    with pytest.raises(step["Refuse"], match="authorized"):
        step["guard"](env, {**event, "sender": {"id": 1, "login": step["ACTOR"]}})
    with pytest.raises(step["Refuse"], match="authorized"):
        step["guard"](env, {**event, "head_commit": {"message": "Other subject\n" + step["MARKER"] + " Publish"}})


def test_draft_notes_must_stay_unchanged_before_tagging(step, service):
    original = service.request

    def changed_notes(method, url, **kwargs):
        if method == "POST" and url.startswith(step["UPLOAD"] + "?"):
            service.notes = "Changed during upload"
        return original(method, url, **kwargs)

    with pytest.raises(step["Refuse"], match="notes changed"):
        step["publish"](changed_notes, service.bundle)
    assert len(service.writes) == 3 and all(url.startswith(step["UPLOAD"] + "?") for _, url in service.writes)
    assert not service.public and service.tag_sha is None
