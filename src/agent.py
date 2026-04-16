"""
Automation Testing Agent — Main Entry Point

Combines an LLM brain with Playwright MCP for manual testing and
multi-language script generation.

Usage:
    python src/agent.py                                    # interactive REPL
    python src/agent.py --scenario "..."                   # one-shot test
    python src/agent.py --scenario "..." --generate python # test + code gen
    python src/agent.py --batch tests/suite.yaml           # batch mode
    python src/agent.py --health-check                     # verify setup
"""

import argparse
import asyncio
import json
import os
import sys
from datetime import datetime
from pathlib import Path

import yaml
from dotenv import load_dotenv
from langchain_anthropic import ChatAnthropic
from langchain_mcp_adapters.client import MultiServerMCPClient
from langgraph.prebuilt import create_react_agent

from reporter import JSONReporter, ConsoleReporter
from script_generator import generate_script, SUPPORTED_LANGUAGES

load_dotenv()

# ─────────────────────────────────────────────────────────────────────
# Configuration
# ─────────────────────────────────────────────────────────────────────

PROJECT_ROOT = Path(__file__).parent.parent
PROMPTS_DIR = PROJECT_ROOT / "prompts"
SCRIPTS_DIR = PROJECT_ROOT / "generated_scripts"
REPORTS_DIR = PROJECT_ROOT / "reports"
SCREENSHOTS_DIR = PROJECT_ROOT / "screenshots"

MODEL_NAME = os.getenv("AGENT_MODEL", "claude-opus-4-7")
HEADLESS = os.getenv("AGENT_HEADLESS", "true").lower() == "true"
MAX_RETRIES = int(os.getenv("AGENT_MAX_RETRIES", "3"))


def load_prompt(name: str) -> str:
    """Load a prompt template from prompts/ directory."""
    path = PROMPTS_DIR / f"{name}.md"
    if not path.exists():
        raise FileNotFoundError(f"Prompt not found: {path}")
    return path.read_text()


# ─────────────────────────────────────────────────────────────────────
# Agent construction
# ─────────────────────────────────────────────────────────────────────

async def build_mcp_client() -> MultiServerMCPClient:
    """Initialize the Playwright MCP server connection."""
    mcp_args = ["@playwright/mcp@latest"]
    if HEADLESS:
        mcp_args.append("--headless")

    client = MultiServerMCPClient({
        "playwright": {
            "command": "npx",
            "args": mcp_args,
            "transport": "stdio",
        }
    })
    return client


async def build_agent(mode: str = "manual"):
    """
    Build the LangGraph ReAct agent.

    Args:
        mode: "manual" for exploratory testing, "script" for code generation.
    """
    client = await build_mcp_client()
    tools = await client.get_tools()

    if not tools:
        raise RuntimeError(
            "No MCP tools loaded. Is Playwright MCP installed? "
            "Run: npm install -g @playwright/mcp@latest"
        )

    # Compose system prompt based on mode
    manual_prompt = load_prompt("manual_tester")
    if mode == "script":
        script_prompt = load_prompt("script_generator")
        system_prompt = f"{manual_prompt}\n\n---\n\n{script_prompt}"
    else:
        system_prompt = manual_prompt

    model = ChatAnthropic(
        model=MODEL_NAME,
        temperature=0,
        max_tokens=8192,
    )

    agent = create_react_agent(
        model=model,
        tools=tools,
        prompt=system_prompt,
    )
    return agent, tools


# ─────────────────────────────────────────────────────────────────────
# Execution modes
# ─────────────────────────────────────────────────────────────────────

