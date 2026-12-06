"""Environment-specific offline verification helper; never a deployment installer."""

import email
import os
from pathlib import Path
import subprocess
import sys

cache = Path("/tmp/fica-uv-cache/archive-v0")
chosen = {}
for meta in cache.glob("*/*.dist-info/METADATA"):
    msg = email.message_from_string(meta.read_text())
    name, version = msg["Name"].lower().replace("-", "_"), msg["Version"]
    # Cached native wheels must support the available Python 3.13 interpreter.
    wheel = meta.with_name("WHEEL").read_text()
    if "Root-Is-Purelib: false" in wheel and not any(
        t in wheel for t in ("cp313", "abi3", "py3-none")
    ):
        continue
    key = tuple(int(v) if v.isdigit() else 0 for v in version.split("."))
    if name not in chosen or key > chosen[name][0]:
        chosen[name] = (key, str(meta.parent.parent))
env = dict(os.environ)
env["PYTHONPATH"] = os.pathsep.join([str(Path("src").resolve())] + [v[1] for v in chosen.values()])
env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
sys.exit(subprocess.call(["/opt/homebrew/opt/python@3.13/bin/python3.13", *sys.argv[1:]], env=env))
