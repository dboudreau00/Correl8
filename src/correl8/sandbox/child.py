"""The confined reader: `python -m correl8.sandbox.child TASK SECONDS [container] [weak]`. Confinement comes first, then the
file. The caller says whether it is the parser container and whether an administrator accepted a weak sandbox."""
from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

from correl8.sandbox.common import Unreadable

NOT_ALONE = ("The reader could not shut itself off from this computer's files, so the file was not opened. Allow unprivileged user "
             "namespaces (Linux 5.12 or later), or run the parser container with CORREL8_SANDBOX=spool. CORREL8_ALLOW_WEAK_SANDBOX=1 "
             "opens files without that protection.")


def confine(seconds: float = 600, accepted=("alone",)) -> str | bool:
    """What `confine.leave` achieved, when that is enough to open a file."""
    from correl8.sandbox import confine as c
    how = c.leave(seconds)
    if how == "container" and "container" in accepted:
        c.landlock(Path.cwd())
    elif how in ("container", "exposed") and "weak" in accepted:
        how = "weak"
    elif how and how not in accepted:
        raise Unreadable(NOT_ALONE + (f" ({c.problem[0]})" if c.problem else ""))
    return how


def read(task: str, params: dict) -> dict:
    if task not in ("image", "text", "chat", "dump", "roster"):
        raise ValueError("unknown task")
    return importlib.import_module(f"correl8.sandbox.{task}").read("input", params)


def main() -> int:
    task, seconds = sys.argv[1], float(sys.argv[2]) if len(sys.argv) > 2 else 600.0
    with open("params.json", encoding="utf-8") as f:
        params = json.load(f)
    confined: str | bool = ""
    try:
        confined = confine(*([seconds, ("alone", *sys.argv[3:])] if len(sys.argv) > 2 else ()))
        if not confined:
            raise Unreadable("The reader could not cut itself off from the network, so the file was not opened. Allow unprivileged "
                             "user namespaces on this computer, or run the parser container with CORREL8_SANDBOX=spool.")
        result = read(task, params | {"seconds": seconds})
    except MemoryError:
        result = {"error": "That file needs more memory than its reader is allowed."}
    except Exception as exc:  # noqa: BLE001 - whatever a hostile file provokes ends here
        text = str(exc) if isinstance(exc, Unreadable) else f"The file could not be read ({type(exc).__name__})."
        result = {"error": text[:500]}
    result |= {"offline": bool(confined), "confined": confined or "none"}
    # Half a surrogate pair, which real chat exports contain, has no UTF-8 form and would lose the whole result.
    with open("result.json", "w", encoding="utf-8", errors="replace") as f:
        json.dump(result, f, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
