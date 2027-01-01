"""用基準的原始候選重新選句；只測生成與驗證，不重跑檢索。"""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from time import perf_counter

from openai import OpenAI, OpenAIError
from dual_models import B, session
from evidence_selection import respond
from focused_evidence import clean


def prepared_resolver(root):
    """同版 PDF 僅供核對講者；實際送出的句子仍須完整存在原候選。"""
    import re
    import sqlite3
    from functools import lru_cache
    from evidence_selection import prepared_pages

    @lru_cache(maxsize=16)
    def load(revision, ticker, period, source):
        import pypdfium2 as pdf
        db = sqlite3.connect((root / 'filings.sqlite3').resolve().as_uri() + '?mode=ro', uri=True)
        try:
            row = db.execute("SELECT digest FROM filings WHERE id=? AND ticker=? AND period=? "
                             "AND url=? AND kind='transcript'", (revision, ticker, period, source)).fetchone()
        finally:
            db.close()
        if not row or ticker != '2454' or not re.fullmatch(r'[0-9]{4}Q[1-4]', period):
            return [], {}
        path = root / 'raw' / f'{ticker}_{period}_transcript.pdf'
        if not path.is_file():
            return [], {}
        raw = path.read_bytes()
        if sha256(raw).hexdigest() != row[0]:
            return [], {}
        with pdf.PdfDocument(raw) as doc:
            pages = [page.get_textpage().get_text_bounded().replace('\r', '').strip() for page in doc]
        return pages, prepared_pages(pages)

    def resolve(text, md):
        pages, blocks = load(md['revision'], md['ticker'], f"{md['year']}{md['quarter']}", md['source'])
        n = md['page']
        if n not in blocks or pages[n-1].count(text) != 1:
            return []
        page = pages[n-1]
        start = page.index(text)
        # 只接受位於這個候選範圍的原文，避免同頁重複句跨講者借用。
        result = []
        for speaker, block in blocks[n]:
            if page.count(block) != 1:
                continue
            offset = page.index(block)
            left, right = max(start, offset), min(start + len(text), offset + len(block))
            if left < right:
                # 不切出半句：句子由完整段落切分，再核對是否也在交集內。
                result.append((speaker, block, page[left:right]))
        return result
    return resolve


def replay(archive, destination, *, prepared=None):
    gold=(archive.parent/'gold300.json').read_bytes()
    manifest=json.loads((archive/'manifest.json').read_bytes())
    if sha256(gold).hexdigest()!=manifest['gold300.json']:
        raise ValueError('題庫已變動')
    rows=[r for r in json.loads(gold) if r['category']=='earnings_call']
    if len(rows)!=50 or len({r['id'] for r in rows})!=50:
        raise ValueError('題目缺漏')
    destination.mkdir(exist_ok=True)
    version=sha256(Path('evidence_selection.py').read_bytes() + Path(__file__).read_bytes() + bytes([bool(prepared)])).hexdigest()
    counts=Counter()
    with session(), OpenAI(api_key='lm-studio',base_url='http://127.0.0.1:1234/v1',timeout=150,max_retries=0) as client:
        for row in rows:
            key=row['id']
            source=archive/f'{key}-{B}.json'
            if not source.exists():
                counts['missing']+=1
                continue
            data=source.read_bytes()
            original=json.loads(data)
            if (original['id'],original['model'])!=(key,B):
                raise ValueError(key)
            fingerprint=sha256(data+version.encode()+gold).hexdigest()
            target=destination/f'{key}.json'
            if target.exists():
                result=json.loads(target.read_bytes())
                if result['fingerprint']!=fingerprint:
                    raise ValueError('來源或程式改版，請使用新目錄')
            else:
                pairs=[(r['text'],r['metadata']) for r in original['contexts']]
                audit={}
                start=perf_counter()
                try:
                    answer=respond(row['question'],pairs,client,B,prepared=prepared,audit=audit)
                    status='cited'
                except ValueError as exc:
                    if type(exc) is not ValueError or isinstance(exc.__cause__,OpenAIError):
                        print(key,type(exc).__name__,'invalid output',flush=True)
                        counts['error']+=1
                        continue
                    status,answer='rejected',str(exc)
                except OpenAIError as exc:
                    print(key,type(exc).__name__,flush=True)
                    counts['error']+=1
                    continue
                result=dict(id=key,fingerprint=fingerprint,status=status,answer=answer,audit=audit,seconds=round(perf_counter()-start,3))
                tmp=target.with_suffix('.tmp')
                tmp.write_text(json.dumps(result,ensure_ascii=False),encoding='utf8')
                tmp.replace(target)
            counts[result['status']]+=1
            counts['previous_chinese_cited']+=int(original['chinese_with_quote'])
            for label,text in [('before',original['answer']),('after',result['answer'])]:
                quote=clean(text.partition('：「')[2])
                counts[label+'_full_quote']+=int(any(clean(e['quote']) in quote for e in row['evidence'] if clean(e['quote'])))
            print(key,result['status'],result['answer'][:48],flush=True)
    print(counts)
    (destination/'summary.json').write_text(json.dumps(counts,indent=2),encoding='utf8')
    return int(counts['cited']+counts['rejected']!=50)


if __name__=='__main__':
    root=Path('.financial_data')
    raise SystemExit(replay(root/'dual-p24-original', root/'selection-p24-v3',
                            prepared=prepared_resolver(root)))
