'''Merge multiple unpacked Chrome extensions into one launch argument set.'''

from __future__ import annotations
import pathlib

def merge_extension_browser_args(extension_paths: 'list') -> 'list[str]':
    resolved = []
    for entry in extension_paths or []:
        if entry:
            path = pathlib.Path(entry).resolve()
            if not path.is_dir():
                continue
            if (path / 'manifest.json').is_file():
                resolved.append(str(path))
    if not resolved:
        return []
    joined = ','.join(resolved)
    return ['--disable-features=DisableDisableExtensionsExceptCommandLineSwitch,DisableLoadExtensionCommandLineSwitch', f'--load-extension={joined}', f'--disable-extensions-except={joined}']

