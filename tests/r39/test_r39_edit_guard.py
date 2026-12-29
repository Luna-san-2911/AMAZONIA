import pytest

from amazonia.edit_guard import EditGuard, definitions, escapes, parse_problem
from amazonia.tool_errors import ToolError

BS = chr(92)
NL = chr(10)


def refused(guard, code, *args, **kwargs):
    with pytest.raises(ToolError) as exc:
        guard.check(*args, **kwargs)
    assert exc.value.details['code'] == code
    return exc.value.details


def test_escapes_counts_only_outside_strings():
    inside = NL.join([
        "a = 'x\\ny'",
        'b = "x\\ny"',
        "c = '''x\\ny'''",
        'd = """x\\ny"""',
        "e = r'x\\ny'",
        "f = b'x\\ny'",
        "g = f'{a}\\ny'",
        "# x\\ny",
        'h = 1 \\\\',
        '    + 2',
    ])
    assert escapes(inside) == 0
    assert escapes('x = 1' + BS + 'n' + 'y = 2') == 1
    assert escapes('x = 1' + BS + 'u000a' + 'y = 2') == 1


def test_parse_problem():
    assert parse_problem('m.py', 'x = 1') is None
    assert parse_problem('d.json', '{"x": 1}') is None
    assert parse_problem('m.py', 'def f(:')[0] == 1
    assert parse_problem('d.json', '{bad')[0] == 1
    assert parse_problem('notes.txt', 'def f(:') is None


def test_definitions():
    source = NL.join([
        'def a():',
        '    pass',
        'async def b():',
        '    pass',
        'class C:',
        '    def test_x(self):',
        '        pass',
        '    def helper(self):',
        '        pass',
        'class TestD:',
        '    def test_y(self):',
        '        pass',
    ])
    expected = {'a', 'b', 'C', 'C.test_x', 'TestD', 'TestD.test_y'}
    assert definitions(source) == expected
    assert definitions('def f(:') == set()


def test_check_refuses_new_syntax_error():
    guard = EditGuard()
    code = 'INVALID_PATCH_SYNTAX'
    assert refused(guard, code, 'm.py', 'x = 1', 'x = (')['line'] == 1
    assert guard.check('m.py', 'x = (', 'x = ((') is None
    refused(guard, code, 'new.py', None, 'def f(:')
    refused(guard, code, 'd.json', '{"x": 1}', '{bad')


def test_check_refuses_escaped_newlines():
    guard = EditGuard()
    escaped = 'x = 1' + BS + 'n' + 'y = 2'
    refused(guard, 'INVALID_PATCH_SYNTAX', 'm.py', 'x = 1', escaped)
    quoted = "x = 'a" + BS + "nb'"
    assert guard.check('m.py', 'x = 1', quoted) is None


def test_whole_file_removal_needs_a_repeat():
    before = NL.join(['def a():', '    pass', 'def b():', '    pass'])
    after = NL.join(['def a():', '    pass'])
    guard = EditGuard()
    details = refused(guard, 'OPERATION_BLOCKED', 'm.py', before, after,
                      whole_file=True)
    assert details['removed'] == ['b']
    assert guard.check('m.py', before, after, whole_file=True) is None
    assert EditGuard().check('m.py', before, after, whole_file=False) is None


def test_move_uses_before_name():
    guard = EditGuard()
    text = 'not python ('
    refused(guard, 'INVALID_PATCH_SYNTAX', 'x.py', text, text,
            before_name='notes.txt')
    assert guard.check('y.py', 'def f(:', 'def f(:',
                       before_name='old.py') is None


def test_raw_string_with_escaped_quote():
    q = chr(39)
    bs = chr(92)
    source = "x = r'" + q + "a" + bs + q + "b" + q + " + " + q + "c" + bs + q + "n" + q
    assert escapes(source) == 0
