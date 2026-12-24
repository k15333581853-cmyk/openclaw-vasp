"""Signed JumpServer API requests using the local server configuration."""
import base64
import email.utils
import hashlib
import hmac
import json
import urllib.request
import urllib.error


def request(config, path, method='GET', data=None):
    body = json.dumps(data).encode() if data is not None else None
    headers = {'Accept': 'application/json', 'Date': email.utils.formatdate(usegmt=True)}
    names = ['(request-target)', 'accept', 'date']
    lines = [f'(request-target): {method.lower()} {path}', 'accept: application/json', 'date: ' + headers['Date']]
    if body is not None:
        headers['Content-Type'] = 'application/json'
    signature = base64.b64encode(hmac.new(config['api_key_secret'].encode(), '\n'.join(lines).encode(), hashlib.sha256).digest()).decode()
    headers['Authorization'] = f'Signature keyId="{config["api_key_id"]}",algorithm="hmac-sha256",headers="{" ".join(names)}",signature="{signature}"'
    url = config.get('api_url', 'https://' + config['host']).rstrip('/') + path
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            raw = response.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f'JumpServer API HTTP {exc.code}: {exc.read().decode(errors="replace")[:300]}') from None
