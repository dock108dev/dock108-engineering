"""Conservative shell inspection. Never interpret embedded source as commands."""

import re
import shlex
from pathlib import Path


def without_heredocs(command):
    result, pending, quote = [], [], None
    for line in command.splitlines(keepends=True):
        if pending:
            delimiter, tabs = pending[0]
            candidate = line.rstrip("\r\n")
            if (candidate.lstrip("\t") if tabs else candidate) == delimiter:
                pending.pop(0)
            continue
        cleaned, i = [], 0
        while i < len(line):
            char = line[i]
            if char == "\\" and quote != "'":
                cleaned.append(line[i : i + 2])
                i += 2
                continue
            if quote:
                if char == quote:
                    quote = None
            elif char in "\"'":
                quote = char
            elif char == "#" and (i == 0 or line[i - 1].isspace()):
                cleaned.append("\n")
                break
            elif line[i : i + 3] == "<<<":
                raise ValueError("Here-string input")
            elif line[i : i + 2] == "<<" and line[i : i + 3] != "<<<":
                match = re.match(
                    r"<<(-?)\s*('([^']+)'|\"([^\"]+)\"|([A-Za-z_][A-Za-z0-9_]*))", line[i:]
                )
                if not match:
                    raise ValueError("Unsupported heredoc delimiter")
                pending.append((match[3] or match[4] or match[5], bool(match[1])))
                cleaned.append(" < /dev/null ")
                i += match.end()
                continue
            cleaned.append(char)
            i += 1
        result.append("".join(cleaned))
    if pending or quote:
        raise ValueError("Incomplete shell input")
    return "".join(result)


def segments(command):
    source = without_heredocs(command)
    if re.search(r"(?:^|[;\n])\s*(?:function\s+|[\w-]+\s*\(\s*\))", source):
        raise ValueError("Shell function definition")
    groups, current, quote, i = [], [], None, 0
    while i < len(source):
        char = source[i]
        if char == "\\" and quote != "'":
            current.append(source[i : i + 2])
            i += 2
            continue
        if quote:
            if char == quote:
                quote = None
        elif char in "\"'":
            quote = char
        elif char == "`" or source[i : i + 2] == "$(":
            raise ValueError("Shell substitution")
        elif char in ";&|\n":
            if current:
                groups.append(shlex.split("".join(current), comments=True))
                current = []
            i += 1
            continue
        current.append(char)
        i += 1
    if current:
        groups.append(shlex.split("".join(current), comments=True))
    groups = [g for g in groups if g]
    if any(g[0] in {"if", "then", "for", "while", "case", "do", "{"} for g in groups):
        raise ValueError("Shell control structure")
    return groups


def unwrap(tokens):
    tokens = list(tokens)
    while tokens:
        name = Path(tokens[0]).name
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[0]) or name in {
            "env",
            "time",
            "command",
            "exec",
        }:
            tokens = tokens[1:]
        elif (
            name in {"uv", "poetry", "pipenv", "npm", "pnpm", "yarn"}
            and len(tokens) > 1
            and tokens[1] in {"run", "exec"}
        ):
            # Keep package-manager run scripts intact for labels and detection.
            if name in {"npm", "pnpm", "yarn"} and tokens[1] == "run":
                break
            tokens = tokens[2:]
        elif name in {"npx", "bunx"}:
            tokens = tokens[1:]
        else:
            break
    return tokens


def invocations(command, depth=0):
    if depth > 4:
        raise ValueError("Nested shell limit")
    result = []
    for group in segments(command):
        group = unwrap(group)
        if not group:
            continue
        if (
            Path(group[0]).name in {"bash", "sh", "zsh"}
            and len(group) > 2
            and group[1] in {"-c", "-lc"}
        ):
            result.extend(invocations(group[2], depth + 1))
        else:
            result.append(group)
    return result
