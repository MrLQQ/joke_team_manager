"""Create one project Landing and update named sections with optimistic locking."""

import argparse
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parents[1] / "assets" / "LANDING.md"
KEYS = ("goal", "roles", "structure", "run", "verify", "release", "limits")
BLOCK = re.compile(
    r"^<!-- jtm:(\w+) ([a-f0-9]{64}) -->\r?\n(.*?)\r?\n<!-- /jtm:\1 -->(?=\r?$)",
    re.MULTILINE | re.DOTALL,
)


def digest(content):
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def managed(key, text):
    text = text.replace("\r\n", "\n").strip("\n")
    if not text.strip() or "\0" in text or "jtm:" in text or "\r" in text:
        raise ValueError("章节不能为空或包含保留标记、无效换行或空字符")
    return f"<!-- jtm:{key} {digest(text)} -->\n{text}\n<!-- /jtm:{key} -->"


def initial(project, goal, empty):
    if (
        not project.strip()
        or len(project.splitlines()) != 1
        or "jtm:" in project
        or "\0" in project
    ):
        raise ValueError("项目名称必须为非空单行文本")
    values = {
        "{{goal}}": goal or "本轮目标尚待确认。PM 在首次派工前核实用户场景和通过条件。",
        "{{run}}": ("尚无可运行版本。" if empty else "现有运行方式待核实。")
        + "开发在首次提测前补齐工作目录、环境依赖、启动步骤和预期现象。实测前标明未验证。",
    }
    title, *parts = TEMPLATE.read_text(encoding="utf-8").split("\n## ")
    blocks = [title.strip().replace("{{project}}", project.strip())]
    for key, part in zip(KEYS, parts, strict=True):
        heading, body = part.strip().split("\n", 1)
        body = values.get(body.strip(), body.strip())
        blocks.append(f"## {heading}\n\n{managed(key, body)}")
    return "\n\n".join(blocks) + "\n"


def sections(content):
    blocks = {}
    for match in BLOCK.finditer(content):
        key = match[1]
        if key not in KEYS or key in blocks:
            raise ValueError("章节标记重复或未知，请手动核对")
        blocks[key] = match
    if content.count("<!-- jtm:") + content.count("<!-- /jtm:") != 2 * len(blocks):
        raise ValueError("章节标记不完整，请手动核对")
    return blocks


def edited(block):
    return digest(block[3].replace("\r\n", "\n")) != block[2]


def read(path):
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(mode):
        raise ValueError("目标须为普通文件，不能是符号链接")
    return path.read_bytes().decode("utf-8")


def write_checked(path, old, new):
    # Only cooperating writers share this lock. Re-read before replacing the file.
    lock = path.with_name("." + path.name + ".jtm-lock")
    lock.mkdir()
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
            tmp = Path(f.name)
            f.write(new.encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
        if read(path) != old:
            raise ValueError("文件在写入前已改变，请重新检查")
        if old is None:
            os.link(tmp, path)  # Exclusive creation, even with another writer.
        else:
            tmp.chmod(stat.S_IMODE(path.stat().st_mode))
            os.replace(tmp, path)
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)
        lock.rmdir()


def execute(args):
    path = args.path.absolute()
    aliases = {Path("/tmp"), Path("/var")} if sys.platform == "darwin" else set()
    if (
        path.suffix.lower() != ".md"
        or ".." in path.parts
        or any(p.is_symlink() and p not in aliases for p in path.parents)
    ):
        raise ValueError("请直接指定真实目录中的 Markdown 文件路径，不能包含上级跳转")
    path = path.parent.resolve(strict=True) / path.name
    old = read(path)
    new = old
    if old is None:
        if args.action != "init":
            raise ValueError("未找到项目 Landing，请先检查共享入口")
        new = initial(args.project, args.goal, args.empty)
    elif args.action == "update":
        if digest(old) != args.expected:
            raise ValueError("版本已变化，请重新读取文件并合并修改")
        block = sections(old).get(args.key)
        if not block:
            raise ValueError("缺少受管章节，请沿用现有文档结构人工合并")
        if edited(block) and not args.merged:
            raise ValueError("章节已有手写改动，请保留这些内容，合并后使用 --merged")
        text = sys.stdin.read() if args.text == "-" else args.text
        replacement = managed(args.key, text)
        if "\r\n" in block[0]:
            replacement = replacement.replace("\n", "\r\n")
        new = old[: block.start()] + replacement + old[block.end() :]
    blocks = sections(new)
    if new != old:
        write_checked(path, old, new)
    return {
        "path": str(path),
        "revision": digest(new),
        "changed": new != old,
        "sections": list(blocks),
        "edited": [k for k, b in blocks.items() if edited(b)],
    }


def main():
    parser = argparse.ArgumentParser(description="维护项目级 Landing 文档")
    parser.add_argument("--path", type=Path, required=True, help="项目约定的 Markdown 文件")
    commands = parser.add_subparsers(dest="action", required=True)
    init = commands.add_parser("init", help="仅在文件不存在时创建")
    init.add_argument("--project", required=True)
    init.add_argument("--goal", help="已确认的目标及验收条件")
    init.add_argument("--empty", action="store_true", help="项目尚无可运行版本")
    commands.add_parser("inspect", help="读取版本和受管章节")
    update = commands.add_parser("update", help="替换一个受管章节的正文")
    update.add_argument("key", choices=KEYS)
    update.add_argument("--text", required=True, help="完整章节正文，使用 - 从标准输入读取")
    update.add_argument("--expected", required=True, help="读取文件时的 revision")
    update.add_argument("--merged", action="store_true", help="已检查并保留手写改动")
    try:
        print(json.dumps(execute(parser.parse_args()), ensure_ascii=False))
    except (ValueError, OSError) as error:
        parser.exit(1, json.dumps({"error": str(error)}, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
