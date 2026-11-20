# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0
"""Copy the exact image checkout into a disposable Docker-volume filesystem."""

import os
import shutil
import sys
from pathlib import Path


# AGENT developer SHALL IMPLEMENT FUNCTION main.
def main():
    source = Path("/opt/checkout")
    target = Path("/work/checkout")
    shutil.copytree(source, target)
    os.chdir(target)
    os.environ.update(
        HOME="/work/home",
        XDG_DATA_HOME="/work/data",
        TMPDIR="/work/tmp",
        PYTHONPATH=str(target / "src"),
        TRUGS_CONTAINER_CHECK="1",
    )
    for directory in ("home", "data", "tmp"):
        (Path("/work") / directory).mkdir(mode=0o700)
    # Qualify the actual volume used for record/store tests, not just tmpfs.
    from executable_trug.storage import (
        fsync_directory,
        open_root_directory,
        rename_noreplace,
    )

    root = Path("/work")
    (root / "qualification-source").write_bytes(b"no-replace")
    fd = open_root_directory(str(root))
    try:
        rename_noreplace("qualification-source", fd, "qualification-destination", fd)
        fsync_directory(fd)
    finally:
        os.close(fd)
    print(
        "storage qualification: no-replace rename and directory fsync; uid="
        + str(os.getuid()),
        flush=True,
    )
    os.execvp(sys.argv[1], sys.argv[1:])


if __name__ == "__main__":
    main()
