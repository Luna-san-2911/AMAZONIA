"""A local, authenticated projection of Home state and a reviewable steering inbox."""
from __future__ import annotations

from hmac import compare_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
import json
from secrets import token_urlsafe
from time import time
from types import SimpleNamespace
from uuid import uuid4

from .resume_rules import INVESTIGATIONS
from .session_registry import inbox_lock, list_sessions, predecessor_proposals, refuse_unfinished
from .supervision import campaigns, outcomes, session_metrics
from .storage import Blocked, digest, ident
from .telemetry import recent_activity


def _fields(row, keys):
    return {key: row[key] for key in keys if key in row}


def _workspace(batches, proposals):
    """Match exact approved plans, including queued steps absent from the live record."""
    plans = {}
    for proposal in proposals:
        if proposal["action"] in INVESTIGATIONS and proposal.get("started_at"):
            plans.setdefault(digest(proposal["parameters"]), proposal)
    views = []
    for batch in batches:
        proposal = plans.get(batch.get("binding"))
        if not proposal:
            continue
        plan = proposal["parameters"]
        steps = []
        for task in plan["tasks"]:
            row = batch["tasks"].get(task["id"], {})
            step = _fields(task, ("id", "role", "depends_on", "seconds"))
            step.update(status=row.get("status", "queued"), blocked_by=row.get("blocked_by", []),
                        sources=[_fields(ref, ("line", "sha256")) for ref in row.get("sources", [])[:12]])
            step.update(_fields(row, ("patch_sha256", "receipt")))
            steps.append(step)
        views.append({**_fields(proposal, ("id", "session")),
                      **_fields(plan, ("project", "parallel", "max_worker_seconds",
                                       "source_revision", "evidence_digest")),
                      "status": batch["status"], "observed_at": batch["observed_at"], "steps": steps,
                      "verification": (proposal.get("verification") or {}).get("status", "unverified")})
    return views


def _project_plans(store):
    from .actions import Actions
    from .project_plan import linked_receipt, plan_view
    from .artifact_review import artifact_sources

    reader = Actions(SimpleNamespace(store=store))
    projects = sorted({row["project"] for row in store.items("project_plans")
                       if isinstance(row, dict) and isinstance(row.get("project"), str)})
    views = []
    for project in projects[:25]:
        try:
            view = plan_view(reader, project)
            for task in view["tasks"]:
                sources = (artifact_sources(linked_receipt(reader, project, task))
                           if task["evidence"] == "verified" else [])
                task["artifact_count"] = len(sources)
        except (Blocked, KeyError, OSError, TypeError, ValueError):
            view = {"project": project, "status": "unavailable", "tasks": []}
        views.append(view)
    return views


def _approvals(store, rows):
    """Pending approvals; one from an archived chat under its session name carries `archived_chat`."""
    from .proposal_expiry import live
    shown = [_fields(row, ("id", "action", "session"))
             for row in live(store, [row for row in rows if row["status"] == "pending"])][:25]
    for session in {row.get("session") for row in shown if isinstance(row.get("session"), str)}:
        tagged = predecessor_proposals(store, session)
        for row in shown:
            if row.get("session") == session and row.get("id") in tagged:
                row["archived_chat"] = tagged[row["id"]]
    return shown


def snapshot(store):
    sessions = list_sessions(store)[:30]
    approvals = sorted(store.items("proposals"), key=lambda row: row.get("created_at") or 0, reverse=True)
    batches = sorted(store.items("investigation_batches"), key=lambda row: row["observed_at"], reverse=True)
    checks = sorted(store.items("ssh_verification"), key=lambda row: row["observed_at"], reverse=True)
    activity = recent_activity(store, limit=15)
    return {
        "observed_at": time(),
        "campaigns": campaigns(store),
        "outcomes": outcomes(approvals),
        "models": [session_metrics(store, row) for row in sessions],
        "sessions": [{**_fields(row, ("id", "active", "checkpoint_status", "task_phase", "project_focus")),
                      "steering_pending": bool(store.get("hub_steering", row["id"], {}).get("pending"))}
                     for row in sessions],
        "approvals": _approvals(store, approvals),
        "projects": [_fields(row, ("id", "host", "status"))
                     for row in store.items("autonomous_home_projects")][:25],
        "ssh_checks": [_fields(row, ("alias", "status", "stage", "reason", "observed_at")) for row in checks[:12]],
        "investigations": [{**_fields(row, ("project", "status", "observed_at")),
                            "tasks": {name: task["status"] for name, task in row["tasks"].items()}}
                           for row in batches[:12]],
        "project_plans": _project_plans(store),
        "workspace": _workspace(batches[:12], approvals),
        "activity": activity["events"],
        "audit_warnings": len(activity["warnings"]),
    }


def _inbox_lock(store, session):
    return inbox_lock(store, session)


