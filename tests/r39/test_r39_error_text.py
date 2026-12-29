import getpass
import socket
from pathlib import Path
from amazonia.tool_errors import safe_reason


def test_plain_messages_unchanged():
    assert safe_reason('File changed; inspect it again before deleting') == 'File changed; inspect it again before deleting'
    assert safe_reason('Move requires one source file and a new destination') == 'Move requires one source file and a new destination'
    assert safe_reason('Rollback conflict. Undo later edits first') == 'Rollback conflict. Undo later edits first'
    assert safe_reason('Edit tests/test_a.py again') == 'Edit tests/test_a.py again'
    assert safe_reason('Proposal p-0c31fdd5f33845e9ba0e8af4d39202bd is executing') == 'Proposal p-0c31fdd5f33845e9ba0e8af4d39202bd is executing'


def test_windows_path():
    msg = 'Cannot read C:\\\\Users\\\\someone\\\\secret\\\\data.csv now'
    result = safe_reason(msg)
    assert '<path>' in result
    assert 'someone' not in result


def test_home_path():
    home_path = str(Path.home() / 'x.txt')
    msg = 'missing ' + home_path
    result = safe_reason(msg)
    assert str(Path.home()) not in result
    assert Path.home().name not in result


def test_address():
    msg = 'ssh alice@cluster.example.org failed'
    result = safe_reason(msg)
    assert 'alice' not in result
    assert 'cluster.example.org' not in result


def test_secrets():
    msg1 = 'token=abc123SECRETvalue'
    result1 = safe_reason(msg1)
    assert '<secret>' in result1
    assert 'abc123SECRETvalue' not in result1

    msg2 = 'Authorization: Bearer abcDEF123ghiJKL456mnoPQR789'
    result2 = safe_reason(msg2)
    assert '<secret>' in result2
    assert 'abcDEF123ghiJKL456mnoPQR789' not in result2


def test_url_credentials():
    msg = 'see https://user:pass@example.com/x'
    result = safe_reason(msg)
    assert 'pass' not in result


def test_ip():
    assert safe_reason('host 10.1.2.3 down') == 'host <ip> down'


def test_user_and_host():
    user = getpass.getuser()
    host = socket.gethostname()
    msg = f'{user} on {host} failed'
    result = safe_reason(msg)
    # Host should be replaced (i.e., not appear in result) when len(host) >= 3
    if len(host) < 3:
        assert host in result
    else:
        assert host not in result
    # User is leaked only when len(user) < 3
    if len(user) < 3:
        assert user in result
    else:
        assert user not in result


def test_length():
    long_msg = 'word ' * 200
    result = safe_reason(long_msg)
    assert len(result) <= 300
    assert result.endswith('…')


def test_empty():
    assert safe_reason(None) is None
    assert safe_reason('') is None
    assert safe_reason('   ') is None

def test_hex_key():
    # a 64-character string of 'ab' repeated 32 times gives '<hex>'
    key = 'ab' * 32
    assert safe_reason(key) == '<hex>'
    # 'Proposal p-0c31fdd5f33845e9ba0e8af4d39202bd is executing' stays unchanged
    msg = 'Proposal p-0c31fdd5f33845e9ba0e8af4d39202bd is executing'
    assert safe_reason(msg) == msg

def test_ipv6():
    assert safe_reason('peer fe80::1ff:fe23:4567:890a lost') == 'peer <ip> lost'
    assert safe_reason('line 12:30:45') == 'line 12:30:45'

def test_path_in_parentheses():
    assert safe_reason('path=(/etc/passwd)') == 'path=(<path>)'

def test_host_port():
    assert safe_reason('connect to host-1.example:22 refused') == 'connect to <host> refused'
