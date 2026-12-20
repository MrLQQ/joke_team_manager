"""Create a reproducible, allowlisted project-local Skill archive."""

import hashlib
import os
import re
import tempfile
import zipfile
from pathlib import Path

NAME = "joke_team_manager"
ROOT = Path(__file__).resolve().parents[1]
FILES = (
    "SKILL.md",
    "agents/openai.yaml",
    "assets/LANDING.md",
    "assets/PRD.md",
    "assets/model-guide.json",
    "references/adoption.md",
    "references/prd.md",
    "references/models.md",
    "references/work.md",
    "references/quality.md",
    "references/landing.md",
    "references/notifications.md",
    "scripts/team.py",
    "scripts/store.py",
    "scripts/prd.py",
    "scripts/catalog.py",
    "scripts/advanced.py",
    "scripts/selection.py",
    "scripts/work.py",
    "scripts/quality.py",
    "scripts/landing.py",
    "scripts/notifications.py",
)


def collect(root):
    package = root / NAME
    files = {}
    for filename in FILES:
        path = package / filename
        if path.resolve() != path or not path.is_file():
            raise ValueError(f"Missing or linked file: {filename}")
        content = path.read_bytes()
        if filename.endswith(".md"):
            doc = content.decode()
            for link in re.findall(r"\]\(([^)]+)\)", doc):
                if link.startswith(("https://", "#")):
                    continue
                dest = (path.parent / link.split("#")[0]).resolve().relative_to(package)
                if dest.as_posix() not in FILES:
                    raise ValueError(f"Missing reference in {filename}: {link}")
        if filename.endswith(".py"):
            compile(content, filename, "exec")
        files[f"{NAME}/{filename}"] = content
    if f"\nname: {NAME}\n" not in files[f"{NAME}/SKILL.md"].decode():
        raise ValueError("Skill name mismatch")
    return files


def main():
    files = collect(ROOT)
    directory = ROOT / "dist"
    if directory.is_symlink():
        raise ValueError("dist must be a local directory")
    directory.mkdir(exist_ok=True)
    output = directory / f"{NAME}.zip"
    with tempfile.TemporaryDirectory(dir=directory) as folder:
        temp = Path(folder) / output.name
        with zipfile.ZipFile(temp, "w") as bundle:
            for name, content in files.items():
                info = zipfile.ZipInfo(name)
                info.external_attr = 0o100644 << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                bundle.writestr(info, content)
        with zipfile.ZipFile(temp) as bundle:
            if bundle.namelist() != list(files) or any(
                bundle.read(k) != v for k, v in files.items()
            ):
                raise ValueError("Archive verification failed")
        os.replace(temp, output)
    print(
        f"{output.relative_to(ROOT)}  {len(files)} files  SHA-256 {hashlib.sha256(output.read_bytes()).hexdigest()}"
    )


if __name__ == "__main__":
    main()