def queue_steering(store, session, text):
    session = ident(session)
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 4000 or "\0" in text:
        raise ValueError("Enter a steering message of up to 4,000 characters")
    if store.get("interactive_sessions", session) is None:
        raise Blocked("Unknown conversation")
    with _inbox_lock(store, session):
        # Again under the lock: an archive holds it while it moves the chat's records away.
        refuse_unfinished(store, session, required=True)
        if store.get("hub_steering", session, {}).get("pending"):
            raise Blocked("This conversation already has a message to review in the terminal")
        message = {"id": uuid4().hex, "text": text.strip(), "observed_at": time(), "pending": True}
        store.put("hub_steering", session, message)
        return {"status": "queued_for_terminal_review"}


def take_steering(store, session, message_id):
    with _inbox_lock(store, session):
        message = store.get("hub_steering", session, {})
        if not message.get("pending") or message.get("id") != message_id:
            raise Blocked("The queued message changed; review it again")
        store.put("hub_steering", session, {"id": message_id, "pending": False, "observed_at": time()})
        return message["text"]


_ASSETS = {"/": ("index.html", "text/html"), "/hub.css": ("hub.css", "text/css"),
           "/hub.js": ("hub.js", "text/javascript")}


def create_server(store, port=0, token=None):
    token = token or token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def setup(self):
            self.request.settimeout(6)
            super().setup()

        def _send(self, status, body, content="application/json"):
            self.send_response(status)
            self.send_header("Content-Type", content + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; "
                             "style-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status, value):
            self._send(status, json.dumps(value, ensure_ascii=False).encode("utf-8"))

        def _local(self):
            if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
                self._json(403, {"error": "Invalid local Hub address"})
                return False
            return True

        def _authorized(self):
            provided = self.headers.get("Authorization", "").encode("utf-8")
            if not compare_digest(provided, ("Bearer " + token).encode("ascii")):
                self._json(401, {"error": "Open the access URL printed by amazonia hub"})
                return False
            return True

        def _artifact(self, body=None):
            from .artifact_review import artifact_review
            try:
                project, task, revision, number = self.path.removeprefix("/api/task-artifact/").split("/")
                result = artifact_review(store, project, task, int(revision), int(number), finding=body)
                self._json(200, result)
            except (Blocked, KeyError, OSError, TypeError, ValueError):
                self._json(409, {"error": "Artifact or review unavailable. Refresh and inspect current evidence."})

        def do_GET(self):
            if not self._local():
                return
            if self.path in _ASSETS:
                asset, mime = _ASSETS[self.path]
                self._send(200, files("amazonia").joinpath("hub_ui", asset).read_bytes(), mime)
            elif self.path == "/api/state":
                if self._authorized():
                    try:
                        self._json(200, snapshot(store))
                    except (Blocked, OSError, ValueError, KeyError):
                        self._json(503, {"error": "Home state is temporarily unavailable"})
            elif self.path.startswith("/api/task-artifact/"):
                if self._authorized():
                    self._artifact()
            elif self.path.startswith("/api/task-diff/"):
                if self._authorized():
                    from .project_handoff import task_diff
                    try:
                        project, task, revision = self.path.removeprefix("/api/task-diff/").split("/")
                        self._json(200, task_diff(store, project, task, int(revision)))
                    except (Blocked, KeyError, OSError, TypeError, ValueError):
                        self._json(404, {"error": "Candidate unavailable. Refresh or inspect it in the terminal."})
            else:
                self._json(404, {"error": "Unknown Hub resource"})

        def do_POST(self):
            if not self._local() or not self._authorized():
                return
            if self.headers.get("Origin") != f"http://127.0.0.1:{self.server.server_port}":
                self._json(403, {"error": "Steering requests must originate in this Hub"})
                return
            if self.path.startswith("/api/task-artifact/"):
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 1 <= size <= 4000:
                        raise ValueError("Invalid review size")
                    body = json.loads(self.rfile.read(size))
                    if not isinstance(body, dict):
                        raise ValueError("Expected a review object")
                except (ValueError, OSError):
                    self._json(400, {"error": "Invalid artifact review"})
                else:
                    self._artifact(body)
                return
            if self.path != "/api/steer":
                self._json(404, {"error": "Unknown Hub action"})
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 1 <= size <= 20_000:
                    raise ValueError("Invalid steering request size")
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict) or set(data) != {"session", "text"}:
                    raise ValueError("Invalid steering request")
                self._json(202, queue_steering(store, data["session"], data["text"]))
            except Blocked as exc:
                self._json(409, {"error": str(exc)})
            except (ValueError, OSError):
                self._json(400, {"error": "Invalid steering request"})

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    return server, f"http://127.0.0.1:{server.server_port}/#{token}"


def serve(store, port):
    server, url = create_server(store, port)
    with server:
        # Each launch has a fresh key. URL fragments stay on the browser side.
        print(f"AMAZONIA Hub · {url}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return 0
