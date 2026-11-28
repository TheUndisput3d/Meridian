"""Runs the parsers in a short-lived child process with CPU, memory and file limits.

A malicious or malformed upload can at worst crash or stall that process: it is killed after a
deadline, can't grow past the memory cap, gets a minimal environment (no secrets) and can't write
files. The worker only reads JSON back from it.
"""

from __future__ import annotations

import asyncio
import json
import os
import resource
import sys

from meridian.knowledge.parsing import Page, ParseError

TIMEOUT_SECONDS = 60
CPU_SECONDS = 45
MEMORY_BYTES = 1024 * 1024 * 1024
MAX_OUTPUT = 8 * 1024 * 1024


def _limit() -> None:  # runs in the child before exec
    resource.setrlimit(resource.RLIMIT_CPU, (CPU_SECONDS, CPU_SECONDS))
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY_BYTES, MEMORY_BYTES))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


async def parse_in_sandbox(content: bytes, media_type: str) -> list[Page]:
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8"}
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        "-m",
        "meridian.knowledge.parse_child",
        media_type,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
        preexec_fn=_limit,
        limit=MAX_OUTPUT,
    )
    try:
        out, err = await asyncio.wait_for(process.communicate(content), TIMEOUT_SECONDS)
    except TimeoutError as error:
        process.kill()
        await process.wait()
        raise ParseError(f"parsing took longer than {TIMEOUT_SECONDS} seconds") from error
    if process.returncode != 0:
        tail = err.decode(errors="replace").strip().splitlines()[-1:] or ["no output"]
        raise ParseError(f"the parser crashed (exit {process.returncode}: {tail[0][:200]})")
    try:
        result = json.loads(out)
    except ValueError as error:
        raise ParseError("the parser returned unreadable output") from error
    if "error" in result:
        raise ParseError(result["error"])
    return [Page(int(p["number"]), str(p["text"])) for p in result["pages"]]