async def run_scenario(
    scenario: str,
    generate_lang: str | None = None,
    output_path: str | None = None,
) -> dict:
    """Run a single test scenario and optionally generate a script."""
    mode = "script" if generate_lang else "manual"
    agent, _ = await build_agent(mode=mode)

    print(f"\n▶ Running scenario (mode={mode})")
    print(f"  {scenario}\n")

    user_input = f"Execute this test scenario: {scenario}"
    if generate_lang:
        if generate_lang.lower() not in SUPPORTED_LANGUAGES:
            raise ValueError(
                f"Unsupported language: {generate_lang}. "
                f"Supported: {', '.join(SUPPORTED_LANGUAGES)}"
            )
        user_input += (
            f"\n\nAfter executing successfully, generate a Playwright "
            f"automation script in {generate_lang}. Use role-based locators, "
            f"proper waits, and include setup/teardown."
        )

    result = await agent.ainvoke({
        "messages": [{"role": "user", "content": user_input}]
    })

    final_message = result["messages"][-1].content
    tool_calls = [
        m for m in result["messages"]
        if hasattr(m, "tool_calls") and m.tool_calls
    ]

    report = {
        "timestamp": datetime.utcnow().isoformat(),
        "scenario": scenario,
        "mode": mode,
        "tool_call_count": sum(len(m.tool_calls) for m in tool_calls),
        "final_output": final_message,
        "status": "passed" if "PASS" in final_message.upper() else "failed",
    }

    # Save generated script if requested
    if generate_lang:
        script_path = output_path or (
            SCRIPTS_DIR / f"test_{generate_lang.lower()}_{int(datetime.utcnow().timestamp())}.{_ext(generate_lang)}"
        )
        saved = generate_script(
            agent_output=final_message,
            language=generate_lang,
            output_path=script_path,
        )
        report["generated_script"] = str(saved)
        print(f"✔ Generated script: {saved}")

    # Persist report
    REPORTS_DIR.mkdir(exist_ok=True)
    report_path = REPORTS_DIR / f"report_{int(datetime.utcnow().timestamp())}.json"
    report_path.write_text(json.dumps(report, indent=2))

    ConsoleReporter().print(report)
    return report


async def run_batch(yaml_path: str) -> list[dict]:
    """Run a suite of scenarios from a YAML file."""
    with open(yaml_path) as f:
        suite = yaml.safe_load(f)

    print(f"\n▶ Running suite: {suite.get('suite_name', 'Unnamed')}")
    print(f"  {len(suite['scenarios'])} scenarios\n")

    reports = []
    for idx, s in enumerate(suite["scenarios"], 1):
        print(f"── [{idx}/{len(suite['scenarios'])}] {s['name']} ──")
        report = await run_scenario(
            scenario=s["steps"],
            generate_lang=s.get("generate_script"),
        )
        report["name"] = s["name"]
        reports.append(report)

    # Summary
    passed = sum(1 for r in reports if r["status"] == "passed")
    print(f"\n═══ Summary: {passed}/{len(reports)} passed ═══")
    return reports


async def run_interactive():
    """Interactive REPL mode."""
    agent, tools = await build_agent(mode="manual")
    print(f"\n✔ Agent ready. {len(tools)} MCP tools loaded.")
    print("Type 'exit' to quit, 'generate <lang>' to get a script for the last flow.\n")

    history = []
    while True:
        try:
            user_input = input("test> ").strip()
        except (KeyboardInterrupt, EOFError):
            break
        if not user_input or user_input.lower() in ("exit", "quit"):
            break

        history.append({"role": "user", "content": user_input})
        result = await agent.ainvoke({"messages": history})
        response = result["messages"][-1].content
        history.append({"role": "assistant", "content": response})
        print(f"\n{response}\n")


async def health_check() -> bool:
    """Verify all dependencies are working."""
    print("Running health check...")
    try:
        agent, tools = await build_agent()
        print(f"✔ Agent built successfully")
        print(f"✔ MCP server connected")
        print(f"✔ {len(tools)} tools available: {', '.join(t.name for t in tools[:5])}...")
        print(f"✔ Model: {MODEL_NAME}")
        return True
    except Exception as e:
        print(f"✘ Health check failed: {e}")
        return False


# ─────────────────────────────────────────────────────────────────────
# Utilities
# ─────────────────────────────────────────────────────────────────────

def _ext(lang: str) -> str:
    return {
        "python": "py", "typescript": "ts", "javascript": "js",
        "java": "java", "csharp": "cs",
    }.get(lang.lower(), "txt")


# ─────────────────────────────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="AI Testing Agent")
    parser.add_argument("--scenario", type=str, help="Test scenario in plain English")
    parser.add_argument("--generate", type=str, choices=list(SUPPORTED_LANGUAGES),
                        help="Generate automation script in this language")
    parser.add_argument("--output", type=str, help="Output path for generated script")
    parser.add_argument("--batch", type=str, help="Path to YAML suite file")
    parser.add_argument("--health-check", action="store_true", help="Verify setup")
    args = parser.parse_args()

    if args.health_check:
        ok = asyncio.run(health_check())
        sys.exit(0 if ok else 1)

    if args.batch:
        asyncio.run(run_batch(args.batch))
    elif args.scenario:
        asyncio.run(run_scenario(
            scenario=args.scenario,
            generate_lang=args.generate,
            output_path=args.output,
        ))
    else:
        asyncio.run(run_interactive())


if __name__ == "__main__":
    main()
