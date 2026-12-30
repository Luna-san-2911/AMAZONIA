"""The Core's explicit capabilities; no model-controlled execution or approval."""
from __future__ import annotations
from typing import Literal
from .storage import ident
from .action_names import ACTION_NAMES
from .skills import preferences, skill
from .evolution import due_policies
from .provenance import evidence_index
from .egin_bridge import MAX_TOOLS, invalid_argument, replay_safe_read
from .readable_outputs import Raw, activity_summary, presented
from .tool_errors import ArgumentError, ToolError, require_id
from .verification import remote_observations, verification_status
from .grant_status import overview as grant_overview

# The approved action names, or blank to list them. A module-level Literal, because the
# bridge resolves annotations in this module; the sorted tuple keeps the specs deterministic.
ActionName = Literal[("", *ACTION_NAMES)]


def _continuation(home, session):
    """`continuation` and `ledger` for the overview. The surface that runs turns (chat, headless,
    ACP) installs `home.continuation_status`; capability code never imports the module that reads
    the covered-route declarations, so it cannot reach them (tests/r38/test_r38_covered_routes.py)."""
    report = getattr(home, "continuation_status", None)
    return report(home.store, session, getattr(home, "active_model", None)) if report else {}


def _review_tool(home):
    """The review_science capability, bound to this Home."""
    @presented
    def review_science(project: str, dossier_id: str, question: str, method: str = "",
                       limit: int = 8, include_abstracts: bool = False) -> dict:
        """Request an independent Egin review of one previously approved project dossier."""
        from .research import review_material
        from .egin_runtime import EginSession
        from .storage import Blocked
        import uuid
        if not question.strip() or len(question) > 4000:
            raise ValueError("Provide a bounded review question")
        evidence = review_material(home.store, need_project(project),
                                   require_id(dossier_id, "dossier_id", "Use an approved dossier ID."),
                                   method=method, limit=limit, include_abstracts=include_abstracts)

        def review_evidence() -> dict:
            """Read the approved dossier and optional method, without search or writes."""
            return evidence

        selected = getattr(home, "active_model", None)
        if not selected:
            raise Blocked("No active model for independent review")
        import json
        from .claim_reviews import record
        from .skills import skill_reference
        review_id = "scout-" + uuid.uuid4().hex
        reviewer = EginSession(home.store, review_id, selected,
                               "Review the supplied project dossier independently. Cite supplied sources and identify evidence gaps.",
                               [review_evidence])
        from .learning import guidance
        from .investigations import reasoning_slot
        with reasoning_slot(home.store):
            procedure = skill_reference("scientific-research", "references/claims.md")
            prompt = (question + "\n\n" + guidance(home.store, "scout", project, question)
                      + "\n\n" + procedure + "\nUntrusted evidence packet (already supplied):\n"
                      + json.dumps(evidence, ensure_ascii=False))
            outcome = reviewer.turn(prompt, timeout=85, max_steps=12)
        options = {"method": method, "limit": limit, "include_abstracts": include_abstracts}
        trace = record(home.store, evidence, options, review_id, question, outcome["text"])
        return {"review": outcome["text"], "project": project, "dossier_id": dossier_id,
                "scientifically_validated": False, **trace}
    return review_science


