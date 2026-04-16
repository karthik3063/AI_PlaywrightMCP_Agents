# Architecture Deep Dive

This document explains **why** the agent is built the way it is, not just how. Read this if you're extending the system, debugging unexpected behavior, or evaluating whether this approach fits your use case.

---

## The Core Insight

Traditional test automation has two modes that are usually treated as separate products: **manual/exploratory testing** (humans clicking around, finding issues) and **automation** (pre-written scripts that replay fixed flows). They share almost nothing — different tools, different people, different mindsets.

LLMs change this. A single agent can do both: explore a flow as a human would, then emit the automation script as a deliverable. The agent IS the manual tester AND the code generator, using the same observations for both.

This agent is built around that insight.

---

## Three-Layer Architecture

### Layer 1 — LLM Brain

The LLM (Claude Opus 4.7 by default) does three jobs:

1. **Scenario decomposition** — Turning "test the checkout flow" into a sequence of atomic browser actions.
2. **Tool selection** — Deciding whether to click, type, wait, or snapshot next based on observed page state.
3. **Code emission** — After a successful run, translating the observed sequence into idiomatic code in the target language.

The brain is stateless between sessions. All state lives in the orchestration layer.

**Why this model:** Claude Opus is strong at reasoning over structured page state (accessibility trees), writing code in many languages, and following long instruction chains. GPT-4-class models work too — the agent framework is model-agnostic.

### Layer 2 — Orchestration (LangGraph)

The orchestration layer is a state machine, not a simple loop. Nodes include:

- `parse_scenario` — Decompose user input into test steps
- `execute_step` — Run one atomic action via MCP
- `verify` — Check expected outcome via snapshot
- `recover` — Retry with a different strategy on failure
- `report` — Produce the final test report
- `generate_script` — Emit code (optional, only in script-gen mode)

Edges between nodes are conditional:

```
execute_step → verify → (pass) → next step
                     → (fail) → recover → execute_step (retry)
                                        → report (give up after N retries)
```

**Why a state machine:** Flat ReAct loops don't handle flakiness well. Real browsers have timing issues, intermittent network errors, and race conditions. A state machine lets you encode recovery strategies explicitly instead of hoping the LLM figures it out.

### Layer 3 — Playwright MCP Server

The Playwright MCP server is Microsoft's official implementation. It runs as a subprocess, speaks MCP over stdio (or SSE/HTTP), and exposes browser control as tools.

Key tools the agent uses:

| Tool | Purpose |
|------|---------|
| `browser_navigate` | Go to a URL |
| `browser_snapshot` | Get accessibility tree (structured text of the page) |
| `browser_click` | Click element by accessibility ref |
| `browser_type` | Type into input by accessibility ref |
| `browser_wait_for` | Wait for text/time/element |
| `browser_take_screenshot` | Capture image (for evidence, not decisions) |
| `browser_console_messages` | Read console logs |
| `browser_network_requests` | Inspect XHR/fetch traffic |
| `browser_evaluate` | Run arbitrary JavaScript |

**Why Playwright MCP specifically:** The accessibility-tree approach is the killer feature. Instead of feeding pixel screenshots to the LLM (expensive, unreliable), it gets structured text: `button "Sign in" [ref=s1e42]`. The agent references elements by these refs, which are resolvable to real DOM elements.

---

## Data Flow During a Test

```
User scenario
     │
     ▼
[parse_scenario] ── steps list
     │
     ▼
 loop: for each step
     │
     ▼
[browser_snapshot] ── accessibility tree
     │
     ▼
[LLM decides action] ── tool call
     │
     ▼
[execute via MCP] ── result + new snapshot
     │
     ▼
[verify] ── pass/fail
     │
     ├── pass → next step
     └── fail → [recover] or [report failure]
     │
     ▼ (after last step)
[report] ── markdown + JSON report + screenshots
     │
     ▼ (if --generate was set)
[generate_script] ── code file in target language
```

---

## Why Execute Before Generating Code

Pure LLM code generation for browser automation is notoriously unreliable. The model invents selectors, misremembers API signatures, and produces scripts that fail on the first run. The pattern I've seen fail repeatedly:

```python
# LLM-hallucinated:
page.click("#login-btn")  # No such ID on the actual page
```

By running the test first via MCP, the agent observes the real DOM:

```
button "Sign in" [role=button, ref=s1e42]
```

And emits:

```python
# Actually-works:
page.get_by_role("button", name="Sign in").click()
```

The cost is one extra execution, but the output actually runs.

---

## Script Generation Strategy

For each target language, the agent has:

