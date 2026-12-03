'''Download random profile pictures from public image URLs (no API keys, no browser scrape).'''

from __future__ import annotations
import asyncio
import os
import pathlib
import random
import uuid
from discord_register import emit
_DICEBEAR_STYLES = ('notionists', 'lorelei', 'avataaars', 'adventurer', 'fun-emoji', 'pixel-art', 'micah')

def avatar_cache_dir() -> 'pathlib.Path':
    base = os.environ.get('APPDATA') or os.path.expanduser('~')
    path = pathlib.Path(base) / 'luna-token-gen' / 'avatar-cache'
    path.mkdir(parents=True, exist_ok=True)
    return path

def _fetch_randomuser_portrait_url() -> 'str':
    '''randomuser.me — free, no key; returns a direct portrait JPG URL.'''

    from curl_cffi import requests
    response = requests.get('https://randomuser.me/api/?inc=picture', impersonate='chrome131', timeout=25)
    if response.status_code != 200:
        raise RuntimeError(f'randomuser.me HTTP {response.status_code}')
    payload = response.json()
    results = payload.get('results') or []
    if not results:
        raise RuntimeError('randomuser.me returned no results')
    url = (results[0].get('picture') or {}).get('large') or (results[0].get('picture') or {}).get('medium')
    if not url:
        raise RuntimeError('randomuser.me had no picture URL')
    return str(url).strip()

def _build_direct_download_jobs() -> 'list[tuple[str, str | None]]':
    '''
    (label, url) — url None means resolve in thread (e.g. randomuser portrait link).
    '''

    seed = uuid.uuid4().hex
    jobs = [('Random portrait (randomuser.me)', None), ('Random photo (picsum.photos)', f'https://picsum.photos/512/512?random={seed}'), ('Random face (pravatar.cc)', f'https://i.pravatar.cc/512?u={seed}'), ('Random avatar (robohash.org)', f'https://robohash.org/{seed}.png?size=512x512')]
    style = random.choice(_DICEBEAR_STYLES)
    jobs.append((f'Generated avatar (dicebear.com/{style})', f'https://api.dicebear.com/9.x/{style}/png?size=512&seed={seed}'))
    random.shuffle(jobs)
    return jobs

def _download_url_to_cache(url: 'str', cache_dir: 'pathlib.Path') -> 'pathlib.Path':
    from curl_cffi import requests
    response = requests.get(str(url), impersonate='chrome131', timeout=45, allow_redirects=True)
    if response.status_code != 200 or not response.content:
        raise RuntimeError(f'Download failed (HTTP {response.status_code})')
    content_type = (response.headers.get('content-type') or '').lower()
    if 'html' in content_type and 'image' not in content_type:
        raise RuntimeError('Source returned a web page instead of an image')
    ext = '.jpg'
    if 'png' in content_type:
        ext = '.png'
    elif 'webp' in content_type:
        ext = '.webp'
    elif 'gif' in content_type:
        ext = '.gif'
    dest = cache_dir / f'avatar_{uuid.uuid4().hex[:12]}{ext}'
    dest.write_bytes(response.content)
    if dest.stat().st_size < 512:
        dest.unlink(missing_ok=True)
        raise RuntimeError('Downloaded file was too small')
    return dest

def _download_job_to_cache(label: 'str', url: 'str | None', cache_dir: 'pathlib.Path') -> 'pathlib.Path':
    if url is None:
        portrait_url = _fetch_randomuser_portrait_url()
        return _download_url_to_cache(portrait_url, cache_dir)
    return _download_url_to_cache(url, cache_dir)

async def fetch_random_avatar_image(page=None, *, cache_dir: 'pathlib.Path | None'=None) -> 'pathlib.Path':
    '''
    Download one random PFP to avatar-cache. No API keys; Discord tab is not used.
    '''

    del page
    cache_dir = cache_dir or avatar_cache_dir()
    jobs = _build_direct_download_jobs()
    emit('info', 'HUMANIZE', 'Downloading a random profile picture (no API key required)')
    last_error = None
    for label, url in jobs:
        try:
            path = await asyncio.to_thread(_download_job_to_cache, label, url, cache_dir)
            emit('info', 'HUMANIZE', f'Saved profile picture from {label} ({path.name})')
        except Exception as error:
            last_error = error
            emit('warning', 'HUMANIZE', f'{label}: {error}')
            continue
        return path
    raise RuntimeError(f'Could not download a profile picture: {last_error}')

