"""唯讀診斷：先用實際候選建選項，再對照參考原句，不呼叫模型。"""
from collections import Counter
from pathlib import Path
import json
from hashlib import sha256

from dual_models import B
from evidence_selection import _options
from focused_evidence import clean


def audit(root, prepared=None):
    archive=root/'dual-p24-original'
    gold=(root/'gold300.json').read_bytes()
    if sha256(gold).hexdigest()!=json.loads((archive/'manifest.json').read_bytes())['gold300.json']:
        raise ValueError('題庫已變更')
    counts=Counter()
    for row in json.loads(gold):
        if row['category']!='earnings_call':
            continue
        source=archive/f"{row['id']}-{B}.json"
        if not source.exists():
            counts['missing']+=1
            continue
        data=json.loads(source.read_bytes())
        if (data['id'],data['model'])!=(row['id'],B):
            raise ValueError(str(source))
        pairs=[(x['text'],x['metadata']) for x in data['contexts']]
        options=_options(row['question'],pairs,prepared)[1]
        refs=[clean(e['quote']) for e in row['evidence'] if clean(e['quote'])]
        if not refs:
            raise ValueError(row['id'])
        found=any(q in clean(t) for t,_ in pairs for q in refs)
        kept=any(q in clean(t) for t,_ in options.values() for q in refs)
        kind=pairs[0][1]['kind'] if pairs else 'empty'
        counts[kind+(':kept' if kept else ':filtered' if found else ':not_retrieved')]+=1
    return counts


if __name__=='__main__':
    from RAGAS_folder.replay_selection import prepared_resolver
    root = Path('.financial_data')
    print('chunks', audit(root))
    print('verified PDF', audit(root, prepared_resolver(root)))
