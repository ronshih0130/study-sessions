# Study sessions

Twice-weekly current-affairs study sessions: one topic, short readings, one discussion agenda.

Site: https://ronshih0130.github.io/study-sessions/

This repository and its issues are public. Do not put names, emails, addresses or household details in them.

## Publish a session

Write one JSON file (see [docs/example-session.json](docs/example-session.json)), then from an up-to-date clone of `main`:

```sh
python3 scripts/publish_session.py path/to/session.json --dry-run   # check only
python3 scripts/publish_session.py path/to/session.json             # publish
```

It needs Python 3.9+, `git` and a signed-in `gh`, and a git `user.email` that is a GitHub noreply address.

The script validates the file, opens the session's issue, writes `sessions/<date>.json` and `sessions/index.json`, commits, pushes to `main`, waits for GitHub Pages and prints the session URL. Running it again is safe: one issue per date. Running it with an edited file updates that session and its issue.

### Rules it enforces

- All fields present and no unknown ones (`issue` is filled in by the script). Only `explainer` is optional.
- `explainer`, our own short article: `title`, `minutes` (1 to 10, not part of the reading limit), `sections` (`heading`, `paragraphs`) and `sources` (`title`, `https` `url`). The page shows it first and labels the readings "Go deeper (optional)".
- A section may have `figures`, shown after its first paragraph: `[{"src": "assets/<date>/name.svg", "alt": "...", "caption": "..."}]`. Put the SVG files at those paths in your clone before publishing; the script commits them with the session. Names use `a-z`, `0-9` and hyphens. Give each SVG its own light background so it reads in dark mode.
- `day` is `Mon`, `Tue`, `Wed`, `Thu`, `Fri`, `Sat` or `Sun` and matches `date`.
- Agenda minutes add up to `duration_min`.
- 2 or 3 readings, 20 minutes at most in total, `https` links only.
- `area` is one of `climate-science`, `politics`, `economy`, `geopolitics`, `technology`, `society`, `history-culture`, `health`, and was not used in the previous 3 sessions.

## Done and skipped

Each session has one issue with the `session` label. The page reads the issue's state:

| Issue | Page shows |
|---|---|
| Closed as completed | Done |
| Closed as not planned | Skipped |
| Open, date is past | Not checked |
| Open, date is today or later | Upcoming |
| GitHub unreachable, rate limited, or label missing | Status unavailable |

"Mark as done" on a session page opens its issue; closing it marks it done. Reopening undoes it. You need a GitHub account with access to this repository to close the issue.

The streak counts done sessions in a row, newest first. A skipped or not-checked session ends it.

A change can take about a minute to appear, because GitHub caches unsigned reads.

GitHub allows about 60 status reads per hour from one network without signing in. Past that, the page says the status is unavailable for a while.

## Tests

```sh
python3 -m unittest discover -s tests
```
