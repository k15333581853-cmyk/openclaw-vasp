"""Parse ICOHPLIST bond records without plotting or remote access."""
import re

def parse_icohplist(text):
    bonds={}
    for line in text.splitlines():
        fields=line.split()
        if len(fields)<6 or not fields[0].isdigit():continue
        a=re.fullmatch(r'([A-Za-z]+)(\d+)',fields[1]);b=re.fullmatch(r'([A-Za-z]+)(\d+)',fields[2])
        if not a or not b:continue
        key=(fields[0],fields[1],fields[2],*fields[4:-1])
        record=bonds.setdefault(key,dict(label=fields[0],atoms=[int(a[2]),int(b[2])],
            elements=[a[1],b[1]],length_angstrom=float(fields[3]),spin_icohp_ev=[]))
        record['spin_icohp_ev'].append(float(fields[-1]))
    if not bonds:raise ValueError('ICOHPLIST 中未找到可解析的键')
    for record in bonds.values():
        record['icohp_ev']=sum(record['spin_icohp_ev']);record['minus_icohp_ev']=-record['icohp_ev']
    return list(bonds.values())


