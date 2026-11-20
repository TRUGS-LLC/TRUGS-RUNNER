# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Record that the character at the cursor is not R.

AGENT developer SHALL IMPLEMENT FUNCTION record_not_r.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _receipt import write_receipt

write_receipt("record_not_r")
