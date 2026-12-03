import base64
import json
import mimetypes
import pathlib
import random
IMAGE_EXTENSIONS = {'.gif', '.jpg', '.png', '.jpeg', '.webp'}

def list_profile_images(folder_path):
    folder = pathlib.Path(folder_path)
    if not folder.is_dir():
        return []
    images = [path for path in folder.iterdir()
         if path.is_file()
         if path.suffix.lower() in IMAGE_EXTENSIONS]
    return sorted(images, key=(lambda item: item.name.lower()))

def pick_random_image(folder_path):
    images = list_profile_images(folder_path)
    if not images:
        return
    return random.choice(images)

def avatar_data_uri(image_path):
    path = pathlib.Path(image_path)
    mime, _ = mimetypes.guess_type(str(path))
    if not mime:
        ext = path.suffix.lower()
        mime = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.gif': 'image/gif', '.webp': 'image/webp'}.get(ext, 'image/png')
    encoded = base64.b64encode(path.read_bytes()).decode('ascii')
    return f'data:{mime};base64,{encoded}'

def upload_user_avatar(token, fingerprint, image_path):
    token = str(token or '').strip().strip('"')
    fingerprint = str(fingerprint or '').strip()
    if not token:
        raise RuntimeError('Missing Discord token.')
    if not fingerprint:
        raise RuntimeError('Missing x-fingerprint for this account.')
    image_path = pathlib.Path(image_path)
    if not image_path.is_file():
        raise RuntimeError(f'Profile image not found: {image_path}')
    from browser_stealth import discord_api_request
    body = json.dumps({'avatar': avatar_data_uri(image_path)}).encode('utf-8')
    discord_api_request('PATCH', 'https://discord.com/api/v9/users/@me', data=body, headers={'Authorization': token, 'Content-Type': 'application/json', 'x-fingerprint': fingerprint})

