"""Test reporters — format results for console, JSON, and JUnit XML."""

import json
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree as ET


class ConsoleReporter:
    """Human-readable output to stdout."""

    def print(self, report: dict) -> None:
        status = report.get("status", "unknown").upper()
        icon = "✔" if status == "PASSED" else "✘"
        print(f"\n{icon} {status} — {report.get('scenario', '')[:80]}")
        print(f"  Tool calls:  {report.get('tool_call_count', 0)}")
        print(f"  Mode:        {report.get('mode')}")
        if report.get("generated_script"):
            print(f"  Script:      {report['generated_script']}")
        print()


class JSONReporter:
    """Persist reports as JSON files."""

    def __init__(self, output_dir: str | Path = "reports"):
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(exist_ok=True)

    def save(self, report: dict) -> Path:
        ts = int(datetime.utcnow().timestamp())
        path = self.output_dir / f"report_{ts}.json"
        path.write_text(json.dumps(report, indent=2))
        return path


class JUnitXMLReporter:
    """
    JUnit XML output for CI integration (GitHub Actions, Jenkins, GitLab).
    Most CI systems render test results automatically if you upload this.
    """

    def __init__(self, output_path: str | Path = "reports/junit.xml"):
        self.output_path = Path(output_path)

    def save(self, reports: list[dict]) -> Path:
        testsuite = ET.Element("testsuite", {
            "name": "AI Testing Agent",
            "tests": str(len(reports)),
            "failures": str(sum(1 for r in reports if r["status"] != "passed")),
            "timestamp": datetime.utcnow().isoformat(),
        })

        for r in reports:
            testcase = ET.SubElement(testsuite, "testcase", {
                "name": r.get("name", r.get("scenario", "")[:60]),
                "classname": "agent.test",
            })
            if r["status"] != "passed":
                failure = ET.SubElement(testcase, "failure")
                failure.text = r.get("final_output", "Test failed")

        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        tree = ET.ElementTree(testsuite)
        tree.write(self.output_path, encoding="utf-8", xml_declaration=True)
        return self.output_path
