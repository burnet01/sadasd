import pathlib
import random
import re
import string
from discord_register import example_account
from luna_mail import LunaMailError, create_temp_email as create_luna_temp_email
_shuffled_real_usernames = None

def _random_password(config=None):
    config = config or {}
    use_prefix = bool(config.get('passwordPrefixEnabled'))
    if use_prefix:
        prefix = str(config.get('passwordPrefix') or 'Luna!').strip()
        if not prefix:
            prefix = 'Luna!'
        core = ''.join(random.choices(string.ascii_lowercase + string.digits, k=random.randint(6, 10)))
        tail = random.choice(string.ascii_uppercase) + random.choice(string.digits)
        password = f'{prefix}{core}{tail}'
        if len(password) < 8:
            password += ''.join(random.choices(string.ascii_letters + string.digits, k=8 - len(password)))
        return password
    suffix = ''.join(random.choices(string.ascii_lowercase + string.digits, k=6))
    return f'Luna!{suffix}9A'

def _random_birthday():
    return {'birth_month': 'January', 'birth_day': '15', 'birth_year': '2000'}

def sanitize_discord_username(value):
    text = re.sub('[^a-zA-Z0-9._]', '', str(value or '').strip().lower())
    text = re.sub('\\.{2,}', '.', text)
    text = text.strip('.')
    if len(text) < 2:
        raise RuntimeError('Username must be at least 2 characters after sanitizing.')
    if len(text) > 32:
        text = text[:32].rstrip('.')
    if len(text) < 2:
        raise RuntimeError('Username is too short for Discord.')
    return text

def make_username_variant(base_username, attempt=1):
    '''Build a new Discord username when the original is taken.'''

    attempt = max(1, int(attempt))
    if attempt >= 6:
        return sanitize_discord_username(''.join(random.choices(string.ascii_lowercase, k=random.randint(7, 11))) + str(random.randint(1000, 999999)))
    base = sanitize_discord_username(base_username)
    digits = ''.join(random.choices(string.digits, k=random.randint(4, 7)))
    alnum = ''.join(random.choices(string.ascii_lowercase + string.digits, k=random.randint(5, 9)))
    candidates = [f'{base}{digits}', f'{alnum}{digits}', f'{base[:max(2, 22)]}_{alnum}', f'{base[:max(2, 32 - len(digits))]}{digits}', f'{alnum[:12]}.{digits[:4]}', f'{base[:max(2, 18)]}{alnum[:6]}']
    return sanitize_discord_username(random.choice(candidates))

def username_to_display(username):
    cleaned = str(username or '').replace('.', ' ').replace('_', ' ')
    parts = [part for part in cleaned.split() if part]
    if not parts:
        return 'Discord User'
    display = ' '.join((part.capitalize() for part in parts))
    return display[:32]

def generate_random_string_username():
    length = random.randint(8, 14)
    return ''.join(random.choices(string.ascii_lowercase + string.digits, k=length))

def _real_username_pool():
    global _shuffled_real_usernames
    if _shuffled_real_usernames is None:
        from real_usernames_lib import REAL_USERNAME_POOL
        _shuffled_real_usernames = list(REAL_USERNAME_POOL)
        random.shuffle(_shuffled_real_usernames)
    return _shuffled_real_usernames

def generate_real_username(task_index=0):
    pool = _real_username_pool()
    index = int(task_index) % len(pool)
    return sanitize_discord_username(pool[index])

def load_usernames_from_file(path):
    file_path = pathlib.Path(path).expanduser()
    if not file_path.is_file():
        raise RuntimeError(f'Usernames file not found: {file_path}')
    names = []
    for line in file_path.read_text(encoding='utf-8', errors='ignore').splitlines():
        raw = line.strip()
        if not raw or raw.startswith('#'):
            continue
        names.append(sanitize_discord_username(raw))
    if not names:
        raise RuntimeError(f'No valid usernames found in {file_path.name}')
    return names

def username_from_file(path, task_index=0):
    names = load_usernames_from_file(path)
    if task_index >= len(names):
        raise RuntimeError(f'usernames.txt has {len(names)} username(s) but task {task_index + 1} needs another.')
    return names[task_index]

def resolve_username(config, task_index=0):
    method = str(config.get('usernameMethod') or 'Generate Random String').strip()
    if method == 'Generate Real Usernames':
        return generate_real_username(task_index=task_index)
    if method == 'Use Custom usernames.txt':
        usernames_path = (config.get('usernamesPath') or '').strip()
        if not usernames_path:
            raise RuntimeError('Select a usernames.txt file in Token Gen settings.')
        return username_from_file(usernames_path, task_index=task_index)
    return generate_random_string_username()

def uses_luna_mail(email_provider):
    return 'LUNA' in str(email_provider or '')

