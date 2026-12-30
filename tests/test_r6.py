from pathlib import Path


def test_import_audit(tmp_path):
    import runpy
    audit = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/audit_dependencies.py"))
    (tmp_path / "a.py").write_text("from .b import x\nimport amazonia.c\n")
    (tmp_path / "b.py").write_text("from . import c\n")
    (tmp_path / "c.py").write_text("def lazy():\n    import amazonia.a\n")
    assert audit["dependencies"](tmp_path) == {"a": {"b", "c"}, "b": {"c"}, "c": set()}
