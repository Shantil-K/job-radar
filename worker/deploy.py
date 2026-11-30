"""Deploy the job-radar-fetch Cloudflare Worker (free plan).

Uploads src/index.js with:
  - placement near AWS Mumbai (aws:ap-south-1), so outbound requests come from India
  - a secret TOKEN binding read from .secrets.env (TOKEN=...)
and enables its workers.dev URL, which it prints.

Auth: CLOUDFLARE_API_TOKEN if set, otherwise the `cf auth login` OAuth token.
Usage: python worker/deploy.py
"""
import json
import os
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAME = "job-radar-fetch"
API = "https://api.cloudflare.com/client/v4"


def token():
    if os.environ.get("CLOUDFLARE_API_TOKEN"):
        return os.environ["CLOUDFLARE_API_TOKEN"]
    cfg = Path.home() / ".config/cloudflare/config/default.json"
    return json.loads(cfg.read_text())["oauth_token"]


def call(method, path, body=None, content_type="application/json"):
    req = urllib.request.Request(API + path, data=body, method=method,
                                 headers={"Authorization": f"Bearer {token()}", "Content-Type": content_type})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        sys.exit(f"{method} {path} failed: {e.code} {e.read().decode()[:500]}")


def main():
    secrets = dict(l.split("=", 1) for l in (HERE / ".secrets.env").read_text().split() if "=" in l)
    accounts = call("GET", "/accounts")["result"]
    acct = os.environ.get("CLOUDFLARE_ACCOUNT_ID") or accounts[0]["id"]

    metadata = {
        "main_module": "index.js",
        "compatibility_date": "2026-06-01",
        "bindings": [{"type": "secret_text", "name": "TOKEN", "text": secrets["TOKEN"]}],
        "placement": {"region": "aws:ap-south-1"},
    }
    boundary = "----jobradar" + os.urandom(8).hex()
    parts = [
        ("metadata", "metadata.json", "application/json", json.dumps(metadata).encode()),
        ("index.js", "index.js", "application/javascript+module", (HERE / "src/index.js").read_bytes()),
    ]
    body = b""
    for name, filename, ctype, data in parts:
        body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"; filename=\"{filename}\"\r\n"
                 f"Content-Type: {ctype}\r\n\r\n").encode() + data + b"\r\n"
    body += f"--{boundary}--\r\n".encode()

    r = call("PUT", f"/accounts/{acct}/workers/scripts/{NAME}", body, f"multipart/form-data; boundary={boundary}")
    print("uploaded:", r["success"], "placement:", r["result"].get("placement"))
    call("POST", f"/accounts/{acct}/workers/scripts/{NAME}/subdomain",
         json.dumps({"enabled": True, "previews_enabled": False}).encode())
    sub = call("GET", f"/accounts/{acct}/workers/subdomain")["result"]["subdomain"]
    print(f"URL: https://{NAME}.{sub}.workers.dev")


if __name__ == "__main__":
    main()
