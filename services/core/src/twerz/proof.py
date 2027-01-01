"""Private upload quarantine. Static PNG and scanned PDF, raster previews only."""

import os
import socket
import struct
import subprocess
import sys
import tempfile
import zlib
from collections.abc import Callable
from pathlib import Path
from threading import BoundedSemaphore

from fastapi import HTTPException, Request

LIMIT = 2 * 1024 * 1024
Scanner = Callable[[bytes], bool]


def local_scan(data: bytes) -> bool:
    """ClamAV INSTREAM on loopback. Accept only an explicit clean verdict."""
    with socket.create_connection(("127.0.0.1", 3310), timeout=5) as sock:
        sock.sendall(b"zINSTREAM\0" + struct.pack(">I", len(data)) + data + bytes(4))
        with sock.makefile("rb") as stream:
            result = bytearray()
            while len(result) < 256:
                byte = stream.read(1)
                if not byte or byte == b"\0":
                    break
                result.extend(byte)
            if byte != b"\0" or not result.endswith((b" OK", b" FOUND")):
                raise OSError("No verdict")
            return result == b"stream: OK"


def valid_png(data: bytes) -> bool:
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return False
    pos = 8
    stride = height = 0
    compressed = bytearray()
    while pos + 12 <= len(data):
        size, kind = struct.unpack_from(">I4s", data, pos)
        end = pos + 8 + size
        if end + 4 > len(data) or zlib.crc32(data[pos + 4 : end]) != int.from_bytes(
            data[end : end + 4]
        ):
            return False
        chunk = data[pos + 8 : end]
        if pos == 8:
            if kind != b"IHDR" or size != 13:
                return False
            width, height, bits, color, method, filters, interlace = struct.unpack(
                ">IIBBBBB", chunk
            )
            channels = {0: 1, 2: 3, 4: 2, 6: 4}.get(color)
            if (
                not channels
                or bits != 8
                or method
                or filters
                or interlace
                or not (
                    0 < width <= 4096
                    and 0 < height <= 4096
                    and width * height <= 6000000
                )
            ):
                return False
            stride = width * channels + 1
        elif kind == b"IDAT":
            compressed.extend(chunk)
        elif kind == b"IEND" and not size and end + 4 == len(data):
            decoder = zlib.decompressobj()
            try:
                pixels = decoder.decompress(compressed, stride * height + 1)
            except zlib.error:
                return False
            return (
                decoder.eof
                and not decoder.unused_data
                and len(pixels) == stride * height
                and max(pixels[::stride]) <= 4
            )
        elif kind not in (b"pHYs", b"sRGB", b"gAMA", b"cHRM") or size > 32:
            return False
        pos = end + 4
    return False


async def quarantine(request: Request) -> bytes:
    with tempfile.TemporaryFile() as file:
        async for chunk in request.stream():
            if file.tell() + len(chunk) > LIMIT:
                raise HTTPException(413, "Maximum 2 MiB")
            file.write(chunk)
        file.seek(0)
        data = file.read()
    if request.headers.get("content-type") == "application/pdf" and data.startswith(
        b"%PDF-"
    ):
        return data
    if request.headers.get("content-type") != "image/png" or not valid_png(data):
        raise HTTPException(415, "Use a static 8-bit PNG or scanned PDF")
    return data


def check(data: bytes, scan: Scanner) -> None:
    try:
        clean = scan(data)
    except OSError:
        raise HTTPException(503, "Scanner unavailable. Proof blocked.") from None
    if clean is not True:
        raise HTTPException(422, "Scan rejected this file")


workers = BoundedSemaphore(2)


def page(data: bytes, number: int = 1) -> tuple[bytes, int]:
    if not data.startswith(b"%PDF-"):
        if number != 1:
            raise HTTPException(404, "No such page")
        return data, 1
    if not workers.acquire(False):
        raise HTTPException(429, "Preview busy. Retry shortly.")
    try:
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                str(Path(__file__).with_name("pdf_page.py")),
                str(number),
            ],
            env={
                k: os.environ[k]
                for k in ("SystemRoot", "WINDIR", "SYSTEMROOT", "TEMP", "TMP")
                if k in os.environ
            },
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=10,
        ).stdout
        if not result or not 1 <= number <= result[0] <= 6 or not valid_png(result[1:]):
            raise ValueError
        return result[1:], result[0]
    except (OSError, ValueError, subprocess.SubprocessError):
        raise HTTPException(
            422,
            "Cannot safely render this page. Use a plain PDF of up to six pages or a PNG.",
        ) from None
    finally:
        workers.release()
