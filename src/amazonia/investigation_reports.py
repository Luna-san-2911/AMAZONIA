"""Durable scoped investigation reports with explicit incomplete legacy handling."""
from __future__ import annotations

from .storage import Blocked, digest

MAX_REPORT_BYTES = 256_000
PAGE_CHARS = 3000


def save_report(store, contract, task, checkpoint, text):
    if not isinstance(text, str) or not text or len(text.encode("utf-8")) > MAX_REPORT_BYTES:
        raise Blocked("Investigation report is empty or exceeds the complete-report limit")
    key = "report-" + digest([contract["batch_id"], task["id"]])[:40]
    row = {"project": contract["project"], "batch": contract["batch_id"],
           "task": task["id"], "checkpoint": checkpoint, "text": text,
           "sha256": digest(text), "length": len(text)}
    prior = store.get("investigation_reports", key)
    if prior is not None and prior != row:
        raise Blocked("Investigation report changed; reconcile the prior checkpoint")
    if prior is None:
        store.put("investigation_reports", key, row)
    return {"key": key, "sha256": row["sha256"], "length": row["length"],
            "pages": (len(text) + PAGE_CHARS - 1) // PAGE_CHARS, "complete": True}


def read_report(store, contract, task, ref, page):
    if type(page) is not int or page < 0 or page >= 128 or not isinstance(ref, dict):
        raise ValueError("Invalid report reference or page")
    row = store.get("investigation_reports", ref.get("key", ""))
    if (not isinstance(row, dict) or row.get("project") != contract["project"]
            or row.get("batch") != contract["batch_id"] or row.get("task") != task
            or row.get("sha256") != ref.get("sha256")
            or row.get("length") != ref.get("length")
            or digest(row.get("text")) != row.get("sha256")):
        raise Blocked("Prerequisite report is missing, changed or outside this batch")
    text = row["text"]
    start = page * PAGE_CHARS
    if start >= len(text):
        raise ValueError("Page outside complete report")
    end = min(len(text), start + PAGE_CHARS)
    return {"task": task, "text": text[start:end], "page": page,
            "next_page": page + 1 if end < len(text) else None,
            "sha256": row["sha256"], "complete": True}


def preview(text, limit):
    if len(text) <= limit:
        return text
    marker = "\n[INCOMPLETE PREVIEW: read the full scoped report before relying on this finding]"
    return text[:max(0, limit - len(marker))] + marker
