#!/usr/bin/env python3
"""Scala の .scala を字句で読み、dependency-cruiser と同じ形の依存の JSON を標準出力へ書く。

使い方（リポジトリの根を cwd にして打つ）:
  python3 scala_dependencies.py [走査するディレクトリ ...] > dependencies.json

出力は {"modules": [{"source": <cwd からの相対パス>, "dependencies": [{"resolved": <同じ>}]}]} で、
source 順・resolved 順に並べ、依存の無いファイルも並べる。summary.ruleSetUsed.forbidden は出さない
（意図したエッジは地図の定義に書いたものだけになる）。ディレクトリの既定は .。target/ と道具の隠しディレクトリは読まない。
渡したディレクトリが無ければ標準エラーに1行を出して終了コード 2。標準ライブラリだけで動く。

解決の範囲:
- 明示の import（{C, D => E}・C as D を含む）は、そのパッケージでトップレベルの C を定義するファイルへ張る。
  候補は完全名 → 見えるパッケージを内から外へ前置した相対の名前の順で、最初に当たった候補を採る（_root_. で始まれば完全名だけ）。
  当て方は最長のパッケージ＋名前（a.b.C.member と a.b.C._ は a.b の C）。C => _ は張らない
- ワイルドカードの import（a.b._・a.b.*・a.b.given）と見えるパッケージ（連ねた package の親を含む）は、
  本文に名前が出る定義のファイルにだけ張る。本文の語は import・package の句を除き、明示の import の別名を引いたもの
- 名前を定義するファイルが複数なら全部へ張る。自分自身へは張らない

字句:
- コメント（入れ子を含む）・文字列（三重引用符・補間の文字列部分・エスケープ）・文字リテラルを、長さと改行の位置を変えずに空白にしてから読む。補間の ${…} と $名前 は残す
- package a { … } は package a と同じ。package object x { … } の中身は x のパッケージのトップレベル
- トップレベルは、包む波括弧がすべて package の塊で、字下げがその塊の最初の文の字下げ以下の定義（Scala 3 の字下げ構文の中身は外れる）
- 索引に入れるのは class・trait・object・enum・type・def・val・var・名前つきの given。無名の given と extension のメソッドは入れない

限界:
- 同じパッケージとワイルドカードの名前は字句で照合するので、トップレベルの名前と同じ局所の名前があると過大なエッジになる
- 局所の import のスコープは区別せず、ファイル全体に効くものとして読む。export 句は追わない
- 1ファイルの兄弟の波括弧 package は、どちらのパッケージも見えるものとして読む。字下げ構文の package a: の塊は読まない
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass

SKIPPED_DIRECTORIES = frozenset(
    {"target", ".bloop", ".metals", ".bsp", ".git", ".idea", ".vscode", ".scala-build", "node_modules"}
)
DEFINERS = frozenset({"class", "trait", "object", "enum", "type", "def", "val", "var", "given"})
MODIFIERS = frozenset(
    {"abstract", "case", "erased", "final", "implicit", "infix", "inline", "lazy", "opaque", "open", "override"}
    | {"private", "protected", "sealed", "transparent"}
)
WILDCARDS = frozenset({"_", "*", "given"})
RENAMES = frozenset({"=>", "⇒", "as"})
TOKEN = re.compile(r"(?P<name>`[^`\n]+`|[^\W\d]\w*)|\d\w*|=>|\n|[^\s\w]")
NAME_AT = re.compile(r"[^\W\d]\w*")


@dataclass(frozen=True)
class ScalaFile:
    path: str
    visible: tuple[str, ...]
    defines: frozenset[tuple[str, str]]
    explicit: frozenset[str]
    wildcards: frozenset[str]
    words: frozenset[str]


Index = dict[str, dict[str, set[str]]]


@dataclass(frozen=True)
class Token:
    text: str
    indent: int
    name: bool


@dataclass
class Region:
    package: bool
    name: str
    base: int | None = None


@dataclass
class CodeFrame:
    depth: int = 0


@dataclass(frozen=True)
class StringFrame:
    interpolated: bool
    triple: bool


def blank_literals(text: str) -> str:
    out = list(text)
    n = len(text)

    def blank(start, end):
        for k in range(start, min(end, n)):
            if out[k] != "\n":
                out[k] = " "

    frames: list[CodeFrame | StringFrame] = [CodeFrame()]
    i = 0
    while i < n:
        frame = frames[-1]
        c = text[i]
        if isinstance(frame, StringFrame):
            if frame.triple and text.startswith('"""', i):
                end = i + 3
                while end < n and text[end] == '"':
                    end += 1
                blank(i, end)
                frames.pop()
                i = end
            elif not frame.triple and c in '"\n':
                blank(i, i + 1)
                frames.pop()
                i += 1
            elif frame.interpolated and c == "$":
                following = text[i + 1 : i + 2]
                name = NAME_AT.match(text, i + 1)
                if following == "{":
                    frames.append(CodeFrame())
                    i += 2
                elif following in ('$', '"'):
                    blank(i, i + 2)
                    i += 2
                elif name:
                    i = name.end()
                else:
                    blank(i, i + 1)
                    i += 1
            elif c == "\\" and not frame.triple:
                blank(i, i + 2)
                i += 2
            else:
                blank(i, i + 1)
                i += 1
        elif text.startswith("//", i):
            end = text.find("\n", i)
            end = n if end == -1 else end
            blank(i, end)
            i = end
        elif text.startswith("/*", i):
            end = comment_end(text, i)
            blank(i, end)
            i = end
        elif c == '"':
            interpolated = i > 0 and (text[i - 1].isalnum() or text[i - 1] == "_")
            width = 3 if text.startswith('"""', i) else 1
            blank(i, i + width)
            frames.append(StringFrame(interpolated, width == 3))
            i += width
        elif c == "'" and (end := char_literal_end(text, i)):
            blank(i, end)
            i = end
        elif c == "{":
            frame.depth += 1
            i += 1
        elif c == "}" and frame.depth == 0 and len(frames) > 1:
            frames.pop()
            i += 1
        else:
            if c == "}":
                frame.depth -= 1
            i += 1
    return "".join(out)


