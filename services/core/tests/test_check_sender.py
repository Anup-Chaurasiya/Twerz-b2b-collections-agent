import smtplib
from unittest.mock import patch

import pytest

from twerz.check_sender import main


@pytest.mark.parametrize(
    "failure", [None, OSError(), smtplib.SMTPAuthenticationError(535, b"private")]
)
def test_sender_check(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    failure: OSError | None,
) -> None:
    for key, value in {
        "HOST": "smtp.gmail.com",
        "PORT": "465",
        "USERNAME": "sender@example.test",
        "SENDER": "sender@example.test",
        "PASSWORD": "private",
    }.items():
        monkeypatch.setenv("TWERZ_SMTP_" + key, value)
    with patch("twerz.check_sender.smtplib.SMTP_SSL") as connect:
        smtp = connect.return_value.__enter__.return_value
        smtp.login.side_effect = failure
        assert main() == int(failure is not None)
        smtp.login.assert_called_once_with("sender@example.test", "private")
        smtp.send_message.assert_not_called()
        smtp.sendmail.assert_not_called()
        assert "private" not in capsys.readouterr().out
        monkeypatch.setenv("TWERZ_SMTP_HOST", "other.example.test")
        assert main() == 1
        connect.assert_called_once()
