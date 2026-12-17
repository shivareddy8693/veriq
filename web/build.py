"""Generate client assets, including an instant sample and portable Python runtime."""

import importlib.metadata
import json
import shutil
import zipfile
from pathlib import Path

import pypdf

from backend import core, search

root = Path("web")
dest = root / "dist"
dest.mkdir(exist_ok=True)
for file in ["index.html", "style.css", "app.js", "worker.js"]:
    shutil.copy(root / file, dest)
for file in [
    "pyodide.js",
    "pyodide.asm.js",
    "pyodide.asm.wasm",
    "python_stdlib.zip",
    "pyodide-lock.json",
]:
    shutil.copy(root / "node_modules/pyodide" / file, dest)
for file in ["core.py", "policy_rules.json", "vectors.json"]:
    shutil.copy(Path("backend") / file, dest)
with zipfile.ZipFile(dest / "pdf.zip", "w", zipfile.ZIP_DEFLATED) as z:
    package = Path(pypdf.__file__).parent
    for path in package.rglob("*"):
        if path.is_file() and "__pycache__" not in path.parts:
            z.write(path, path.relative_to(package.parent))
    for path in importlib.metadata.files("pypdf"):
        if "LICENSE" in str(path):
            z.write(path.locate(), "pypdf/LICENSE")
files = [Path("data/demo") / name for name in core.FILES]
with zipfile.ZipFile(dest / "sample.zip", "w") as z:
    for file in files:
        z.write(file, file.name)
cases = core.analyze(core.parse([f.read_bytes() for f in files]), search.search)
# Model notes are precomputed for matching sample records only.
for item in json.loads(Path("evals/model_run.json").read_text()):
    if item["status"] == 200:
        case = next(c for c in cases if c["transaction_id"] == item["transaction_id"])
        case["model_note"] = item["output"]
(dest / "sample.json").write_text(json.dumps(cases))
(dest / ".nojekyll").touch()
