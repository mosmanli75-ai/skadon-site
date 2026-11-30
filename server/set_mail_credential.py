"""Store a verified Timeweb SMTP credential from an interactive root session."""
from getpass import getpass
from pathlib import Path
from tempfile import NamedTemporaryFile
import os
import smtplib
import ssl
import subprocess

from mail_delivery import ADDRESS, HOST, PORT


def main():
    if os.geteuid() != 0 or not os.isatty(0):
        raise SystemExit("Откройте интерактивное SSH-соединение с сервером.")
    secret = getpass(f"Пароль почтового ящика {ADDRESS} (ввод скрыт): ")
    if not secret:
        raise SystemExit("Пароль не введён.")
    try:
        with smtplib.SMTP_SSL(HOST, PORT, timeout=20, context=ssl.create_default_context()) as connection:
            connection.login(ADDRESS, secret)
    except (smtplib.SMTPException, OSError):
        raise SystemExit("Timeweb не подтвердил вход. Настройки сохранены без изменений.") from None
    directory = Path("/etc/skadon-mail")
    directory.mkdir(mode=0o700, exist_ok=True)
    with NamedTemporaryFile(mode="w", dir=directory, delete=False) as temporary:
        temporary.write(secret)
    os.replace(temporary.name, directory / "smtp-password")
    subprocess.run(["systemctl", "restart", "skadon-lead.service", "skadon-upload.service"], check=True)
    print("SMTP Timeweb подтвердил вход. Очереди писем запущены.")


if __name__ == "__main__":
    main()
