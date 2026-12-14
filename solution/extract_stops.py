"""Minimize the weekly workbook using the same tag aliases as the receipt feed."""
import csv
import hashlib
import re
import sys
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

def rows(path, index, columns):
    with ZipFile(path) as z:
        text = [''.join(e.itertext()) for e in ET.fromstring(z.read('xl/sharedStrings.xml'))]
        for r in ET.fromstring(z.read(f'xl/worksheets/sheet{index}.xml')).findall('.//{*}row'):
            row = {}
            for c in r:
                key = c.get('r').rstrip('0123456789')
                val = c.findtext('{*}v')
                if key in columns and val is not None:
                    row[key] = text[int(val)] if c.get('t')=='s' else val
            yield int(r.get('r')), row

def build(raw, weekly):
    task = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(task/'solution'))
    from feed_reconstruction import STATUS, extract
    if hashlib.md5(weekly.read_bytes()).hexdigest() != '30c498808666e581104aeb437379f419':
        raise ValueError('Unexpected weekly file')
    events = list(extract(raw))
    with (task/'solution/urbane_events.csv').open() as f:
        assert events == list(csv.DictReader(f))
    tags = {}
    codes = [row['C'].lower() for i,row in rows(raw,1,{'C','E','F'})
             if row.get('F')=='DeliveryApp' and row['E'].strip() in STATUS]
    for code, event in zip(codes, events, strict=True):
        assert tags.setdefault(code,event['tracking_code'])==event['tracking_code']
    extra = {}
    with Path(__file__).with_name('urbane_stops.csv').open('w',newline='') as out:
        writer = csv.writer(out,lineterminator='\n')
        writer.writerow(['sheet','row','group','tag','local_time'])
        for i,sheet in enumerate(['P2W1','P2W2','P3W1','P3W2'],1):
            group=None
            for row,fields in rows(weekly,i,{'A','F'}):
                epc = fields.get('A','').strip().lower()
                if epc.startswith('day '):
                    group = epc.upper()
                if not re.fullmatch('[0-9a-f]{24}',epc):
                    continue
                assert group
                tag = tags.get(epc) or extra.setdefault(epc,f'WK-{len(extra)+1:05}')
                time = ''
                if fields.get('F'):
                    minutes = float(fields['F'])*1440
                    assert abs(minutes-round(minutes))<1e-6
                    time = '%02d:%02d' % divmod(round(minutes),60)
                writer.writerow([sheet,row,group,tag,time])
if __name__=='__main__':
    build(*map(Path,sys.argv[1:]))
