"""The Core's explicit capabilities; no model-controlled execution or approval."""
from __future__ import annotations
from typing import Literal
from .storage import ident
from .skills import preferences, skill
from .evolution import due_policies
from .provenance import evidence_index
from .egin_bridge import MAX_TOOLS

SCOUT = """You are AMAZONIA's independent scientific reviewer. Read only the
approved evidence through amazonia__review_evidence. Critique biological
assumptions, scope, species/ploidy, methodology, alternatives and uncertainty.
Cite supplied DOI/URLs, distinguish abstracts from verified methods and
request further evidence if needed. You cannot search, modify files,
authorize actions or certify scientific QC. Never claim absence of results
establishes novelty."""

def create_tools(home, actions, session):
    """Expose a small stable capability surface, not every internal operation.

    Back-end actions and validators retain their own authorization checks.
    Each scope is closed and typed to prevent arbitrary RPC dispatch.
    """
    def inspect_status(scope: Literal["overview", "host", "campaign", "input",
                                      "scientific_qc", "activity", "evolution", "autonomous_project"],
                       host: str = "", campaign: str = "", key: str = "",
                       limit: int = 30) -> dict:
        """Read verified project, HPC, QC, activity or evolution status (no side effects)."""
        if type(limit) is not int or not 1 <= limit <= 30:
            raise ValueError("Status history limit must be 1-30")
        if scope == "overview":
            return {"headquarters": home.headquarters, "hosts": home.hosts(),
                    "local_projects": home.store.items("projects"),
                    "autonomous_projects": home.projects(refresh=False)}
        if scope == "activity":
            from .telemetry import recent_activity
            return recent_activity(home.store, limit=limit)
        if scope == "evolution":
            return {"due": due_policies(home.store), "evidence": evidence_index(home.store),
                    "autonomous_ecosystem": home.ecosystem_scorecard(),
                    "limitation": "Project-local evaluated instincts are autonomous; code release and scientific decisions remain operator-controlled."}
        if not host:
            raise ValueError("Registered host ID is required for remote inspection")
        remote = home.remote_factory(home.host(ident(host)))
        if scope == "host":
            return remote.request("profile")
        if scope == "input":
            return remote.request("input_status", key=ident(key))
        if scope == "campaign":
            return remote.request("campaign", id=ident(campaign))
        if scope == "scientific_qc":
            return remote.request("qc_status", id=ident(campaign))
        if scope == "autonomous_project":
            return remote.request("project_status", project=ident(campaign))
        raise ValueError("Unsupported inspection scope")

    def read_context(scope: Literal["projects", "active_project", "focus", "brief", "notes", "dossiers",
                                    "methods", "method", "preferences", "memory_domains", "entire_trail",
                                    "learning", "instincts", "autonomous_projects", "entire_history"],
                     project: str = "", query: str = "",
                     role: Literal["all", "core", "code", "scout"] = "all") -> dict | list | str:
        """Read bounded project notes, past evidence, research, or local preferences."""
        if scope == "projects":
            return home.store.items("projects")
        if scope == "autonomous_projects":
            # Explicit inspection reconciles scoped Remote memory on reconnect.
            return home.projects(refresh=True)
        if scope == "entire_history":
            from .entire_capture import search_history
            return search_history(home.store, ident(project), query)
        if scope == "active_project":
            return home.store.get("session_focus", session, {"project": ""})
        if scope == "focus":
            from .project_memory import _projects
            selected = ident(project)
            if selected not in _projects(home.store):
                raise ValueError("Focus must be a registered or tracked project")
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
                                    limit=16, active_only=scope == "instincts")
            if scope == "instincts":
                return rows
            from .learning_assets import status
            return {"instincts": rows, "evidence": evidence(home.store, project),
                    "updates": status(home.store),
                    "limitation": "Verified recovery does not prove cause or scientific validity."}
        if scope == "notes":
            # Existing tool: blank project searches only shared knowledge.
            return (home.vault.retrieve(ident(project), query, limit=4000)
                    if project else home.vault.recall_shared(query, limit=4000))
        project = ident(project)
        if scope == "brief":
            from .project_memory import brief
            return brief(home.store, project, limit=1200)
        if scope == "dossiers":
            from .research import summary
            return summary(home.store, project)
        if scope == "methods":
            from .method_memory import list_methods
            return list_methods(home.store, project)
        if scope == "method":
            from .method_memory import get_method
            return get_method(home.store, project, ident(query))
        if scope == "entire_trail":
            from .entire import read_trail
            return read_trail(home.store, project)
        raise ValueError("Unsupported context scope")

    def software_context(scope: Literal["inventory", "environments", "recipe"],
                         host: str = "", tool_requirements: list | None = None,
                         python_candidates: list[str] | None = None,
                         recipe: dict | None = None) -> dict:
        """Inventory software, group compatible requirements or validate a pinned recipe."""
        if scope == "inventory":
            from .software import inventory, starter_recipes
            rows = (home.remote_factory(home.host(ident(host))).request("software_inventory")
                    if host else inventory(home.store))
            return {"managed": rows, "starters": starter_recipes(),
                    "note": "Recorded evidence; revalidate tools on the execution host."}
        if scope == "environments":
            from .environment_planning import plan_toolsets
            return plan_toolsets(tool_requirements, python_candidates)
        if scope == "recipe":
            from .software import normalize, recipe_id, remote_argv
            if recipe is None:
                raise ValueError("A pinned recipe is required")
            spec = normalize(recipe)
            result = {"recipe": spec, "id": recipe_id(spec), "status": "planned_only"}
            if host:
                result.update(argv=remote_argv(home.host(ident(host)), spec),
                              outputs=["software-receipt.json"],
                              minimum_walltime_minutes=(spec["timeout"] + 59) // 60 + 2)
            return result
        raise ValueError("Unsupported software scope")

    def skill_library(scope: Literal["list", "read", "reference", "asset"],
                      name: str = "", reference: str = "") -> list[str] | str | dict:
        """Read skills or inspect the exact current skill/role revision for evolution."""
        from .skills import available_skills, skill_reference, effective_asset
        if scope == "list":
            return available_skills()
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

    def propose(action: str, parameters: dict) -> dict:
        """Prepare an immutable terminal-approved action; NEVER execute it."""
        rec = actions.propose(action, parameters, session)
        return {"id": rec["id"], "fingerprint": rec["fingerprint"], "status": "pending",
                "message": "Proposed only. Wait for the terminal approval."}

    def action_history(scope: Literal["recent", "result"],
                       proposal_id: str = "") -> list | dict:
        """Inspect real action receipts, including pending, failed and approved outcomes."""
        if scope == "result":
            record = actions.get(proposal_id, session)
            return {k: record[k] for k in ("id", "action", "status", "result", "error")
                    if k in record}
        if scope == "recent":
            rows = [r for r in home.store.items("proposals") if r["session"] == session]
            rows.sort(key=lambda r: r["created_at"], reverse=True)
            return [{k: r[k] for k in ("id", "action", "status")} for r in rows[:20]]
        raise ValueError("Unsupported history scope")

    def action_schema(action: str = "") -> dict:
        """Get the approved operation schema without exposing extra tools."""
        from .action_contracts import describe_action
        return describe_action(action)

    def review_science(project: str, dossier_id: str, question: str, method: str = "",
                       limit: int = 8, include_abstracts: bool = False) -> dict:
        """Request an independent Egin review of one previously approved project dossier."""
        from .research import review_material
        from .egin_runtime import EginSession
        from .storage import Blocked
        import uuid
        if not question.strip() or len(question) > 4000:
            raise ValueError("Provide a bounded review question")
        evidence = review_material(home.store, ident(project), ident(dossier_id),
                                   method=method, limit=limit, include_abstracts=include_abstracts)

        def review_evidence() -> dict:
            """Read the approved dossier and optional method, without search or writes."""
            return evidence

        selected = getattr(home, "active_model", None)
        if not selected:
            raise Blocked("No active model for independent review")
        reviewer = EginSession(home.store, "scout-" + uuid.uuid4().hex, selected,
                               SCOUT, [review_evidence])
        from .learning import guidance
        outcome = reviewer.turn(question + "\n\n" +
                                guidance(home.store, "scout", project, question),
                                timeout=85, max_steps=12)
        return {"review": outcome["text"], "project": project, "dossier_id": dossier_id,
                "scientifically_validated": False}

    tools = [inspect_status, read_context, software_context, skill_library,
             action_schema, propose, action_history, review_science]
    if len({fn.__name__ for fn in tools}) != len(tools) or len(tools) > MAX_TOOLS:
        raise RuntimeError("Supervisor tool budget exceeded or names duplicated")
    return tools


