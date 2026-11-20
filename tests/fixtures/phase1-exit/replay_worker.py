# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Offline worker consumes already verified immutable bytes, without reopening paths."""

import base64
import json
import sys

packet = json.loads(base64.b64decode(sys.argv[1], validate=True))
prompt = sys.stdin.buffer.read()
if prompt != base64.b64decode(packet["prompt"], validate=True):
    print("retained prompt mismatch", file=sys.stderr)
    raise SystemExit(91)
sys.stdout.buffer.write(base64.b64decode(packet["stdout"], validate=True))
sys.stderr.buffer.write(base64.b64decode(packet["stderr"], validate=True))
raise SystemExit(packet["exit_code"])