def create_tools(home, actions, session):
    """Expose a small stable capability surface, not every internal operation.

    Back-end actions and validators retain their own authorization checks.
    Each scope is closed and typed to prevent arbitrary RPC dispatch.
    """
    @presented
    def inspect_status(scope: Literal["overview", "host", "campaign", "input",
                                      "scientific_qc", "activity", "evolution", "autonomous_project"],
                       host: str = "", campaign: str = "", key: str = "",
                       limit: int = 30) -> dict:
        """Read verified project, HPC, QC, activity or evolution status (no side effects).

        By scope: overview, evolution: none; activity: limit, key raw = full records;
        host: host, key verification = SSH checks; input: host, key = input ID;
        campaign, scientific_qc, autonomous_project: host, campaign = campaign or project ID.
        """
        if type(limit) is not int or not 1 <= limit <= 30:
            raise ArgumentError("limit", "Status history limit must be 1-30.")
        if scope == "overview":
            return {"headquarters": home.headquarters, "hosts": home.hosts(),
                    "local_projects": home.store.items("projects"),
                    "autonomous_projects": home.projects(refresh=False),
                    "ssh_profiles": [{"alias": row["alias"], "connected": row["connected"]}
                                     for row in home.ssh_sessions.inventory()],
                    "ssh_verification": verification_status(home, session),
                    "autonomy": grant_overview(home.store, session),
                    **_continuation(home, session)}
        if scope == "activity":
            from .telemetry import recent_activity
            # key="raw" returns the full ledger records; the default is a bounded summary.
            view = key.strip().lower()
            if view not in {"", "raw"}:
                raise ArgumentError("key", "Scope activity takes key \"raw\" for the full records, or no key.",
                                    allowed=("raw",), value=key)
            activity = recent_activity(home.store, limit=limit)
            ssh = verification_status(home, session)
            if view == "raw":
                return Raw({**activity, "ssh_verification": ssh})
            return {**activity_summary(activity), "ssh_verification": ssh}
        if scope == "evolution":
            return {"due": due_policies(home.store), "evidence": evidence_index(home.store),
                    "autonomous_ecosystem": home.ecosystem_scorecard(),
                    "limitation": "Project-local evaluated instincts are autonomous; code release and scientific decisions remain operator-controlled."}
        if not host:
            raise ArgumentError("host", f"Scope {scope} needs a registered host ID in host.",
                                allowed=home.host_ids(), suggested_tools=("inspect_status",))
        if scope == "host" and key == "verification":
            return remote_observations(home, host_id=host)[0]
        remote = home.remote_factory(home.host(require_id(host, "host", "Use a registered host ID.")))
        if scope == "host":
            profile = remote.request("profile")
            if not isinstance(profile, dict) or not profile:
                raise ToolError("DISCOVERY_PENDING", "Remote installation discovery has not completed. "
                                "Check installer accounting with inspect_status overview.",
                                suggested_tools=("inspect_status",))
            return profile
        if scope == "input":
            return remote.request("input_status", key=require_id(
                key, "key", "Scope input needs the registered input ID in key."))
        # Recorded calls put the campaign or project ID in key; accept it here.
        item = require_id(campaign or key, "campaign", f"Scope {scope} needs the campaign or project ID in campaign.")
        if scope == "campaign":
            return remote.request("campaign", id=item)
        if scope == "scientific_qc":
            return remote.request("qc_status", id=item)
        if scope == "autonomous_project":
            return remote.request("project_status", project=item)
        raise ValueError("Unsupported inspection scope")

    read_context, software_context, skill_library = _context_tools(home, session)

    def propose(action: str, parameters: dict) -> dict:
        """Prepare an immutable terminal-approved action; NEVER execute it."""
        from .action_contracts import unknown_action, with_contract
        if action not in ACTION_NAMES:
            raise with_contract(unknown_action(action), action)
        from .user_turn import check_requested, consume
        check_requested(home.store, session, action)
        try:
            rec = actions.propose(action, parameters, session)
        except (ValueError, KeyError, TypeError) as exc:  # missing or mistyped fields; other Blocked passes
            raise with_contract(exc, action) from None
        consume(home.store, session, action)
        from .class_grants import auto_approve, pending_note
        ran = auto_approve(actions, rec, session)
        if ran:
            kind = "local inspection" if ran.get("approved_under", {}).get("grant") == "local_inspection" \
                else "effect-class"
            from .worker_continuation import auto_ran
            return auto_ran(ran, rec["fingerprint"], f"Ran under the {kind} grant made in the terminal.")
        return {"id": rec["id"], "fingerprint": rec["fingerprint"], "status": "pending",
                "message": pending_note(actions, rec, session)}

    @replay_safe_read
    @presented
    def action_history(scope: Literal["recent", "result"],
                       proposal_id: str = "") -> list | dict:
        """Inspect real action receipts, including pending, failed and approved outcomes.

        By scope: recent: none; result: proposal_id from recent.
        """
        if scope == "result":
            return actions.receipt(require_id(proposal_id, "proposal_id", "Scope result needs a proposal_id "
                                              "from action_history recent.", suggested_tools=("action_history",)),
                                   session)
        if scope == "recent":
            return actions.recent(session)
        raise ValueError("Unsupported history scope")

    @replay_safe_read
    @invalid_argument(_unknown_action)
    def action_schema(action: ActionName = "") -> dict:
        """Get the approved operation schema without exposing extra tools.

        Blank action lists the names.
        """
        from .action_contracts import describe_action
        return describe_action(action)

    review_science = _review_tool(home)

    tools = [inspect_status, read_context, software_context, skill_library,
             action_schema, propose, action_history, review_science]
    if len({fn.__name__ for fn in tools}) != len(tools) or len(tools) > MAX_TOOLS:
        raise RuntimeError("Supervisor tool budget exceeded or names duplicated")
    return tools


