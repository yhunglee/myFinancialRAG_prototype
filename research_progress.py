"""研究介面的安全摘要：只顯示流程、數量和狀態，不複製問題或原始文件。"""
from time import perf_counter

ROUTES={
    'focused_call':'核對單季法說會或新聞稿引文',
    'market_math':'核對市場快照與計算',
    'release_math':'核對財報數值與計算',
    'check_premise':'檢查財務前提',
}


def describe(node,update):
    if node=='check_premise':
        return '前提未通過，不採用題目中的數值'
    ok=update.get('sufficient') is True
    if node=='focused_call':
        count=len(update.get('focused_contexts') or [])
        status='引文可回查，解讀仍需判讀' if ok and count else '無法核對，未採用模型解讀'
        return f'候選片段 {count} 段｜{status}'
    return '已取得可計算資料' if ok else '資料不足或不可比，未提供數值'


class Progress:
    def __init__(self):
        self.start=perf_counter()
        self.steps=0

    def record(self):
        self.steps+=1

    def finish(self,state):
        elapsed=perf_counter()-self.start
        if not state.get('final_answer'):
            outcome='未產生回答'
        elif state.get('sufficient') is False:
            outcome='證據不足或前提不符'
        else:
            outcome='已產生回答'
        return f'{outcome}｜{self.steps} 項流程更新｜{elapsed:.2f} 秒'
