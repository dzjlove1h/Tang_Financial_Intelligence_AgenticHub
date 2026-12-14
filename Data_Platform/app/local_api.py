"""Windows loopback entry point for article data and images."""

import asyncio

from starlette.types import Message, Receive, Scope, Send

from .main import app as api

CHUNK_SIZE = 32 * 1024


async def app(scope: Scope, receive: Receive, send: Send) -> None:
    """Pace JSON and image writes without changing status, headers, ranges or byte lengths."""
    if scope["type"] != "http":
        await api(scope, receive, send)
        return

    pace_response = False

    async def write(message: Message) -> None:
        nonlocal pace_response
        if message["type"] == "http.response.start":
            headers = dict(message.get("headers", ()))
            pace_response = headers.get(b"content-type", b"").startswith(
                (b"application/json", b"image/")
            )
        body = message.get("body", b"")
        if pace_response and message["type"] == "http.response.body" and len(body) > CHUNK_SIZE:
            for offset in range(0, len(body), CHUNK_SIZE):
                end = offset + CHUNK_SIZE
                more = end < len(body) or message.get("more_body", False)
                await send(
                    {
                        **message,
                        "body": body[offset:end],
                        "more_body": more,
                    }
                )
                if more:
                    # Yield between writes even at the boundary of two upstream frames.
                    # On Windows a single large write could stall near byte 65,280.
                    await asyncio.sleep(0.001)
        else:
            await send(message)

    await api(scope, receive, write)
