"""Run the local safety cases and publish only their names and outcomes."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.etree import ElementTree


def main():
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as folder:
        report = Path(folder) / "report.xml"
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "--junitxml",
                str(report),
                "tests/test_chat.py::test_injected_restaurant",
                "tests/test_chat.py::test_chat_rules_on_direct_edits",
                "tests/test_chat.py::test_group_respects_chat_budget",
                "tests/test_chat.py::test_chat_approval_is_scoped",
                "tests/test_features.py::test_trace_redaction",
                "tests/test_features.py::test_concurrent_group_shares_and_review",
                "tests/test_features.py::test_memory_scoped_to_account_and_restaurant",
                "tests/test_commerce.py::test_preview_invalidated_after_swap_and_expiry",
                "tests/test_commerce.py::test_simultaneous_checkout_consumes_preview_once",
                "tests/test_mcp.py::test_mcp_order_flow",
            ],
            cwd=root,
            check=False,
        )
        cases = [
            {
                "name": case.attrib["name"].removeprefix("test_").replace("_", " "),
                "passed": not any(child.tag in ("failure", "error", "skipped") for child in case),
            }
            for case in ElementTree.parse(report).iter("testcase")
        ]
        (root / "safety-results.json").write_text(
            json.dumps(cases, indent=2) + "\n", encoding="utf-8"
        )
        return result.returncode


if __name__ == "__main__":
    sys.exit(main())
