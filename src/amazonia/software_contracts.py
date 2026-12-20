"""Pure validation for software recipes and approved recovery alternatives."""
import re

_PACKAGE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*=[a-zA-Z0-9][a-zA-Z0-9_.+-]*")
_IMAGE = re.compile(r"docker://[a-z0-9][a-z0-9./:_-]*@sha256:[0-9a-f]{64}")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+-]{0,127}")
_MODULE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+-]*(?:/[A-Za-z0-9][A-Za-z0-9_.+-]*)+")


def normalize(recipe: dict) -> dict:
    if not isinstance(recipe, dict) or not set(recipe) <= {"backend", "packages", "image", "tests", "timeout"}:
        raise ValueError("Invalid software recipe fields")
    backend = recipe.get("backend")
    timeout = recipe.get("timeout", 1800)
    if type(timeout) is not int or not 60 <= timeout <= 7200:
        raise ValueError("Installation walltime must be 60–7200 seconds")
    tests = recipe.get("tests")
    if not isinstance(tests, list) or not 1 <= len(tests) <= 20:
        raise ValueError("Provide 1–20 reviewed smoke tests")
    for argv in tests:
        if (not isinstance(argv, list) or not 1 <= len(argv) <= 32
                or any(not isinstance(x, str) or not x or len(x) > 4000 or "\0" in x for x in argv)
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+-]*", argv[0])):
            raise ValueError("Each smoke test requires a bare executable and bounded argv")
    out = {"backend": backend, "tests": tests, "timeout": timeout}
    if backend == "conda":
        packages = recipe.get("packages")
        if ("image" in recipe or not isinstance(packages, list) or not 1 <= len(packages) <= 50
                or any(not isinstance(x, str) or not _PACKAGE.fullmatch(x) for x in packages)):
            raise ValueError("Use explicit Conda name=version constraints; no URLs or flags")
        if len({x.split("=")[0].lower() for x in packages}) != len(packages):
            raise ValueError("Duplicate package constraints")
        out["packages"] = sorted(packages)
    elif backend == "sif":
        image = recipe.get("image")
        if "packages" in recipe or not isinstance(image, str) or not _IMAGE.fullmatch(image):
            raise ValueError("SIF recipe requires docker://registry/image@sha256:<digest>")
        out["image"] = image
    else:
        raise ValueError("Supported backends: conda, sif")
    return out

def normalize_rules(rules):
    if not isinstance(rules, list) or len(rules) > 8:
        raise ValueError("At most eight approved dependency recovery alternatives")
    result = []
    for rule in rules:
        if not isinstance(rule, dict) or set(rule) not in (
                {"missing", "modules", "tests"}, {"missing", "recipe"}):
            raise ValueError("Recovery requires missing dependency names and modules/tests or a recipe")
        missing = rule["missing"]
        if (not isinstance(missing, list) or not 1 <= len(missing) <= 20 or
                any(not isinstance(x, str) or not _NAME.fullmatch(x) for x in missing)):
            raise ValueError("Invalid exact missing dependency names")
        rec = {"missing": sorted(set(missing))}
        if "modules" in rule:
            modules = rule["modules"]
            tests = rule["tests"]
            if (not isinstance(modules, list) or not 1 <= len(modules) <= 8 or
                    any(not isinstance(x, str) or not _MODULE.fullmatch(x) for x in modules)):
                raise ValueError("Use exact site module name/version strings")
            # Reuse the same bounded smoke-test argv validation as recipes.
            normalize({"backend": "conda", "packages": ["python=3.11"], "tests": tests})
            rec.update(modules=modules, tests=tests)
        else:
            rec["recipe"] = normalize(rule["recipe"])
        if rec in result:
            raise ValueError("Duplicate recovery alternative")
        result.append(rec)
    return result
