"""Read a `GraphBuild` on stdin, write a `BuiltGraph` on stdout.

Lab runs this once per graph and kills it at its time limit. A request it
cannot read is one line on stderr, a build that fails is a traceback, and
either way the exit status is 1. Lab logs the end of stderr and tells the
user the build failed, so the last line is the message an operator reads.
"""

from __future__ import annotations

import logging
import sys

from primer_graphs.settings import forbid_downloads


def main() -> int:
    forbid_downloads()
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    from primer_contracts.lab_graphs import GraphBuild
    from pydantic import ValidationError

    try:
        request = GraphBuild.model_validate_json(sys.stdin.buffer.read())
    except ValidationError as error:
        print(f"the build request is not valid: {error.errors()[0]['msg']}", file=sys.stderr)
        return 1

    from primer_graphs.build import build

    sys.stdout.write(build(request).model_dump_json())
    return 0


if __name__ == "__main__":
    sys.exit(main())
