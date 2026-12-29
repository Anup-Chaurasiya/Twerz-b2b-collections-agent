"""Interactive local Gmail setup check. Authenticate without sending mail."""

import smtplib
import ssl

from twerz.email_login import Sender


def main() -> int:
    sender = Sender()
    if (sender.host, sender.port) != ("smtp.gmail.com", 465):
        print("This check requires Gmail SMTP on port 465.")
        return 1
    try:
        with smtplib.SMTP_SSL(
            sender.host, sender.port, timeout=8, context=ssl.create_default_context()
        ) as smtp:
            smtp.login(sender.username, sender.password.get_secret_value())
    except smtplib.SMTPAuthenticationError:
        print("Gmail rejected the sender address or app password. Check both.")
        return 1
    except (OSError, ValueError):
        print("Gmail SMTP connection failed. Check network access to port 465.")
        return 1
    print("Gmail accepted the sender login. No email was sent.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
