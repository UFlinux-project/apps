#!/usr/bin/env python3
"""Remove a Pages artifact that an earlier attempt of this run left behind.

`actions/deploy-pages` finds the site to deploy by artifact name, and artifacts
outlive the attempt that uploaded them, so re-running a run that had already
reached its publish job leaves two artifacts named `github-pages` on that run.
The deploy step then refuses to pick one: "Multiple artifacts named
github-pages were unexpectedly found for this workflow run. Artifact count is 2",
and the release fails on the machinery rather than on any package.

That is worth a step of its own because a re-run is how a transient Pages or
Actions failure gets retried without paying for the compile shards again, which
is hours of work, much of it under emulation. This happened to the first Alpine
3.25 release: the deploy step failed once on an Actions API hiccup, the run was
re-run to get past it, and the second attempt could not publish at all.

Only this run's artifacts of that name are removed, and only before this attempt
has uploaded its own, so nothing here can lose a site: the deployment is not
touched until the deploy step runs, and a Pages site whose deployment fails keeps
serving what it served before.

Usage: clear-pages-artifact.py [--run-id N] [--name NAME]
run-id defaults to $GITHUB_RUN_ID, the name to `github-pages`. Reads
GITHUB_API_URL, GITHUB_REPOSITORY and GITHUB_TOKEN from the environment.
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

PER_PAGE = 100


def request(url, token, method="GET", tolerate=()):
    """Call the Actions API and return the decoded body, or None if it failed.

    `tolerate` holds status codes that mean the call worked well enough. A 404 on
    a delete is one of them: the artifact listing lags a little behind a removal,
    so a second look can name an artifact that is already gone, and the state
    asked for is the state that holds.
    """
    req = urllib.request.Request(
        url,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as response:
            if response.status == 204:
                return {}
            return json.load(response)
    except urllib.error.HTTPError as error:
        if error.code in tolerate:
            return {}
        # A caller that cannot ask has not lost anything; a caller that cannot
        # delete has, and the deploy step would only fail later and less clearly.
        print(f"warning: {method} {url} returned HTTP {error.code}", file=sys.stderr)
        return None


def artifacts(api, repository, token, run_id):
    """Every artifact of a run, following the pages of the listing."""
    page = 1
    while True:
        body = request(
            f"{api}/repos/{repository}/actions/runs/{run_id}/artifacts"
            f"?per_page={PER_PAGE}&page={page}",
            token,
        )
        if body is None:
            return None
        found = body.get("artifacts", [])
        yield from found
        if len(found) < PER_PAGE:
            return


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run-id", default=os.environ.get("GITHUB_RUN_ID", ""))
    parser.add_argument("--name", default="github-pages")
    args = parser.parse_args()

    api = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    token = os.environ.get("GITHUB_TOKEN", "")
    if not (args.run_id and repository and token):
        print("warning: no run, repository or token; leaving artifacts alone")
        return 0

    stale = [
        artifact
        for artifact in artifacts(api, repository, token, args.run_id) or []
        if artifact.get("name") == args.name and not artifact.get("expired")
    ]
    if not stale:
        print(f"No artifact named {args.name} on this run; nothing to remove.")
        return 0

    failed = 0
    for artifact in stale:
        size = int(artifact.get("size_in_bytes", 0)) // (1024 * 1024)
        print(f"Removing {args.name} artifact {artifact['id']} ({size} MiB) "
              "from an earlier attempt")
        url = f"{api}/repos/{repository}/actions/artifacts/{artifact['id']}"
        if request(url, token, method="DELETE", tolerate=(404,)) is None:
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
