"""The confined reader. Limits come first, then the file."""
from __future__ import annotations

import contextlib
import json
import os
import resource
import sys

GB = 1024 ** 3


def confine() -> bool:
    """Set limits and leave the network. Returns whether the network is really gone."""
    for what, amount in ((resource.RLIMIT_AS, 3 * GB), (resource.RLIMIT_FSIZE, GB), (resource.RLIMIT_NOFILE, 256),
                         (resource.RLIMIT_CPU, 600), (resource.RLIMIT_CORE, 0)):
        with contextlib.suppress(ValueError, OSError):
            resource.setrlimit(what, (amount, amount))
    try:
        os.unshare(os.CLONE_NEWUSER | os.CLONE_NEWNET)
        return True
    except (AttributeError, OSError):
        # Refused inside most containers, where the parser container's own `network_mode: none` does this job.
        with contextlib.suppress(OSError):
            return os.listdir("/sys/class/net") == ["lo"]
        return False


def main() -> int:
    task = sys.argv[1]
    offline = confine()
    with open("params.json") as f:
        params = json.load(f)
    try:
        if task == "image":
            from correl8.sandbox.image import read
        elif task == "text":
            from correl8.sandbox.text import read
        elif task == "chat":
            from correl8.sandbox.chat import read
        elif task == "dump":
            from correl8.sandbox.dump import read
        elif task == "roster":
            from correl8.sandbox.roster import read
        else:
            raise ValueError("unknown task")
        result = read("input", params)
    except MemoryError:
        result = {"error": "That file needs more memory than its reader is allowed."}
    except Exception as exc:  # noqa: BLE001 - whatever a hostile file provokes ends here
        text = str(exc) if type(exc).__name__ == "Unreadable" else f"The file could not be read ({type(exc).__name__})."
        result = {"error": text[:500]}
    result["offline"] = offline
    with open("result.json", "w") as f:
        json.dump(result, f, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
