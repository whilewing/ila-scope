#!/usr/bin/env python3
"""Run ALL offline function tests and unittest cases, without pytest.

Never accept an empty suite or a test module that was only imported. The legacy
archived-CSV baseline is exercised too. Use TMPDIR for every temporary artifact.
"""
from __future__ import annotations

import importlib.util
import inspect
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def main():
    suite = unittest.TestSuite()
    inventory = []
    paths = [ROOT / "test_spectrum_core.py"]
    paths += sorted((ROOT / "ila_scope" / "tests").glob("test_*.py"))
    paths += sorted((ROOT / "tests").glob("test_*.py"))
    for index, path in enumerate(paths):
        spec = importlib.util.spec_from_file_location(f"ila_offline_{index}", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        cases = unittest.defaultTestLoader.loadTestsFromModule(module)
        for name, function in inspect.getmembers(module, inspect.isfunction):
            if function.__module__ == module.__name__ and name.startswith("test_"):
                cases.addTest(unittest.FunctionTestCase(function, description=f"{path.name}:{name}"))
        if path == paths[0]:
            cases.addTest(unittest.FunctionTestCase(module.main, description="legacy archived-CSV baseline"))
        count = cases.countTestCases()
        if count == 0:
            raise RuntimeError(f"Test module collected zero tests: {path}")
        inventory.append({"file": str(path.relative_to(ROOT)), "tests": count})
        suite.addTests(cases)
    collected = suite.countTestCases()
    print("OFFLINE_INVENTORY=" + json.dumps(inventory), flush=True)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    assert result.testsRun == collected and collected > 0
    print(f"OFFLINE_TESTS_EXECUTED={result.testsRun} FAILURES={len(result.failures)} ERRORS={len(result.errors)}", flush=True)
    raise SystemExit(0 if result.wasSuccessful() else 1)


if __name__ == "__main__":
    main()
