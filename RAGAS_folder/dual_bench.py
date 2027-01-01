"""Windows py313: python -m RAGAS_folder.dual_bench LABEL"""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re

from dual_models import A, B, session, lms
from RAGAS_folder.dual_check import compare


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--retry-bolt',metavar='ID')
    parser.add_argument('label',type=lambda s:s if re.fullmatch('[a-zA-Z0-9_-]+',s) else parser.error('invalid label'))
    args=parser.parse_args()
    if bool(args.retry_bolt)!=(args.label=='retry4096'):
        parser.error('使用 retry4096 --retry-bolt ID；不可混入首輪')
    os.environ['RAG_FILING_STORE']='1'
    os.environ.pop('RAG_AS_OF',None)
    root=Path('.financial_data')
    archive=root/('dual-'+args.label)
    archive.mkdir(exist_ok=True)
    files=[Path(f) for f in ('agent_graph.py','agent_node.py','focused_evidence.py','filing_views.py',
                            'dual_models.py','RAGAS_folder/dual_check.py',__file__)]
    files.extend([root/'gold300.json',root/'filings.sqlite3'])
    with session():
        meta={f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in files}
        for m in lms('ps',data=True):
            meta[m['identifier']]=[m['path'],m['contextLength'],m['parallel']]
        path=archive/'manifest.json'
        if path.exists() and json.loads(path.read_bytes())!=meta:
            raise RuntimeError('輸入版本已改變，請換新標籤')
        path.write_text(json.dumps(meta,indent=2),encoding='utf8')
        if args.retry_bolt:
            return asyncio.run(compare((B,),archive,retry_id=args.retry_bolt))
        return asyncio.run(compare((A,B),archive))


if __name__=='__main__':
    raise SystemExit(main())
