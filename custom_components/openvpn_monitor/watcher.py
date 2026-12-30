"""Async inotify watcher, independent of Home Assistant."""

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path

from asyncinotify import Inotify, Mask

from .models import Snapshot
from .parser import StatusError, parse_status

WATCH_MASK = (
    Mask.MODIFY
    | Mask.CLOSE_WRITE
    | Mask.CREATE
    | Mask.MOVED_TO
    | Mask.DELETE
    | Mask.MOVED_FROM
    # Permission changes can make an unreadable status file readable again.
    | Mask.ATTRIB
    | Mask.DELETE_SELF
    | Mask.MOVE_SELF
)


def check_directory_watch(path: Path) -> None:
    """Verify the actual inotify watch can be opened, then close it immediately."""
    with Inotify() as watcher:
        watcher.add_watch(path.parent, WATCH_MASK | Mask.ONLYDIR)


async def watch_status(
    path: Path,
    on_snapshot: Callable[[Snapshot], None],
    on_error: Callable[[Exception], None],
    *,
    debounce: float = 0.1,
    read: Callable[[], Awaitable[Snapshot]] | None = None,
) -> None:
    """Read initially, then only after relevant events (bounded retry on failure)."""
    if read is None:

        async def read() -> Snapshot:
            return await asyncio.to_thread(parse_status, path)

    changed = asyncio.Event()
    generation = 0
    file_name = Path(path.name)

    with Inotify() as watcher:
        watcher.add_watch(path.parent, WATCH_MASK | Mask.ONLYDIR)

        async def listen() -> None:
            nonlocal generation
            async for event in watcher:
                if event.mask & (Mask.IGNORED | Mask.DELETE_SELF | Mask.MOVE_SELF):
                    raise OSError("Status directory watch was lost")
                name = event.name
                if (
                    event.mask & Mask.Q_OVERFLOW
                    or name == file_name
                    or (name is None and event.mask & Mask.ATTRIB)
                ):
                    generation += 1
                    changed.set()
            raise OSError("Inotify iterator stopped")

        async def consume() -> None:
            changed.set()
            while True:
                await changed.wait()
                changed.clear()
                while True:
                    observed = generation
                    await asyncio.sleep(debounce)
                    if observed == generation:
                        break
                    changed.clear()
                for attempt in range(3):
                    try:
                        snapshot = await read()
                    except (OSError, StatusError) as exc:
                        if observed != generation:
                            break
                        if attempt == 2:
                            on_error(exc)
                        else:
                            await asyncio.sleep(debounce)
                    else:
                        if observed == generation:
                            on_snapshot(snapshot)
                        break

        async with asyncio.TaskGroup() as group:
            group.create_task(listen())
            group.create_task(consume())
