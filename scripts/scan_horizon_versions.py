#!/usr/bin/env python3
"""Create a verified catalog of installable official Horizon Nightly releases."""
from __future__ import annotations

import argparse
import json
import os
import stat
import tempfile
import re
import urllib.parse
from pathlib import Path

try:
    from scripts.github_api import open_url, read_json_limited
except ModuleNotFoundError:  # direct execution: python scripts/scan_horizon_versions.py
    from github_api import open_url, read_json_limited

API = "https://gitlab.com/api/v4/projects/horizon-rust%2Fhorizon/repository/tags?per_page=100"
SHA = re.compile(r"^[0-9a-f]{40}$")
NIGHTLY_TAG = re.compile(r"^nightly(?:-\d{4}-\d{2}-\d{2})?$")


def fetch_tags() -> list[dict]:
    value = read_json_limited(API, opener=open_url)
    if not isinstance(value, list):
        raise ValueError("Horizon tags endpoint did not return a list.")
    return value


def build_catalog(tags: list[dict], limit: int) -> dict:
    versions = []
    seen = set()
    for tag in tags:
        name = tag.get("name", "")
        if not isinstance(name, str) or name in seen or not NIGHTLY_TAG.fullmatch(name):
            continue
        commit_info = tag.get("commit") if isinstance(tag.get("commit"), dict) else {}
        commit = tag.get("target") or commit_info.get("id", "")
        if not isinstance(commit, str) or not SHA.fullmatch(commit):
            raise ValueError(f"{name}: no immutable source commit.")
        published = commit_info.get("created_at") or tag.get("created_at") or ""
        if not isinstance(published, str) or not published:
            continue
        date = published[:10]
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            continue
        versions.append({
            "tag": name,
            "name": f"Nightly {date} \u00b7 {commit[:7]}",
            "published_at": published,
            "commit": commit,
            "install_tag": f"nightly-{date}-{commit[:7]}",
            "url": f"https://gitlab.com/horizon-rust/horizon/-/tags/{urllib.parse.quote(name, safe='')}",
        })
        seen.add(name)
    versions.sort(key=lambda item: (item["published_at"], item["tag"]), reverse=True)
    if not versions:
        raise ValueError("No installable Horizon Nightly tags with immutable commits were found.")
    return {
        "schema": 1,
        "source": "https://gitlab.com/horizon-rust/horizon/-/tags",
        "versions": versions[:limit],
    }


def _metadata_is_link_or_reparse_point(metadata) -> bool:
    return stat.S_ISLNK(metadata.st_mode) or bool(
        getattr(metadata, "st_file_attributes", 0) & 0x400
    )


def refuse_linked_output(path: Path) -> None:
    """Reject existing links, reparse points, directories, FIFOs and special outputs."""
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return
    except OSError as error:
        raise ValueError(f"Cannot inspect catalog output safely: {path}: {error}") from error
    if _metadata_is_link_or_reparse_point(metadata) or not stat.S_ISREG(metadata.st_mode):
        raise ValueError(f"Refusing to write to a symlink/reparse point or non-regular path: {path}")


def write_catalog_atomically(path: Path, catalog: dict) -> None:
    """Publish a complete catalog with same-directory replace, never opening the leaf."""
    path = Path(path)
    if path.name in {"", ".", ".."}:
        raise ValueError(f"Catalog output must name a file: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path = path.parent.resolve(strict=False) / path.name
    refuse_linked_output(path)

    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
    )
    temporary = Path(temporary_name)
    descriptor_owned = True
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            descriptor_owned = False
            stream.write(json.dumps(catalog, indent=2, sort_keys=True))
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())

        # os.replace replaces a link inserted after this check; it never follows its target.
        refuse_linked_output(path)
        os.replace(temporary, path)
        temporary = None
        if hasattr(os, "O_DIRECTORY"):
            try:
                directory_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
            except OSError:
                pass
    finally:
        if descriptor_owned:
            os.close(descriptor)
        if temporary is not None:
            temporary.unlink(missing_ok=True)

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=50)
    args = parser.parse_args()
    if not 1 <= args.limit <= 100:
        raise SystemExit("--limit must be between 1 and 100.")
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output = output.parent.resolve(strict=False) / output.name
    refuse_linked_output(output)
    catalog = build_catalog(fetch_tags(), args.limit)
    write_catalog_atomically(output, catalog)
    print(f"Catalogued {len(catalog['versions'])} installable Horizon Nightly versions.")
    for item in catalog["versions"][:5]:
        print(f"- {item['tag']}: {item['commit']}")


if __name__ == "__main__":
    main()
