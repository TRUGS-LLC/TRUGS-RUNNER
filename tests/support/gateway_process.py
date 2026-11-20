"""Test-only separate daemon bootstrap; rows arrive over inherited stdin."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from support.scripted_gateway_provider import ScriptedGatewayProvider

from executable_trug.gateway import serve
from executable_trug.gateway_config import decode_config
from executable_trug.json_codec import loads


# AGENT developer SHALL IMPLEMENT FUNCTION main.
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True, type=Path)
    args = parser.parse_args()
    payload = loads(sys.stdin.buffer.readline().decode())
    provider = ScriptedGatewayProvider(payload["rows"], sys.stdout.buffer)
    config = decode_config(args.config.read_bytes())
    asyncio.run(
        serve(
            config,
            _providers={"local-vllm": provider},
            _ready=lambda server: provider.emit(
                {"event": "ready", "instance": server.instance_id}
            ),
        )
    )


if __name__ == "__main__":
    main()
