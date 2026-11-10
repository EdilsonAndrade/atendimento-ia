"""Envio do convite iCalendar por SMTP — Infrastructure layer.

Mesmas env vars `SMTP_*` do `SmtpEmailSender` (EDI-63). O formato é o que Gmail,
Outlook e Apple Mail reconhecem como convite:

multipart/mixed
├── multipart/alternative
│   ├── text/plain
│   └── text/calendar; method=REQUEST|CANCEL   ← vira o card "Adicionar à agenda"
└── invite.ics (anexo, para clientes que só leem anexos)
"""
import os
import smtplib
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, formatdate, make_msgid, parseaddr
from email import encoders


class SmtpInviteSender:
    def __init__(self):
        self._host = os.getenv("SMTP_HOST")
        self._port = int(os.getenv("SMTP_PORT", "587"))
        self._username = os.getenv("SMTP_USERNAME")
        self._password = os.getenv("SMTP_PASSWORD")
        self._use_tls = os.getenv("SMTP_USE_TLS", "true").lower() != "false"
        raw_from = os.getenv("SMTP_FROM", self._username or "")
        name, address = parseaddr(raw_from)
        self.from_name = name or "InterasisAI"
        self.from_address = address

    @property
    def configured(self) -> bool:
        return bool(self._host and self.from_address)

    def send(self, to_email: str, to_name: str | None, subject: str, body: str, ics: str, method: str) -> None:
        """Lança exceção em falha — quem chama (BookingInviteService) decide não propagar."""
        if not self.configured:
            raise RuntimeError("SMTP_HOST/SMTP_FROM não configurados")

        message = MIMEMultipart("mixed")
        message["Subject"] = subject
        message["From"] = formataddr((self.from_name, self.from_address))
        message["To"] = formataddr((to_name or "", to_email))
        message["Date"] = formatdate(localtime=True)
        message["Message-ID"] = make_msgid(domain=self.from_address.split("@")[-1])

        alternative = MIMEMultipart("alternative")
        alternative.attach(MIMEText(body, "plain", "utf-8"))
        calendar_part = MIMEText(ics, "calendar", "utf-8")
        calendar_part.set_param("method", method)
        alternative.attach(calendar_part)
        message.attach(alternative)

        attachment = MIMEBase("application", "ics", name="invite.ics")
        attachment.set_payload(ics.encode("utf-8"))
        encoders.encode_base64(attachment)
        attachment.add_header("Content-Disposition", "attachment", filename="invite.ics")
        message.attach(attachment)

        with smtplib.SMTP(self._host, self._port, timeout=10) as smtp:
            if self._use_tls:
                smtp.starttls()
            if self._username and self._password:
                smtp.login(self._username, self._password)
            smtp.sendmail(self.from_address, [to_email], message.as_string())
