"""可選的新聞稿差額實驗：只開放題目已限定的資料，不接受模型提供金額。"""
import json
from openai import OpenAIError
import release_math


def tool(name, description, fields):
    return {'type': 'function', 'function': {'name': name, 'description': description,
            'parameters': {'type': 'object', 'properties': fields,
                           'required': list(fields), 'additionalProperties': False}}}


TOOLS = [tool('lookup_release', '查詢本題限定的兩個財報欄位，不傳參數。', {}),
         tool('calculate', '依照已查到的順序計算差額。',
              {'operation': {'type': 'string', 'enum': ['subtract']}})]


def run(question, view, client, model):
    task = release_math.intent(question)
    messages = [{'role': 'system', 'content': '差額題先 lookup_release 再 calculate，每輪一個工具。'
                 '算完就停止。其他問題不要呼叫工具。不可自行計算。'},
                {'role': 'user', 'content': question}]
    ids = set()
    inputs = None
    for step in range(3):
        try:
            reply = client.chat.completions.create(model=model, messages=list(messages), tools=TOOLS,
                                                   tool_choice='auto', temperature=0, max_tokens=1024)
        except OpenAIError as exc:
            raise ValueError('模型原生工具請求失敗') from exc
        if len(reply.choices) != 1:
            raise ValueError('模型回覆不唯一')
        choice = reply.choices[0]
        calls = choice.message.tool_calls or []
        if not calls and choice.finish_reason == 'stop':
            if step == 0 and not task:
                return None
            if step == 2:
                # 只由 Python 呈現已查核的輸入；失敗路徑不留下採用證據。
                return release_math.render_inputs(task, inputs)
            raise ValueError('尚未查證並完成計算')
        if (not task or task[0] != 'subtract' or step >= 2 or len(calls) != 1
                or choice.finish_reason != 'tool_calls'):
            raise ValueError('非差額題、呼叫超限或回覆不完整')
        call = calls[0]
        if call.type != 'function' or not call.id or call.id in ids:
            raise ValueError('工具呼叫類型或識別碼錯誤')
        ids.add(call.id)
        name, raw = call.function.name, call.function.arguments
        expected = [('lookup_release', {}), ('calculate', {'operation': 'subtract'})][step]
        # 保留鍵值對以拒絕重複鍵；不接受額外參數、任意查詢或模型輸入數值。
        if (name != expected[0] or not isinstance(raw, str) or len(raw) > 256
                or not raw.lstrip().startswith('{') or json.loads(raw, object_pairs_hook=list) != list(expected[1].items())):
            raise ValueError('工具名稱或參數不符')
        if step == 0:
            inputs = release_math.collect_inputs(view, task)
            output = json.dumps([dict(ticker=c, period=p, metric=m, value=str(v), unit=inputs[3])
                                 for (c,p,m),v in zip(task[1], inputs[0], strict=True)], ensure_ascii=False)
        else:
            value = release_math.compute(task[0], inputs[0])
            unit = '個百分點' if task[1][0][-1] in release_math.RATES else inputs[3]
            output = f'{value:f} {unit}'
        messages.extend([{'role': 'assistant', 'content': None, 'tool_calls': [
            {'id': call.id, 'type': 'function', 'function': {'name': name, 'arguments': raw}}]},
            {'role': 'tool', 'tool_call_id': call.id, 'content': output}])
