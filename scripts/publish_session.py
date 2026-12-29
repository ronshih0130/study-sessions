#!/usr/bin/env python3
"""Publish one study session: validate, open its issue, commit, push, wait until live.

Usage: python3 scripts/publish_session.py <file.json> [--dry-run]
Needs Python 3.9+, git and an authenticated gh. Safe to run again after any failure.
"""
import argparse
import datetime
import fcntl
import json
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
AREAS = ("climate-science", "politics", "economy", "geopolitics",
         "technology", "society", "history-culture", "health")
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
LABEL = "session"
COMMIT_PREFIX = "Publish session "
INDEX_FIELDS = ("date", "day", "title", "area", "duration_min", "hook", "key_question", "issue")
LIVE_TIMEOUT = 900
LIVE_INTERVAL = 10


class PublishError(Exception):
    pass


# ---------- validation ----------

def _text(value, where, errors):
    if not isinstance(value, str) or not value.strip():
        errors.append(f"{where}: must be a non-empty string")


def _minutes(value, where, errors):
    if type(value) is not int or value <= 0:
        errors.append(f"{where}: must be a positive whole number")
        return 0
    return value


def _https(value, where, errors):
    ok = isinstance(value, str) and not re.search(r"\s", value)
    if ok:
        try:
            parsed = urlparse(value)
            ok = parsed.scheme == "https" and bool(parsed.hostname) and "@" not in parsed.netloc
        except ValueError:
            ok = False
    if not ok:
        errors.append(f"{where}: must be an https URL")


def _object(value, where, keys, errors):
    """Check value is an object with exactly these keys."""
    if not isinstance(value, dict):
        errors.append(f"{where}: must be an object")
        return False
    missing = [k for k in keys if k not in value]
    unknown = [k for k in value if k not in keys]
    if missing:
        errors.append(f"{where}: missing {', '.join(missing)}")
    if unknown:
        errors.append(f"{where}: unknown field {', '.join(unknown)}")
    return not missing


def _list(value, where, errors):
    if not isinstance(value, list) or not value:
        errors.append(f"{where}: must be a non-empty list")
        return []
    return value


def _objects(value, where, keys, errors):
    for i, item in enumerate(_list(value, where, errors)):
        if _object(item, f"{where}[{i}]", keys, errors):
            yield f"{where}[{i}]", item


def _figures(value, where, date, root, errors):
    for at, figure in _objects(value, where, ("src", "alt", "caption"), errors):
        _text(figure["alt"], f"{at}.alt", errors)
        _text(figure["caption"], f"{at}.caption", errors)
        src = figure["src"]
        if not (isinstance(src, str) and re.fullmatch(rf"assets/{re.escape(str(date))}/[a-z0-9-]+\.svg", src)):
            errors.append(f"{at}.src: must look like assets/{date}/name.svg (a-z, 0-9, hyphens)")
        elif root and (not (root / src).is_file() or (root / src).is_symlink()):
            errors.append(f"{at}.src: file {src} does not exist in the repo")


def figure_paths(session):
    sections = session.get("explainer", {}).get("sections", [])
    return sorted({figure["src"] for part in sections for figure in part.get("figures", [])})


def _explainer(value, date, root, errors):
    if not _object(value, "explainer", ("title", "minutes", "sections", "sources"), errors):
        return
    _text(value["title"], "explainer.title", errors)
    if _minutes(value["minutes"], "explainer.minutes", errors) > 10:
        errors.append("explainer.minutes: must be 1 to 10")
    sections = value["sections"]
    if isinstance(sections, list):
        for i, part in enumerate(sections):
            if isinstance(part, dict) and "figures" in part:  # optional
                _figures(part["figures"], f"explainer.sections[{i}].figures", date, root, errors)
        sections = [{k: v for k, v in part.items() if k != "figures"} if isinstance(part, dict) else part
                    for part in sections]
    for where, part in _objects(sections, "explainer.sections", ("heading", "paragraphs"), errors):
        _text(part["heading"], f"{where}.heading", errors)
        for i, paragraph in enumerate(_list(part["paragraphs"], f"{where}.paragraphs", errors)):
            _text(paragraph, f"{where}.paragraphs[{i}]", errors)
    for where, source in _objects(value["sources"], "explainer.sources", ("title", "url"), errors):
        _text(source["title"], f"{where}.title", errors)
        _https(source["url"], f"{where}.url", errors)


