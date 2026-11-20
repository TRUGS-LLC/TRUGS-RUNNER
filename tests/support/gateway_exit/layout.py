"""Capture original modes and bytes; replay a temporary, relocated evidence tree."""

import hashlib
import json
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path

LAYOUT = "evidence-layout.json"
MAX_FILE = 64 * 1024 * 1024
MAX_TOTAL = 256 * 1024 * 1024
MAX_ENTRIES = 20000


# AGENT developer SHALL IMPLEMENT FUNCTION require.
def require(condition, message):
    if not condition:
        raise ValueError(message)


# AGENT developer SHALL IMPLEMENT FUNCTION read_bytes.
def read_bytes(path, limit=MAX_FILE):
    require(stat.S_ISREG(path.lstat().st_mode), "regular evidence file required")
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    require(len(raw) <= limit, "evidence file limit")
    return raw


# AGENT developer SHALL IMPLEMENT FUNCTION digest.
def digest(raw):
    return hashlib.sha256(raw).hexdigest()


# AGENT developer SHALL IMPLEMENT FUNCTION inventory.
def inventory(directory, *, include_layout=False):
    directory = Path(directory)
    rows, total = [], 0
    pending = [directory]
    while pending:
        path = pending.pop()
        relative = path.relative_to(directory).as_posix()
        if relative == LAYOUT and not include_layout:
            continue
        info = path.lstat()
        row = {"path": relative, "mode": stat.S_IMODE(info.st_mode)}
        if stat.S_ISDIR(info.st_mode):
            row["kind"] = "directory"
            pending.extend(sorted(path.iterdir(), reverse=True))
        else:
            require(stat.S_ISREG(info.st_mode), "regular evidence entry required")
            raw = read_bytes(path)
            total += len(raw)
            require(total <= MAX_TOTAL, "evidence total limit")
            row.update(kind="file", bytes=len(raw), sha256=digest(raw))
        rows.append(row)
        require(len(rows) <= MAX_ENTRIES, "evidence entry limit")
    return rows


# AGENT developer SHALL IMPLEMENT FUNCTION validate_entries.
def validate_entries(entries):
    require(
        isinstance(entries, list) and 0 < len(entries) <= MAX_ENTRIES, "layout entries"
    )
    seen, total = {}, 0
    for row in entries:
        name = row["path"]
        path = Path(name)
        require(
            isinstance(name, str)
            and name == path.as_posix()
            and not path.is_absolute()
            and ".." not in path.parts
            and "\\" not in name
            and "\x00" not in name,
            "relative evidence path",
        )
        require(name not in seen, "distinct layout entries")
        require(type(row["mode"]) is int and 0 <= row["mode"] <= 0o777, "layout mode")
        kind = row["kind"]
        fields = {"path", "mode", "kind"}
        if kind == "file":
            fields |= {"bytes", "sha256"}
            require(
                type(row["bytes"]) is int and 0 <= row["bytes"] <= MAX_FILE,
                "layout file limit",
            )
            require(
                len(row["sha256"]) == 64
                and all(c in "0123456789abcdef" for c in row["sha256"]),
                "layout digest",
            )
            total += row["bytes"]
        else:
            require(kind == "directory", "layout kind")
        require(set(row) == fields, "layout fields")
        if name == ".":
            require(not seen and kind == "directory", "layout root")
        else:
            require(seen.get(path.parent.as_posix()) == "directory", "layout parent")
        seen[name] = kind
    require(entries[0]["path"] == "." and total <= MAX_TOTAL, "layout root and total")


# AGENT developer SHALL IMPLEMENT FUNCTION capture.
def capture(directory):
    entries = inventory(directory)
    validate_entries(entries)
    with (Path(directory) / LAYOUT).open("x") as stream:
        json.dump({"version": 1, "entries": entries}, stream, indent=2)
        stream.write("\n")
    return entries


# AGENT developer SHALL IMPLEMENT FUNCTION make_writable.
def make_writable(directory):
    directory = Path(directory)
    if not directory.exists():
        return
    directory.chmod(0o700)
    for path in directory.iterdir():
        if path.is_dir() and not path.is_symlink():
            make_writable(path)
        elif not path.is_symlink():
            path.chmod(0o600)


# AGENT developer SHALL IMPLEMENT FUNCTION materialize.
def materialize(source, target):
    source, target = Path(source), Path(target)
    layout = json.loads(read_bytes(source / LAYOUT))
    require(
        set(layout) == {"version", "entries"} and layout["version"] == 1,
        "layout version",
    )
    entries = layout["entries"]
    validate_entries(entries)
    expected_files = {r["path"] for r in entries if r["kind"] == "file"}
    actual = inventory(source, include_layout=True)
    require(
        {r["path"] for r in actual if r["kind"] == "file"} == expected_files | {LAYOUT},
        "retained file inventory",
    )
    require(
        {r["path"] for r in actual} <= {r["path"] for r in entries} | {LAYOUT},
        "retained directory inventory",
    )
    target.mkdir(mode=0o700)
    for row in entries:
        destination = target / row["path"]
        if row["kind"] == "directory":
            destination.mkdir(mode=0o700, exist_ok=True)
        else:
            raw = read_bytes(source / row["path"])
            require(
                len(raw) == row["bytes"] and digest(raw) == row["sha256"],
                "retained file bytes",
            )
            destination.write_bytes(raw)
    for row in reversed(entries):
        (target / row["path"]).chmod(row["mode"])
    require(inventory(target) == entries, "materialized inventory")
    return entries


# AGENT developer SHALL IMPLEMENT FUNCTION restored.
@contextmanager
def restored(source):
    with tempfile.TemporaryDirectory(prefix="gateway-replay-") as temporary:
        target = Path(temporary) / "evidence"
        try:
            materialize(source, target)
            yield target
        finally:
            make_writable(Path(temporary))
