from local_ai_hub.command_redaction import redact_secrets
from local_ai_hub.command_broker import _redact_secrets


def test_command_redaction_wrapper_preserves_all_secret_patterns():
    openai_key = "sk-" + "1234567890abcdef" + "123456"
    github_token = "ghp_" + "12345678901234567890" + "1234567890123456"
    aws_access_key = "AKIA" + "1234567890" + "ABCDEF"
    raw = (
        "--password=password-value-1 --token token-value-2 Bearer bearer-value-3 "
        f"Basic abcdefghijklmnop {openai_key} {github_token} {aws_access_key} "
        "aws_secret_access_key=aws-secret"
    )

    direct = redact_secrets(raw)

    assert _redact_secrets(raw) == direct
    for secret in (
        "password-value-1",
        "token-value-2",
        "bearer-value-3",
        "abcdefghijklmnop",
        openai_key,
        github_token,
        aws_access_key,
        "aws-secret",
    ):
        assert secret not in direct
    assert "***" in direct


def test_empty_command_output_stays_empty():
    assert redact_secrets("") == ""
