"""Direct costs before project markup and tax. All lengths in feet unless marked."""
from collections import Counter
from datetime import date
from math import ceil
from bisect import bisect_left, insort

SPF = {'2×4':78, '2×6':130, '2×8':215, '2×10':259, '2×12':399}


def pad_sizes(run):
    depth = run['depth']
    override = run.get('courses','')
    if override:
        sizes = [int(x) for x in override.split('+')]
        if not 1 <= len(sizes) <= 20 or any(n not in (6,8,10,12) for n in sizes):
            raise ValueError
    elif depth <= 12:
        sizes = [next(n for n in (6,8,10,12) if n >= depth)]
    else:
        raise ValueError
    dressed = sum(n - (.5 if n == 6 else .75) for n in sizes)
    return ['2×'+str(n) for n in sizes], dressed


def pack(cuts, sizes, kerf=0, remnants=()):
    """Longest first. Use a suitable remnant before buying another board.
    Trim new orders down to the smallest stocked length covering each bin."""
    available = sorted(remnants)
    bins = []
    for cut in sorted(cuts, reverse=True):
        if cut <= 0 or cut > sizes[-1]+1e-8:
            raise ValueError
        for pool in (available,bins):
            i = bisect_left(pool,cut-1e-8)
            if i < len(pool) and (abs(pool[i]-cut)<1e-8 or pool[i]>=cut+kerf-1e-8):
                remaining = pool.pop(i)-cut-kerf
                if remaining>1e-8:
                    insort(pool,remaining)
                elif pool is bins:
                    insort(pool,0)
                break
        else:
            insort(bins,sizes[-1]-cut)
    return Counter(next(n for n in sizes if n+1e-8 >= sizes[-1]-left) for left in bins)


def add_costs(lines, pours, steel, dowels, corners):
    def add(key,name,qty,unit,rate=None,kind='Material',winter=False):
        if qty:
            lines.append(dict(key=key,name=name,quantity=str(round(qty,4)),unit=unit,
                              default=rate,kind=kind,winter=winter))
    bars = pack(steel+[3]*dowels,(10,20))
    reserve=ceil(sum(size*n for size,n in bars.items())/100)
    if reserve//2: bars[20]+=reserve//2
    if reserve%2: bars[10]+=1
    add('wire','Rebar tie wire · suspension and ties',1,'ROLL')
    for size,n in sorted(bars.items()):
        add('bar'+str(size),f'15 mm fibreglass · {size} ft',n,'EA')
    add('bends','15 mm preformed corner · 24″ × 24″',2*corners+2*bool(corners),'EA')
    for number,p in sorted(pours.items()):
        suffix = f' · pour {number}'
        winter = bool(p['date'] and date.fromisoformat(p['date']).month in (12,1,2,3))
        ordered = ceil((p['net']*1.075 + (0.764554857984 if p['pump'] else 0))*2-1e-9)/2
        billed = max(4,ordered)
        p.update(winter=winter,ordered=ordered,billed=billed,net=round(p['net'],4))
        add('supply'+number,'25 MPa concrete incl. delivery'+suffix,billed,'m³',275,winter=winter)
        if p['pump']:
            add('pump'+number,'Overhead pump'+suffix,1,'EA',1750,'Equipment')
        for key,label in [('strip','Strip'),('pad','Pad perimeter')]:
            add(key+'fix'+number,label+' fasteners'+suffix,p[key],'LF',4)
            add(key+'hours'+number,label+' labour'+suffix,p[key]*.4,'HR',70,'Labour',winter)
        add('steps'+number,'Step labour'+suffix,p['steps']*3,'HR',70,'Labour',winter)
