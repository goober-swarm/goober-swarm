"""The orchestrator runs with orchestrator/ itself as the import root (the VM's service: `uvicorn main:app` in
/mnt/orchestrator), so there is no `orchestrator` package there. PR #86's `from orchestrator.policy import …` in
main.py passed the suite but stopped the swarm from starting (ModuleNotFoundError, 2026-12-17).

Standard library only:  python3 -m unittest discover -s orchestrator/tests -v
"""
import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class FlatImportTests(unittest.TestCase):
    def test_no_module_imports_the_orchestrator_package(self):
        bad = []
        for f in sorted(ROOT.glob("*.py")):
            for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
                names = ([node.module or ""] if isinstance(node, ast.ImportFrom)
                         else [a.name for a in node.names] if isinstance(node, ast.Import) else [])
                bad += [f"{f.name}:{node.lineno} {n}" for n in names if n == "orchestrator" or n.startswith("orchestrator.")]
        self.assertEqual(bad, [], "import sibling modules by their own name (from policy import …)")

    def test_local_imports_name_real_modules(self):
        local = {f.stem for f in ROOT.glob("*.py")}
        main = ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
        for node in main.body:
            if isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[0] in local:
                self.assertTrue((ROOT / f"{node.module.split('.')[0]}.py").is_file())


if __name__ == "__main__":
    unittest.main()
