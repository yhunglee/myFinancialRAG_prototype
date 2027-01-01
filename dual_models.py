"""方案 B：只管理本次啟動的 LM Studio 資源；沿用既有 Chainlit 入口。"""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

GEMMA='gemma-4-e2b-it'
BOLT='NVIDIA-Nemotron-3.5-Bolt-E4B-Q4_K_M.gguf'
A='local_model'
B='nemotron-bolt-e4b'


def lms(*args, data=False):
    exe=shutil.which('lms') or str(Path.home()/'.cache/lm-studio/bin/lms.exe')
    cmd=[exe,*args]
    if data:
        cmd.append('--json')
    run=subprocess.run(cmd,capture_output=True,encoding='utf8',errors='replace',timeout=240)
    if run.returncode:
        raise RuntimeError((run.stderr or run.stdout)[-600:])
    return json.loads(run.stdout) if data else run.stdout


def is_bolt(model):
    return any(model.get(field,'').replace('\\','/').split('/')[-1].lower()==BOLT.lower()
               for field in ('indexedModelIdentifier','path'))


def resolve(groups):
    matches=[v for group in groups for v in group.get('variants',[]) if is_bolt(v)]
    if len(matches)!=1:
        raise RuntimeError('LM Studio 找不到唯一 Bolt E4B Q4_K_M，請確認下載完成。')
    return matches[0]['modelKey']


def validate(models):
    for m in models:
        name=m['identifier']
        if name==A and m.get('modelKey')==GEMMA:
            continue
        if name==B and is_bolt(m):
            continue
        raise RuntimeError(f'已有其他模型或別名衝突：{name}，不自動卸載。')


@contextmanager
def session():
    # --variants 不含單檔模型；先查一般清單，再查分組量化版本。
    direct=[m for m in lms('ls',data=True) if is_bolt(m)]
    bolt=resolve([{'variants':direct}] if direct else lms('ls','--variants',data=True))
    active=lms('ps',data=True)
    validate(active)
    server=lms('server','status',data=True)
    if server['running'] and server.get('port')!=1234:
        raise RuntimeError('既有 LM Studio 服務不是 1234，保持原設定。')
    owned=[]
    started=False
    try:
        for name,key,extra in [(A,GEMMA,[]),(B,bolt,['--parallel','1'])]:
            if not any(m['identifier']==name for m in active):
                print('Loading',name,flush=True)
                lms('load',key,'--identifier',name,'--context-length','16384',*extra,'-y')
                owned.append(name)
        active=lms('ps',data=True)
        validate(active)
        if {m['identifier'] for m in active}!={A,B}:
            raise RuntimeError('未能同時載入 A、B，停止啟動。')
        if not server['running']:
            lms('server','start','--bind','127.0.0.1','--port','1234')
            started=True
        print([(m['identifier'],m['contextLength'],m['parallel']) for m in active],flush=True)
        yield
    finally:
        for command in ([('server','stop')] if started else [])+[('unload',name) for name in reversed(owned)]:
            try:
                lms(*command)
            except Exception as exc:
                print('清理失敗',command,exc,file=sys.stderr)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--check',action='store_true')
    parser.add_argument('--headless',action='store_true')
    args=parser.parse_args()
    os.chdir(Path(__file__).resolve().parent)
    with session():
        if args.check:
            from RAGAS_folder.dual_check import check
            return check()
        env=dict(os.environ,RAG_FILING_STORE='1',RAG_ANALYST_MODEL=B)
        return subprocess.call(['cmd.exe','/d','/c','start_chainlit.bat']+(['--headless'] if args.headless else []),env=env)


if __name__=='__main__':
    try:
        raise SystemExit(main())
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(f'雙模型啟動或檢查失敗：{exc}') from None
