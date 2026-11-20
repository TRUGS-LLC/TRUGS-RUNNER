"""Bounded stdout framing for evidence that outlives a disposable container."""

import base64
import json
import shutil
import tempfile
from pathlib import Path

from .layout import (
    MAX_TOTAL,
    digest,
    inventory,
    make_writable,
    read_bytes,
    require,
    validate_entries,
)

MAGIC = b"TRUGS-GATEWAY-EVIDENCE 1 "
END = b"\nTRUGS-GATEWAY-EVIDENCE-END\n"
MAX_BUNDLE = 384 * 1024 * 1024
MAX_LOG = 512 * 1024 * 1024


# AGENT developer SHALL IMPLEMENT FUNCTION emit.
def emit(directory, stream):
    rows = inventory(directory, include_layout=True)
    value = {
        "version": 1,
        "inventory": rows,
        "files": {
            row["path"]: base64.b64encode(
                read_bytes(Path(directory) / row["path"])
            ).decode("ascii")
            for row in rows
            if row["kind"] == "file"
        },
    }
    raw = json.dumps(value, separators=(",", ":")).encode("ascii")
    require(len(raw) <= MAX_BUNDLE, "bundle length limit")
    stream.write(MAGIC + str(len(raw)).encode() + b" " + digest(raw).encode() + b"\n")
    stream.write(raw)
    stream.write(END)
    stream.flush()
    return {"bytes": len(raw), "sha256": digest(raw)}


# AGENT developer SHALL IMPLEMENT FUNCTION extract.
def extract(log, output, *, verify=None):
    log, output = Path(log), Path(output)
    require(not output.exists(), "fresh output directory required")
    # A regular, bounded log avoids reading an open-ended transport or pipe.
    require(
        log.is_file() and not log.is_symlink() and log.stat().st_size <= MAX_LOG,
        "bounded regular log required",
    )
    log_size = log.stat().st_size
    with log.open("rb") as stream:
        header = None
        while stream.tell() < log_size:
            line = stream.readline(min(4096, log_size - stream.tell()))
            if not line:
                break
            if line.startswith(MAGIC):
                header = line
                break
        require(header is not None and header.endswith(b"\n"), "bundle frame header")
        fields = header[len(MAGIC) :].strip().split(b" ")
        require(len(fields) == 2 and fields[0].isdigit(), "bundle frame fields")
        length = int(fields[0])
        require(0 < length <= MAX_BUNDLE, "bundle frame length limit")
        raw = stream.read(length)
        require(len(raw) == length, "incomplete bundle payload")
        require(digest(raw).encode() == fields[1], "bundle frame digest")
        require(stream.read(len(END)) == END, "bundle frame end")
        require(stream.tell() <= log_size, "bundle exceeds captured log length")
        while stream.tell() < log_size:
            line = stream.readline(min(4096, log_size - stream.tell()))
            if not line:
                break
            require(not line.startswith(MAGIC), "one bundle per log")
    value = json.loads(raw)
    require(
        set(value) == {"version", "inventory", "files"} and value["version"] == 1,
        "bundle version",
    )
    rows = value["inventory"]
    validate_entries(rows)
    require(
        set(value["files"]) == {r["path"] for r in rows if r["kind"] == "file"},
        "bundle exact file inventory",
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix="gateway-extract-", dir=output.parent))
    try:
        total = 0
        for row in rows:
            path = staging / row["path"]
            if row["kind"] == "directory":
                path.mkdir(mode=0o700, exist_ok=True)
            else:
                data = base64.b64decode(value["files"][row["path"]], validate=True)
                total += len(data)
                require(
                    total <= MAX_TOTAL
                    and len(data) == row["bytes"]
                    and digest(data) == row["sha256"],
                    "bundle file identity",
                )
                path.write_bytes(data)
        for row in reversed(rows):
            (staging / row["path"]).chmod(row["mode"])
        require(
            inventory(staging, include_layout=True) == rows,
            "extracted original inventory",
        )
        # Replay verifies all case layouts and records before publication.
        from .replay import replay

        replay_report = replay(staging, verify=verify)
        require(not output.exists(), "fresh output directory required")
        staging.rename(output)
        return {
            "status": replay_report["status"],
            "bytes": length,
            "sha256": digest(raw),
            "inventory": rows,
            "replay": replay_report,
        }
    finally:
        if staging.exists():
            make_writable(staging)
            shutil.rmtree(staging)
