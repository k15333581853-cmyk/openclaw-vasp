"""Feishu delivery using the already configured OpenClaw account (no copied secrets)."""
import json
import mimetypes
from pathlib import Path
import urllib.request
import urllib.error
import uuid

CONFIG = Path.home()/'.config/vasp-research-agent/feishu.json'


def settings():
    data = json.loads(CONFIG.read_text())
    if not str(data.get('recipient', '')).startswith('ou_'):
        raise ValueError('飞书个人通知尚未配置')
    return data


class Client:
    def __init__(self):
        self.config = settings()
        if not self.config.get("enabled"):
            raise ValueError("飞书通知已禁用")
        config = json.loads((Path.home()/'.openclaw/openclaw.json').read_text())
        channel = config['channels']['feishu']
        account = {**channel, **channel.get('accounts', {}).get(self.config.get('account', 'default'), {})}
        if not all(isinstance(account.get(k), str) for k in ('appId', 'appSecret')):
            raise ValueError('凭证使用 SecretRef 时请通过 OpenClaw 原生消息工具发送')
        self.base = 'https://open.larksuite.com/open-apis/' if account.get('domain') == 'lark' else 'https://open.feishu.cn/open-apis/'
        auth = self.request('POST', 'auth/v3/tenant_access_token/internal',
                            {'app_id': account['appId'], 'app_secret': account['appSecret']})
        self.token = auth['tenant_access_token']

    def request(self, method, path, body=None, raw=None, content_type=None):
        headers = {'Content-Type': content_type or 'application/json'}
        if hasattr(self, 'token'):
            headers['Authorization'] = 'Bearer '+self.token
        payload = raw if raw is not None else json.dumps(body, ensure_ascii=False).encode() if body is not None else None
        req = urllib.request.Request(self.base+path, data=payload, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                data = json.load(response)
        except urllib.error.HTTPError as exc:
            # Never expose request headers, authentication body or response credentials.
            try:
                detail=json.loads(exc.read())
                reason=f" code={detail.get('code')}：{detail.get('msg', '请求失败')}"
            except Exception:
                reason=''
            raise RuntimeError(f'飞书请求失败 HTTP {exc.code}{reason}：{path.split("?")[0]}') from None
        if data.get('code', 0) != 0:
            raise RuntimeError(f'飞书 API code={data.get("code")}：{data.get("msg", "请求失败")}')
        return data

    def send(self, text, message_id=None):
        card = {'config': {'wide_screen_mode': True, 'update_multi': True},
                'elements': [{'tag': 'markdown', 'content': text}]}
        content = json.dumps(card, ensure_ascii=False)
        if message_id:
            return self.request('PATCH', f'im/v1/messages/{message_id}', {'content': content})
        return self.request('POST', 'im/v1/messages?receive_id_type=open_id',
                            {'receive_id': self.config['recipient'], 'msg_type': 'interactive',
                             'content': content, 'uuid': str(uuid.uuid4())})

    def upload(self, path):
        path = Path(path)
        if not path.is_file() or not 0 < path.stat().st_size <= 20*1024*1024:
            raise ValueError('附件必须为非空且不超过 20 MiB 的文件')
        is_image = path.suffix.lower() in ('.png', '.jpg', '.jpeg', '.webp')
        fields = {'image_type': 'message'} if is_image else {'file_type': 'stream', 'file_name': path.name}
        boundary = 'vasp-'+uuid.uuid4().hex
        parts = []
        for key, value in fields.items():
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
        name = 'image' if is_image else 'file'
        # Filename is metadata, not a filesystem command or multipart header fragment.
        filename = path.name.replace('"', '_').replace('\r', '_').replace('\n', '_')
        mime = mimetypes.guess_type(filename)[0] or 'application/octet-stream'
        parts += [f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\nContent-Type: {mime}\r\n\r\n'.encode(),
                  path.read_bytes(), f'\r\n--{boundary}--\r\n'.encode()]
        data = self.request('POST', 'im/v1/images' if is_image else 'im/v1/files',
                            raw=b''.join(parts), content_type='multipart/form-data; boundary='+boundary)
        key = 'image_key' if is_image else 'file_key'
        return self.request('POST', 'im/v1/messages?receive_id_type=open_id',
                            {'receive_id': self.config['recipient'], 'msg_type': 'image' if is_image else 'file',
                             'content': json.dumps({key: data['data'][key]}), 'uuid': str(uuid.uuid4())})
