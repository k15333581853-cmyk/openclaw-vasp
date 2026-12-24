"""Run bounded Python through the bastion PTY without its line-length limit."""
import base64
import json
import shlex
import zlib


def run_python(session,script,marker,timeout=120):
    payload=base64.b64encode(zlib.compress(script.encode())).decode()
    loader='import base64,zlib;exec(zlib.decompress(base64.b64decode('+repr(payload)+')))'
    output=session.run('python3 -c '+shlex.quote(loader),timeout=timeout)
    line=next((x for x in output.splitlines() if x.startswith(marker)),None)
    if not line:raise RuntimeError(output[-1800:] or '远端操作未返回完成标记')
    return json.loads(line[len(marker):])