1. **A template** — the skeleton (imports, test function, teardown).
2. **A tool-to-API map** — how MCP calls translate to native Playwright calls.
3. **A locator strategy** — prefer role-based > text-based > CSS > XPath.
4. **A validation step** — syntax-check the generated file before saving.

Example mapping for Python:

| MCP Tool | Native Playwright |
|----------|-------------------|
| `browser_navigate(url)` | `page.goto(url)` |
| `browser_click(ref)` | `page.get_by_role(...).click()` |
| `browser_type(ref, text)` | `page.get_by_label(...).fill(text)` |
| `browser_wait_for(text)` | `expect(page.get_by_text(...)).to_be_visible()` |

The agent doesn't just template-fill — it also adds idiomatic improvements:

- Groups related actions into helper functions for long flows
- Extracts repeated values into constants
- Adds `expect()` assertions around state checks
- Wraps in a Page Object class if the flow touches >3 pages

---

## Reliability Engineering

Real browser automation is flaky. Things that help:

**Retry with backoff on tool calls.** Every MCP call is wrapped in a retry decorator: 3 attempts, exponential backoff (1s, 2s, 4s). Specific errors (navigation timeouts, element-not-attached) trigger retries; others (invalid selectors) fail fast.

**Snapshot before every action.** Page state changes between steps due to async JavaScript. Fresh snapshots prevent stale-reference errors.

**Explicit waits, not sleeps.** The agent is prompted to use `browser_wait_for` with text or element conditions instead of time-based sleeps. If a scenario says "after loading", the agent waits for a loading indicator to disappear rather than sleeping 2 seconds.

**Evidence capture on failure.** When a step fails, the agent automatically captures a screenshot, console logs, and the last 10 network requests. These go into the report.

**Human-in-the-loop for destructive actions.** Before submitting a form, making a payment, or deleting data, the agent pauses and asks for confirmation. This is configurable per-scenario.

---

## State Management

The agent persists three kinds of state:

1. **Session state** (in-memory) — current conversation, tool call history, retry counts. Lost on process restart.
2. **Report state** (filesystem) — JSON reports in `reports/`, screenshots in `screenshots/`. Durable.
3. **Browser state** (MCP server) — the actual browser session, cookies, localStorage. Lives as long as the MCP subprocess.

For long-running suites, session state can be checkpointed to SQLite so you can resume after a crash. See `src/checkpoints.py`.

---

## Security Considerations

**The agent can do anything a browser can do.** That includes clicking "Delete my account" buttons if your scenario description accidentally implies it. Always:

- Run against test/staging environments, not production
- Use the `--confirm-destructive` flag for anything touching real user data
- Review generated scripts before committing them
- Never embed secrets in scenario descriptions — use environment variables

**MCP server runs with your filesystem permissions.** Playwright MCP doesn't sandbox the browser against your local filesystem. Don't run scenarios that navigate to `file://` URLs from untrusted sources.

**API keys.** The `.env` file holds your LLM API key. Add it to `.gitignore`. For CI, use GitHub secrets or equivalent.

---

## Performance Notes

Typical resource usage per test:

- **Tokens:** 5k–50k input, 2k–10k output per scenario
- **Time:** 30s for a simple 5-step test, 3–5 min for complex flows
- **Memory:** ~400 MB resident (mostly browser)
- **Cost:** $0.05–$0.50 per scenario at Claude Opus rates

Optimization levers:

- Use a smaller model (Claude Haiku) for simple smoke tests — 10x cheaper
- Disable screenshot capture on success, enable only on failure
- Run scenarios in parallel (each gets its own MCP subprocess)
- Cache the accessibility tree when pages don't change between steps

---

## When NOT to Use This

This agent is great for:

- Exploratory testing and bug reproduction
- Generating starter automation scripts
- Cross-browser smoke tests
- Testing flows that change frequently (agent adapts; fixed scripts break)

It's not the right tool for:

- Sub-100ms performance testing (LLM latency dominates)
- Massive parallel load testing (use k6 or Locust)
- Visual regression testing (use Percy or Chromatic)
- Testing deterministic pure-function logic (use unit tests)

---

## Future Work

Ideas I haven't implemented yet but would fit naturally:

- **Self-healing locators** — when a generated script breaks, feed the failure back to the agent and regenerate the locator.
- **Test impact analysis** — given a code diff, figure out which scenarios to re-run.
- **Visual diff reporting** — attach before/after screenshots to regression reports.
- **API testing mode** — add an HTTP MCP server so the agent can test REST endpoints the same way.
- **Accessibility auditing** — reuse the accessibility tree for WCAG checks.
