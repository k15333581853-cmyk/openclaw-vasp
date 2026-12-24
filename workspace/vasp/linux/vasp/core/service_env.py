"""Resolve the Python environment of each MCP service in one place.

The service owned environments are the default.  The older installations stay
available only as an explicit fallback that the operator selects by setting the
environment variable, never as a silent default.
"""
import os
from pathlib import Path

SERVICES = {'matplotlib': 'mcp/matplotlib', 'vesta': 'mcp/vesta'}
ENV_DIR_VAR = {'matplotlib': 'MATPLOTLIB_MCP_ENV', 'vesta': 'VESTA_MCP_ENV'}
PYTHON_VAR = {'matplotlib': 'MATPLOTLIB_MCP_PYTHON', 'vesta': 'VESTA_MCP_PYTHON'}
LEGACY_ENV = {'matplotlib': Path(__file__).resolve().parents[4]/'.venv',
              'vesta': Path.home()/'.local/opt/vesta-mcp/.venv'}


def _absolute(path) -> Path:
    """Absolute path that keeps symlinks.

    A virtual environment keeps its interpreter as a symlink into the base
    installation; resolving that symlink would drop the environment's
    site-packages, so the link must survive.
    """
    return Path(os.path.abspath(os.path.expanduser(str(path))))


def project_root() -> Path:
    return Path(__file__).resolve().parents[3]


def service_root(service: str) -> Path:
    """Directory holding the service source and its own environment."""
    if service not in SERVICES:
        raise ValueError(f'未知服务：{service}')
    return project_root()/'linux'/SERVICES[service]


def service_env(service: str) -> Path:
    """Environment directory: operator override first, then the project default."""
    override = os.environ.get(ENV_DIR_VAR[service])
    if override:
        return _absolute(override)
    return service_root(service)/'.venv'


def service_python(service: str) -> Path:
    """Interpreter used to run the service and to talk to it."""
    explicit = os.environ.get(PYTHON_VAR[service])
    if explicit:
        path = _absolute(explicit)
        if not path.is_file():
            raise FileNotFoundError(f'{PYTHON_VAR[service]} 指向的解释器不存在：{path}')
        return path
    path = service_env(service)/'bin/python'
    if not path.is_file():
        raise FileNotFoundError(
            f'{service} 服务环境缺失：{path}\n'
            f'重建方式见 linux/mcp/README.md；'
            f'如需临时使用旧环境，请显式设置 {ENV_DIR_VAR[service]}={LEGACY_ENV[service]}'
            f'（或 {PYTHON_VAR[service]}=<解释器>）。')
    return path


def legacy_env(service: str) -> Path:
    """Older installation, only reachable through an explicit override."""
    if service not in LEGACY_ENV:
        raise ValueError(f'未知服务：{service}')
    return LEGACY_ENV[service]
