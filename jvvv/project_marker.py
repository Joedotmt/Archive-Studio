"""On-disk identification for archived projects."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from uuid import UUID

from .content_hash import new_hasher


MAX_MARKER_BYTES = 16 * 1024


def marker_filename(project_name):
    name = project_name + ".jvvv-project.json"
    return name if len(name.encode("utf-8", errors="surrogatepass")) <= 255 else "JVVV Project.json"


def is_marker_filename(name):
    folded = name.casefold()
    return folded.endswith(".jvvv-project.json") or folded in {"jvvv-project.json", "jvvv project.json"}


def marker_bytes(name, project_id):
    fields = {"schema_version": 2, "project_name": name, "archived_by": "JVVV"}
    if project_id:
        fields["project_id"] = project_id
    return (json.dumps(fields, indent=2) + "\n").encode("utf-8")


def marker_identity(data):
    if len(data) > MAX_MARKER_BYTES:
        return None
    try:
        value = json.loads(data)
        if not isinstance(value, dict) or value.get("archived_by") != "JVVV":
            return None
        version = value.get("schema_version")
        name = value.get("project_name")
        if type(version) is not int or version not in (1, 2) or not isinstance(name, str) or not name.strip():
            return None
        if "project_id" in value:
            return UUID(value["project_id"]).hex, name
        # Standalone archives can have a marker without a shared project UUID.
        return "marker-" + hashlib.sha256(data).hexdigest(), name
    except (ValueError, TypeError, AttributeError, RecursionError):
        return None


def catalogued_markers(db, volumes):
    markers = {v["id"]: json.loads(v["project_markers"] or "{}") for v in volumes}
    # Older scans stored file hashes. Recognize known current-format markers
    # by their exact bytes even when the archive disks are disconnected.
    older = {v["id"] for v in volumes if v["project_markers"] is None and v["last_scan_at"]}
    if older:
        for project in db.archive_records.list_projects():
            name, identifier = Path(project["source"]).name, project["id"]
            hasher = new_hasher(project["algorithm"])
            hasher.update(marker_bytes(name, identifier))
            for volume_id, path in db.connection.execute(
                "SELECT volume_id,relative_path FROM files WHERE name=? COLLATE NOCASE "
                "AND content_hash_algorithm=? AND content_hash=? AND missing=0",
                (marker_filename(name), project["algorithm"], hasher.digest()),
            ):
                if volume_id in older:
                    markers[volume_id][path] = (identifier, name)
    return markers


def index_previous_scan(db, volume, connected_path, check_cancelled):
    """Read only marker candidates from an older scan, verifying their saved hashes."""
    if db.read_only or volume["project_markers"] is not None or not volume["last_scan_at"]:
        return
    root = Path(connected_path)
    markers = {}
    candidates = db.connection.execute(
        "SELECT relative_path,name,content_hash,content_hash_algorithm FROM files "
        "WHERE volume_id=? AND extension COLLATE NOCASE IN ('.json','json') "
        "AND missing=0 AND size_bytes<=? AND content_hash IS NOT NULL", (volume["id"], MAX_MARKER_BYTES),
    )
    for relative, name, digest, algorithm in candidates:
        check_cancelled()
        if not is_marker_filename(name):
            continue
        path = root / relative
        if not path.is_relative_to(root) or ".." in path.parts or path.name != name:
            continue
        try:
            if not path.resolve(strict=True).is_relative_to(root.resolve(strict=True)) or not path.is_file():
                continue
            with path.open("rb") as stream:
                data = stream.read(MAX_MARKER_BYTES + 1)
        except OSError:
            return  # Keep the older scan eligible when the volume reconnects.
        hasher = new_hasher(algorithm)
        hasher.update(data)
        if hasher.digest() == digest and (identity := marker_identity(data)) is not None:
            markers[relative] = identity
    check_cancelled()
    with db.transaction():
        db.set_project_markers(volume["id"], markers)
