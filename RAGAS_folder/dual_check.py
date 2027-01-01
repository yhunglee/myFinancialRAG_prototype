"""以相同的問題與截止日透過實際 Graph 比較兩模型；不將參考答案傳給模型。"""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from time import perf_counter
from unittest.mock import patch

from dual_models import A, B, lms


def gpu():
    try:
        return int(subprocess.check_output(['nvidia-smi','-i','0','--query-gpu=memory.used',
                                            '--format=csv,noheader,nounits'],timeout=8))
    except (OSError,ValueError,subprocess.SubprocessError):
        return None


async def compare(models, archive=None, *, retry_id=None):
    import agent_node
    import analyst_nodes
    from agent_graph import build_agent_graph
    from filing_views import Snapshot
    from filing_store import open_store
    root=Path('.financial_data')
    rows={r['id']:r for r in json.loads((root/'gold300.json').read_bytes())}
    graph=build_agent_graph()
    store=open_store()
    results=[]
    keys=('F201','F213','F226')
    if archive:
        keys=sorted(k for k,r in rows.items() if r['category']=='earnings_call')
        if len(keys)!=50:
            raise ValueError('預期 50 題歸因題')
        if retry_id is not None:
            if retry_id not in keys or archive.name!='dual-retry4096':
                raise ValueError('補測必須隔離')
            keys=[retry_id]
    for index,key in enumerate(keys):
        row=rows[key]
        analyst_nodes.rag_service.collection=Snapshot(store,row['as_of'])
        for model in (models[::-1] if index%2 and archive else models):
            target=archive/f'{key}-{model}.json' if archive else None
            if target and target.exists():
                results.append(json.loads(target.read_bytes()))
                continue
            calls=[]
            api=agent_node.client.chat.completions
            parse=api.parse

            def measured(**kwargs):
                start=perf_counter()
                if kwargs['model']!=model:
                    raise RuntimeError('模型分流不符')
                if retry_id:
                    kwargs['max_tokens']=4096
                try:
                    response=parse(**kwargs)
                except Exception as exc:
                    if archive:
                        failure=dict(id=key,model=model,error=type(exc).__name__,
                                     budget=kwargs.get('max_tokens'),seconds=perf_counter()-start)
                        target.with_suffix('.failure').write_text(json.dumps(failure),encoding='utf8')
                    raise
                seconds=perf_counter()-start
                calls.append(dict(model=kwargs['model'],request_hash=hashlib.sha256(json.dumps(kwargs['messages'],ensure_ascii=False).encode()).hexdigest(),prompt=response.usage.prompt_tokens,
                                  output=response.usage.completion_tokens,
                                  end_to_end_tps=round(response.usage.completion_tokens/seconds,2)))
                return response

            with patch.dict(os.environ,RAG_ANALYST_MODEL=model), patch.object(api,'parse',measured):
                start=perf_counter()
                try:
                    state=await graph.ainvoke({'question':row['question'],'chat_history':[]})
                except Exception as exc:
                    if not archive:
                        raise
                    print(key,model,type(exc).__name__,flush=True)
                    continue
                elapsed=perf_counter()-start
            answer=state['final_answer']
            cited=bool(state['sufficient'] and '：「' in answer and re.search('[一-鿿]',answer.split('[')[0]))
            if [c['model'] for c in calls]!=[model]:
                if archive:
                    print(key,model,'missing_call',answer[:90],flush=True)
                    continue
                raise RuntimeError(f'{key} 分流不符：{calls}')
            result=dict(id=key,**calls[0],seconds=round(elapsed,3),gpu_used_mib=gpu(),
                        chinese_with_quote=cited,answer=answer)
            if target:
                result['contexts']=state['focused_contexts']
                tmp=target.with_suffix('.tmp')
                tmp.write_text(json.dumps(result,ensure_ascii=False),encoding='utf8')
                tmp.replace(target)
            results.append(result)
            print(key,model,cited,result['seconds'],result['gpu_used_mib'],calls[0],answer[:90],flush=True)
    if not archive:
        (root/('dual-check.json' if B in models else 'gemma-check.json')).write_text(
            json.dumps(results,ensure_ascii=False,indent=2),encoding='utf8')
    if not set(models).issubset({m['identifier'] for m in lms('ps',data=True)}):
        raise RuntimeError('測試後模型不再同時載入')
    if archive:
        if retry_id:
            return int(len(results)!=len(models))
        from RAGAS_folder.dual_report import report
        return report(archive)
    return int(any(not any(r['chinese_with_quote'] and r['model']==m for r in results) for m in models))


def check(models=(A,B)):
    os.environ['RAG_FILING_STORE']='1'
    os.environ.pop('RAG_AS_OF',None)
    return asyncio.run(compare(models))


if __name__=='__main__':
    raise SystemExit(check((A,)))