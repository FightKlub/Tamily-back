"""Phase 6 slice 2: load + save from the app. Brief tests: "save writes only that entry and makes
one commit"; "Tamil bytes unchanged". All Tamil here is read from the owner's config files (never
typed); new quotes are re-orderings of those bytes."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from app import config_edit as ce
from app.server import ApiError
from tests.frozen import DEFAULT_CONFIG
from tools.validate_config import load_yaml_text

REAL = load_yaml_text((DEFAULT_CONFIG / "content" / "2026-12.yaml").read_text("utf-8"))
E15 = next(e for e in REAL if e["date"] == "2026-12-15")
WORDS = E15["quote"].split(" ")
NEW_QUOTE = " ".join(reversed(WORDS))  # other Tamil bytes, from the file, never typed
ZWNJ, LS = "‌", " "  # a joiner and a Unicode line separator must survive exactly


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True, encoding="utf-8").stdout  # fmt: skip


@pytest.fixture
def repo(tmp_path) -> Path:
    """A git repo with a copy of config/ and a bare 'GitHub' remote."""
    r = tmp_path / "repo"
    shutil.copytree(DEFAULT_CONFIG, r / "config")
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    git(r.parent, "init", "-q", str(r))
    for k, v in [("user.name", "Test"), ("user.email", "t@example.com"),
                 ("core.autocrlf", "false"), ("commit.gpgsign", "false")]:  # fmt: skip
        git(r, "config", k, v)
    git(r, "add", "-A")
    git(r, "commit", "-q", "-m", "start")
    git(r, "remote", "add", "origin", str(remote))
    git(r, "push", "-q", "-u", "origin", "HEAD")
    return r


def cfg(repo: Path) -> Path:
    return repo / "config"


def commits(repo: Path) -> int:
    return int(git(repo, "rev-list", "--count", "HEAD").strip())


def new_entry(**kw) -> dict:
    e = {"date": "2026-12-16", "quote": NEW_QUOTE, "author_id": E15["author_id"],
         "source": "test source", "background": "", "music": "", "layout": "", "meaning": "",
         "translation_en": "", "approved": False}  # fmt: skip
    return {**e, **kw}


def save(repo, entry, push=False):
    sha = ce.version(cfg(repo) / "content" / f"{entry['date'][:7]}.yaml")
    return ce.save_entry(cfg(repo), entry, sha, repo, push)


def test_new_entry_writes_only_that_entry_and_one_commit(repo):
    path = cfg(repo) / "content" / "2026-12.yaml"
    before, n = path.read_bytes(), commits(repo)
    out = save(repo, new_entry())
    after = path.read_bytes()
    assert after.startswith(before)  # comments + every old entry byte-for-byte, new one appended
    assert commits(repo) == n + 1 and out["commit"]
    assert git(repo, "show", "--name-only", "--format=", "HEAD").split() == [
        "config/content/2026-12.yaml"]  # fmt: skip
    assert b"\r\n" not in after


def test_editing_one_field_changes_one_line(repo):
    path = cfg(repo) / "content" / "2026-12.yaml"
    before = path.read_text("utf-8").splitlines()
    e15 = {**{f: E15.get(f) or "" for f in ce.TEXT_FIELDS}, "date": "2026-12-15",
           "approved": False, "source": "Purananuru 192 (edited)"}  # fmt: skip
    save(repo, e15)
    after = path.read_text("utf-8").splitlines()
    changed = [(a, b) for a, b in zip(before, after, strict=True) if a != b]
    assert len(changed) == 1 and "Purananuru 192 (edited)" in changed[0][1]


def test_tamil_bytes_unchanged_after_save_and_load(repo):
    meaning = WORDS[0] + ZWNJ + " " + WORDS[-1] + LS + WORDS[1]
    save(repo, new_entry(meaning=meaning, translation_en="  spaced  "))
    got = next(e for e in ce.month_data(cfg(repo), "2026-12")["entries"]
               if e["date"] == "2026-12-16")  # fmt: skip
    assert got["quote"].encode("utf-8") == NEW_QUOTE.encode("utf-8")
    assert got["meaning"].encode("utf-8") == meaning.encode("utf-8")
    assert got["translation_en"] == "  spaced  "  # never trimmed
    old = next(e for e in ce.month_data(cfg(repo), "2026-12")["entries"]
               if e["date"] == "2026-12-15")  # fmt: skip
    assert old["quote"].encode("utf-8") == E15["quote"].encode("utf-8")


def test_new_month_file_is_created(repo):
    out = save(repo, new_entry(date="2027-01-03"))
    assert out["commit"] and (cfg(repo) / "content" / "2027-01.yaml").is_file()
    assert ce.month_data(cfg(repo), "2027-01")["entries"][0]["quote"] == NEW_QUOTE


def test_invalid_entry_changes_nothing(repo):
    path = cfg(repo) / "content" / "2026-12.yaml"
    before, n = path.read_bytes(), commits(repo)
    for bad in (new_entry(author_id="nobody"), new_entry(quote=E15["quote"]),
                new_entry(background="purple"), new_entry(approved=True)):  # fmt: skip
        with pytest.raises(ApiError):
            save(repo, bad)
    assert path.read_bytes() == before and commits(repo) == n


def test_bad_requests_refused(repo):
    for raw in (None, {"date": "2026-02-30"}, {"date": "2099-01-01"},
                new_entry(quote=5), new_entry(source="x" * 3000)):  # fmt: skip
        with pytest.raises(ApiError):
            ce.save_entry(cfg(repo), raw, None, repo, False)


def test_stale_copy_refused(repo):
    with pytest.raises(ApiError) as e:
        ce.save_entry(cfg(repo), new_entry(), "0000", repo, False)
    assert e.value.status == 409


def test_approved_texts_are_locked(repo):
    authors = cfg(repo) / "authors.yaml"  # approving needs the author's Tamil name
    ce.save_author(cfg(repo), E15["author_id"], WORDS[0], ce.version(authors), repo, False)
    save(repo, new_entry(meaning=WORDS[0], translation_en="t", approved=True))
    with pytest.raises(ApiError, match="locked"):
        save(repo, new_entry(meaning=WORDS[1], translation_en="t", approved=True))
    save(repo, new_entry(meaning=WORDS[0], translation_en="t", approved=False))  # unlock: ok


def test_push_reaches_the_remote(repo, tmp_path):
    out = save(repo, new_entry(), push=True)
    assert out["pushed"] is True and out["push_note"] is None
    remote_head = subprocess.run(["git", "--git-dir", str(tmp_path / "remote.git"), "rev-parse",
                                  "--short", "HEAD"], capture_output=True, text=True,
                                 check=True).stdout.strip()  # fmt: skip
    assert remote_head == out["commit"]


def test_failed_push_keeps_the_commit(repo):
    git(repo, "remote", "set-url", "origin", str(repo.parent / "missing.git"))
    n = commits(repo)
    out = save(repo, new_entry(), push=True)
    assert out["pushed"] is False and "not sent to GitHub yet" in out["push_note"]
    assert commits(repo) == n + 1


def test_other_changes_in_the_repo_are_not_committed(repo):
    (cfg(repo) / "styles.yaml").write_text("# local edit\n" +
                                           (cfg(repo) / "styles.yaml").read_text("utf-8"),
                                           "utf-8")  # fmt: skip
    git(repo, "add", "config/styles.yaml")
    save(repo, new_entry())
    assert git(repo, "show", "--name-only", "--format=", "HEAD").split() == [
        "config/content/2026-12.yaml"]  # fmt: skip


def test_author_name_saved_exactly(repo):
    path = cfg(repo) / "authors.yaml"
    before = path.read_text("utf-8")
    name = WORDS[0] + ZWNJ
    out = ce.save_author(cfg(repo), "tolkappiyar", name, ce.version(path), repo, False)
    assert out["commit"]
    authors = ce.month_data(cfg(repo), "2026-12")["authors"]
    assert next(a for a in authors if a["id"] == "tolkappiyar")["name_ta"].encode() == \
        name.encode()  # fmt: skip
    old, new = before.splitlines(), path.read_text("utf-8").splitlines()
    assert len(old) == len(new) and sum(a != b for a, b in zip(old, new, strict=True)) == 1


def test_author_name_is_locked_once_approved(repo):
    path = cfg(repo) / "authors.yaml"

    def put(name):
        return ce.save_author(cfg(repo), E15["author_id"], name, ce.version(path), repo, False)

    put(WORDS[0])
    put(WORDS[1])  # no approved entry yet: free to correct
    save(repo, new_entry(meaning=WORDS[0], translation_en="t", approved=True))
    before = path.read_bytes()
    with pytest.raises(ApiError, match="2026-12-16"):
        put(WORDS[0])
    assert path.read_bytes() == before
    put(WORDS[1])  # the same name again: nothing to refuse
    save(repo, new_entry(meaning=WORDS[0], translation_en="t", approved=False))
    put(WORDS[0])


def test_commit_left_by_a_failed_push_goes_with_the_next_save(repo, tmp_path):
    git(repo, "remote", "set-url", "origin", str(tmp_path / "missing.git"))
    assert save(repo, new_entry(), push=True)["pushed"] is False
    git(repo, "remote", "set-url", "origin", str(tmp_path / "remote.git"))
    out = save(repo, new_entry(), push=True)  # unchanged: no new commit, still pushed
    assert out["commit"] is None and out["pushed"] is True
    assert git(repo, "rev-list", "--count", "@{u}..HEAD").strip() == "0"


def test_styles_saved_only_when_valid(repo):
    path = cfg(repo) / "styles.yaml"
    text = path.read_text("utf-8")
    with pytest.raises(ApiError, match="Not saved"):
        ce.save_styles(cfg(repo), text.replace("defaults:", "defaults_broken:"),
                       ce.version(path), repo, False)  # fmt: skip
    assert path.read_text("utf-8") == text
    edited = text + "# owner note\n"
    out = ce.save_styles(cfg(repo), edited, ce.version(path), repo, False)
    assert out["commit"] and path.read_bytes() == edited.encode("utf-8")


def test_month_data_shape(repo):
    d = ce.month_data(cfg(repo), "2026-12")
    assert {"entries", "contentSha", "authors", "authorsSha", "styles", "stylesText",
            "stylesSha", "history"} <= set(d)  # fmt: skip
    assert ce.month_data(cfg(repo), "2031-05")["entries"] == []
    with pytest.raises(ApiError):
        ce.month_data(cfg(repo), "../x")


def test_push_signs_in_through_windows(tmp_path, monkeypatch):
    """WSL's git has no GitHub sign-in: without this every push from the app fails."""
    from app import git as app_git

    helper = tmp_path / "Program Files" / "gcm.exe"
    monkeypatch.setattr(app_git, "WINDOWS_LOGIN", helper)
    assert app_git.login_args() == []
    helper.parent.mkdir()
    helper.write_bytes(b"")
    seen = []

    def fake(repo, *args, timeout=60):
        seen.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(app_git, "_git", fake)
    assert app_git.push(tmp_path) == (True, None)
    assert seen[0][0] == "-c" and "Program\\ Files" in seen[0][1] and "push" in seen[0]