def uses_cybertemp(email_provider):
    value = str(email_provider or '').strip().lower().replace(' ', '').replace('-', '')
    return 'cybertemp' in value

def uses_own_mail(email_provider):
    value = str(email_provider or '').strip().lower()
    return 'own domain' in value or 'cloudflare' in value

def uses_gmail_alias(email_provider):
    return 'gmail' in str(email_provider or '').strip().lower()

def supports_auto_email_verify(email_provider):
    return uses_luna_mail(email_provider) or uses_cybertemp(email_provider) or uses_own_mail(email_provider) or uses_gmail_alias(email_provider)

def load_email_from_file(path):
    file_path = pathlib.Path(path).expanduser()
    if not file_path.is_file():
        raise RuntimeError(f'Email file not found: {file_path}')
    for line in file_path.read_text(encoding='utf-8', errors='ignore').splitlines():
        email = line.strip()
        if not email:
            continue
        if '@' not in email:
            continue
        if email.startswith('#'):
            continue
        return email
    raise RuntimeError(f'No valid email addresses found in {file_path.name}')

def can_swap_temp_email(account):
    return account.get('email_source') in ('luna_mail', 'cybertemp', 'own_mail', 'gmail_alias')

def provision_swap_email(account, swap_index=1):
    '''New disposable inbox when Discord says the current email is already registered.'''

    if not can_swap_temp_email(account):
        raise RuntimeError('This email source cannot be swapped automatically.')
    swap_index = max(1, int(swap_index))
    username = str(account.get('username') or '').strip()
    local = make_username_variant(username, swap_index) if username else generate_random_string_username()
    source = account.get('email_source')
    previous_email = str(account.get('email') or '').strip()
    if source == 'luna_mail':
        try:
            return create_luna_temp_email(local=local)
        except LunaMailError as error:
            raise RuntimeError(str(error)) from error
    if source == 'cybertemp':
        from cybertemp_client import (CyberTempError, create_temp_email as create_cybertemp_email, release_inbox)
        try:
            new_email = create_cybertemp_email(local=local)
        except CyberTempError as error:
            raise RuntimeError(str(error)) from error
        if previous_email and previous_email != new_email:
            try:
                release_inbox(previous_email)
            except CyberTempError:
                pass
            return new_email
        return new_email
    if source == 'own_mail':
        from own_domain_mail import OwnMailError, create_temp_email as create_own_email, release_inbox
        try:
            new_email = create_own_email(local=local)
        except OwnMailError as error:
            raise RuntimeError(str(error)) from error
        if previous_email and previous_email != new_email:
            release_inbox(previous_email)
        return new_email
    if source == 'gmail_alias':
        from gmail_alias_mail import GmailAliasError, create_temp_email as create_gmail_email
        try:
            return create_gmail_email(local=local)
        except GmailAliasError as error:
            raise RuntimeError(str(error)) from error
    raise RuntimeError('This email source cannot be swapped automatically.')

def build_account(config, task_index=0):
    email_provider = config.get('emailProvider', 'Use Built-In LUNA API')
    username = resolve_username(config, task_index=task_index)
    creds = {'email': '', 'display_name': username_to_display(username), 'username': username, 'password': _random_password(config), **_random_birthday()}
    if uses_luna_mail(email_provider):
        try:
            email = create_luna_temp_email(local=username)
        except LunaMailError as error:
            raise RuntimeError(str(error)) from error
        creds['email'] = email
        creds['email_source'] = 'luna_mail'
        return creds
    if uses_cybertemp(email_provider):
        from cybertemp_client import CyberTempError, create_temp_email as create_cybertemp_email
        try:
            email = create_cybertemp_email(local=username)
        except CyberTempError as error:
            raise RuntimeError(str(error)) from error
        creds['email'] = email
        creds['email_source'] = 'cybertemp'
        return creds
    if uses_own_mail(email_provider):
        from own_domain_mail import OwnMailError, create_temp_email as create_own_email
        try:
            email = create_own_email(local=username)
        except OwnMailError as error:
            raise RuntimeError(str(error)) from error
        creds['email'] = email
        creds['email_source'] = 'own_mail'
        return creds
    if uses_gmail_alias(email_provider):
        from gmail_alias_mail import GmailAliasError, create_temp_email as create_gmail_email
        try:
            email = create_gmail_email(local=username)
        except GmailAliasError as error:
            raise RuntimeError(str(error)) from error
        creds['email'] = email
        creds['email_source'] = 'gmail_alias'
        return creds
    if email_provider == 'Use email from emails.txt':
        emails_path = (config.get('emailsPath') or '').strip()
        if not emails_path:
            raise RuntimeError('Select an emails.txt file in Token Gen settings.')
        creds['email'] = load_email_from_file(emails_path)
        creds['email_source'] = 'file'
        return creds
    account = example_account()
    account.update(creds)
    account['email_source'] = 'example'
    return account

