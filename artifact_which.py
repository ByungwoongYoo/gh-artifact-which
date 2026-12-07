"""Find an Actions artifact by ID when a run has reused its name."""

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urlencode

REPO_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+")
MAX_PAGES = 20
MAX_INPUT_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class Artifact:
    id: int
    name: str
    created_at: str
    expires_at: str | None
    expired: bool
    digest: str | None
    url: str


def positive_int(value):
    if not re.fullmatch(r"[1-9][0-9]{0,18}", value):
        raise argparse.ArgumentTypeError("expected a positive integer with up to 19 digits")
    return int(value)


def repository(value):
    if not REPO_PATTERN.fullmatch(value) or value.split("/")[1] in {".", ".."}:
        raise argparse.ArgumentTypeError("expected a GitHub repository in OWNER/REPO format")
    return value


def timestamp(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", value, re.ASCII
    ):
        raise ValueError("artifact timestamp must be UTC in YYYY-MM-DDTHH:MM:SSZ format")
    datetime.fromisoformat(value[:-1] + "+00:00")
    return value


def read_page(value):
    if not isinstance(value, dict) or not isinstance(value.get("artifacts"), list):
        raise ValueError("expected an artifacts API object with an 'artifacts' array")
    if any(not isinstance(row, dict) for row in value["artifacts"]):
        raise ValueError("expected each artifact to be a JSON object")
    return value["artifacts"]


def local_rows(path):
    with path.open("rb") as file:
        data = file.read(MAX_INPUT_BYTES + 1)
    if len(data) > MAX_INPUT_BYTES:
        raise ValueError("local metadata exceeds 8 MiB")
    value = json.loads(data)
    pages = value if isinstance(value, list) else [value]
    return [row for page in pages for row in read_page(page)]


def github_rows(repo, run, name):
    path = f"repos/{repo}/actions/runs/{run}/artifacts"
    environment = {**os.environ, "GH_PROMPT_DISABLED": "1"}
    environment.pop("GH_DEBUG", None)
    rows = []
    expected_count = None
    for page in range(1, MAX_PAGES + 1):
        query = urlencode({"name": name, "per_page": 100, "page": page})
        completed = subprocess.run(
            ["gh", "api", "--hostname", "github.com", "--method", "GET", f"{path}?{query}"],
            capture_output=True,
            encoding="utf-8",
            env=environment,
            timeout=20,
            check=False,
        )
        if completed.returncode:
            error = next((line[4:] for line in completed.stderr.splitlines() if line.startswith("gh: ")), "")
            detail = f" ({json.dumps(error)})" if error else ""
            raise ValueError(f"GitHub CLI returned exit status {completed.returncode}{detail}")
        value = json.loads(completed.stdout)
        page_rows = read_page(value)
        total_count = value.get("total_count")
        if type(total_count) is not int or total_count < 0:
            raise ValueError("GitHub did not provide a valid artifact count")
        if expected_count is not None and total_count != expected_count:
            raise ValueError("artifact count changed during pagination, retry the listing")
        expected_count = total_count
        rows.extend(page_rows)
        if len(rows) == expected_count:
            return rows
        if len(page_rows) < 100 or len(rows) > expected_count:
            raise ValueError("returned artifact count does not match the API total, retry the listing")
    raise ValueError(f"matching artifacts exceed the {MAX_PAGES * 100} row limit")


def matching_artifacts(rows, repo, run, name):
    matches = {}
    for row in rows:
        if row.get("name") != name:
            continue
        artifact_id = row.get("id")
        if type(artifact_id) is not int or artifact_id <= 0:
            raise ValueError("artifact ID must be a positive integer")
        if artifact_id in matches:
            raise ValueError(f"artifact ID {artifact_id} appeared twice, retry the listing")
        workflow = row.get("workflow_run")
        if workflow is not None and (not isinstance(workflow, dict) or workflow.get("id") != run):
            raise ValueError(f"artifact ID {artifact_id} is not from run {run}")
        if type(row.get("expired")) is not bool:
            raise ValueError(f"artifact ID {artifact_id} has no valid expiry status")
        digest = row.get("digest")
        if digest is not None and (
            not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest)
        ):
            raise ValueError(f"artifact ID {artifact_id} has an invalid SHA-256 digest")
        expires = row.get("expires_at")
        matches[artifact_id] = Artifact(
            id=artifact_id,
            name=name,
            created_at=timestamp(row.get("created_at")),
            expires_at=timestamp(expires) if expires is not None else None,
            expired=row["expired"],
            digest=digest,
            url=f"https://github.com/{repo}/actions/runs/{run}/artifacts/{artifact_id}",
        )
    return sorted(matches.values(), key=lambda item: (item.created_at, item.id), reverse=True)


def choose(matches, requested):
    if requested is not None:
        for match in matches:
            if match.id == requested:
                if match.expired:
                    return "expired_selection", None
                return "selected", match
        return "missing_selection", None
    available = [match for match in matches if not match.expired]
    if len(available) == 1:
        return "unique", available[0]
    if available:
        return "ambiguous", None
    return "no_available_match", None


def show_report(args, matches, status, selected):
    if args.json:
        print(json.dumps({
            "repository": args.repo,
            "run_id": args.run,
            "name": args.name,
            "source": "json_file" if args.from_json else "github_api",
            "status": status,
            "requested_id": args.id,
            "selected_id": selected.id if selected else None,
            "matches": [asdict(item) for item in matches],
        }, indent=2))
        return
    print(f"{args.repo} run {args.run} | artifact {json.dumps(args.name)}")
    for item in matches:
        state = "expired" if item.expired else "available"
        print(f"  {item.id}  {item.created_at}  {state}  expires {item.expires_at or 'unknown'}")
        print(f"    {item.digest or 'digest unavailable'}")
    if selected:
        print(f"Selected {selected.id}: {selected.url}")
        return
    messages = {
        "ambiguous": "Several matches are available. Specify --id with the ID you want.",
        "expired_selection": "The requested artifact has expired.",
        "missing_selection": "The requested artifact ID was not in this listing.",
        "no_available_match": "No available match found.",
    }
    print(messages[status])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, type=repository, help="GitHub repository OWNER/REPO")
    parser.add_argument("--run", required=True, type=positive_int, help="workflow run ID")
    parser.add_argument("--name", required=True, help="exact artifact name")
    parser.add_argument("--id", type=positive_int, help="select an artifact by its ID")
    parser.add_argument("--from-json", type=Path, help="read a saved API response")
    parser.add_argument("--json", action="store_true", help="emit a JSON report")
    args = parser.parse_args(argv)
    if not args.name or len(args.name) > 256:
        parser.error("--name must contain 1–256 characters")
    try:
        rows = local_rows(args.from_json) if args.from_json else github_rows(args.repo, args.run, args.name)
        matches = matching_artifacts(rows, args.repo, args.run, args.name)
    except FileNotFoundError:
        detail = "could not open the metadata file" if args.from_json else "GitHub CLI (gh) was not found"
        print(f"artifact-which: {detail}", file=sys.stderr)
        return 2
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        print(f"artifact-which: {error}", file=sys.stderr)
        return 2
    status, selected = choose(matches, args.id)
    show_report(args, matches, status, selected)
    return 0 if selected else 1


if __name__ == "__main__":
    raise SystemExit(main())
