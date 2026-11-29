"""Print a section of the project handbook as a UTF-8 prompt for an AI reader."""

import argparse
from pathlib import Path
import re
import sys


SOURCE = "docs/technical-reference.zh-CN.md"
HANDBOOK = Path(__file__).resolve().parents[1] / SOURCE
MAX_UNITS = 2048  # TaskHttp.validPrompt uses Java String.length().
TOPICS = {
    "overview": "## 1. 一份任务经过哪些进程",
    "setup": "## 2. 从源码跑通一次",
    "tasks": "## 3. 任务身份、接口与续读",
    "isolation": "## 4. 三层并发与账号隔离",
    "pipes": "### 管道读写与事件队列",
    "tools": "### 工具取消与断线",
    "cleanup": "### JVM 退出与进程树回收",
    "desktop": "## 6. 桌面端的恢复边界",
    "packaging": "## 7. Electron 如何分发 x64 和 arm64 预编译包",
    "signing": "## 8. Linux 包的签名、安装与升级",
    "diagnosis": "## 9. 值班时先判断哪一段出问题",
    "verify": "## 10. 如何复跑验证",
}


def read_section(heading):
    lines = HANDBOOK.read_text(encoding="utf-8").splitlines()
    start = lines.index(heading) + 1
    depth = heading.index(" ")
    end_heading = re.compile(r"^#{1,%d} " % depth)
    fence = ""
    for end in range(start, len(lines)):
        line = lines[end]
        if fence:
            if line.rstrip() == fence:
                fence = ""
        elif end_heading.match(line):
            break
        else:
            opening = re.match(r"^(`{3,}|~{3,})", line)
            if opening:
                fence = opening.group(1)
    else:
        end = len(lines)
    section = "\n".join(lines[start:end]).strip()
    if not section:
        raise ValueError("empty section")
    return section


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("topic", choices=TOPICS, nargs="?")
    parser.add_argument("--list", action="store_true", help="list the available topics")
    parser.add_argument("--question", help="include a question after the excerpt")
    args = parser.parse_args()
    if args.list:
        if args.topic or args.question is not None:
            parser.error("--list takes no topic or question")
        output = "".join(f"{key}\t{heading.lstrip('# ')}\n" for key, heading in TOPICS.items())
    else:
        if not args.topic:
            parser.error("select a topic or use --list")
        heading = TOPICS[args.topic]
        try:
            excerpt = read_section(heading)
        except (OSError, ValueError):
            parser.exit(1, f"Could not read the {args.topic} section in {SOURCE}.\n")
        output = f"Pipe RPC Bridge · {heading.lstrip('# ')}\n来源：{SOURCE}\n\n{excerpt}\n"
        if args.question is not None:
            if not args.question.strip():
                parser.error("--question must contain text")
            output += f"\n问题：{args.question}\n"
        if "\0" in output:
            parser.error("the prompt contains a NUL character")
        try:
            units = len(output.encode("utf-16-le")) // 2
        except UnicodeEncodeError:
            parser.error("the prompt contains invalid Unicode")
        if units > MAX_UNITS:
            parser.error(f"prompt is {units} UTF-16 units; limit {MAX_UNITS} (over by {units - MAX_UNITS})")
    sys.stdout.buffer.write(output.encode("utf-8"))


if __name__ == "__main__":
    main()
