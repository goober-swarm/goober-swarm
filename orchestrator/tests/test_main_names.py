"""main.py needs FastAPI, which the tests don't have, so nothing here imports it. A name missing in a signature stops the whole
swarm when it starts (#392: `Any` wasn't imported), so this looks for such names in its source."""
import ast, builtins, unittest
from pathlib import Path


def undefined_in_signatures(source: str) -> set:
    tree = ast.parse(source)
    known = set(dir(builtins)) | {"__file__", "__name__"}
    for n in ast.walk(tree):
        if isinstance(n, (ast.Import, ast.ImportFrom)): known |= {(a.asname or a.name).split(".")[0] for a in n.names}
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)): known.add(n.name)
        elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store): known.add(n.id)
    used = []
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            a = n.args
            used += [x.annotation for x in [*a.posonlyargs, *a.args, *a.kwonlyargs, a.vararg, a.kwarg] if x and x.annotation]
            used += [x for x in [n.returns, *a.defaults, *a.kw_defaults, *n.decorator_list] if x]
        elif isinstance(n, ast.AnnAssign): used.append(n.annotation)
    return {x.id for u in used for x in ast.walk(u) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Load)} - known


class MainNames(unittest.TestCase):
    def test_every_name_in_a_signature_exists(self):
        self.assertEqual(undefined_in_signatures((Path(__file__).parents[1] / "main.py").read_text()), set())

    def test_it_finds_a_missing_import(self):
        self.assertEqual(undefined_in_signatures("from typing import Dict\ndef f(a: Dict[str, Any] = None): pass"), {"Any"})


if __name__ == "__main__":
    unittest.main()
