"""Validate skill count, front matter, word limits and packaged references."""
from pathlib import Path
import re
import sys

SKILL_ROOT = Path(__file__).resolve().parents[1] / "src" / "amazonia" / "agent" / "skills"
WORD_CAP = 500
REFERENCE = re.compile(r"references/([^\s`]+\.md)")


def check(root=SKILL_ROOT):
    errors = []
    folders = sorted(path for path in root.iterdir() if path.is_dir())
    if len(folders) > 10:
        excess = ", ".join(path.name for path in folders[10:])
        errors.append(f"catalog count={len(folders)} excess={excess} fix=merge or replace skills")

    for folder in folders:
        skill_file = folder / "SKILL.md"
        if not skill_file.is_file():
            errors.append(f"{folder.name} count=0 fix=add SKILL.md")
            continue
        text = skill_file.read_text(encoding="utf-8")
        lines = text.splitlines()
        name = None
        descriptions = []
        if len(lines) >= 3 and lines[0].strip() == "---":
            end = next((index for index in range(1, len(lines)) if lines[index].strip() == "---"), None)
            if end is not None:
                for index, line in enumerate(lines[1:end], start=1):
                    if line.startswith("name:"):
                        name = line.removeprefix("name:").strip()
                    elif line.startswith("description:"):
                        descriptions.append((index, line.removeprefix("description:").strip()))
        if name != folder.name:
            errors.append(f"{folder.name} count=wrong-name fix=set front-matter name to {folder.name}")
        description_ok = len(descriptions) == 1
        if description_ok:
            line_index, description = descriptions[0]
            description_ok = bool(description) and not description.startswith(("|", ">"))
            next_field = next((line for line in lines[line_index + 1:end] if line.strip()), "")
            description_ok = description_ok and not next_field[:1].isspace()
            if description.startswith(('"', "'")):
                quote = description[0]
                pattern = r'"(?:[^"\\]|\\.)*"' if quote == '"' else r"'(?:[^']|'')*'"
                description_ok = (description_ok and bool(description[1:-1].strip())
                                  and re.fullmatch(pattern, description) is not None)
        if not description_ok:
            errors.append(f"{folder.name} count=0 fix=write a one-line description")

        words = len(text.split())
        if words > WORD_CAP:
            errors.append(f"{folder.name} count={words} fix=move detail to references; limit is {WORD_CAP}")

        for reference in REFERENCE.findall(text):
            if not (folder / "references" / reference).is_file():
                errors.append(f"{folder.name} count=missing-reference fix=add references/{reference}")

    return errors


def main():
    errors = check()
    if errors:
        for error in errors:
            print(error)
        return 1
    print("skills: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