def comment_end(text, i):
    depth = 0
    while i < len(text):
        if text.startswith("/*", i):
            depth += 1
            i += 2
        elif text.startswith("*/", i):
            depth -= 1
            i += 2
            if depth == 0:
                return i
        else:
            i += 1
    return len(text)


def char_literal_end(text, i):
    if text.startswith("\\", i + 1):
        end = text.find("'", i + 3)
        newline = text.find("\n", i)
        if end != -1 and (newline == -1 or end < newline):
            return end + 1
        return None
    if i + 2 < len(text) and text[i + 2] == "'" and text[i + 1] != "\n":
        return i + 3
    return None


def tokenize(text):
    indents = [len(line) - len(line.lstrip(" \t")) for line in text.split("\n")]
    tokens = []
    line = 0
    for match in TOKEN.finditer(text):
        value = match.group()
        if match.group("name"):
            tokens.append(Token(value.strip("`"), indents[line], True))
        else:
            tokens.append(Token(value, indents[line], False))
        if value == "\n":
            line += 1
    return tokens


def join(parent, child):
    return f"{parent}.{child}" if parent else child


def skip_group(tokens, k):
    closing = {"(": ")", "[": "]", "{": "}"}[tokens[k].text]
    opening = tokens[k].text
    depth = 0
    while k < len(tokens):
        if tokens[k].text == opening:
            depth += 1
        elif tokens[k].text == closing:
            depth -= 1
            if depth == 0:
                return k + 1
        k += 1
    return k


def skip_dotted(tokens, k):
    while k < len(tokens) and tokens[k].name:
        k += 1
        if k < len(tokens) and tokens[k].text == ".":
            k += 1
        else:
            break
    return k


def defined_name(tokens, i):
    k = i
    while k < len(tokens):
        value = tokens[k].text
        if value == "@":
            k = skip_dotted(tokens, k + 1)
            while k < len(tokens) and tokens[k].text in ("(", "["):
                k = skip_group(tokens, k)
        elif value in MODIFIERS:
            k += 1
            if value in ("private", "protected") and k < len(tokens) and tokens[k].text == "[":
                k = skip_group(tokens, k)
        else:
            break
    if k + 1 >= len(tokens) or tokens[k].text not in DEFINERS or not tokens[k + 1].name:
        return None
    if tokens[k].text == "given":
        after = k + 2
        while after < len(tokens) and tokens[after].text in ("[", "("):
            after = skip_group(tokens, after)
        if after >= len(tokens) or tokens[after].text != ":":
            return None
    return tokens[k + 1].text


def read_package(tokens, k, current):
    if k + 1 < len(tokens) and tokens[k].text == "object" and tokens[k + 1].name:
        return (join(current, tokens[k + 1].text), True), k + 2
    end = skip_dotted(tokens, k)
    parts = [t.text for t in tokens[k:end] if t.name]
    return ((join(current, ".".join(parts)), False) if parts else None), end


def import_end(tokens, k):
    depth = 0
    while k < len(tokens):
        value = tokens[k].text
        if value == "{":
            depth += 1
        elif value == "}":
            if depth == 0:
                return k
            depth -= 1
        elif depth == 0 and (value == ";" or (value == "\n" and tokens[k - 1].text != ",")):
            return k
        k += 1
    return k


def split_top(tokens):
    parts = [[]]
    depth = 0
    for token in tokens:
        if token.text == "\n":
            continue
        if token.text == "," and depth == 0:
            parts.append([])
            continue
        if token.text == "{":
            depth += 1
        elif token.text == "}":
            depth -= 1
        parts[-1].append(token)
    return [part for part in parts if part]


