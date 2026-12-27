#!/usr/bin/env python3
"""Download the newest official registry .hmod source bundles for Horizon's pinned game build."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import pathlib
import re
import tempfile
import tomllib
import urllib.parse
import zipfile

try:
    from scripts.promote_directory import promote_directory
except ModuleNotFoundError:  # direct execution: python scripts/download_registry_mods.py
    from promote_directory import promote_directory

try:
    from scripts.github_api import open_url
except ModuleNotFoundError:  # direct execution: python scripts/download_registry_mods.py
    from github_api import open_url

try:
    from scripts.verify_native_artifacts import write_report_atomically
except ModuleNotFoundError:  # direct execution: python scripts/<name>.py
    from verify_native_artifacts import write_report_atomically

try:
    from scripts.prepare import preflight_zip_stream, validate_zip_archive
except ModuleNotFoundError:  # direct execution: python scripts/download_registry_mods.py
    from prepare import preflight_zip_stream, validate_zip_archive

INDEX_URL = "https://horizon-rust.github.io/horizon-mods/index.json"
DEFAULT_IDS = (
    "appleskin_hzn",
    "freecam_plus",
    "inventory_blur",
    "map_preview",
    "durability",
    "chattimestamps",
    "dynamicfps",
    "centered_crosshair",
    "gamma",
    "imfast",
)
SHA256 = re.compile(r"^[0-9a-f]{64}$")
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_BUNDLE_MEMBER_BYTES = 64 * 1024 * 1024
MAX_BUNDLE_TOTAL_BYTES = 256 * 1024 * 1024
MAX_MANIFEST_BYTES = 1024 * 1024
CHUNK_BYTES = 1024 * 1024

# The registry index is served from GitHub Pages and its bundles from GitHub
# Releases, whose asset downloads redirect to GitHub's asset CDN.
APPROVED_DOWNLOAD_HOSTS = frozenset({
    "horizon-rust.github.io",
    "github.com",
    "release-assets.githubusercontent.com",
    "objects.githubusercontent.com",
})


def _validate_download_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or host not in APPROVED_DOWNLOAD_HOSTS:
        raise ValueError(f"Refusing unapproved download URL: {url}")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError(f"Refusing download URL with credentials: {url}")
    if parsed.port is not None and parsed.port != 443:
        raise ValueError(f"Refusing download URL with non-standard port: {url}")
    return url


def fetch_bytes(url: str, max_bytes: int = MAX_FILE_BYTES) -> bytes:
    _validate_download_url(url)
    with open_url(
        url,
        timeout=180,
        accept="application/json, application/octet-stream",
    ) as response:
        _validate_download_url(response.geturl())
        length = response.headers.get("Content-Length")
        if length and int(length) > max_bytes:
            raise ValueError(f"Download exceeds the {max_bytes}-byte safety limit: {url}")
        data = response.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise ValueError(f"Download exceeds the {max_bytes}-byte safety limit: {url}")
        return data


def fetch_json(url: str) -> dict:
    try:
        value = json.loads(fetch_bytes(url, max_bytes=MAX_FILE_BYTES))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"Invalid JSON from {url}: {error}") from error
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object from {url}")
    return value


def choose_versions(index: dict, ids: tuple[str, ...], game: str) -> tuple[list[dict], list[dict]]:
    if index.get("schema") != 1:
        raise ValueError("Registry index has an unsupported schema.")
    projects = index.get("projects")
    if not isinstance(projects, list) or not all(isinstance(project, dict) for project in projects):
        raise ValueError("Registry index has no valid 'projects' array.")
    by_id = {project.get("id"): project for project in projects}
    revoked = index.get("revoked", [])
    if not isinstance(revoked, list):
        raise ValueError("Registry revoked list must be a list.")
    revoked_ids = set()
    revoked_digests = set()
    for item in revoked:
        if isinstance(item, str):
            revoked_ids.add(item)
        elif isinstance(item, dict):
            if item.get("sha256"):
                revoked_digests.add(item["sha256"])
            else:
                revoked_ids.add(item.get("id"))

    selected: list[dict] = []
    skipped: list[dict] = []
    for mod_id in ids:
        project = by_id.get(mod_id)
        if not project or project.get("kind") != "native-mod":
            raise ValueError(f"Registry mod {mod_id!r} is missing or is not a native mod.")
        if mod_id in revoked_ids:
            skipped.append({"id": mod_id, "reason": "revoked by the Horizon registry"})
            continue
        versions = [version for version in project.get("versions", [])
                    if isinstance(version, dict) and isinstance(version.get("file"), dict)]
        matching = [version for version in versions if version.get("game") == game]
        if not matching:
            games = sorted({str(version.get("game")) for version in versions})
            skipped.append({
                "id": mod_id,
                "reason": f"targets game {games!r}, not {game}",
            })
            continue
        version = max(matching, key=lambda item: str(item.get("published", "")))
        number = version.get("version")
        if not isinstance(number, str) or not number:
            raise ValueError(f"{mod_id}: registry entry has no version.")
        file = version["file"]
        digest = file.get("sha256")
        if not isinstance(digest, str) or not SHA256.fullmatch(digest):
            raise ValueError(f"{mod_id}: registry SHA-256 is missing or malformed.")
        if digest in revoked_digests:
            skipped.append({"id": mod_id, "version": number,
                            "reason": "revoked by the Horizon registry"})
            continue
        name = file.get("name")
        if not isinstance(name, str) or not name.endswith(".hmod") or pathlib.PurePosixPath(name).name != name:
            raise ValueError(f"{mod_id}: invalid .hmod filename in registry.")
        size = file.get("size")
        if not isinstance(size, int) or size <= 0 or size > MAX_FILE_BYTES:
            raise ValueError(f"{mod_id}: invalid or oversized registry file.")
        url = file.get("url")
        if not isinstance(url, str):
            raise ValueError(f"{mod_id}: registry entry has no download URL.")
        _validate_download_url(url)
        selected.append({
            "id": mod_id,
            "version": number,
            "game": game,
            "published": version.get("published", ""),
            "file": name,
            "url": url,
            "size": size,
            "sha256": digest,
        })
    return selected, skipped


def validate_bundle(data: bytes, expected: dict) -> None:
    """Validate a downloaded .hmod source bundle with the shared path policy."""
    mod_id = expected["id"]
    if len(data) > MAX_FILE_BYTES:
        raise ValueError(f"{mod_id}: archive exceeds the {MAX_FILE_BYTES}-byte safety limit.")
    if expected.get("size") is not None and len(data) != expected["size"]:
        raise ValueError(
            f"{mod_id}: file size mismatch; expected {expected['size']}, got {len(data)}."
        )
    actual = hashlib.sha256(data).hexdigest()
    if actual != expected["sha256"]:
        raise ValueError(
            f"{mod_id}: SHA-256 mismatch; expected {expected['sha256']}, got {actual}."
        )

    stream = io.BytesIO(data)
    try:
        preflight_zip_stream(stream, f"{mod_id}.hmod")
        stream.seek(0)
        with zipfile.ZipFile(stream) as archive:
            _, names = validate_zip_archive(archive)
            infos = archive.infolist()
            if len(infos) != len(names):
                raise ValueError(f"{mod_id}: ZIP entries changed during validation.")
            members = dict(zip(names, infos))

            def is_directory(info: zipfile.ZipInfo) -> bool:
                return info.is_dir() or info.filename.replace(chr(92), "/").endswith("/")

            manifests = [
                name for name, info in members.items()
                if not is_directory(info) and name == "horizon-mod.toml"
            ]
            if len(manifests) != 1:
                raise ValueError(f"{mod_id}: expected one root horizon-mod.toml.")
            manifest_name = manifests[0]

            total_declared = 0
            for name, info in members.items():
                if is_directory(info):
                    continue
                if info.file_size < 0 or info.file_size > MAX_BUNDLE_MEMBER_BYTES:
                    raise ValueError(
                        f"{mod_id}: ZIP member exceeds the uncompressed size limit: {name}"
                    )
                total_declared += info.file_size
                if total_declared > MAX_BUNDLE_TOTAL_BYTES:
                    raise ValueError(
                        f"{mod_id}: bundle exceeds the total uncompressed size limit "
                        f"({MAX_BUNDLE_TOTAL_BYTES} bytes)."
                    )
                if name == manifest_name and info.file_size > MAX_MANIFEST_BYTES:
                    raise ValueError(f"{mod_id}: metadata file exceeds its size limit: {name}")

            manifest_bytes = bytearray()
            total_actual = 0
            for name, info in members.items():
                if is_directory(info):
                    continue
                member_bytes = 0
                with archive.open(info) as member:
                    while True:
                        chunk = member.read(CHUNK_BYTES)
                        if not chunk:
                            break
                        member_bytes += len(chunk)
                        total_actual += len(chunk)
                        if member_bytes > MAX_BUNDLE_MEMBER_BYTES:
                            raise ValueError(
                                f"{mod_id}: ZIP member expanded beyond the size limit: {name}"
                            )
                        if total_actual > MAX_BUNDLE_TOTAL_BYTES:
                            raise ValueError(
                                f"{mod_id}: bundle expanded beyond the total size limit "
                                f"({MAX_BUNDLE_TOTAL_BYTES} bytes)."
                            )
                        if name == manifest_name:
                            manifest_bytes.extend(chunk)
                if member_bytes != info.file_size:
                    raise ValueError(
                        f"{mod_id}: ZIP member size does not match its declaration: {name}"
                    )

            try:
                manifest = tomllib.loads(manifest_bytes.decode("utf-8"))
            except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
                raise ValueError(f"{mod_id}: invalid horizon-mod.toml: {error}") from error
            native = manifest.get("native") if isinstance(manifest, dict) else None
            if (
                not isinstance(manifest, dict)
                or manifest.get("id") != expected["id"]
                or manifest.get("version") != expected["version"]
                or not isinstance(native, dict)
                or native.get("game") != expected["game"]
            ):
                raise ValueError(f"{mod_id}: archive manifest does not match registry metadata.")
    except zipfile.BadZipFile as error:
        raise ValueError(f"{mod_id}: invalid ZIP archive: {error}") from error


def download_registry_mods(output: pathlib.Path, report_path: pathlib.Path,
                           ids: tuple[str, ...], game: str, horizon_commit: str,
                           index_url: str = INDEX_URL) -> dict:
    index = fetch_json(index_url)
    selected, skipped = choose_versions(index, ids, game)

    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="horizon-registry-mods-", dir=output.parent) as temp:
        staging = pathlib.Path(temp)
        downloaded = []
        for item in selected:
            data = fetch_bytes(item["url"], max_bytes=MAX_FILE_BYTES)
            validate_bundle(data, item)
            (staging / item["file"]).write_bytes(data)
            downloaded.append({
                "id": item["id"],
                "version": item["version"],
                "game": item["game"],
                "file": item["file"],
                "size": len(data),
                "sha256": item["sha256"],
                "url": item["url"],
            })
        if not downloaded:
            raise ValueError("No compatible registry native mods remain; refusing to publish a core-only build.")
        promote_directory(staging, output)

    result = {
        "schema": 1,
        "source": "Horizon official mod registry",
        "registry_generated_at": index.get("generated", ""),
        "horizon_commit": horizon_commit,
        "game": game,
        "selected": downloaded,
        "skipped": skipped,
    }
    write_report_atomically(report_path, json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps({
        "horizon_commit": horizon_commit,
        "selected": [{"id": item["id"], "version": item["version"]} for item in downloaded],
        "skipped": skipped,
        "report": str(report_path),
    }, indent=2))
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ids", default=",".join(DEFAULT_IDS))
    parser.add_argument("--game", default="26.3")
    parser.add_argument("--horizon-commit", required=True)
    parser.add_argument("--output", type=pathlib.Path, required=True)
    parser.add_argument("--report", type=pathlib.Path, required=True)
    args = parser.parse_args()
    ids = tuple(part.strip() for part in args.ids.split(",") if part.strip())
    if not ids or len(set(ids)) != len(ids):
        raise SystemExit("--ids must contain unique, non-empty registry project IDs.")
    try:
        download_registry_mods(args.output, args.report, ids, args.game, args.horizon_commit)
    except Exception as error:
        raise SystemExit(f"Registry mod preparation failed closed: {error}") from error


if __name__ == "__main__":
    main()
