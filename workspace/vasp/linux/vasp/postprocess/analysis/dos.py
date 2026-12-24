"""Spin-preserving orbital shell summation."""
import numpy as np

def sum_spd(curves):
    """Sum complete orbital shells within each spin channel, never the tot column."""
    summed=[];mapping={}
    spins=[' ↑',' ↓'] if any(label.endswith(' ↑') for label,_ in curves) else ['']
    for spin in spins:
        columns={label[:-2] if spin else label:values for label,values in curves if not spin or label.endswith(spin)}
        groups={'s':['s'],'p':['py','pz','px'],'d':['dxy','dyz','dz2','dxz','dx2']}
        # VASPKIT may already export l-resolved s/p/d rather than all lm components.
        for orbital,components in groups.items():
            selected=[orbital] if orbital in columns else components
            if not all(name in columns for name in selected):return None
            name=orbital+spin
            summed.append((name,np.sum([columns[key] for key in selected],axis=0)))
            mapping[name]=[key+spin for key in selected]
    return summed,mapping


