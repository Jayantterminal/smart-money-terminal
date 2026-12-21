"""Keep the fortnightly history in the GitHub repo, because Streamlit Cloud forgets local files on restart.
Needs two Streamlit secrets: GITHUB_TOKEN (Contents: read and write) and GITHUB_REPO ("user/repo")."""
import base64
import os

import requests

FILES = ("fortnightly_flows.csv", "fortnight_saved.json")


def _call(method, repo, token, name, **kw):
    return requests.request(method, f"https://api.github.com/repos/{repo}/contents/data/{name}",
                            headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
                            timeout=20, **kw)


def pull(data_dir, repo, token):
    for name in FILES:
        r = _call("GET", repo, token, name)
        if r.status_code == 404:
            continue
        r.raise_for_status()
        os.makedirs(data_dir, exist_ok=True)
        with open(os.path.join(data_dir, name), "wb") as fh:
            fh.write(base64.b64decode(r.json()["content"]))


def push(data_dir, repo, token):
    for name in FILES:
        path = os.path.join(data_dir, name)
        if not os.path.exists(path):
            continue
        old = _call("GET", repo, token, name)
        if old.status_code != 404:
            old.raise_for_status()
        with open(path, "rb") as fh:
            raw = fh.read()
        body = {"message": f"update {name}", "content": base64.b64encode(raw).decode()}
        if old.status_code == 200:
            if base64.b64decode(old.json()["content"]) == raw:
                continue
            body["sha"] = old.json()["sha"]
        _call("PUT", repo, token, name, json=body).raise_for_status()
