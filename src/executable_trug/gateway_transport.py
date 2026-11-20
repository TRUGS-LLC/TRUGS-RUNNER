"""One bounded wire-v1 frame per socket operation."""

import time

from .gateway_protocol import DEFAULT_LIMITS, GatewayDecoder, GatewayProtocolError


# AGENT developer SHALL DEFINE RECORD frame_reader.
class FrameReader:
    def __init__(self, limits):
        self.decoder = GatewayDecoder(limits=limits)
        self.header = bytearray()
        self.remaining = 4

    # AGENT developer SHALL IMPLEMENT FUNCTION feed.
    def feed(self, chunk):
        if not chunk:
            self.decoder.finish()
            raise GatewayProtocolError("gateway_eof")
        messages = self.decoder.feed(chunk)
        self.remaining -= len(chunk)
        if len(self.header) < 4:
            self.header.extend(chunk)
            if len(self.header) == 4:
                self.remaining = int.from_bytes(self.header, "big")
        if messages:
            self.decoder.finish()
            return messages[0]


# AGENT developer SHALL IMPLEMENT FUNCTION receive_frame.
def receive_frame(connection, *, limits=DEFAULT_LIMITS, deadline=None):
    frame = FrameReader(limits)
    try:
        while frame.remaining:
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("gateway_client_deadline")
                connection.settimeout(remaining)
            result = frame.feed(connection.recv(min(65536, frame.remaining)))
            if result is not None:
                return result
    except OSError:
        frame.decoder.finish()
        raise


# AGENT developer SHALL IMPLEMENT FUNCTION read_frame.
async def read_frame(reader, *, limits=DEFAULT_LIMITS):
    frame = FrameReader(limits)
    while frame.remaining:
        result = frame.feed(await reader.read(min(65536, frame.remaining)))
        if result is not None:
            return result


# AGENT developer SHALL IMPLEMENT FUNCTION message.
def message(kind, **fields):
    return {"gateway_protocol_version": 1, "kind": kind, **fields}
