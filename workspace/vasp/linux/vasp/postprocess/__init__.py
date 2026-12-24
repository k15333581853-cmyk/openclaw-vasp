"""Post-processing operations for completed VASP runs.

The pre-2026-10-24 flat module names stay importable through a thin
compatibility layer:

* a legacy name owned by exactly one module resolves to **that very module
  object**, so identity, state, locks and ``patch`` behave exactly as if the
  new path had been used;
* a legacy name that was split across several modules resolves to a forwarding
  module which reads dynamically and writes through to the module that owns the
  name, so replacing a function through the old name still takes effect.

There is never a second copy of the business logic.
"""
import importlib
import importlib.abc
import importlib.machinery
import sys
import types

# Old flat name -> modules that now provide its historical public names.
_ALIASES = {
    'bader': ('postprocess.extractors.bader',),
    'band': ('postprocess.extractors.band',),
    'chgdiff': ('postprocess.extractors.chgdiff',),
    'cohp': ('postprocess.extractors.cohp', 'postprocess.analysis.cohp',
             'postprocess.plotters.cohp'),
    'dos': ('postprocess.extractors.dos',),
    'elf': ('postprocess.plotters.elf',),
    'elf_layout': ('postprocess.analysis.elf_layout',),
    'figure_layout': ('postprocess.plotters.figure_layout',),
    'plot_band': ('postprocess.plotters.plot_band',),
    'plot_dos': ('postprocess.plotters.plot_dos', 'postprocess.analysis.dos'),
    'bader_analysis': ('postprocess.analysis.bader_analysis',),
    'matplotlib_backend': ('postprocess.backends.matplotlib.matplotlib_backend',),
    'matplotlib_mcp': ('postprocess.backends.matplotlib.matplotlib_mcp',),
    'matplotlib_mcp_bridge': ('postprocess.backends.matplotlib.matplotlib_mcp_bridge',),
    'vesta_2d_runner': ('postprocess.backends.vesta.vesta_2d_runner',),
    'vesta_chgdiff': ('postprocess.backends.vesta.vesta_chgdiff',),
    'vesta_chgdiff_bridge': ('postprocess.backends.vesta.vesta_chgdiff_bridge',),
    'vesta_chgdiff_runner': ('postprocess.backends.vesta.vesta_chgdiff_runner',),
    'vesta_chgdiff_server': ('postprocess.backends.vesta.vesta_chgdiff_server',),
    'vesta_mcp_bridge': ('postprocess.backends.vesta.vesta_mcp_bridge',),
}
_CANONICAL = {name: targets[0] for name, targets in _ALIASES.items() if len(targets) == 1}
_FORWARDING: dict[str, types.ModuleType] = {}


class _ForwardingModule(types.ModuleType):
    """Compatibility module for a legacy name that was split across modules."""

    def __init__(self, name, targets):
        super().__init__(name)
        self.__dict__['_targets'] = tuple(targets)
        self.__dict__['_owners'] = {}

    def _owner(self, attr):
        # Import machinery metadata belongs to this compatibility module.
        if attr.startswith('__') and attr.endswith('__'):
            return None
        owners = self.__dict__['_owners']
        if attr in owners:
            return importlib.import_module(owners[attr])
        for target in self.__dict__['_targets']:
            module = importlib.import_module(target)
            if hasattr(module, attr):
                # Keep ownership stable even while mock.patch temporarily
                # deletes the attribute before restoring its original value.
                owners[attr] = target
                return module
        return None

    def __getattr__(self, attr):
        owner = self._owner(attr)
        if owner is None:
            raise AttributeError(f'module {self.__name__!r} has no attribute {attr!r}')
        return getattr(owner, attr)

    def __setattr__(self, attr, value):
        owner = self._owner(attr)
        if owner is None:
            super().__setattr__(attr, value)
            return
        setattr(owner, attr, value)
        self.__dict__['_owners'][attr] = owner.__name__

    def __delattr__(self, attr):
        owner = self._owner(attr)
        if owner is not None:
            delattr(owner, attr)
            return
        super().__delattr__(attr)


def _forwarding_module(name: str) -> types.ModuleType:
    if name in _FORWARDING:
        return _FORWARDING[name]
    targets = _ALIASES[name]
    module = _ForwardingModule(f'{__name__}.{name}', targets)
    module.__doc__ = (f'兼容别名：分层前的平铺模块 {name}，现由 '
                      f'{"、".join(targets)} 提供；读取与赋值都转发到实际实现，'
                      f'本模块不含业务实现。')
    _FORWARDING[name] = module
    return module


def resolve(name: str):
    """Module object behind a legacy name."""
    if name in _CANONICAL:
        return importlib.import_module(_CANONICAL[name])
    return _forwarding_module(name)


class _AliasLoader(importlib.abc.Loader):
    def __init__(self, name: str):
        self._name = name
        self._saved = {}

    def create_module(self, spec):
        module = resolve(self._name)
        if self._name in _CANONICAL:
            # The import machinery would rename the real module; restore it.
            self._saved = {key: getattr(module, key) for key in
                           ('__name__', '__loader__', '__package__', '__spec__',
                            '__file__', '__path__') if hasattr(module, key)}
        return module

    def exec_module(self, module):
        for key, value in self._saved.items():
            try:
                setattr(module, key, value)
            except (AttributeError, TypeError):
                pass


class _AliasFinder(importlib.abc.MetaPathFinder):
    """Resolve ``import postprocess.<old name>`` to the owning implementation."""

    def find_spec(self, fullname, path=None, target=None):
        prefix = __name__ + '.'
        if not fullname.startswith(prefix):
            return None
        name = fullname[len(prefix):]
        if '.' in name or name not in _ALIASES:
            return None
        return importlib.machinery.ModuleSpec(fullname, _AliasLoader(name),
                                              is_package=False)


if not any(isinstance(finder, _AliasFinder) for finder in sys.meta_path):
    sys.meta_path.append(_AliasFinder())


def __getattr__(name: str):
    if name in _ALIASES:
        module = resolve(name)
        sys.modules[f'{__name__}.{name}'] = module
        globals()[name] = module
        return module
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')


def compat_map() -> dict:
    """Report which module now owns each legacy flat name."""
    return {name: list(targets) for name, targets in sorted(_ALIASES.items())}
