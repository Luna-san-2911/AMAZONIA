"""Apply the minimal AMAZONIA tool-boundary patch to a pinned Egin checkout.

This is a source preparation step, not an installer. Build and test the patched
checkout before registering its binary digest with AMAZONIA.
"""
from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

EGIN_REVISION = "72cf605ab91258336009d7f9c59a16310ea58330"

# An external-tools-only agent must not merely hide the built-in tools.
# Reject fabricated calls at the dispatch boundary as well.
PATCHES = {
    "src/tools/mod.rs": [
        (
            "    let cfg = &agent.cfg;\n    let s = json!({\"type\": \"string\"});",
            "    let cfg = &agent.cfg;\n    if cfg.tool_style == \"external\" { return vec![]; }\n"
            "    let s = json!({\"type\": \"string\"});",
        ),
        (
            '    if name == "read_file" {\n        let path = args["path"]',
            '    if agent.cfg.tool_style == "external" {\n'
            '        let text = if mcp::exists(app, agent, name).await {\n'
            '            mcp::call(app, agent, name, args).await.unwrap_or_else(|| "error: tool unavailable".into())\n'
            '        } else { "error: tool not authorized by the external capability boundary".into() };\n'
            '        return Output { text, images: vec![] };\n'
            '    }\n'
            '    if name == "read_file" {\n        let path = args["path"]',
        ),
    ],
    "src/agent/run.rs": [
        (
            "    let safe = tools::call_is_safe(agent, name, &args);",
            '    if agent.cfg.tool_style == "external" && !tools::mcp::exists(app, agent, name).await {\n'
            '        return Some("error: tool not authorized by the external capability boundary".into());\n'
            '    }\n'
            "    let safe = tools::call_is_safe(agent, name, &args);",
        ),
        (
            "        let info = app.model_info(&cfg.model).await;",
            '        // External mode never consults an unrelated model router for prices or context.\n'
            '        let info = if cfg.tool_style == "external" { None } else { app.model_info(&cfg.model).await };',
        ),
    ],
    "src/agent/mod.rs": [
        (
            '        if !matches!(cfg.approval.as_str(), "ask" | "once" | "never") {',
            '        if cfg.tool_style == "external" && (cfg.web != "off" || cfg.ask || cfg.review || cfg.helper\n'
            '            || cfg.memory_max != 0 || cfg.index || cfg.planning || cfg.mcp_tools != "listed"\n'
            '            || cfg.sandbox != "local" || cfg.max_cost != 0.0) {\n'
            '            bail!("external mode requires listed MCP capabilities, no built-in execution, and host-enforced budgets");\n'
            '        }\n'
            '        if !matches!(cfg.approval.as_str(), "ask" | "once" | "never") {',
        ),
    ],
}


def patch_checkout(root: Path) -> None:
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    if revision != EGIN_REVISION:
        raise RuntimeError("Unexpected Egin revision; do not apply the boundary patch")
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=root, text=True).strip():
        raise RuntimeError("Egin source checkout must be clean")
    changed = {}
    for relative, replacements in PATCHES.items():
        path = root / relative
        source = path.read_text(encoding="utf-8")
        for old, new in replacements:
            if source.count(old) != 1:
                raise RuntimeError("Egin source anchor mismatch: " + relative)
            source = source.replace(old, new, 1)
        changed[path] = source
    for path, source in changed.items():
        path.write_text(source, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    patch_checkout(parser.parse_args().checkout)
