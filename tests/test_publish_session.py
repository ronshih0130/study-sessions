import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "scripts"))
import publish_session as ps  # noqa: E402

EXAMPLE = json.loads((ROOT / "docs" / "example-session.json").read_text(encoding="utf-8"))


def sample(**changes):
    data = copy.deepcopy(EXAMPLE)
    data.update(changes)
    return data


class ValidationTests(unittest.TestCase):
    def assertError(self, data, text, published=()):
        errors = ps.validate(data, published)
        self.assertTrue(any(text in e for e in errors), f"{text!r} not in {errors}")

    def test_example_is_valid(self):
        self.assertEqual(ps.validate(EXAMPLE), [])

    def test_every_required_field(self):
        for key in set(EXAMPLE) - {"explainer"}:
            data = sample()
            del data[key]
            self.assertError(data, key)

    def test_unknown_field(self):
        self.assertError(sample(notes="x"), "unknown field notes")

    def test_empty_and_wrong_types(self):
        self.assertError(sample(title="  "), "title")
        self.assertError(sample(background=[]), "background")
        self.assertError(sample(duration_min=True), "duration_min")
        self.assertError(sample(key_terms=["x"]), "key_terms[0]")
        self.assertError(sample(backup_topic="x"), "backup_topic")
        self.assertTrue(ps.validate([]))

    def test_date_and_day(self):
        self.assertError(sample(date="2099-02-30"), "real date")
        self.assertError(sample(date="20990104"), "real date")
        self.assertError(sample(day="Monday"), "must be one of")
        self.assertError(sample(day="Wed"), "is not a Wed")
        self.assertEqual(ps.validate(sample(date="2099-01-06", day="Tue")), [])

    def test_agenda_minutes(self):
        self.assertError(sample(duration_min=61), "add up to 60")

    def test_reading_count_and_minutes(self):
        one = EXAMPLE["readings"][0]
        self.assertError(sample(readings=[one]), "2 or 3")
        self.assertError(sample(readings=[one] * 4), "2 or 3")
        self.assertError(sample(readings=[one, dict(one, minutes=11)]), "limit is 20")
        self.assertEqual(ps.validate(sample(readings=[one, dict(one, minutes=10)])), [])

    def test_https_and_paywall(self):
        for url in ("http://example.org/a", "javascript:alert(1)", "https://", "https://a b.org",
                    "https://user@example.org/"):
            data = sample()
            data["readings"][0]["url"] = url
            self.assertError(data, "https URL")
        data = sample()
        data["readings"][0]["paywall"] = "no"
        self.assertError(data, "true or false")

    def test_explainer_is_optional_but_checked(self):
        data = sample()
        del data["explainer"]
        self.assertEqual(ps.validate(data), [])

        def bad(text, **changes):
            self.assertError(sample(explainer=dict(EXAMPLE["explainer"], **changes)), text)
        bad("1 to 10", minutes=11)
        bad("positive whole number", minutes=0)
        bad("explainer.title", title="")
        bad("explainer.sections", sections=[])
        bad("paragraphs", sections=[{"heading": "h", "paragraphs": []}])
        bad("explainer.sources", sources=[])
        bad("https URL", sources=[{"title": "t", "url": "http://example.org"}])
        self.assertError(sample(explainer="text"), "explainer: must be an object")

    def test_figures(self):
        def with_figure(**changes):
            data = sample()
            figure = dict({"src": "assets/2099-01-04/a-1.svg", "alt": "a", "caption": "c"}, **changes)
            data["explainer"]["sections"][0]["figures"] = [figure]
            return data
        self.assertEqual(ps.validate(with_figure()), [])
        for src in ("assets/2099-01-05/a.svg", "assets/2099-01-04/A.svg", "assets/2099-01-04/a.png",
                    "assets/2099-01-04/../a.svg", "https://example.org/a.svg", "assets/2099-01-04/a.svg\n"):
            self.assertError(with_figure(src=src), "must look like")
        self.assertError(with_figure(alt=""), "alt")
        self.assertError(with_figure(caption=" "), "caption")
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(any("does not exist" in e for e in ps.validate(with_figure(), root=Path(tmp))))

    def test_area(self):
        self.assertError(sample(area="sport"), "must be one of")

        def used(date, area):
            return {"date": date, "area": area}
        recent = [used("2098-12-21", "technology"), used("2098-12-24", "health"),
                  used("2098-12-28", "economy"), used("2098-12-31", "politics")]
        self.assertEqual(ps.validate(EXAMPLE, recent), [])  # fourth back is fine
        self.assertError(EXAMPLE, "previous 3", recent[:3])
        same_date = [used(EXAMPLE["date"], "technology")]
        self.assertEqual(ps.validate(EXAMPLE, same_date), [])


class FakeGitHub:
    def __init__(self):
        self.issues = {}
        self.creates = 0

    def __call__(self, args, root):
        if args[0] == "api" and args[1].endswith("/pages"):
            return "https://example.github.io/study-sessions/"
        if args[0] == "api":
            return "\n".join(json.dumps({"number": n, "body": i["body"]}) for n, i in self.issues.items())
        if args[:2] == ["label", "create"]:
            return ""
        options = dict(zip(args[2::2], args[3::2]))
        if args[:2] == ["issue", "create"]:
            self.creates += 1
            self.issues[self.creates] = {"title": options["--title"], "body": options["--body"]}
            return f"https://github.com/o/r/issues/{self.creates}"
        if args[:2] == ["issue", "view"]:
            return json.dumps(self.issues[int(args[2])])
        if args[:2] == ["issue", "edit"]:
            options = dict(zip(args[3::2], args[4::2]))
            self.issues[int(args[2])] = {"title": options["--title"], "body": options["--body"]}
            return ""
        raise AssertionError(args)


class PublishTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.origin, self.root = base / "origin.git", base / "work"
        self.git(base, "init", "--quiet", "--bare", str(self.origin))
        self.git(base, "init", "--quiet", str(self.root))
        self.git(self.root, "config", "user.name", "bot")
        self.git(self.root, "config", "user.email", "1+bot@users.noreply.github.com")
        self.git(self.root, "config", "commit.gpgsign", "false")
        (self.root / "sessions").mkdir()
        (self.root / "sessions" / "index.json").write_text('{"sessions": []}\n')
        self.git(self.root, "add", "-A")
        self.git(self.root, "commit", "--quiet", "-m", "start")
        self.git(self.root, "remote", "add", "origin", str(self.origin))
        self.git(self.root, "push", "--quiet", "origin", "HEAD:main")
        self.source = base / "input.json"
        self.source.write_text(json.dumps(EXAMPLE))
        self.github = FakeGitHub()
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        for patch in (mock.patch.object(ps, "gh", self.github),
                      mock.patch.object(ps, "wait_until_live"),
                      mock.patch.dict("os.environ", env, clear=True)):
            patch.start()
            self.addCleanup(patch.stop)

    def git(self, cwd, *args):
        return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()

    def commits(self):
        return int(self.git(self.origin, "rev-list", "--count", "main"))

    def publish(self, **kwargs):
        return ps.publish(self.source, self.root, **kwargs)

    def test_run_twice(self):
        url = self.publish()
        self.assertEqual(url, "https://example.github.io/study-sessions/session.html?d=2099-01-04")
        self.assertEqual(self.publish(), url)
        self.assertEqual(self.github.creates, 1)
        self.assertEqual(self.commits(), 2)
        index = json.loads(self.git(self.origin, "show", "main:sessions/index.json"))
        self.assertEqual([s["issue"] for s in index["sessions"]], [1])

    def test_issue_is_reused_if_the_file_was_never_written(self):
        with mock.patch.object(ps, "write_index", side_effect=ps.PublishError("boom")):
            with self.assertRaises(ps.PublishError):
                self.publish()
        (self.root / "sessions" / "2099-01-04.json").unlink()
        self.publish()
        self.assertEqual(self.github.creates, 1)

    def test_failed_push_is_finished_by_the_next_run(self):
        real = ps.run

        def no_push(args, root):
            if args[:2] == ["git", "push"]:
                raise ps.PublishError("offline")
            return real(args, root)
        with mock.patch.object(ps, "run", no_push):
            with self.assertRaises(ps.PublishError):
                self.publish()
        self.assertEqual(self.commits(), 1)
        self.publish()
        self.assertEqual((self.github.creates, self.commits()), (1, 2))

    def test_edit_updates_the_same_issue(self):
        self.publish()
        self.source.write_text(json.dumps(sample(title="New @someone title")))
        self.publish()
        self.assertEqual(self.github.creates, 1)
        self.assertIn("New @\u200bsomeone title", self.github.issues[1]["title"])
        live = json.loads(self.git(self.origin, "show", "main:sessions/2099-01-04.json"))
        self.assertEqual((live["title"], live["issue"], self.commits()), ("New @someone title", 1, 3))

    def test_figures_are_committed_with_the_session(self):
        data = sample()
        data["explainer"]["sections"][0]["figures"] = [
            {"src": "assets/2099-01-04/a.svg", "alt": "a", "caption": "c"}]
        self.source.write_text(json.dumps(data))
        asset = self.root / "assets" / "2099-01-04" / "a.svg"
        asset.parent.mkdir(parents=True)
        for drawing in ("<svg/>", "<svg><g/></svg>"):  # first publish, then a changed picture
            asset.write_text(drawing)
            self.publish()
            self.assertEqual(self.git(self.origin, "show", "main:assets/2099-01-04/a.svg"), drawing)
        self.assertEqual(self.github.creates, 1)

    def test_dry_run_touches_nothing(self):
        before = self.git(self.root, "status", "--porcelain", "--ignored")
        self.assertIsNone(self.publish(dry_run=True))
        self.assertEqual(self.git(self.root, "status", "--porcelain", "--ignored"), before)
        self.assertFalse((self.root / ".git" / "publish.lock").exists())
        self.assertEqual((self.github.creates, self.commits()), (0, 1))

    def test_refuses_foreign_commits_and_real_email(self):
        self.git(self.root, "commit", "--quiet", "--allow-empty", "-m", "work in progress")
        with self.assertRaisesRegex(ps.PublishError, "unpushed commits"):
            self.publish()
        self.git(self.root, "config", "user.email", "someone@example.org")
        with self.assertRaisesRegex(ps.PublishError, "noreply"):
            self.publish()
        self.assertEqual(self.github.creates, 0)


if __name__ == "__main__":
    unittest.main()
