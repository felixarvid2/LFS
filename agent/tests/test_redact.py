from ai_agent.redact import Redactor

r = Redactor()


def test_key_values():
    assert r("password=hunter2") == "password=[REDACTED]"
    assert r("psk: 'abc def'") == "psk: '[REDACTED]'"
    assert r('{"api_key": "xyz", "user": "bob"}') == '{"api_key": "[REDACTED]", "user": "bob"}'
    assert r("WPA PSK=supersecret ssid=home") == "WPA PSK=[REDACTED] ssid=home"


def test_log_lines_stay_readable():
    line = "Failed password for invalid user bob from 10.0.0.5 port 4242 ssh2"
    assert r(line) == line


def test_tokens_and_headers():
    assert "[REDACTED]" in r("key sk-ant-api03-abcdefghijklmnopqrstuvwxyz")
    assert "abcdefghij" not in r("Authorization: Bearer abcdefghijklmnop")
    assert r("https://alice:s3cret@example.com/x") == "https://alice:[REDACTED]@example.com/x"
    assert r("AKIAABCDEFGHIJKLMNOP") == "[REDACTED]"


def test_private_key_block():
    pem = "a\n-----BEGIN OPENSSH PRIVATE KEY-----\nAAAA\nBBBB\n-----END OPENSSH PRIVATE KEY-----\nb"
    assert r(pem) == "a\n[REDACTED PRIVATE KEY]\nb"


def test_extra_rules():
    custom = Redactor(extra_keys=["pin"], extra_patterns=[r"\b\d{6}-\d{4}\b"])
    assert custom("pin=1234") == "pin=[REDACTED]"
    assert custom("personnummer 900101-1234") == "personnummer [REDACTED]"


def test_idempotent():
    once = r("password=hunter2 token: abc")
    assert r(once) == once
