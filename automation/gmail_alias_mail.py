'''Gmail plus-alias provider.

Uses `base+tag@gmail.com` so Discord sees gmail.com while every signup gets a
unique address. Reads over IMAP with an app password; searches All Mail and
Spam because Discord verification mail often lands in spam.
'''

import email
import imaplib
import os
import random
import re
import smtplib
import string
import time
from email.message import EmailMessage

IMAP_HOST = 'imap.gmail.com'
SMTP_HOST = 'smtp.gmail.com'
_DISCORD_LINK_PATTERN = re.compile(
    'https?://(?:click\\.discord\\.com/[^\\s\\"\'<>]+|discord(?:app)?\\.com/verify[^\\s\\"\'<>]+)',
    re.IGNORECASE,
)


class GmailAliasError(Exception):
    pass


def _base_address():
    value = (os.environ.get('LUNA_GMAIL_ADDRESS') or '').strip().lower()
    if '@' not in value:
        raise GmailAliasError('LUNA_GMAIL_ADDRESS is missing or not an email address.')
    return value


def _app_password():
    value = re.sub('\\s+', '', os.environ.get('LUNA_GMAIL_APP_PASSWORD') or '')
    if not value:
        raise GmailAliasError('LUNA_GMAIL_APP_PASSWORD is missing.')
    return value


def _random_tag():
    return ''.join(random.choices(string.ascii_lowercase + string.digits, k=10))


def create_temp_email(local=None):
    name, domain = _base_address().split('@', 1)
    tag = re.sub('[^a-z0-9.]', '', str(local or '').lower())[:32].strip('.')
    return f'{name}+{tag or _random_tag()}@{domain}'


def _connect():
    try:
        imap = imaplib.IMAP4_SSL(IMAP_HOST, 993)
        imap.login(_base_address(), _app_password())
        return imap
    except imaplib.IMAP4.error as error:
        raise GmailAliasError(f'Gmail IMAP login failed (check the app password): {error}') from error
    except OSError as error:
        raise GmailAliasError(f'Could not reach Gmail IMAP: {error}') from error


def _folders(imap, attribute, fallback):
    try:
        _typ, data = imap.list()
    except imaplib.IMAP4.error:
        return [fallback]
    found = []
    for line in data or []:
        text = line.decode('utf-8', 'replace') if isinstance(line, bytes) else str(line)
        if attribute.lower() not in text.lower():
            continue
        match = re.search('"([^"]+)"\\s*$', text)
        if match:
            found.append(match.group(1))
    return found or [fallback]


def _search(imap, folder, address):
    try:
        typ, _data = imap.select(f'"{folder}"', readonly=True)
        if typ != 'OK':
            return []
        typ, data = imap.search(None, 'TO', f'"{address}"')
    except imaplib.IMAP4.error:
        return []
    if typ != 'OK' or not data:
        return []
    return (data[0] or b'').split()


def _fetch(imap, message_id):
    try:
        typ, data = imap.fetch(message_id, '(BODY.PEEK[])')
    except imaplib.IMAP4.error:
        return b''
    if typ != 'OK' or not data:
        return b''
    for item in data:
        if isinstance(item, tuple) and len(item) > 1:
            return item[1] or b''
    return b''


def _body_parts(message):
    parts = []
    if message.is_multipart():
        for part in message.walk():
            if part.get_content_type() not in ('text/plain', 'text/html'):
                continue
            payload = part.get_payload(decode=True) or b''
            parts.append(payload.decode(part.get_content_charset() or 'utf-8', 'replace'))
    else:
        payload = message.get_payload(decode=True) or b''
        parts.append(payload.decode(message.get_content_charset() or 'utf-8', 'replace'))
    return parts


def _recipients(message):
    values = []
    for header in ('To', 'Delivered-To', 'X-Original-To', 'X-Forwarded-To'):
        values.extend(str(item) for item in (message.get_all(header) or []))
    return ' '.join(values).lower()


def _extract_link(*blobs):
    for blob in blobs:
        match = _DISCORD_LINK_PATTERN.search(str(blob or ''))
        if match:
            return match.group(0).replace('&amp;', '&').rstrip('.,;)')
    return ''


def get_latest_message(address):
    address = str(address or '').strip().lower()
    if '@' not in address:
        return
    imap = _connect()
    try:
        for attribute, fallback in (('\\All', '[Gmail]/All Mail'), ('\\Junk', '[Gmail]/Spam')):
            for folder in _folders(imap, attribute, fallback):
                ids = _search(imap, folder, address)
                if not ids:
                    continue
                # Gmail threads messages; walk newest-first and require the
                # exact alias in the recipient headers.
                for message_id in reversed(ids[-10:]):
                    raw = _fetch(imap, message_id)
                    if not raw:
                        continue
                    message = email.message_from_bytes(raw)
                    if address not in _recipients(message):
                        continue
                    parts = _body_parts(message)
                    return {
                        'subject': str(message.get('Subject') or ''),
                        'text': parts[0] if parts else '',
                        'html': '',
                        'verificationLink': _extract_link(*parts, message.get('Subject', '')),
                    }
    finally:
        try:
            imap.logout()
        except imaplib.IMAP4.error:
            pass


def release_inbox(_address):
    return True


def send_test(address):
    message = EmailMessage()
    message['From'] = _base_address()
    message['To'] = address
    message['Subject'] = 'LUNA mail preflight'
    message.set_content('LUNA preflight test message.')
    try:
        with smtplib.SMTP_SSL(SMTP_HOST, 465, timeout=30) as smtp:
            smtp.login(_base_address(), _app_password())
            smtp.send_message(message)
    except (smtplib.SMTPException, OSError) as error:
        raise GmailAliasError(f'Gmail SMTP send failed: {error}') from error


def wait_for_verification_link(address, timeout_seconds=180, poll_interval=4):
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        message = get_latest_message(address)
        if message and message.get('verificationLink'):
            return message['verificationLink']
        time.sleep(poll_interval)
