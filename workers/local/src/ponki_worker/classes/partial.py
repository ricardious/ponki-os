"""Read a recording's transcript without downloading the video (ADR-0033).

An MP4 carries an index (``moov``) that says where each track is. Reading the index and the
few pieces of the subtitle track takes some MiB instead of the hundreds the video weighs, and
the index alone tells whether there is a transcript at all. The pieces go to their original
offsets in a sparse file, so ffmpeg reads it exactly as it would read the whole recording.
"""

import os
import struct
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from itertools import pairwise
from pathlib import Path
from urllib.parse import quote

import httpx

from ponki_worker.classes.drive import REMOTE, DriveFile, Rclone
from ponki_worker.errors import ConfigurationError

MAX_INDEX = 64 << 20
MAX_TEXT = 64 << 20
MAX_BOXES = 64
START_TIMEOUT = 20
READ_TIMEOUT = 120
_CONTAINERS = (b"mdia", b"minf", b"stbl")
_TEXT = (b"sbtl", b"text", b"subt")

Read = Callable[[int, int], bytes]  # (offset, length)


class PartialUnavailableError(ConfigurationError):
    """This file cannot be read by pieces; downloading it whole may still work."""


class NoTranscriptError(ConfigurationError):
    def __init__(self) -> None:
        super().__init__(
            "this recording has no Google transcript (transcription was off in the class)"
        )


def _boxes(data: bytes, start: int, end: int) -> Iterator[tuple[bytes, int, int]]:
    while start + 8 <= end:
        size, kind = struct.unpack_from(">I4s", data, start)
        header = 8
        if size == 1 and start + 16 <= end:
            size, header = struct.unpack_from(">Q", data, start + 8)[0], 16
        if size < header or start + size > end:
            raise PartialUnavailableError("the recording's index is damaged")
        yield kind, start + header, start + size
        start += size


def _child(data: bytes, start: int, end: int, *path: bytes) -> tuple[int, int] | None:
    for name in path:
        found = next(((a, b) for k, a, b in _boxes(data, start, end) if k == name), None)
        if found is None:
            return None
        start, end = found
    return start, end


def _offsets(data: bytes, start: int, end: int) -> list[int]:
    for name, code, width in ((b"stco", "I", 4), (b"co64", "Q", 8)):
        if box := _child(data, start, end, *_CONTAINERS, name):
            at, stop = box
            count = struct.unpack_from(">I", data, at + 4)[0]
            if at + 8 + count * width > stop:
                raise PartialUnavailableError("the recording's index is damaged")
            return list(struct.unpack_from(f">{count}{code}", data, at + 8))
    return []


def _index(read: Read, size: int) -> tuple[int, bytes]:
    position = 0
    for _ in range(MAX_BOXES):
        if position + 16 > size:
            break
        head = read(position, 16)
        length, kind = struct.unpack_from(">I4s", head)
        if length == 1:
            length = struct.unpack_from(">Q", head, 8)[0]
        elif length == 0:
            length = size - position
        if length < 8 or position + length > size:
            break
        if kind == b"moov":
            if length > MAX_INDEX:
                break
            return position, read(position, length)
        position += length
    raise PartialUnavailableError("the recording has no readable index")


def pieces(read: Read, size: int) -> list[tuple[int, bytes]]:
    """Everything ffmpeg needs for the first subtitle track, with its offset."""
    try:
        return _pieces(read, size)
    except struct.error:
        raise PartialUnavailableError("the recording's index is damaged") from None


def _pieces(read: Read, size: int) -> list[tuple[int, bytes]]:
    at, moov = _index(read, size)
    body = next(((a, b) for k, a, b in _boxes(moov, 0, len(moov)) if k == b"moov"), (0, 0))
    wanted: list[int] | None = None
    limits = {at, size}
    for kind, start, end in _boxes(moov, *body):
        if kind != b"trak":
            continue
        offsets = _offsets(moov, start, end)
        limits.update(offsets)
        handler = _child(moov, start, end, b"mdia", b"hdlr")
        if wanted is None and handler and moov[handler[0] + 8 : handler[0] + 12] in _TEXT:
            wanted = offsets
    if not wanted:
        raise NoTranscriptError
    # A chunk ends, at most, where the next chunk of any track or the index begins.
    ordered = sorted(limits)
    following = dict(pairwise(ordered))
    ranges = [(o, following.get(o, size) - o) for o in sorted(set(wanted))]
    if any(o >= size for o, _ in ranges) or sum(n for _, n in ranges) > MAX_TEXT:
        raise PartialUnavailableError("the transcript is spread over the whole recording")
    header = (0, read(0, min(at, 4096)))
    return [header, *((o, read(o, n)) for o, n in ranges), (at, moov)]


def rebuild(parts: list[tuple[int, bytes]], size: int, target: Path) -> None:
    with target.open("wb") as file:
        os.chmod(target, 0o600)
        file.truncate(size)  # sparse: the video itself takes no space
        for offset, data in parts:
            file.seek(offset)
            file.write(data)


class DriveReader:
    def __init__(self, client: httpx.Client) -> None:
        self._client = client

    def reader(self, item: DriveFile) -> Read:
        url = "/" + quote(item.name, safe="")

        def read(offset: int, length: int) -> bytes:
            last = offset + length - 1
            try:
                with self._client.stream(
                    "GET", url, headers={"Range": f"bytes={offset}-{last}"}
                ) as answer:
                    # Another shared file with the same name would have another size.
                    if (
                        answer.status_code != 206
                        or answer.headers.get("content-range")
                        != f"bytes {offset}-{last}/{item.size}"
                    ):
                        raise PartialUnavailableError("Drive did not give that part of the file")
                    data = answer.read()
            except httpx.HTTPError:
                raise PartialUnavailableError("Drive stopped answering") from None
            if len(data) != length:
                raise PartialUnavailableError("Drive sent an incomplete part")
            return data

        return read


@contextmanager
def open_drive(rclone: Rclone) -> Iterator[DriveReader]:
    """rclone answers byte ranges on a private Unix socket, never on a network port."""
    rclone.check()
    with tempfile.TemporaryDirectory(prefix="ponki-drive-") as folder:  # 0700
        socket = Path(folder) / "s"
        command = [
            rclone.binary, "serve", "http", f"{REMOTE}:", "--drive-shared-with-me", "--read-only",
            "--addr", f"unix://{socket}", "--config", str(rclone.config), "--log-level", "ERROR",
        ]  # fmt: skip
        try:
            server = subprocess.Popen(  # noqa: S603 - fixed arguments, no shell
                command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
        except OSError:
            raise ConfigurationError(
                "rclone not found; install it: sudo dnf install rclone"
            ) from None
        try:
            deadline = time.monotonic() + START_TIMEOUT
            while not socket.exists():
                if server.poll() is not None or time.monotonic() > deadline:
                    raise PartialUnavailableError("this rclone cannot read files by pieces")
                time.sleep(0.05)
            transport = httpx.HTTPTransport(uds=str(socket))
            with httpx.Client(
                transport=transport, base_url="http://drive", timeout=READ_TIMEOUT
            ) as client:
                yield DriveReader(client)
        finally:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
