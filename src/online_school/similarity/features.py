from __future__ import annotations

import ast
import io
import keyword
import tokenize
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from .models import SubmissionRecord

IGNORED_TOKENS = {
    tokenize.ENCODING,
    tokenize.ENDMARKER,
    tokenize.NL,
    tokenize.NEWLINE,
    tokenize.INDENT,
    tokenize.DEDENT,
    tokenize.COMMENT,
}

CONSTANT_NAMES = {"True", "False", "None"}
KEYWORDS = set(keyword.kwlist)


@dataclass(frozen=True, slots=True)
class CodeFeatures:
    tokens: tuple[tuple[str, int], ...]
    ngrams: frozenset[tuple[str, ...]]
    template_lines: frozenset[str]
    ast_shape: tuple[str, ...] | None
    ast_ngrams: frozenset[tuple[str, ...]]
    error: str | None


def _normalized_name(value: str) -> str:
    if value in CONSTANT_NAMES:
        return "<CONST>"
    if value in KEYWORDS:
        return value
    return "<NAME>"


def tokenize_code(
    code: str, template_lines: Iterable[str] = ()
) -> tuple[tuple[tuple[str, int], ...], str | None]:
    lines = code.splitlines()
    excluded = {line.strip() for line in template_lines if line.strip()}
    result: list[tuple[str, int]] = []
    error: str | None = None
    try:
        for token in tokenize.generate_tokens(io.StringIO(code).readline):
            if token.type in IGNORED_TOKENS or not token.string.strip():
                continue
            line_number = token.start[0]
            if 1 <= line_number <= len(lines) and lines[line_number - 1].strip() in excluded:
                continue
            if token.type == tokenize.STRING:
                normalized = "<STRING>"
            elif token.type == tokenize.NUMBER:
                normalized = "<NUMBER>"
            elif token.type == tokenize.NAME:
                normalized = _normalized_name(token.string)
            elif token.type == tokenize.OP:
                normalized = token.string
            else:
                continue
            result.append((normalized, line_number))
    except (tokenize.TokenError, IndentationError) as exc:
        error = f"TokenizeError: {exc}"
    return tuple(result), error


def token_stream(code: str, template_lines: Iterable[str] = ()) -> tuple[tuple[str, int], ...]:
    tokens, _ = tokenize_code(code, template_lines)
    return tokens


def _ngrams(values: tuple[str, ...], size: int) -> frozenset[tuple[str, ...]]:
    if len(values) < size:
        return frozenset()
    return frozenset(tuple(values[index : index + size]) for index in range(len(values) - size + 1))


def ast_shape(code: str) -> tuple[str, ...]:
    tree = ast.parse(code)
    names: dict[str, str] = {}

    def normalize_name(value: str) -> str:
        if value not in names:
            names[value] = f"VAR{len(names)}"
        return names[value]

    def visit(node: ast.AST) -> None:
        if isinstance(node, ast.Name):
            node.id = normalize_name(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            node.name = normalize_name(node.name)
        elif isinstance(node, ast.arg):
            node.arg = normalize_name(node.arg)
        elif isinstance(node, ast.Global):
            node.names = [normalize_name(name) for name in node.names]
        elif isinstance(node, ast.Nonlocal):
            node.names = [normalize_name(name) for name in node.names]
        elif isinstance(node, ast.Constant):
            node.value = "<CONST>"
            node.kind = None
        for child in ast.iter_child_nodes(node):
            visit(child)

    visit(tree)
    return tuple(ast.dump(tree, include_attributes=False).split())


def extract_features(record: SubmissionRecord, ngram_size: int = 3) -> CodeFeatures:
    tokens, token_error = tokenize_code(record.code, record.template_lines)
    values = tuple(token[0] for token in tokens)
    ngrams = _ngrams(values, ngram_size)
    shape: tuple[str, ...] | None
    ast_error: str | None = None
    try:
        shape = ast_shape(record.code)
    except SyntaxError as exc:
        shape = None
        ast_error = f"SyntaxError: {exc.msg}"
    error_parts = [item for item in (token_error, ast_error) if item]
    return CodeFeatures(
        tokens=tokens,
        ngrams=ngrams,
        template_lines=frozenset(line.strip() for line in record.template_lines if line.strip()),
        ast_shape=shape,
        ast_ngrams=_ngrams(shape, ngram_size) if shape is not None else frozenset(),
        error="; ".join(error_parts) if error_parts else None,
    )


def jaccard(left: frozenset[Any], right: frozenset[Any]) -> float | None:
    union = left | right
    if not union:
        return None
    return len(left & right) / len(union)
