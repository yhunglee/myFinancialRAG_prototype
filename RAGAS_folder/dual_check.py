"""以相同的問題與截止日透過實際 Graph 比較兩模型；不將參考答案傳給模型。"""
import asyncio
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


async def compare(models):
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
    for key in ('F201','F213','F226'):
        row=rows[key]
        analyst_nodes.rag_service.collection=Snapshot(store,row['as_of'])
        for model in models:
            calls=[]
            api=agent_node.client.chat.completions
            parse=api.parse

            def measured(**kwargs):
                start=perf_counter()
                response=parse(**kwargs)
                seconds=perf_counter()-start
                calls.append(dict(model=kwargs['model'],prompt=response.usage.prompt_tokens,
                                  output=response.usage.completion_tokens,
                                  end_to_end_tps=round(response.usage.completion_tokens/seconds,2)))
                return response

            with patch.dict(os.environ,RAG_ANALYST_MODEL=model), patch.object(api,'parse',measured):
                start=perf_counter()
                state=await graph.ainvoke({'question':row['question'],'chat_history':[]})
                elapsed=perf_counter()-start
            answer=state['final_answer']
            cited=bool(state['sufficient'] and '：「' in answer and re.search('[一-鿿]',answer.split('[')[0]))
            if [c['model'] for c in calls]!=[model]:
                raise RuntimeError(f'{key} 分流不符：{calls}')
            result=dict(id=key,**calls[0],seconds=round(elapsed,3),gpu_used_mib=gpu(),
                        chinese_with_quote=cited,answer=answer)
            results.append(result)
            print(key,model,cited,result['seconds'],result['gpu_used_mib'],calls[0],answer[:90],flush=True)
    (root/('dual-check.json' if B in models else 'gemma-check.json')).write_text(
        json.dumps(results,ensure_ascii=False,indent=2),encoding='utf8')
    if not set(models).issubset({m['identifier'] for m in lms('ps',data=True)}):
        raise RuntimeError('測試後模型不再同時載入')
    return int(any(not any(r['chinese_with_quote'] and r['model']==m for r in results) for m in models))


def check(models=(A,B)):
    os.environ['RAG_FILING_STORE']='1'
    os.environ.pop('RAG_AS_OF',None)
    return asyncio.run(compare(models))


if __name__=='__main__':
    raise SystemExit(check((A,)))