def validate(data, published=(), root=None):
    """Return a list of problems. `published` is the list of already published sessions."""
    errors = []
    fields = ("date", "day", "duration_min", "area", "title", "hook", "key_question",
              "background", "key_terms", "readings", "agenda", "lenses",
              "predictions_prompt", "backup_topic")
    if not isinstance(data, dict):
        return ["session: must be a JSON object"]
    data = {k: v for k, v in data.items() if k != "issue"}  # the script owns this field
    if "explainer" in data:  # optional
        _explainer(data.pop("explainer"), data.get("date"), root, errors)
    if not _object(data, "session", fields, errors):
        return errors

    date = None
    if isinstance(data["date"], str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", data["date"]):
        try:
            date = datetime.date.fromisoformat(data["date"])
        except ValueError:
            pass
    if date is None:
        errors.append("date: must be a real date written YYYY-MM-DD")
    if data["day"] not in DAYS:
        errors.append(f"day: must be one of {', '.join(DAYS)}")
    elif date and DAYS[date.weekday()] != data["day"]:
        errors.append(f"day: {data['date']} is not a {data['day']}")

    duration = _minutes(data["duration_min"], "duration_min", errors)
    for key in ("title", "hook", "key_question", "predictions_prompt"):
        _text(data[key], key, errors)
    for i, paragraph in enumerate(_list(data["background"], "background", errors)):
        _text(paragraph, f"background[{i}]", errors)

    for where, term in _objects(data["key_terms"], "key_terms", ("term", "meaning"), errors):
        _text(term["term"], f"{where}.term", errors)
        _text(term["meaning"], f"{where}.meaning", errors)

    total = 0
    keys = ("title", "publisher", "url", "minutes", "angle", "paywall")
    for where, reading in _objects(data["readings"], "readings", keys, errors):
        for key in ("title", "publisher", "angle"):
            _text(reading[key], f"{where}.{key}", errors)
        _https(reading["url"], f"{where}.url", errors)
        total += _minutes(reading["minutes"], f"{where}.minutes", errors)
        if type(reading["paywall"]) is not bool:
            errors.append(f"{where}.paywall: must be true or false")
    if isinstance(data["readings"], list) and not 2 <= len(data["readings"]) <= 3:
        errors.append("readings: need 2 or 3")
    if total > 20:
        errors.append(f"readings: {total} minutes in total, the limit is 20")

    total = 0
    for where, item in _objects(data["agenda"], "agenda", ("title", "minutes", "prompts"), errors):
        _text(item["title"], f"{where}.title", errors)
        total += _minutes(item["minutes"], f"{where}.minutes", errors)
        if not isinstance(item["prompts"], list):
            errors.append(f"{where}.prompts: must be a list")
        else:
            for i, prompt in enumerate(item["prompts"]):
                _text(prompt, f"{where}.prompts[{i}]", errors)
    if duration and total != duration:
        errors.append(f"agenda: minutes add up to {total}, duration_min is {duration}")

    for where, lens in _objects(data["lenses"], "lenses", ("name", "question"), errors):
        _text(lens["name"], f"{where}.name", errors)
        _text(lens["question"], f"{where}.question", errors)

    backup = data["backup_topic"]
    if _object(backup, "backup_topic", ("title", "one_line"), errors):
        _text(backup["title"], "backup_topic.title", errors)
        _text(backup["one_line"], "backup_topic.one_line", errors)

    if data["area"] not in AREAS:
        errors.append(f"area: must be one of {', '.join(AREAS)}")
    elif date:
        earlier = sorted((s for s in published if s["date"] < data["date"]), key=lambda s: s["date"])
        for session in earlier[-3:]:
            if session["area"] == data["area"]:
                errors.append(f"area: {data['area']} was already used on {session['date']} "
                              "(one of the previous 3 sessions)")
                break
    return errors


# ---------- files ----------

def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        raise PublishError(f"cannot read {path}: {err}")


def dump_json(data):
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def published_sessions(root):
    """Every session file that has an issue number."""
    sessions = []
    for path in sorted((root / "sessions").glob("????-??-??.json")):
        session = read_json(path)
        if isinstance(session, dict) and type(session.get("issue")) is int:
            sessions.append(session)
    return sessions


def write_index(root):
    entries = [{k: s[k] for k in INDEX_FIELDS} for s in published_sessions(root)]
    (root / "sessions" / "index.json").write_text(dump_json({"sessions": entries}), encoding="utf-8")


# ---------- git and GitHub ----------

def run(args, root):
    result = subprocess.run(args, cwd=root, capture_output=True, text=True)
    if result.returncode != 0:
        raise PublishError(f"{' '.join(args[:3])} failed: {result.stderr.strip() or result.stdout.strip()}")
    return result.stdout.strip()


def gh(args, root):
    return run(["gh"] + args, root)


def check_identity(root):
    for var in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT"):
        ident = run(["git", "var", var], root)
        if "@users.noreply.github.com>" not in ident:
            raise PublishError("this repo is public: set git user.email to your GitHub noreply address first")


def unpushed(root):
    return run(["git", "log", "--format=%s", "origin/main..HEAD"], root).splitlines()


def sync(root):
    """Catch up with origin/main, refusing to push anything this script did not commit."""
    run(["git", "fetch", "--quiet", "origin", "main"], root)
    ahead = unpushed(root)
    if any(not subject.startswith(COMMIT_PREFIX) for subject in ahead):
        raise PublishError("this branch has unpushed commits of its own; run from an up-to-date main")
    if run(["git", "rev-list", "--count", "HEAD..origin/main"], root) != "0":
        if ahead:
            run(["git", "rebase", "--quiet", "origin/main"], root)
        else:
            run(["git", "merge", "--quiet", "--ff-only", "origin/main"], root)


def marker(date):
    return f"<!-- study-session:{date} -->"


def plain(text):
    """Stop text in an issue from notifying anyone."""
    return " ".join(text.split()).replace("@", "@\u200b")


def issue_text(session, url):
    title = f"Session {session['date']} ({session['day']}): {plain(session['title'])}"
    agenda = "\n".join(f"- {item['minutes']} min: {plain(item['title'])}" for item in session["agenda"])
    body = (f"Session page: {url}\n\n{agenda}\n\n"
            "Close this issue as **completed** to mark the session done, "
            "or as **not planned** to skip it.\n\n" + marker(session["date"]))
    return title[:250], body


def find_issue(root, date):
    """An earlier run may have created the issue and then failed. Only labelled issues count."""
    out = gh(["api", "--paginate", f"repos/{{owner}}/{{repo}}/issues?labels={LABEL}&state=all&per_page=100",
              "--jq", ".[] | {number, body}"], root)
    numbers = [issue["number"] for issue in map(json.loads, out.splitlines())
               if marker(date) in (issue["body"] or "")]
    return min(numbers) if numbers else None


def ensure_issue(root, session, url, number):
    title, body = issue_text(session, url)
    if number is None:
        number = find_issue(root, session["date"])
    if number is None:
        gh(["label", "create", LABEL, "--force", "--color", "1d76db",
            "--description", "One study session"], root)
        created = gh(["issue", "create", "--title", title, "--body", body, "--label", LABEL], root)
        return int(created.rstrip("/").rsplit("/", 1)[1])
    current = json.loads(gh(["issue", "view", str(number), "--json", "title,body"], root))
    if current["title"] != title or current["body"].replace("\r\n", "\n").strip() != body.strip():
        gh(["issue", "edit", str(number), "--title", title, "--body", body], root)
    return number


def fetch_live(url):
    request = urllib.request.Request(f"{url}?t={time.time_ns()}", headers={"User-Agent": "publish-session"})
    with urllib.request.urlopen(request, timeout=20) as response:
        return response.read().decode("utf-8")


def wait_until_live(base, root, date):
    wanted = {f"sessions/{name}.json": read_json(root / "sessions" / f"{name}.json") for name in (date, "index")}
    deadline = time.monotonic() + LIVE_TIMEOUT
    while True:
        try:
            fetch_live(base + "session.html")
            figures = figure_paths(wanted[f"sessions/{date}.json"])
            if (all(json.loads(fetch_live(base + path)) == data for path, data in wanted.items())
                    and all(fetch_live(base + path) == (root / path).read_bytes().decode("utf-8") for path in figures)):
                return
            problem = "still serving the old content"
        except (OSError, ValueError) as err:
            problem = str(err)
        if time.monotonic() >= deadline:
            raise PublishError(f"pushed, but the page is not live after {LIVE_TIMEOUT}s ({problem}). "
                               "Run the same command again.")
        print(f"waiting for GitHub Pages: {problem}", file=sys.stderr)
        time.sleep(LIVE_INTERVAL)


# ---------- main ----------

def publish(source, root=ROOT, dry_run=False):
    session = read_json(source)
    if dry_run:
        errors = validate(session, published_sessions(root), root)
        if errors:
            raise PublishError("invalid session:\n  " + "\n  ".join(errors))
        return None

    errors = validate(session)  # fail before touching anything
    if errors:
        raise PublishError("invalid session:\n  " + "\n  ".join(errors))
    check_identity(root)
    lock_path = root / run(["git", "rev-parse", "--git-path", "publish.lock"], root)
    with open(lock_path, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        sync(root)
        errors = validate(session, published_sessions(root), root)
        if errors:
            raise PublishError("invalid session:\n  " + "\n  ".join(errors))

        date = session["date"]
        target = root / "sessions" / f"{date}.json"
        number = read_json(target).get("issue") if target.exists() else None
        base = gh(["api", "repos/{owner}/{repo}/pages", "--jq", ".html_url"], root).rstrip("/") + "/"
        url = f"{base}session.html?d={date}"

        session.pop("issue", None)
        session["issue"] = ensure_issue(root, session, url, number if type(number) is int else None)
        target.write_text(dump_json(session), encoding="utf-8")
        write_index(root)

        paths = [f"sessions/{date}.json", "sessions/index.json"] + figure_paths(session)
        run(["git", "add", "--"] + paths, root)
        if run(["git", "status", "--porcelain", "--"] + paths, root):
            run(["git", "commit", "--quiet", "-m", f"{COMMIT_PREFIX}{date} (#{session['issue']})",
                 "--"] + paths, root)
        if unpushed(root):
            run(["git", "push", "--quiet", "origin", "HEAD:main"], root)
        wait_until_live(base, root, date)
    return url


def main(argv=None):
    parser = argparse.ArgumentParser(description="Publish one study session.")
    parser.add_argument("file", help="session JSON file")
    parser.add_argument("--dry-run", action="store_true", help="validate only, change nothing")
    args = parser.parse_args(argv)
    try:
        url = publish(args.file, dry_run=args.dry_run)
    except PublishError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    print(url or "valid (dry run, nothing changed)")
    return 0


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.exit(main())