@dataclass
class Imports:
    explicit: set[str]
    wildcards: set[str]
    aliases: set[str]

    def wildcard(self, path):
        if path:
            self.wildcards.add(".".join(path))
            self.explicit.add(".".join(path))

    def member(self, path, name, alias):
        if alias != "_":
            self.explicit.add(".".join([*path, name]))
            self.aliases.add(alias)

    def read(self, tokens):
        for part in split_top(tokens):
            self.read_expression(part)

    def read_expression(self, part):
        path = []
        for k, token in enumerate(part):
            if token.text == "{":
                for selector in split_top(part[k + 1 : skip_group(part, k) - 1]):
                    self.read_selector(path, selector)
                return
            if token.text in WILDCARDS:
                self.wildcard(path)
                return
            if token.text == "as" and path and part[k - 1].text != "." and k + 1 < len(part):
                self.member(path[:-1], path[-1], part[k + 1].text)
                return
            if token.name:
                path.append(token.text)
        if path:
            self.member(path[:-1], path[-1], path[-1])

    def read_selector(self, path, selector):
        if selector[0].text in WILDCARDS:
            self.wildcard(path)
        elif selector[0].name:
            renamed = len(selector) >= 3 and selector[1].text in RENAMES
            self.member(path, selector[0].text, selector[2].text if renamed else selector[0].text)


def read_file(path: str, text: str) -> ScalaFile:
    tokens = tokenize(blank_literals(text))
    regions = [Region(True, "")]
    visible: list[str] = []
    defines: set[tuple[str, str]] = set()
    imports = Imports(set(), set(), set())
    words: set[str] = set()
    pending = None

    def see(package):
        if package not in visible:
            visible.append(package)

    start = True
    i = 0
    while i < len(tokens):
        token = tokens[i]
        region = regions[-1]
        if token.text in ("\n", ";"):
            if pending and not pending[1]:
                region.name = pending[0]
                see(pending[0])
            pending = None
            start = True
        elif token.text == "{":
            if pending:
                regions.append(Region(True, pending[0]))
                see(pending[0])
                pending = None
            else:
                regions.append(Region(False, region.name))
            start = True
        elif token.text == "}":
            if len(regions) > 1:
                regions.pop()
            start = True
        elif start:
            start = False
            if region.package and region.base is None:
                region.base = token.indent
            if token.text == "import":
                end = import_end(tokens, i + 1)
                imports.read(tokens[i + 1 : end])
                i = end
                continue
            if token.text == "package" and region.package:
                pending, i = read_package(tokens, i + 1, region.name)
                continue
            if region.package and token.indent <= region.base:
                name = defined_name(tokens, i)
                if name:
                    defines.add((region.name, name))
            if token.name:
                words.add(token.text)
        elif token.name:
            words.add(token.text)
        i += 1
    if pending and not pending[1]:
        see(pending[0])
    return ScalaFile(
        path=path,
        visible=tuple(visible) or ("",),
        defines=frozenset(defines),
        explicit=frozenset(imports.explicit),
        wildcards=frozenset(imports.wildcards),
        words=frozenset(words - imports.aliases),
    )


def build_index(files: list[ScalaFile]) -> Index:
    index: Index = {}
    for f in files:
        for package, name in f.defines:
            index.setdefault(package, {}).setdefault(name, set()).add(f.path)
    return index


def candidates(name, visible):
    if name.startswith("_root_."):
        return [name.removeprefix("_root_.")]
    return [name] + [f"{package}.{name}" for package in reversed(visible) if package]


def lookup(name, index):
    parts = name.split(".")
    for cut in range(len(parts) - 1, -1, -1):
        found = index.get(".".join(parts[:cut]), {}).get(parts[cut])
        if found:
            return found
    return set()


def dependencies(f: ScalaFile, index: Index) -> set[str]:
    found: set[str] = set()
    for name in f.explicit:
        for candidate in candidates(name, f.visible):
            hit = lookup(candidate, index)
            if hit:
                found |= hit
                break
    packages = set(f.visible)
    for name in f.wildcards:
        package = next((c for c in candidates(name, f.visible) if c in index), None)
        if package is not None:
            packages.add(package)
    for package in packages:
        for name, defined in index.get(package, {}).items():
            if name in f.words:
                found |= defined
    found.discard(f.path)
    return found


def scala_paths(directories):
    found = set()
    for directory in directories:
        for root, subdirectories, names in os.walk(directory):
            subdirectories[:] = [d for d in subdirectories if d not in SKIPPED_DIRECTORIES]
            for name in names:
                if name.endswith(".scala"):
                    found.add(os.path.relpath(os.path.join(root, name)).replace(os.sep, "/"))
    return sorted(found)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("directories", nargs="*", default=["."])
    args = parser.parse_args(argv)
    for directory in args.directories:
        if not os.path.isdir(directory):
            print(f"走査するディレクトリが無い: {directory}", file=sys.stderr)
            return 2
    files = []
    for path in scala_paths(args.directories):
        with open(path, encoding="utf-8", errors="replace") as handle:
            files.append(read_file(path, handle.read()))
    index = build_index(files)
    modules = [
        {"source": f.path, "dependencies": [{"resolved": r} for r in sorted(dependencies(f, index))]} for f in files
    ]
    json.dump({"modules": modules}, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
