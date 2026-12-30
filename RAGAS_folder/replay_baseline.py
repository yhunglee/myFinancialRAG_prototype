"""於同一本機資料庫重跑舊圖。請先還原 1fcf92e 的 Python 原始碼到隔離目錄。"""
import argparse
import asyncio
import importlib.util
from pathlib import Path
import subprocess
import sys


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--limit',type=int,default=300)
    args=parser.parse_args()
    base=Path('.financial_data/replay-1fcf92e').resolve()
    revision='1fcf92ef20c5bd138dc2fdd04bcf39c0c79044ff'
    listing=[s for s in subprocess.check_output(['git','-c','core.quotepath=false','ls-tree','-r',revision]).decode().splitlines() if s.endswith('.py')]
    if not listing:
        raise ValueError('找不到基準程式')
    import hashlib
    for line in listing:
        info,name=line.split('\t',1)
        content=(base/name).read_bytes()
        blob=b'blob '+str(len(content)).encode()+b'\0'+content
        if hashlib.sha1(blob).hexdigest()!=info.split()[-1]:
            raise ValueError('舊版原始碼不符：'+name)
    fixture=Path('tests/test_calculator_integration.py')
    if fixture.read_text(encoding='utf8')!=(base/fixture).read_text(encoding='utf8'):
        raise ValueError('初始化測試程式已異動')
    sys.path.insert(0,str(base))
    spec=importlib.util.spec_from_file_location('instrumented_runner','run_gold_graph.py')
    runner=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    import os
    os.environ['RAG_FILING_STORE']='1'
    import agent_graph,agent_node,filing_views
    for module in (agent_graph,agent_node,filing_views):
        if Path(module.__file__).resolve().parent!=base:
            raise ValueError('基準版本混用')
    print('verified',revision,len(listing),flush=True)
    return asyncio.run(runner.main(args.limit,'replay-'+revision+'-gemma4-16k'))


if __name__=='__main__':
    raise SystemExit(main())
