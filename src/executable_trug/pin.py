# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Pin a graph to the capabilities installed beside it.

A graph names its capabilities, and any pinned data, by path and pins them by
content. Pinning is a separate, deliberate act: editing a capability invalidates the
pin, and the graph is inadmissible until someone re-pins it, which is the point. A path
that is absolute or resolves outside the install root is refused here, as it is at
admission.
"""

from __future__ import annotations

import os
import stat
import tempfile
from pathlib import Path

from .admission import AdmissionError, file_digest, is_pinned, resolve_within
from .identity import IdentityError, parse_rail
from .json_codec import dumps_pretty


# AGENT developer SHALL IMPLEMENT FUNCTION publish_pin.
def _publish_pin(graph_path: Path, source: bytes) -> None:
    """Publish a complete rail; replacement is deliberate for build-time pin."""

    temporary: Path | None = None
    replaced = False
    try:
        mode = stat.S_IMODE(graph_path.stat().st_mode)
        descriptor, name = tempfile.mkstemp(
            prefix=f".{graph_path.name}.", suffix=".tmp", dir=graph_path.parent
        )
        temporary = Path(name)
        with os.fdopen(descriptor, "wb") as output:
            output.write(source)
            output.flush()
            os.fchmod(output.fileno(), mode)
            os.fsync(output.fileno())
        os.replace(temporary, graph_path)
        replaced = True
        directory = os.open(graph_path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    except OSError as exc:
        phase = (
            "replacement visible; durability unknown"
            if replaced
            else "old rail preserved"
        )
        raise PinError(f"pin publication failed ({phase}): {exc}") from exc
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


# AGENT developer SHALL DEFINE RECORD pin_error.
class PinError(Exception):
    """A declared capability could not be pinned."""


# AGENT developer SHALL IMPLEMENT FUNCTION pin_graph.
def pin_graph(graph_path: Path, install_root: Path) -> dict[str, str]:
    """Write the content identity of every pinned node into the graph."""

    graph_path = Path(graph_path)
    install_root = Path(install_root)
    try:
        document = parse_rail(graph_path.read_bytes())
    except (IdentityError, OSError) as exc:
        raise PinError(f"rail {graph_path}: {exc}") from exc
    pinned: dict[str, str] = {}
    for node in document.get("nodes", []):
        if not is_pinned(node):
            continue
        properties = node.setdefault("properties", {})
        path = properties.get("path")
        if not isinstance(path, str) or not path:
            raise PinError(f"capability {node.get('id')!r} declares no path")
        try:
            target = resolve_within(install_root, path)
        except AdmissionError as exc:
            raise PinError(
                f"capability {node.get('id')!r} is not contained: {exc}"
            ) from exc
        if not target.is_file():
            raise PinError(
                f"capability {node.get('id')!r} is not installed at {target}"
            )
        properties["digest"] = file_digest(target)
        pinned[str(node["id"])] = properties["digest"]
    _publish_pin(graph_path, (dumps_pretty(document) + "\n").encode("utf-8"))
    return pinned
