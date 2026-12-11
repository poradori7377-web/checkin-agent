"""Start the isolated mailboxes and the contest MCP in one container."""

import imaplib
import json
import os
import secrets
import signal
import smtplib
import subprocess
import sys
import time


LOOPBACK = '127.0.0.1'
SMTP_PORT = 3025
IMAP_PORT = 3143
APP_PORT = 8765


def wait_for_mail(mail, password):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if mail.poll() is not None:
            raise RuntimeError('The internal GreenMail process exited.')
        try:
            with smtplib.SMTP(LOOPBACK, SMTP_PORT, timeout=1) as smtp:
                smtp.noop()
            with imaplib.IMAP4(LOOPBACK, IMAP_PORT, timeout=1) as imap:
                imap.login('agent', password)
            return
        except (OSError, imaplib.IMAP4.error, smtplib.SMTPException):
            time.sleep(.3)
    raise RuntimeError('The internal mailboxes did not become available.')


def stop(process):
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=4)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def main():
    password = secrets.token_hex(16)
    users = ','.join(f'{role}:{password}@checkin.test' for role in ('agent', 'hotel', 'guest'))
    env = dict(os.environ,
        CHECKIN_JUDGE_ONLY='1', CHECKIN_LOCAL_MAIL_TEST='1',
        CHECKIN_SMTP_HOST=LOOPBACK, CHECKIN_SMTP_PORT=str(SMTP_PORT),
        CHECKIN_MAIL_FROM='agent@checkin.test', CHECKIN_REPLY_TO='agent@checkin.test',
        CHECKIN_IMAP_HOST=LOOPBACK, CHECKIN_IMAP_PORT=str(IMAP_PORT),
        CHECKIN_IMAP_USER='agent', CHECKIN_IMAP_PASSWORD=password, CHECKIN_IMPORT_MAILBOX='INBOX',
        CHECKIN_SEND_TOKEN=secrets.token_urlsafe(24), CHECKIN_AUTO_SEND_IMPORTED='1',
        CHECKIN_AUTO_PROPERTY_EMAILS=json.dumps({'하버 교토 호텔': 'hotel@checkin.test'}),
        CHECKIN_REMINDER_AFTER_HOURS='24')
    env.setdefault('CHECKIN_JUDGE_MAX_TRIALS', '300')
    mail = subprocess.Popen(['/opt/java/bin/java', '-Xmx128m', '-Djava.net.preferIPv4Stack=true',
        f'-Dgreenmail.hostname={LOOPBACK}', '-Dgreenmail.setup.test.smtp', '-Dgreenmail.setup.test.imap',
        f'-Dgreenmail.users={users}', '-jar', '/opt/greenmail.jar'])
    app = None

    def shutdown(*_):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, shutdown)
    try:
        wait_for_mail(mail, password)
        app = subprocess.Popen([sys.executable, '-B', '-m', 'uvicorn', 'app:app',
            '--host', '0.0.0.0', '--port', str(APP_PORT), '--no-access-log'], env=env)
        while app.poll() is None and mail.poll() is None:
            time.sleep(.3)
        return app.returncode if app.returncode is not None else 1
    finally:
        stop(app)
        stop(mail)


if __name__ == '__main__':
    raise SystemExit(main())
