"""
Script generator — turns an agent's executed test run into a runnable
Playwright automation script in the target language.
"""

from pathlib import Path

SUPPORTED_LANGUAGES = {"python", "typescript", "javascript", "java", "csharp"}

LANGUAGE_EXTENSIONS = {
    "python": "py",
    "typescript": "ts",
    "javascript": "js",
    "java": "java",
    "csharp": "cs",
}

# Minimal templates — the real work happens in the agent's prompt which
# tells the LLM to produce code matching these shapes.
TEMPLATES = {
    "python": '''"""Auto-generated Playwright test. Review before committing."""
import pytest
from playwright.sync_api import Page, expect


def test_{name}(page: Page) -> None:
{body}
''',
    "typescript": '''// Auto-generated Playwright test. Review before committing.
import {{ test, expect }} from '@playwright/test';

test('{name}', async ({{ page }}) => {{
{body}
}});
''',
    "javascript": '''// Auto-generated Playwright test. Review before committing.
const {{ test, expect }} = require('@playwright/test');

test('{name}', async ({{ page }}) => {{
{body}
}});
''',
    "java": '''// Auto-generated Playwright test. Review before committing.
import com.microsoft.playwright.*;
import org.junit.jupiter.api.*;
import static com.microsoft.playwright.assertions.PlaywrightAssertions.*;

public class {ClassName}Test {{
    static Playwright playwright;
    static Browser browser;
    Page page;

    @BeforeAll
    static void launchBrowser() {{
        playwright = Playwright.create();
        browser = playwright.chromium().launch();
    }}

    @AfterAll
    static void closeBrowser() {{
        playwright.close();
    }}

    @BeforeEach
    void newPage() {{
        page = browser.newContext().newPage();
    }}

    @Test
    void {methodName}() {{
{body}
    }}
}}
''',
    "csharp": '''// Auto-generated Playwright test. Review before committing.
using Microsoft.Playwright;
using Microsoft.Playwright.NUnit;
using NUnit.Framework;

[TestFixture]
public class {ClassName}Tests : PageTest
{{
    [Test]
    public async Task {MethodName}()
    {{
{body}
    }}
}}
''',
}


def generate_script(
    agent_output: str,
    language: str,
    output_path: str | Path,
) -> Path:
    """
    Extract the code block from the agent's output and save it.

    The agent is prompted to emit the script wrapped in ```<lang> fences.
    We extract that block and write it to disk. If the agent produced a
    full file already (via its own template), we use that verbatim.
    """
    language = language.lower()
    if language not in SUPPORTED_LANGUAGES:
        raise ValueError(f"Unsupported language: {language}")

    code = _extract_code_block(agent_output, language)

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(code)
    return output_path


def _extract_code_block(text: str, language: str) -> str:
    """
    Find the code block the agent produced. Matches common markdown
    code fence patterns including language aliases.
    """
    aliases = {
        "python": ["python", "py"],
        "typescript": ["typescript", "ts"],
        "javascript": ["javascript", "js"],
        "java": ["java"],
        "csharp": ["csharp", "cs", "c#"],
    }

    fences = aliases.get(language, [language])
    lines = text.split("\n")
    in_block = False
    block_lines = []

    for line in lines:
        stripped = line.strip()
        if not in_block:
            if stripped.startswith("```"):
                fence_lang = stripped[3:].strip().lower()
                if fence_lang in fences:
                    in_block = True
                    continue
        else:
            if stripped.startswith("```"):
                break
            block_lines.append(line)

    if not block_lines:
        # Fallback: return the raw output, let the user clean up.
        return text

    return "\n".join(block_lines) + "\n"


def wrap_in_template(body: str, language: str, name: str = "generated_flow") -> str:
    """Wrap a raw code body in the appropriate language template."""
    template = TEMPLATES[language]
    class_name = "".join(word.capitalize() for word in name.split("_"))
    return template.format(
        name=name,
        body=_indent(body, language),
        ClassName=class_name,
        methodName=name,
        MethodName=class_name,
    )


def _indent(body: str, language: str) -> str:
    """Apply language-appropriate indentation to the body."""
    indent = "    " if language in ("python", "java", "csharp") else "  "
    return "\n".join(indent + line if line.strip() else line for line in body.split("\n"))
