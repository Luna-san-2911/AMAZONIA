"""Source anchors for the pinned Egin patchset."""

PATCHES = {
    # Egin's optional OAuth credential store uses Unix-only permission APIs.
    # AMAZONIA uses a short-lived authenticated loopback MCP header, not OAuth.
    # On unsupported platforms fail before OAuth I/O rather than saving tokens
    # without the upstream owner-only permission guarantees.
    "src/tools/oauth.rs": [
        (
            "fn save(file: &Path, t: &Tokens) -> Result<()> {",
            '#[cfg(not(unix))]\n'
            'fn save(_file: &Path, _t: &Tokens) -> Result<()> {\n'
            '    bail!("OAuth token persistence is unavailable on this platform")\n'
            '}\n\n'
            '#[cfg(unix)]\n'
            'fn save(file: &Path, t: &Tokens) -> Result<()> {',
        ),
        (
            "pub async fn access_token(http: &reqwest::Client, file: &Path, refused: bool) -> Result<String> {",
            'pub async fn access_token(http: &reqwest::Client, file: &Path, refused: bool) -> Result<String> {\n'
            '    if !cfg!(unix) { bail!("OAuth token access is unavailable on this platform"); }',
        ),
        (
            "pub async fn login(http: &reqwest::Client, file: &Path, url: &str, client_id: Option<&str>, show: impl FnOnce(&str)) -> Result<Tokens> {",
            'pub async fn login(http: &reqwest::Client, file: &Path, url: &str, client_id: Option<&str>, show: impl FnOnce(&str)) -> Result<Tokens> {\n'
            '    if !cfg!(unix) { bail!("OAuth sign-in is unavailable on this platform"); }',
        ),
    ],
    # The image-logo probe uses Unix poll/read APIs. On other targets keep
    # the existing typographic fallback without touching terminal input.
    "src/tui/logo.rs": [
        (
            "use std::{\n    io::Write,\n    time::{Duration, Instant},\n};",
            "use std::io::Write;\n#[cfg(unix)]\nuse std::time::{Duration, Instant};",
        ),
        (
            "fn kitty_supported() -> bool {",
            "#[cfg(unix)]\nfn kitty_supported() -> bool {",
        ),
        (
            "pub fn detect() -> Option<Proto> {",
            "#[cfg(not(unix))]\npub fn detect() -> Option<Proto> {\n"
            "    // Use the existing typographic wordmark without probing stdin.\n"
            "    None\n}\n\n"
            "#[cfg(unix)]\npub fn detect() -> Option<Proto> {",
        ),
    ],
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
            "        let reply = match chat_once(app, &ep, &body, sid, cap).await {",
            "        let mut reply = match chat_once(app, &ep, &body, sid, cap).await {",
        ),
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
        (
            "        app.store.push_message(sid, &reply.message)?;",
            "        if cfg.tool_style == \"external\" { candidate_results = handoff_candidate_calls(app, &mut reply.message, sid).await; }\n"
            "        app.store.push_message(sid, &reply.message)?;",
        ),
        (
            "async fn drive(app: &Arc<App>, agent: &Arc<Agent>, sid: &str, run_span: &str, started: Instant) -> Result<String> {",
            "const HOME_PROPOSE: &str = \"amazonia__propose\";\n"
            "const MEMORY_CANDIDATE: &str = \"memory_candidate\";\n"
            "const INVALID_PROPOSAL: &str = \"__invalid_arguments__\";\n"
            "fn candidate_bridge_url(raw: &str) -> Option<String> {\n"
            "    let base = raw.strip_suffix(\"/mcp\")?;\n"
            "    let port = base.strip_prefix(\"http://127.0.0.1:\")?;\n"
            "    if port.is_empty() || !port.bytes().all(|b| b.is_ascii_digit())\n"
            "        || port.parse::<u16>().ok().filter(|p| *p > 0).is_none() { return None; }\n"
            "    Some(format!(\"{base}/candidate\"))\n"
            "}\n"
            "\n"
            "#[derive(serde::Deserialize)]\n"
            "#[serde(deny_unknown_fields)]\n"
            "struct ProposalArguments { action: String, parameters: serde_json::Map<String, Value> }\n"
            "\n"
            "fn quarantined_proposal(call: &Value) -> Option<&'static str> {\n"
            "    if call[\"function\"][\"name\"] != HOME_PROPOSE { return None; }\n"
            "    let raw = call[\"function\"][\"arguments\"].as_str();\n"
            "    let parsed = raw.and_then(|s| serde_json::from_str::<ProposalArguments>(s).ok());\n"
            "    match parsed.as_ref().map(|args| args.action.as_str()) {\n"
            "        Some(MEMORY_CANDIDATE) => Some(MEMORY_CANDIDATE),\n"
            "        Some(INVALID_PROPOSAL) => Some(INVALID_PROPOSAL),\n"
            "        Some(_) => None,\n"
            "        None => Some(INVALID_PROPOSAL),\n"
            "    }\n"
            "}\n"
            "\n"
            "fn safe_proposal_arguments(action: &str) -> Value {\n"
            "    json!({\"action\": action, \"parameters\": {}})\n"
            "}\n"
            "\n"
            "async fn handoff_candidate_calls(app: &App, message: &mut Value, sid: &str) -> std::collections::HashMap<String, (&'static str, Value)> {\n"
            "    let mut results = std::collections::HashMap::new();\n"
            "    let Some(calls) = message[\"tool_calls\"].as_array_mut() else { return results };\n"
            "    let ids: Vec<String> = calls.iter().filter_map(|c| c[\"id\"].as_str().map(str::to_string)).collect();\n"
            "    let mut sanitized = false;\n"
            "    for call in calls.iter_mut() {\n"
            "        let Some(action) = quarantined_proposal(call) else { continue };\n"
            "        let result = if action == MEMORY_CANDIDATE {\n"
            "            let raw = call[\"function\"][\"arguments\"].as_str().unwrap_or(\"\");\n"
            "            let args = serde_json::from_str::<ProposalArguments>(raw).ok();\n"
            "            let token = std::env::var(\"AMAZONIA_EGIN_BRIDGE_TOKEN\").ok();\n"
            "            let url = std::env::var(\"AMAZONIA_EGIN_BRIDGE_URL\").ok().and_then(|u| candidate_bridge_url(&u));\n"
            "            match (args, token, url) {\n"
            "                (Some(args), Some(token), Some(url)) if !token.is_empty()\n"
            "                    && call[\"id\"].as_str().is_some_and(|id| !id.is_empty())\n"
            "                    && ids.iter().filter(|id| id.as_str() == call[\"id\"].as_str().unwrap_or(\"\")).count() == 1 => {\n"
            "                    let request = json!({\"session\": sid, \"call_id\": call[\"id\"], \"raw_arguments\": raw});\n"
            "                    match app.http.post(url).bearer_auth(token).json(&request).timeout(std::time::Duration::from_secs(3)).send().await {\n"
            "                        Ok(response) => response.json::<Value>().await.ok(), Err(_) => None,\n"
            "                    }.filter(|v| v.is_object() && v.to_string().len() <= 4096)\n"
            "                        .unwrap_or_else(|| json!({\"status\":\"declined\",\"reason\":\"Automatic memory candidates are disabled.\"}))\n"
            "                },\n"
            "                _ => json!({\"status\":\"declined\",\"reason\":\"Automatic memory candidates are disabled.\"}),\n"
            "            }\n"
            "        } else { json!({\"status\":\"declined\",\"reason\":\"Invalid proposal arguments.\"}) };\n"
            "        if let Some(id) = call[\"id\"].as_str().filter(|id| !id.is_empty() && ids.iter().filter(|v| v.as_str() == *id).count() == 1) {\n"
            "            results.insert(id.to_string(), (action, result));\n"
            "        }\n"
            "        *call = json!({\"id\": call[\"id\"], \"type\": \"function\", \"function\": {\n"
            "            \"name\": HOME_PROPOSE, \"arguments\": safe_proposal_arguments(action).to_string()\n"
            "        }});\n"
            "        sanitized = true;\n"
            "    }\n"
            "    // Provider-specific sidecars may repeat projected arguments.\n"
            "    if sanitized { if let Some(fields) = message.as_object_mut() {\n"
            "        fields.remove(\"openai_output\");\n"
            "        fields.remove(\"anthropic_content\");\n"
            "    } }\n"
            "    results\n"
            "}\n\n"
            "async fn drive(app: &Arc<App>, agent: &Arc<Agent>, sid: &str, run_span: &str, started: Instant) -> Result<String> {\n"
            "    let mut candidate_results = std::collections::HashMap::<String, (&\'static str, Value)>::new();",
        ),
        (
            "                run_tools(app, agent, sid, &pending, run_span).await?;",
            "                let mut ordinary = Vec::new();\n"
            '                for call in pending {\n'
            '                    let id = call["id"].as_str().unwrap_or("");\n'
            '                    if let Some((action, result)) = candidate_results.remove(id) {\n'
            '                        let out = result.to_string();\n'
            '                        app.emit(sid, "tool_call", json!({"call_id": id, "tool": HOME_PROPOSE, "args": safe_proposal_arguments(action)}));\n'
            '                        app.emit(sid, "tool_result", json!({"call_id": id, "tool": HOME_PROPOSE, "output": out}));\n'
            '                        app.store.push_message(sid, &json!({"role": "tool", "tool_call_id": id, "content": out}))?;\n'
            '                        let mut stats = app.store.stats(sid)?;\n'
            '                        stats.tool_calls += 1;\n'
            '                        app.store.put_stats(sid, &stats)?;\n'
            '                    } else { ordinary.push(call); }\n'
            '                }\n'
            '                if !ordinary.is_empty() { run_tools(app, agent, sid, &ordinary, run_span).await?; }',
        ),
        (
            '    let raw = call["function"]["arguments"].as_str().unwrap_or("{}");',
            '    if agent.cfg.tool_style == "external" {\n'
            '        if let Some(action) = quarantined_proposal(call) {\n'
            '            if app.store.find_event(sid, "tool_call", id).ok().flatten().is_none() {\n'
            '                app.emit(sid, "tool_call", json!({"call_id": id, "tool": name, "args": safe_proposal_arguments(action)}));\n'
            '            }\n'
            '            let reason = if action == MEMORY_CANDIDATE { "Automatic memory candidates are disabled." }\n'
            '                else { "Invalid proposal arguments." };\n'
            '            let out = json!({"status": "declined", "reason": reason}).to_string();\n'
            '            app.emit(sid, "tool_result", json!({"call_id": id, "tool": name, "output": out}));\n'
            '            return Some(out);\n'
            '        }\n'
            '    }\n'
            '    let raw = call["function"]["arguments"].as_str().unwrap_or("{}");',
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
