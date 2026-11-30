# tests/test_architecture.py
# Guards the layering: Sentinel is the product and must run against any
# order pipeline, so it may never import the simulated pipeline (demo/test
# environment) or the evaluation harness.
import ast
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
FORBIDDEN = ("simulator", "evaluation")


def _imports(path: pathlib.Path):
    tree = ast.parse(path.read_text(encoding="utf8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom) and node.module:
            yield node.module


def test_sentinel_never_imports_the_simulator_or_evaluation():
    offenders = [
        f"{p.relative_to(ROOT)} imports {name}"
        for p in (ROOT / "sentinel").rglob("*.py")
        for name in _imports(p)
        if name.split(".")[0] in FORBIDDEN
    ]
    assert offenders == []


def test_sentinel_and_simulator_agree_on_idempotency_keys():
    # The key format is a contract between Sentinel and the services
    from sentinel.config import idempotency_key as sentinel_key
    from simulator.config import idempotency_key as service_key
    assert sentinel_key("ORD-1", "payment") == service_key("ORD-1", "payment")
