# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Entry point for `python -m executable_trug`."""

import sys

from .cli import main

sys.exit(main())
