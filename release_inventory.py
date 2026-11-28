"""Refresh the reproducibility file inventory. Run from the repository root."""
import hashlib
import json
from pathlib import Path

root = Path(__file__).resolve().parent
paths = []
for directory in ("src", "analysis", "data", "figures"):
    paths.extend(path for path in (root / directory).rglob("*") if path.is_file()
                 and "__pycache__" not in path.parts and path.suffix != ".pyc")
paths.extend(root / name for name in ("experiment.properties", "pom.xml", "prepare_figures.py",
                                     "run.ps1", "run.sh", "run-benchmark.ps1", "run-benchmark.sh"))
inventory = {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
             for path in sorted(paths)}
(root / "PROVENANCE.json").write_text(json.dumps({"sha256": inventory}, indent=2) + "\n",
                                     encoding="utf-8")
