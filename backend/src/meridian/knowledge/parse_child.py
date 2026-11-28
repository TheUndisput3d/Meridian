"""Entry point of the parsing sandbox: file bytes on stdin, JSON pages (or an error) on stdout."""

from __future__ import annotations

import json
import sys

from meridian.knowledge.parsing import ParseError, parse


def main() -> int:
    media_type = sys.argv[1]
    content = sys.stdin.buffer.read()
    try:
        pages = parse(content, media_type)
    except ParseError as error:
        json.dump({"error": str(error)}, sys.stdout)
        return 0
    json.dump({"pages": [{"number": p.number, "text": p.text} for p in pages]}, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
