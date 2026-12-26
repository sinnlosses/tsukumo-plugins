"""ファイルの行のうち、行頭からコメントの行の番号を求める。

コードの行末に付いたコメントと、Python の docstring は数えない。文字列リテラルの中の `//` や `*` を
コメントと見誤ることがある。
"""

from __future__ import annotations

LINE_MARKS = {
    ".ts": ("//",), ".tsx": ("//",), ".js": ("//",), ".jsx": ("//",), ".mjs": ("//",),
    ".java": ("//",), ".kt": ("//",), ".scala": ("//",), ".go": ("//",), ".rs": ("//",),
    ".swift": ("//",), ".c": ("//",), ".h": ("//",), ".cpp": ("//",), ".cs": ("//",),
    ".py": ("#",), ".rb": ("#",), ".sh": ("#",),
}
C_LIKE = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".java", ".kt", ".scala", ".go", ".rs",
          ".swift", ".c", ".h", ".cpp", ".cs"}


def comment_line_numbers(lines: list[str], ext: str) -> set[int]:
    """コメントの行の番号（1始まり）。空行は含めない。`ext` が `LINE_MARKS` に無ければ空。"""
    marks = LINE_MARKS.get(ext)
    if marks is None:
        return set()
    c_like = ext in C_LIKE
    found: set[int] = set()
    in_block = False
    for number, raw in enumerate(lines, 1):
        text = raw.strip()
        if not text:
            continue
        opens_block = c_like and text.startswith("/*")
        if in_block or opens_block or text.startswith(marks):
            found.add(number)
        if in_block or opens_block:
            in_block = "*/" not in text
    return found
