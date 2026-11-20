"""Operator entry point for the separate host gateway."""

from __future__ import annotations

import argparse
import asyncio
import signal
import sys
from pathlib import Path

from .content import json_bytes
from .gateway_config import MAX_CONFIG_BYTES, GatewayConfigError, decode_config
from .gateway_server import GatewayServer


# AGENT developer SHALL IMPLEMENT FUNCTION serve.
async def serve(config, *, _providers=None, _ready=None):
    server = GatewayServer(config, _providers=_providers)
    stopped = asyncio.Event()
    loop = asyncio.get_running_loop()
    for number in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(number, stopped.set)
    try:
        await server.start()
        if _ready is not None:
            _ready(server)
        await stopped.wait()
    finally:
        await server.stop()
        for number in (signal.SIGTERM, signal.SIGINT):
            loop.remove_signal_handler(number)


# AGENT developer SHALL IMPLEMENT FUNCTION main.
def main(argv=None):
    parser = argparse.ArgumentParser(description="Start the host model gateway.")
    parser.add_argument("--config", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if not args.config.is_absolute():
            raise GatewayConfigError("gateway_config_path_not_absolute")
        with args.config.open("rb") as source:
            config = decode_config(source.read(MAX_CONFIG_BYTES + 1))
        asyncio.run(
            serve(
                config,
                _ready=lambda server: print(
                    json_bytes(
                        {"event": "ready", "instance": server.instance_id}
                    ).decode("utf-8"),
                    flush=True,
                ),
            )
        )
    except (OSError, ValueError) as exc:
        code = (
            exc.code if isinstance(exc, GatewayConfigError) else "gateway_start_failed"
        )
        print(code, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