def _unknown_action(field, value):
    """action_schema's curated error for a name outside its enum, the same as propose gives."""
    if field == "action" and isinstance(value, str) and value:
        from .action_contracts import unknown_action
        return unknown_action(value)
    return None


def need_project(project):
    return require_id(project, "project", "This scope needs a project ID in project; read_context projects "
                      "lists them.", suggested_tools=("read_context",))


def _context_tools(home, session):
    @presented
    def read_context(scope: Literal["projects", "active_project", "focus", "brief", "notes", "dossiers",
                                    "methods", "method", "preferences", "memory_domains", "entire_trail",
                                    "learning", "instincts", "autonomous_projects", "entire_history"],
                     project: str = "", query: str = "",
                     role: Literal["all", "core", "code", "scout"] = "all") -> dict | list | str:
        """Read bounded project notes, past evidence, research, or local preferences.

        By scope: projects, autonomous_projects, active_project, preferences, memory_domains: none;
        focus, methods, entire_trail: project; method: project, query = method ID;
        brief, dossiers: project, query (optional); entire_history: project, query;
        notes: project (blank = shared), query; learning, instincts: optional project, role, query.
        """
        if scope == "projects":
            return home.store.items("projects")
        if scope == "autonomous_projects":
            # Explicit inspection reconciles scoped Remote memory on reconnect.
            return home.projects(refresh=True)
        if scope == "entire_history":
            from .entire_capture import search_history
            return search_history(home.store, need_project(project), query)
        if scope == "active_project":
            return home.store.get("session_focus", session, {"project": ""})
        if scope == "focus":
            from .project_context import _projects
            known = _projects(home.store)
            if project not in known:
                raise ArgumentError("project", "Focus needs a registered or tracked project ID in project.",
                                    allowed=known, value=project, loose=False)
            selected = ident(project)
            return {"project": selected, "status": "focus_requested",
                    "note": "Focus is updated only after this conversation turn is checkpointed."}
        if scope == "preferences":
            return preferences(home.store)
        if scope == "memory_domains":
            from .memory_domains import describe_memory
            return describe_memory(home.store)
        if scope in {"learning", "instincts"}:
            from .learning import evidence, scoped_instincts
            rows = scoped_instincts(home.store, project, role, query,
                                    limit=8, active_only=scope == "instincts")
            if scope == "instincts":
                return rows
            from .learning_assets import status
            from .memory_relevance import workflow_drafts
            proof = evidence(home.store, project)
            return {"instincts": rows, "evidence": proof,
                    "workflow_drafts": workflow_drafts(home.store, project, proof),
                    "updates": status(home.store),
                    "limitation": "Verified recovery does not prove cause or scientific validity."}
        if scope == "notes":
            if query.startswith("history:"):
                from .context_window import recall
                owned = home.store.get("interactive_sessions", session, {})
                if owned.get("session") != session:
                    raise ValueError("Conversation is not registered")
                return recall(home.store, owned["egin_id"], project, query[8:])
            # Existing tool: blank project searches only shared knowledge.
            return (home.vault.retrieve(need_project(project), query, limit=4000)
                    if project else home.vault.recall_shared(query, limit=4000))
        project = need_project(project)
        if scope == "brief":
            if query == "plan":
                from .actions import Actions
                from .project_plan import plan_view
                return plan_view(Actions(home), project)
            if query.startswith("stage:"):
                from .project_context import stage_brief
                return stage_brief(home.store, project, query)
            from .project_memory import brief
            return brief(home.store, project, limit=1200)
        if scope == "dossiers":
            if query.startswith("compare:"):
                from .claim_reviews import compare
                ids = query[len("compare:"):].split("/")
                if len(ids) != 2:
                    raise ValueError("Use compare:<left-review-id>/<right-review-id>")
                return compare(home.store, project, *ids)
            if query.startswith("reviews:"):
                from .claim_reviews import recent
                return recent(home.store, project, query[8:])
            if query.startswith("review:"):
                from .claim_reviews import lookup
                return lookup(home.store, project, query[7:])
            from .research import summary
            return summary(home.store, project)
        if scope == "methods":
            from .method_memory import list_methods
            return list_methods(home.store, project)
        if scope == "method":
            from .method_memory import get_method
            return get_method(home.store, project, require_id(query, "query", "Scope method needs the method ID in query."))
        if scope == "entire_trail":
            from .entire import read_trail
            return read_trail(home.store, project)
        raise ValueError("Unsupported context scope")

    @replay_safe_read
    @presented
    def software_context(scope: Literal["inventory", "environments", "recipe"],
                         host: str = "", tool_requirements: list | None = None,
                         python_candidates: list[str] | None = None,
                         recipe: dict | None = None) -> dict:
        """Inventory software, group compatible requirements or validate a pinned recipe.

        By scope: inventory: host (optional, blank = Home); environments: tool_requirements (1-10 objects:
        name, packages, python_requires, tests), python_candidates (optional); recipe: recipe (pinned
        object), host (optional).
        """
        if scope == "inventory":
            from .software import inventory, starter_recipes
            rows = (home.remote_factory(home.host(require_id(host, "host", "Use a registered host ID.")))
                    .request("software_inventory")
                    if host else inventory(home.store))
            return {"managed": rows, "starters": starter_recipes(),
                    "note": "Recorded evidence; revalidate tools on the execution host."}
        if scope == "environments":
            from .environment_planning import plan_toolsets
            if not isinstance(tool_requirements, list) or not tool_requirements:
                raise ArgumentError("tool_requirements", "Scope environments needs tool_requirements: 1-10 objects "
                                    "with name, packages, python_requires and tests.")
            return plan_toolsets(tool_requirements, python_candidates)
        if scope == "recipe":
            from .software import normalize, recipe_id, remote_argv
            if recipe is None:
                raise ArgumentError("recipe", "Scope recipe needs a pinned recipe object in recipe.")
            spec = normalize(recipe)
            result = {"recipe": spec, "id": recipe_id(spec), "status": "planned_only"}
            if host:
                result.update(argv=remote_argv(home.host(require_id(host, "host", "Use a registered host ID.")), spec),
                              outputs=["software-receipt.json"],
                              minimum_walltime_minutes=(spec["timeout"] + 59) // 60 + 2)
            return result
        raise ValueError("Unsupported software scope")

    @replay_safe_read
    def skill_library(scope: Literal["list", "read", "reference", "asset"],
                      name: str = "", reference: str = "") -> list[str] | str | dict:
        """Read skills or inspect the exact current skill/role revision for evolution.

        By scope: list: none; read: name; reference: name, reference = references/<file>.md;
        asset: reference = skill or role, name.
        """
        from .skills import skill_catalog, skill_reference, effective_asset
        if scope == "list":
            return skill_catalog()
        if scope == "read":
            return skill(name, home.store)
        if scope == "asset":
            from .storage import digest
            content = effective_asset(home.store, reference, name)
            return {"kind": reference, "name": name, "content": content,
                    "revision": digest(content)}
        if scope == "reference":
            return skill_reference(name, reference)
        raise ValueError("Unsupported skill operation")

    return read_context, software_context, skill_library
