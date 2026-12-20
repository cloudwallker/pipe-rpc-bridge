"""Print a section of the project handbook as a UTF-8 prompt for an AI reader."""

import argparse
import json
from pathlib import Path
import re
import sys


SOURCE = "docs/technical-reference.zh-CN.md"
HANDBOOK = Path(__file__).resolve().parents[1] / SOURCE
MAX_UNITS = 2048  # TaskHttp.validPrompt uses Java String.length().


def read_section(heading, lines=None):
    if lines is None:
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


def search_topics(topics, terms):
    """Require every term within one topic, reading at most one handbook snapshot."""
    lines = None
    matches = {}
    for key, title in topics.items():
        catalog = key.casefold(), title.casefold()
        remaining = [term for term in terms if not any(term in value for value in catalog)]
        if remaining:
            if lines is None:
                lines = HANDBOOK.read_text(encoding="utf-8").splitlines()
            excerpt = read_section(title, lines).casefold()
            if not all(term in excerpt for term in remaining):
                continue
        matches[key] = title
    return matches


def prompt(heading, lines=None):
    excerpt = read_section(heading, lines)
    return f"Pipe RPC Bridge · {heading.lstrip('# ')}\n来源：{SOURCE}\n\n{excerpt}\n"


def catalog(topics):
    """Budget for the question itself, including the prompt separator in the cost."""
    lines = HANDBOOK.read_text(encoding="utf-8").splitlines()
    entries = []
    for key, heading in topics.items():
        text = prompt(heading, lines)
        used = len(text.encode("utf-16-le")) // 2
        extra = len("\n问题：\n".encode("utf-16-le")) // 2
        entries.append({"key": key, "title": heading.lstrip("# "), "used": used,
                        "question_units": MAX_UNITS - used - extra})
    return entries


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    try:
        topics = json.loads(HANDBOOK.with_name("project-topics.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        parser.exit(1, "Could not read docs/project-topics.json.\n")
    parser.add_argument("topic", choices=topics, nargs="?")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--find", metavar="TEXT", help="find topics by key or heading")
    mode.add_argument("--search", action="append", metavar="TEXT", help="match all terms in the same topic")
    mode.add_argument("--list", action="store_true", help="list the available topics")
    question = parser.add_mutually_exclusive_group()
    question.add_argument("--question", help="include a question after the excerpt")
    question.add_argument("--question-stdin", action="store_true", help="read a UTF-8 question from stdin")
    parser.add_argument("--budget", action="store_true", help="print the UTF-16 prompt size and remaining capacity as JSON")
    parser.add_argument("--catalog-json", action="store_true", help="show topic and question budgets as JSON")
    args = parser.parse_args()
    if args.list or args.find is not None or args.search is not None or args.catalog_json:
        if args.topic or args.question is not None or args.question_stdin or args.budget:
            parser.error("topic listing takes no topic, question or budget mode")
        if args.search is not None:
            terms = [query.strip().casefold() for query in args.search]
            if not all(terms):
                parser.error("--search requires nonblank text")
            try:
                topics = search_topics(topics, terms)
            except (OSError, ValueError):
                parser.exit(1, f"Could not search sections in {SOURCE}.\n")
        if args.find is not None:
            term = args.find.strip().casefold()
            if not term:
                parser.error("--find requires nonblank text")
            topics = {key: title for key, title in topics.items()
                      if term in key.casefold() or term in title.casefold()}
        if args.catalog_json:
            try:
                print(json.dumps(catalog(topics), ensure_ascii=True))
            except (OSError, ValueError):
                parser.exit(1, f"Could not build catalog from {SOURCE}.\n")
            return
        output = "".join(f"{key}\t{heading.lstrip('# ')}\n" for key, heading in topics.items())
    else:
        if not args.topic:
            parser.error("select a topic or use --list")
        heading = topics[args.topic]
        try:
            output = prompt(heading)
        except (OSError, ValueError):
            parser.exit(1, f"Could not read the {args.topic} section in {SOURCE}.\n")
        if args.question_stdin:
            # A UTF-16 code unit takes at most three UTF-8 bytes. Allow a BOM and final CRLF.
            limit = 3 * MAX_UNITS + 5
            try:
                data = sys.stdin.buffer.read(limit + 1)
                if len(data) > limit:
                    parser.error("question exceeds the input byte limit")
                args.question = data.decode("utf-8-sig")
            except (UnicodeDecodeError, OSError):
                parser.error("could not read a UTF-8 question")
            if args.question.endswith("\n"):
                args.question = args.question[:-2] if args.question.endswith("\r\n") else args.question[:-1]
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
        if args.budget:
            print(json.dumps({"used": units, "limit": MAX_UNITS, "remaining": MAX_UNITS - units}))
            return
        if units > MAX_UNITS:
            parser.error(f"prompt is {units} UTF-16 units; limit {MAX_UNITS} (over by {units - MAX_UNITS})")
    sys.stdout.buffer.write(output.encode("utf-8"))


if __name__ == "__main__":
    main()
