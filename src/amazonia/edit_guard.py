"""Checks a worker edit before it is saved.
Never executes code.
"""


import ast
import json
import warnings
import hashlib

from .tool_errors import ToolError


QUOTES = chr(34) + chr(39)
BACKSLASH = chr(92)


def kind(name):
    if name.endswith('.py'):
        return 'python'
    if name.endswith('.json'):
        return 'json'
    return None


def parse_problem(name, text):
    if kind(name) is None or text is None:
        return None
    BOM = '\ufeff'
    if kind(name) == 'python':
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            try:
                # compile() also finds symbol-table errors ('return' outside function); it never runs code.
                compile(text.removeprefix(BOM), name, 'exec', dont_inherit=True)
                return None
            except SyntaxError as e:
                return (e.lineno, e.msg)
            except (ValueError, RecursionError, MemoryError):
                return None
    else:
        try:
            json.loads(text)
            return None
        except json.JSONDecodeError as e:
            return (e.lineno, e.msg)
        except (ValueError, RecursionError, MemoryError):
            return None


def escapes(text):
    index = 0
    length = len(text)
    backslash_count = 0
    state = 0  # 0 = code, 1 = comment, 2 = string
    quote = None
    triple = False
    while index < length:
        ch = text[index]
        if state == 0:
            if ch == '#':
                state = 1
            elif ch in QUOTES:
                if index + 2 < length and text[index] == text[index + 1] == text[index + 2]:
                    triple = True
                    quote = ch
                    state = 2
                    index += 2
                else:
                    triple = False
                    quote = ch
                    state = 2
            elif ch == BACKSLASH:
                if index + 1 < length:
                    nxt = text[index + 1]
                    if nxt == 'n':
                        backslash_count += 1
                        index += 1
                    elif nxt == 'u' and index + 5 < length and text[index + 2:index + 6] == '000a':
                        backslash_count += 1
                        index += 5
        elif state == 1:
            if ch == '\n':
                state = 0
        else:  # state == 2, inside string
            if ch == BACKSLASH:
                index += 1
            elif ch == quote:
                if triple:
                    if index + 2 < length and text[index] == text[index + 1] == text[index + 2]:
                        state = 0
                        index += 2
                else:
                    state = 0
            elif ch == '\n' and not triple:
                state = 0
        index += 1
    return backslash_count


def definitions(text):
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return set()
    result = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            result.add(node.name)
        elif isinstance(node, ast.ClassDef):
            result.add(node.name)
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if item.name.startswith('test'):
                        result.add(f'{node.name}.{item.name}')
    return result


class EditGuard:
    def __init__(self):
        self.confirmed = set()

    def check(self, name, before, after, *, whole_file=False, before_name=None):
        if kind(name) == 'python':
            after_escapes = escapes(after)
            before_escapes = escapes(before or '')
            if after_escapes > before_escapes:
                raise ToolError(
                    'INVALID_PATCH_SYNTAX',
                    'Not saved: the new text has a literal backslash-n (or backslash-u000a) outside a string, '
                    'which means its newlines were escaped. Send real line breaks. The file is unchanged.',
                    retryable=True
                )
        problem = parse_problem(name, after)
        if problem is not None:
            line_number, message = problem
            check_name = before_name if before_name is not None else name
            before_problem = parse_problem(check_name, before)
            if before_problem is None:
                raise ToolError(
                    'INVALID_PATCH_SYNTAX',
                    f'Not saved: the result does not parse (line {line_number}: {message}). The file is unchanged; fix the text and call again.',
                    retryable=True,
                    line=line_number
                )
        if whole_file and before is not None and kind(name) == 'python':
            if parse_problem(name, before) is None:
                removed = sorted(definitions(before) - definitions(after))
                if removed:
                    digest = hashlib.sha256((name + chr(0) + after).encode()).hexdigest()
                    if digest in self.confirmed:
                        return None
                    self.confirmed.add(digest)
                    removed_preview = removed[:20]
                    removed_list = ', '.join(removed_preview)
                    raise ToolError(
                        'OPERATION_BLOCKED',
                        f'Not saved: this write_code would remove {len(removed)} existing top-level definition(s): {removed_list}. '
                        'The file is unchanged. To change part of a file use edit_code. If removing them is intended, call write_code again with exactly the same path and content.',
                        retryable=True,
                        removed=removed_preview
                    )
        return None
