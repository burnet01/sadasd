'''Chrome/Brave extension install locations per OS.'''

import os
import pathlib
import sys

def chromium_user_data_roots():
    if sys.platform == 'darwin':
        base = pathlib.Path.home() / 'Library' / 'Application Support'
        return [base / 'Google' / 'Chrome', base / 'BraveSoftware' / 'Brave-Browser', base / 'Chromium']
    local = os.environ.get('LOCALAPPDATA', '').strip()
    if not local:
        return []
    base = pathlib.Path(local)
    return [base / 'Google' / 'Chrome' / 'User Data', base / 'BraveSoftware' / 'Brave-Browser' / 'User Data', base / 'Chromium' / 'User Data']

