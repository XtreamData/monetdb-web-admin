"""Writes docs/ROADMAP.md from the milestones and issues on GitHub. Needs the gh command."""
import json
import os
import subprocess

REPO = "XtreamData/monetdb-web-admin"


def api(path):
    out = subprocess.run(["gh", "api", "--paginate", f"repos/{REPO}/{path}"], check=True, capture_output=True, text=True)
    return json.loads(out.stdout.replace("][", ","))


issues = [i for i in api("issues?state=all&per_page=100") if "pull_request" not in i]
lines = ["# Roadmap", "", "Made from the [milestones on GitHub](https://github.com/%s/milestones) by "
         "`scripts/update_roadmap.py`. Change it there, not here." % REPO, ""]
body, table = [], ["| Milestone | Done | |", "|---|---|---|"]
for m in sorted(api("milestones?state=all&per_page=100"), key=lambda m: m["number"]):
    mine = sorted((i for i in issues if i["milestone"] and i["milestone"]["number"] == m["number"]), key=lambda i: i["number"])
    done = sum(i["state"] == "closed" for i in mine)
    bar = "█" * round(10 * done / max(len(mine), 1))
    table.append(f"| {m['title']} | {done} of {len(mine)} | `{bar:░<10}` |")
    body += ["", f"## {m['title']}", "", (m["description"] or "").split("\n---")[0].strip(), ""]
    body += [f"- [{'x' if i['state'] == 'closed' else ' '}] {i['title']} ([#{i['number']}]({i['html_url']}))" for i in mine]
path = os.path.join(os.path.dirname(__file__), "..", "docs", "ROADMAP.md")
with open(path, "w", encoding="utf-8") as f:
    f.write("\n".join(lines + table + body) + "\n")
