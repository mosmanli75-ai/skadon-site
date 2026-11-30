"""Office mailbox delivery shared by the site's local services."""
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import formatdate
from pathlib import Path
import logging
import mimetypes
import os
import smtplib
import ssl
import time


ADDRESS = os.getenv("SKADON_MAIL_ADDRESS", "info@skadon.ru")
HOST = os.getenv("SKADON_SMTP_HOST", "smtp.timeweb.ru")
PORT = int(os.getenv("SKADON_SMTP_PORT", "465"))


def password():
    directory = os.getenv("CREDENTIALS_DIRECTORY")
    if not directory:
        return ""
    path = Path(directory) / "smtp-password"
    return path.read_text().rstrip("\r\n") if path.is_file() else ""


def configured():
    return bool(password())


def send(message_id, title, body, filename=None, attachment=None):
    secret = password()
    if not secret:
        return False
    try:
        message = EmailMessage(policy=SMTP)
        message["From"] = f"TesseracT Group <{ADDRESS}>"
        message["To"] = ADDRESS
        message["Subject"] = title
        message["Message-ID"] = f"<{message_id}@skadon.ru>"
        message["Date"] = formatdate()
        message.set_content(body)
        if filename and attachment:
            mime = mimetypes.guess_type(filename)[0] or "application/octet-stream"
            main, subtype = mime.split("/")
            message.add_attachment(attachment, maintype=main, subtype=subtype, filename=filename)
        with smtplib.SMTP_SSL(HOST, PORT, timeout=30, context=ssl.create_default_context()) as connection:
            connection.login(ADDRESS, secret)
            refused = connection.send_message(message)
        return not refused
    except (OSError, ValueError, smtplib.SMTPException) as error:
        logging.warning("Mail delivery failed: %s", type(error).__name__)
        return False


def work(deliver_one):
    while True:
        try:
            if configured() and deliver_one():
                continue
        except Exception as error:
            logging.warning("Mail queue error: %s", type(error).__name__)
        time.sleep(10)
