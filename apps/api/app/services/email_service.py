
import logging
import smtplib
from email.message import EmailMessage
from urllib.parse import quote

from starlette.concurrency import run_in_threadpool

from app.core.config import settings


logger = logging.getLogger(__name__)


def _deliver_email(
    to_email: str,
    subject: str,
    body: str,
) -> None:
    """Deliver an email through SMTP, or log it when SMTP is absent."""

    if not settings.smtp_host:
        logger.warning(
            "SMTP is not configured. Email to %s with subject %r:\n%s",
            to_email,
            subject,
            body,
        )
        return

    message = EmailMessage()
    message["From"] = settings.smtp_from_email
    message["To"] = to_email
    message["Subject"] = subject
    message.set_content(body)

    with smtplib.SMTP(
        settings.smtp_host,
        settings.smtp_port,
        timeout=15,
    ) as smtp:
        smtp.ehlo()

        if settings.smtp_use_tls:
            smtp.starttls()
            smtp.ehlo()

        if settings.smtp_username and settings.smtp_password:
            smtp.login(
                settings.smtp_username,
                settings.smtp_password.get_secret_value(),
            )

        smtp.send_message(message)


async def _send_email(
    to_email: str,
    subject: str,
    body: str,
) -> None:
    try:
        await run_in_threadpool(
            _deliver_email,
            to_email,
            subject,
            body,
        )
    except Exception:
        logger.exception("Could not deliver email to %s", to_email)


def _verification_url(token: str) -> str:
    base_url = settings.frontend_url.rstrip("/")
    return f"{base_url}/verify-email?token={quote(token)}"


def _password_reset_url(token: str) -> str:
    base_url = settings.frontend_url.rstrip("/")
    return f"{base_url}/reset-password?token={quote(token)}"


async def send_verification_email(
    to_email: str,
    token: str,
) -> None:
    body = (
        "Welcome to DocuFlow AI.\n\n"
        "Verify your email address by opening this link:\n"
        f"{_verification_url(token)}\n\n"
        "This link expires in "
        f"{settings.email_verification_expire_hours} hours.\n"
        "If you did not create this account, you can ignore this message.\n"
    )

    await _send_email(
        to_email,
        "Verify your DocuFlow email",
        body,
    )


async def send_password_reset_email(
    to_email: str,
    token: str,
) -> None:
    body = (
        "A password reset was requested for your DocuFlow account.\n\n"
        "Choose a new password by opening this link:\n"
        f"{_password_reset_url(token)}\n\n"
        "This link expires in "
        f"{settings.password_reset_expire_minutes} minutes.\n"
        "If you did not request this change, you can ignore this message.\n"
    )

    await _send_email(
        to_email,
        "Reset your DocuFlow password",
        body,
    )
