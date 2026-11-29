import csv, io, json
from datetime import datetime, timezone
from pathlib import Path
import requests
IDS=['GDPC1','UNRATE','PCEPI','M2SL','FEDFUNDS','DGS10','MTSO133FMS','GDP','DTWEXBGS']
records=[]
for sid in IDS:
    r=requests.get(f'https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}',timeout=30)
    r.raise_for_status()
    rows=list(csv.DictReader(io.StringIO(r.text)))
    valid=[row for row in rows if row.get(sid) not in (None,'','.','NaN')]
    if not valid: raise RuntimeError(f'No valid observations: {sid}')
    last=valid[-1]
    records.append({'series':sid,'date':last.get('DATE',last.get('observation_date')),'value':last[sid]})
result={'status':'success','retrieved_at_utc':datetime.now(timezone.utc).isoformat(),'series':records}
Path('refresh_audit.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result,indent=2))
