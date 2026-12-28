# Working on this project

- This repository is **public**. Never add passwords, tokens, or details of a real server: names, addresses, usernames or what else runs there. Use `db01` and `you@your-server` in examples.
- Work is tracked in GitHub milestones and issues. Pick work from the earliest open milestone. When a feature is done, close its issue and run `python scripts/update_roadmap.py`.
- Record choices in `docs/decisions.md`.
- Roles: Admin (DBA) can act, Viewer (DevOps) can only look. The backend checks this on every request.
- Try everything against `testdb` first. Never change `webadmin` or a real database by hand without the owner's agreement.
- The portal must never be able to read or change business data. Only `helper/helper.py` has administrator rights. Giving it a new action needs the owner's decision first, then a line in `docs/decisions.md`.
- `RELEASE` holds the version number. Raise it with each release, and note it in the commit.
- Schema changes are new numbered files in `sql/`. Don't edit a file that has been applied.
- Tests: `python -m unittest discover tests`. On a server with MonetDB, also `tests/live_testdb.py` (`scripts/deploy.sh` runs it too).
- After a push, wait for both checks on GitHub, Tests and Installation, before telling the owner to update. If a step of the installation changes, change `docs/install.md` too.
- Text on screens and in documents: plain, short English.
- Names of pages, in the left panel and as page titles, use title case: "Sessions and Queries", "Audit Log". The order in the panel is the owner's choice.
