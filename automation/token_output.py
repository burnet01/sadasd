import pathlib

def format_token_line(account, save_email=True, save_password=True, save_token=True, save_fingerprint=False):
    parts = []
    if save_email:
        parts.append(str(account.get('email') or ''))
    if save_password:
        parts.append(str(account.get('password') or ''))
    if save_token:
        parts.append(str(account.get('token') or ''))
    if save_fingerprint:
        parts.append(str(account.get('fingerprint') or ''))
    if not parts:
        return ''
    return ':'.join(parts)

def should_save_to_file(config):
    path = (config.get('tokenOutputPath') or '').strip()
    if not path:
        return False
    return bool(config.get('saveEmail') or config.get('savePassword') or config.get('saveToken') or config.get('saveFingerprint'))

def append_token_to_file(config, account):
    if not should_save_to_file(config):
        return False
    path = pathlib.Path(config['tokenOutputPath'].strip())
    line = format_token_line(account, save_email=bool(config.get('saveEmail', True)), save_password=bool(config.get('savePassword', True)), save_token=bool(config.get('saveToken', True)), save_fingerprint=bool(config.get('saveFingerprint')))
    if not line.replace(':', '').strip():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8') as handle:
        handle.write(line + '\n')
    return True

