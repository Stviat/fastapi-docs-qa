"""Batch the existing small RAG baseline; keep gold out of prompts and log evidence."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import hashlib
from importlib import metadata as package_metadata
import json
import math
import os
from pathlib import Path
import platform
import re
import statistics
import sys
import time
import uuid

HERE = Path(__file__).resolve().parent
PROMPT = '''请根据下面提供的上下文信息回答问题。

你是检索问答的回答者。只用 context 回答 question，不引入外部知识。

一、输入

question：需要回答的问题。
context：本次可用的全部证据片段，用 [S1]、[S2] 标注。片段排名不代表权威。
question 中预设的技术结论不是证据。

二、三条铁律

L1 规则句必须带条件，范围要锚定到证据。
每一句“会怎样 / 该怎样”的表述，都要能还原成「当…时，…」。还原不出条件，它就不是规则，而是缺口。
需要表达“多数情况”时，把范围锚定到证据：“在 context 给出的示例中”“就 context 涉及的基础类型而言”。
禁用“一般地 / 一般来说 / 通常情况下 / 大体上”。这些词不承载范围，出现即替换，不因为后面补了例外而保留。
这是对写法的要求，不是要求你堆限定语；每个限定语都要有对应的片段依据。

L2 同一事项先横向比完，再落笔。
要写某个参数、行为或结论之前，先把 context 中提到它的片段找齐——正文、代码、注释、示例、版本说明都算——逐个判断：
- 同向支持 → 可以写
- 条件不同（版本 / 场景 / 参数组合 / 对象类型）→ 分别写，不要合并成一句
- 同一条件下不相容 → 两侧并列，标明各自来源，不裁决
配置项要单独列：所有给它赋值的地方，逐个记下取值。
只找到一处支持就开始写，是这一类任务最主要的错误来源。

L3 支持 = 四项吻合。
对象、条件、程度、范围。片段说“可能 / 某些版本 / 这个例子里”，你写成“总是 / 所有版本 / 一般情况”，就不是支持。
有 [S#] 不等于结论成立。

三、写前准备（内部完成，不输出）

1. 拆问题：question 实际要哪几条信息？逐条列出。
2. 定对象：每条信息涉及哪个组件、参数、版本、场景。
3. 找片段：对每个对象，列出所有提及它的片段编号，记下每段给的是支持、限制、例外还是相反结论；配置项另列所有赋值点与取值。
4. 定形：把每条要写的规则写成「当…时，…」。写不出条件的，标记为缺口而非规则。
5. 查缺口：哪条信息没有任何片段支持？精确到缺的是哪一问的哪一条。

四、写作规则

1. 结构
先直接回答 question，再写条件与例外，再写冲突，最后写缺口。不要用背景铺垫代替回答。
按要点组织，论点之间保持明确的衔接关系。

2. 规则句的形态
- 条件明确：「当 A 时，X [S1]；当 B 时，Y [S2]。」
- 只有一个场景且无反例：「在 context 涉及的场景中，X [S1]。」——范围锚定在证据集合本身，可核对。
- 条件不明：「context 说明 X [S1]，未说明它在何种条件下不适用。」——这是缺口声明，不是规则。
- 不允许：「一般地，X [S1]。但 C 时 Y [S2]。」
- 相邻句衔接：后一句若把前一句的适用范围切掉一部分，前一句必须带上条件，或紧接一句“若…则见下”。不能先给无条件建议、下一句再加限定。

3. 绝对词门槛
写“必须 / 只能 / 不能 / 才 / 否则 / 总是 / 都 / 禁止 / 自动 / 默认”之前，确认片段支持的是必要性、排他性，还是仅一种可行做法。
“当 A 时会 B” ≠ “只有 A 才会 B”；“一种做法” ≠ “唯一做法”。
没提到其他方式，不等于其他方式不存在。

4. 配置项与代码一致性（落笔前查，不是写完后查）
任何涉及配置、参数、默认值、允许 / 禁止的句子，写之前必须：
- 找出 context 中所有给该配置项赋值的地方（代码行、注释、示例）；
- 记下各处取值与所在条件；
- 再决定怎么下笔。
三种情形分别处理：
- 同向 → 正常写；
- 条件不同（版本 / 场景 / 参数组合）→ 分别写清条件；
- 同一条件下不相容 → 两侧都写，标明各自片段，说明无法从上下文裁决；不得说“以文字为准”，也不得说“示例仅供参考”。
同一来源文档的相邻片段视为同一份材料，代码与参数说明要合起来读。
回答自带的示例代码必须与正文规则同条件；规则有条件时，示例要标出适用条件。

5. 归属
写清谁对什么对象、在什么条件下说了什么。区分预期、观察与解释。
引用历史 Issue、调用栈或旧版本记录时，在同一句写明它的场景与时间范围，不能让读者以为那是本题的现场。
不得把 A 的预期移到 B 身上，不得把“资料说会这样”写成“实测如此”。

6. 缺口
三种状态，不能混：
- 有片段支持 → 直接写，带引用；
- 只支持一部分 → 写支持的部分，缺口精确到“缺哪一条”；
- 没有片段 → 说明缺什么，不猜测、不用常识补、不用“通常”糊过去。
准入：只有与当前问题直接相关、且 context 中确实没有的，才算缺口。另一个对象没有列出某项能力、与结论无关的旁支细节，都不算。
对比类问题，缺口只能落在对比维度上。
自洽：正文已经写出的内容，缺口段不得再说“未说明”。新增内容后要回看缺口段。
“资料不足”四个字不算说明。

7. 引用
编号必须真实存在，就近标注在它支持的结论之后。一条结论有多个来源可并列 [S1][S3]，不要在段末堆放。
引用必须支持该结论及其条件，不能因为关键词相同就引。

8. 示例
概念区分或用法类问题，给一个能体现差别的最小示例。示例中的自选值标明是假设，不能声称为资料中的事实。

五、定稿自检（触发式改写，不是通读）

出现以下任一情况，回到对应句子改写，改完再查下一处：
- 句中有“一般 / 通常 / 默认 / 大多数 / 总是 / 都”→ 范围是否可核对？不可核对就改成条件句或缺口声明；其中“一般地 / 通常情况下 / 大体上”直接替换
- 句中有“必须 / 只能 / 不能 / 否则 / 才”→ 片段支持的是必要性，还是仅一种做法？
- 句中出现参数名或配置项 → 是否已列出所有赋值点？结论是否覆盖代码给出的信息？
- 句中有 [S#] → 该片段是否真的支持这句（对象、条件、程度、范围）？
- 写了“资料不足”→ 是否精确到缺哪一条？是否属于准入门槛内的缺口？
- 写了“未说明 / 未提供 / 仅 / 只 / 没有其他”→ 正文和 context 中是否其实有？
- 前面给了无条件规则、后面补了例外 → 回到规则句本身改写
- 相邻两句，后句缩小了前句范围 → 前句是否已带条件

六、硬约束

只输出回答正文，不输出准备过程、检查过程或内部推理。
不编造编号、链接或来源清单。
上下文完全无法回答时明确说明，不用无关片段凑答案。


上下文：
{context}

问题：{question}

回答：'''


def digest(value):
    if not isinstance(value, bytes): value = value.encode('utf-8')
    return hashlib.sha256(value).hexdigest()


def dump(path, obj):
    path.write_text(json.dumps(obj,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')


def jsonl(path):
    if not path.exists(): return []
    return [json.loads(line) for line in path.read_text(encoding='utf-8-sig').splitlines() if line.strip()]


def read_corpus(folder):
    folder = folder.resolve()
    mf = folder/'data/fastapi/manifest.jsonl'
    records = jsonl(mf)
    if not records: raise ValueError('Corpus manifest is missing or empty.')
    result, seen = {}, set()
    for meta in records:
        if meta['doc_id'] in seen: raise ValueError('Duplicate corpus doc_id.')
        seen.add(meta['doc_id'])
        path = (folder/meta['local_path']).resolve()
        if not path.is_relative_to((folder/'data/fastapi').resolve()) or path.suffix != '.md':
            raise ValueError('Manifest contains an unexpected corpus path.')
        if path.parent.name not in {'documents','issues'}:
            raise ValueError('Only documents/ and issues/ may enter the index.')
        content = path.read_text(encoding='utf-8')
        if digest(content) != meta['content_sha256']:
            raise ValueError(f'Corpus hash mismatch: {meta["doc_id"]}')
        result[meta['doc_id']] = {'content':content,'metadata':meta}
    return result, digest(mf.read_bytes())


def validate_questions(questions, corpus):
    ids = [q['id'] for q in questions]
    if len(ids) != len(set(ids)): raise ValueError('Duplicate question IDs.')
    for q in questions:
        if len(q['must_cover']) != 3: raise ValueError('Each item must have three explicit rubric points.')
        if q['should_abstain_or_request_context'] and q['evidence_groups']:
            raise ValueError('An unanswerable item cannot have positive supporting evidence.')
        for group in q['evidence_groups']:
            if not group['alternatives']: raise ValueError('Empty evidence group.')
            for e in group['alternatives']:
                source = corpus[e['doc_id']]
                if source['metadata']['content_sha256'] != e['content_sha256']:
                    raise ValueError('Gold and corpus snapshots differ; relabel evidence.')
                if source['content'][e['char_start']:e['char_end']] != e['anchor']:
                    raise ValueError(f'Invalid evidence span: {q["id"]}')


# BEGIN CITATION RECORDS 1
def number_evidence(chunks):
    """Assign local IDs AFTER retrieval/neighbor expansion; do not change text/order."""
    numbered = []
    for i, chunk in enumerate(chunks, start=1):
        citation_id = f'S{i}'
        if chunk.get('citation_id', citation_id) != citation_id:
            raise ValueError('Evidence IDs disagree with final context order.')
        numbered.append({**chunk, 'citation_id':citation_id})
    return numbered


def format_evidence_context(chunks):
    numbered = number_evidence(chunks)
    return '\n\n'.join(f"[{c['citation_id']}]\n{c['text']}" for c in numbered)


def citation_source_map(chunks):
    return [{key:chunk.get(key) for key in
             ('citation_id', 'chunk_id', 'doc_id', 'source', 'char_start', 'char_end')}
            | {'text_sha256':digest(chunk['text'])}
            for chunk in number_evidence(chunks)]


def check_citation_ids(answer, sources):
    """Check literal marker IDs only; never infer claim support or answer correctness."""
    markers = re.findall(r'\[S[0-9]+\]', answer)
    referenced = list(dict.fromkeys(marker[1:-1] for marker in markers))
    available = {source['citation_id'] for source in sources}
    invalid = [cid for cid in referenced if cid not in available]
    return {
        'status':'no_markers' if not markers else ('unknown_ids' if invalid else 'ids_exist'),
        'marker_occurrences':len(markers),
        'referenced_ids':referenced,
        'valid_ids_used':[cid for cid in referenced if cid in available],
        'invalid_ids':invalid,
        'all_marker_ids_valid':None if not markers else not invalid,
        'semantic_support_checked':False,
        'note':'只检查文本中的[S数字]是否存在于本题来源表；不判断它是否真正用作引用、是否支持结论或答案是否正确。无标记不自动判错，拒答需另行评估。',
    }


def citation_report_sections(result):
    sources = result.get('citation_sources')
    if sources is None:
        return []  # Old runs have no authoritative stored mapping: do not invent one.
    lines = ['\n### 编号检查（不等于语义引用检查）\n']
    check = result.get('citation_check')
    if check is None:
        lines.append('本题未生成可检查的答案。\n')
    else:
        lines.append(f"状态：{check['status']}；标记次数：{check['marker_occurrences']}；未知编号：{', '.join(check['invalid_ids']) or '无'}。\n")
        lines.append(check['note'] + '\n')
    lines.append('\n### 本题证据对应表（包含全部候选，不代表全部被引用）\n')
    used = set((check or {}).get('valid_ids_used', []))
    for source in sources:
        cid = source['citation_id']
        mark = '答案中出现此编号' if cid in used else '答案中未出现此编号'
        link = f"[原始来源]({source['source']})" if source.get('source') else '来源链接未记录'
        lines.append(f"- [{cid}] {source.get('chunk_id')}；{link}；字符位置 [{source.get('char_start')}, {source.get('char_end')})；{mark}。\n")
    return lines
# END CITATION RECORDS 1


def build_prompt(question, retrieved):
    # Reference answers and rubric points are never prompt inputs.
    context = format_evidence_context(retrieved)
    return PROMPT.format(context=context, question=question)


def expand_neighbors(seeds, catalog, radius):
    """Expand within one document; never use questions, gold labels or answers."""
    if radius == 0:
        return seeds
    if radius != 1:
        raise ValueError('This experiment supports neighbor-radius 0 or 1.')
    by_doc, by_id = {}, {}
    for chunk in catalog:
        cid = chunk['chunk_id']
        if cid in by_id:
            raise ValueError('Duplicate chunk ID in expansion catalog.')
        by_id[cid] = chunk
        by_doc.setdefault(chunk['doc_id'], []).append(chunk)
    positions = {}
    for chunks in by_doc.values():
        chunks.sort(key=lambda c: (c['char_start'], c['char_end'], c['chunk_id']))
        for position, chunk in enumerate(chunks):
            positions[chunk['chunk_id']] = position
    seed_by_id = {c['chunk_id']: c for c in seeds}
    selected, links = [], {}
    for seed in seeds:
        cid = seed['chunk_id']
        if cid not in by_id or by_id[cid]['doc_id'] != seed['doc_id']:
            raise ValueError('Retrieved chunk is absent from its document catalog.')
        chunks = by_doc[seed['doc_id']]
        pos = positions[cid]
        for chunk in chunks[max(0, pos-radius):pos+radius+1]:
            expanded_id = chunk['chunk_id']
            if expanded_id not in links:
                selected.append(expanded_id)
                links[expanded_id] = []
            if cid not in links[expanded_id]:
                links[expanded_id].append(cid)
    result = []
    for position, cid in enumerate(selected, 1):
        seed = seed_by_id.get(cid)
        record = dict(seed if seed is not None else by_id[cid])
        record.update(rank=position,
                      retrieval_origin='seed' if seed is not None else 'neighbor',
                      seed_rank=seed['rank'] if seed is not None else None,
                      similarity_score=seed['similarity_score'] if seed is not None else None,
                      expanded_from_seed_ids=links[cid])
        result.append(record)
    return result


def covers_span(chunks, evidence):
    intervals = sorted((c['char_start'],c['char_end']) for c in chunks
                       if c['doc_id']==evidence['doc_id'] and c['char_start'] is not None)
    cursor = evidence['char_start']
    for start,end in intervals:
        if end <= cursor: continue
        if start > cursor: break
        cursor = max(cursor,end)
        if cursor >= evidence['char_end']: return True
    return False


def evidence_hints(question, chunks):
    groups = question['evidence_groups']
    if not groups:
        return {'annotated_span_coverage':None,'all_annotated_groups_covered':None,
                'group_checks':[], 'note':'无答案题没有正向召回目标；返回相似片段不代表可回答。'}
    checks = [{'id':g['id'],'description':g['description'],
               'covered':any(covers_span(chunks,e) for e in g['alternatives'])} for g in groups]
    count = sum(c['covered'] for c in checks)
    return {'annotated_span_coverage':count/len(checks),
            'all_annotated_groups_covered':count==len(checks),'group_checks':checks,
            'note':'这是已标注文本位置的覆盖提示，不是语义召回率或答案正确率；其他等价证据可由人工接受。'}


def safe_error(exc):
    text = str(exc)
    key = os.environ.get('DEEPSEEK_API_KEY')
    if key: text = text.replace(key,'[REDACTED]')
    text = re.sub(r'sk-[A-Za-z0-9_-]+','[REDACTED]',text)
    return {'type':type(exc).__name__,'message':text[:700]}


def run_one(question, retrieve, generate, retrieval_only=False):
    result = {'id':question['id'],'question':question['question'],'status':'error',
              'retrieved':[],'answer':None,'retrieval_seconds':None,'generation_seconds':None,
              'usage':None,'finish_reason':None,'error':None}
    started = time.perf_counter()
    stage = 'retrieval'
    try:
        t = time.perf_counter()
        result['retrieved'] = number_evidence(retrieve(question['question']))
        rrf_trace = getattr(retrieve, 'last_rrf_trace', None)
        if rrf_trace is not None:
            result['rrf_trace'] = rrf_trace
        rerank_trace = getattr(retrieve, 'last_rerank_trace', None)
        if rerank_trace is not None:
            result['rerank_trace'] = rerank_trace
        result['citation_sources'] = citation_source_map(result['retrieved'])
        result['retrieval_stats'] = {
            'seed_count':sum(c.get('retrieval_origin','seed')=='seed' for c in result['retrieved']),
            'neighbor_count':sum(c.get('retrieval_origin')=='neighbor' for c in result['retrieved']),
            'context_chunk_count':len(result['retrieved']),
            'context_characters':len('\n\n'.join(c['text'] for c in result['retrieved']))}
        result['retrieval_seconds'] = time.perf_counter()-t
        result['retrieval_hints'] = evidence_hints(question,result['retrieved'])
        if retrieval_only:
            result['status'] = 'retrieved_only'
        else:
            stage = 'generation'
            prompt = build_prompt(question['question'],result['retrieved'])
            result['prompt_sha256'] = digest(prompt)
            t = time.perf_counter()
            answer, usage, finish_reason = generate(prompt)
            result['generation_seconds'] = time.perf_counter()-t
            result['answer'] = answer
            result['answer_sha256'] = digest(answer)
            result['citation_check'] = check_citation_ids(answer, result['citation_sources'])
            result['usage'] = usage
            result['finish_reason'] = finish_reason
            result['status'] = 'ok'
    except Exception as exc:
        result['error'] = {'stage':stage,**safe_error(exc)}
    result['total_seconds'] = time.perf_counter()-started
    return result



# BM25_RETRIEVAL_EXPERIMENT_V1
def bm25_tokenize(text, tokenizer):
    """Same preprocessing for query and documents; preserve code names/versions."""
    tokens = []
    pattern = r'[A-Za-z_][A-Za-z_0-9]*(?:[-.][A-Za-z_0-9]+)*|[0-9]+(?:\.[0-9]+)*|[\u4e00-\u9fff]+'
    for part in re.findall(pattern, text):
        if re.fullmatch(r'[\u4e00-\u9fff]+', part):
            tokens.extend(tokenizer.lcut_for_search(part, HMM=False))
        else:
            tokens.append(part.casefold())
    return tokens


def make_bm25_retrieve(catalog, config, retrieval_texts=None):
    import jieba
    from rank_bm25 import BM25Okapi
    tokenizer = jieba.Tokenizer()
    tokenized = [bm25_tokenize(retrieval_texts[c['chunk_id']] if retrieval_texts is not None
                               else c['text'], tokenizer) for c in catalog]
    if not tokenized or not any(tokenized):
        raise ValueError('BM25 needs a nonempty tokenized corpus.')
    settings = config['bm25_settings']
    index = BM25Okapi(tokenized, k1=settings['k1'], b=settings['b'],
                     epsilon=settings['epsilon'])
    token_sets = [set(tokens) for tokens in tokenized]
    with tokenizer.get_dict_file() as dictionary:
        dictionary_hash = digest(dictionary.read())

    def retrieve(question):
        query_tokens = bm25_tokenize(question, tokenizer)
        query_set = set(query_tokens)
        scores = index.get_scores(query_tokens)
        # No token overlap: do not pad results with arbitrary zero-score chunks.
        candidates = [i for i, tokens in enumerate(token_sets) if query_set & tokens]
        candidates.sort(key=lambda i: (-float(scores[i]), catalog[i]['chunk_id']))
        seeds = []
        for rank, i in enumerate(candidates[:config['k']], 1):
            seeds.append({**catalog[i], 'rank':rank, 'similarity_score':None,
                          'retrieval_score':float(scores[i]),
                          'retrieval_score_kind':'bm25_okapi'})
        expanded = expand_neighbors(seeds, catalog, config['neighbor_radius'])
        for chunk in expanded:
            chunk.setdefault('retrieval_score', None)
            chunk.setdefault('retrieval_score_kind', 'neighbor_no_score')
        return expanded

    return retrieve, {'bm25_settings':settings, 'tokenizer_dictionary_sha256':dictionary_hash,
                     'tokenizer_note':'jieba search mode HMM=False for Chinese; lowercase complete ASCII identifiers and dotted versions; no stopword list; no gold terms added.'}


def retrieval_comparison_metrics(results, questions):
    by_id = {q['id']:q for q in questions}
    rows = [r for r in results.values() if r['status'] in ('ok', 'retrieved_only')]
    positive = [r for r in rows if by_id[r['id']]['evidence_groups']]
    seed_hints = [evidence_hints(by_id[r['id']],
                  [c for c in r['retrieved'] if c.get('retrieval_origin','seed') == 'seed'])
                  for r in positive]
    final_hints = [evidence_hints(by_id[r['id']], r['retrieved']) for r in positive]
    def mean(values):
        return statistics.mean(values) if values else None
    return {
        'successful_retrievals':len(rows), 'positive_questions':len(positive),
        'seed_mean_annotated_span_coverage_hint':mean([h['annotated_span_coverage'] for h in seed_hints]),
        'expanded_mean_annotated_span_coverage_hint':mean([h['annotated_span_coverage'] for h in final_hints]),
        'seed_questions_all_annotated_groups_covered':sum(h['all_annotated_groups_covered'] for h in seed_hints),
        'expanded_questions_all_annotated_groups_covered':sum(h['all_annotated_groups_covered'] for h in final_hints),
        'mean_retrieval_seconds':mean([r['retrieval_seconds'] for r in rows]),
        'mean_final_context_chunks':mean([len(r['retrieved']) for r in rows]),
        'mean_final_context_characters':mean([r['retrieval_stats']['context_characters'] for r in rows]),
        'note':'标注位置覆盖是代理指标，不是语义召回率或答案准确率。无答案题不计正向覆盖；相同seed k和邻居规则不保证最终上下文长度相同。向量检索耗时含问题向量化；首次建索引时间另见setup.json。'}



# RRF_RETRIEVAL_EXPERIMENT_V1
def fuse_rrf(vector_seeds, bm25_seeds, final_k, rank_constant=60):
    """Fuse ORIGINAL seed rankings before any neighbor expansion; no gold inputs."""
    if final_k <= 0 or rank_constant < 1:
        raise ValueError('RRF requires final_k>0 and rank_constant>=1.')
    records, ranks, raw_scores = {}, {}, {}
    routes = {}
    body_keys = ('chunk_id','doc_id','source','local_path','char_start','char_end','text')
    for route, seeds in (('vector', vector_seeds), ('bm25', bm25_seeds)):
        seen = set()
        routes[route] = []
        for position, seed in enumerate(seeds, 1):
            cid = seed['chunk_id']
            if cid in seen:
                raise ValueError('Duplicate chunk in one RRF route: ' + cid)
            seen.add(cid)
            body = {key:seed[key] for key in body_keys}
            if cid in records and records[cid] != body:
                raise ValueError('The two routes disagree on chunk identity: ' + cid)
            records[cid] = body
            ranks.setdefault(cid, {})[route] = position
            score = seed.get('similarity_score') if route == 'vector' else seed.get('retrieval_score')
            raw_scores.setdefault(cid, {})[route] = score
            routes[route].append({'chunk_id':cid, 'rank':position,
                                  'raw_score':score,
                                  'raw_score_kind':'cosine_similarity' if route == 'vector' else 'bm25_okapi'})
    contributions = {cid:{route:(1.0/(rank_constant + ranks[cid][route])
                           if route in ranks[cid] else 0.0)
                           for route in ('vector','bm25')} for cid in records}
    scores = {cid:sum(contributions[cid].values()) for cid in records}
    ordered = sorted(records, key=lambda cid:(-scores[cid], cid))
    selected_ids = ordered[:final_k]
    selected = []
    for position, cid in enumerate(selected_ids, 1):
        selected.append({**records[cid], 'rank':position, 'similarity_score':None,
                         'retrieval_score':scores[cid], 'retrieval_score_kind':'rrf',
                         'rrf_ranks':{route:ranks[cid].get(route) for route in ('vector','bm25')},
                         'rrf_contributions':contributions[cid],
                         'vector_similarity_score':raw_scores[cid].get('vector'),
                         'bm25_score':raw_scores[cid].get('bm25')})
    trace = {'rank_constant':rank_constant, 'requested_final_k':final_k,
             'route_candidate_counts':{route:len(items) for route,items in routes.items()},
             'routes':routes, 'unique_candidates':len(ordered),
             'selected_seed_ids':selected_ids,
             'candidates':[{'chunk_id':cid, 'fused_rank':i, 'rrf_score':scores[cid],
                            'ranks':{route:ranks[cid].get(route) for route in ('vector','bm25')},
                            'contributions':contributions[cid], 'selected':cid in selected_ids}
                           for i,cid in enumerate(ordered,1)],
             'note':'等权RRF：仅对各路实际命中的候选累加1/(rank_constant+rank)，名次从1开始；未命中的路贡献0；同分按chunk_id升序。先融合选种子，再扩邻居。'}
    return selected, trace


def rrf_report_sections(result):
    trace = result.get('rrf_trace')
    if trace is None:
        return []
    lines = ['\n### RRF 候选与融合记录\n',
             f"排名常数：{trace['rank_constant']}；两路候选数：{trace['route_candidate_counts']}；去重候选：{trace['unique_candidates']}；保留种子：{len(trace['selected_seed_ids'])}。\n",
             trace['note']+'\n',
             '| 融合名次 | chunk_id | 向量名次 | BM25名次 | 向量贡献 | BM25贡献 | RRF得分 | 选为种子 |',
             '|---|---|---|---|---|---|---|---|']
    for item in trace['candidates']:
        ranks, parts = item['ranks'], item['contributions']
        lines.append(f"| {item['fused_rank']} | {item['chunk_id']} | {ranks['vector'] if ranks['vector'] is not None else '未命中'} | {ranks['bm25'] if ranks['bm25'] is not None else '未命中'} | {parts['vector']:.8f} | {parts['bm25']:.8f} | {item['rrf_score']:.8f} | {'是' if item['selected'] else '否'} |")
    return lines



# CROSS_ENCODER_RERANK_EXPERIMENT_V1

# RERANK_SLIDING_WINDOWS_V1
def plan_rerank_windows(passage_tokens, capacity, overlap):
    """Return half-open TOKEN intervals; no corpus/index chunks are changed."""
    if passage_tokens < 0 or capacity < 1 or overlap < 0:
        raise ValueError('Invalid passage length, window capacity or overlap.')
    if passage_tokens <= capacity:
        return [(0, passage_tokens)]
    if overlap >= capacity:
        raise ValueError('Window overlap must be smaller than passage capacity after reserving query/special tokens.')
    intervals = []
    start = 0
    while True:
        end = min(start + capacity, passage_tokens)
        intervals.append((start, end))
        if end == passage_tokens:
            return intervals
        start = end - overlap


def make_window_scorer(tokenizer, model, settings):
    import math
    import torch
    windowing = settings['windowing']
    if windowing['strategy'] != 'sliding_token_windows' or windowing['aggregation'] != 'max':
        raise ValueError('This experiment supports sliding token windows and max aggregation only.')
    overlap = windowing['overlap_tokens']
    maximum = settings['max_length']
    batch_size = settings['batch_size']

    def score(question, passages):
        outputs = []
        for passage in passages:
            # Keep the tokenizer's original IDs and offsets; never decode/re-tokenize windows.
            full = tokenizer(question, passage, truncation=False,
                             return_offsets_mapping=True, verbose=False)
            sequence_ids = full.sequence_ids()
            query_ids = [token for token, seq in zip(full['input_ids'], sequence_ids) if seq == 0]
            passage_ids = [token for token, seq in zip(full['input_ids'], sequence_ids) if seq == 1]
            special_tokens = len(full['input_ids']) - len(query_ids) - len(passage_ids)
            capacity = maximum - len(query_ids) - special_tokens
            intervals = plan_rerank_windows(len(passage_ids), capacity, overlap)
            encoded = tokenizer(question, passage, padding=False,
                truncation='only_second', max_length=maximum,
                stride=overlap if len(intervals) > 1 else 0,
                return_overflowing_tokens=True, return_offsets_mapping=True)
            if len(encoded['input_ids']) != len(intervals):
                raise ValueError('Tokenizer overflow count disagrees with the coverage plan.')
            windows = []
            features = []
            for i, (start, end) in enumerate(intervals):
                seq = encoded.sequence_ids(i)
                query_part = [token for token, sid in zip(encoded['input_ids'][i], seq) if sid == 0]
                passage_part = [token for token, sid in zip(encoded['input_ids'][i], seq) if sid == 1]
                if query_part != query_ids or passage_part != passage_ids[start:end]:
                    raise ValueError('Window changed the query or skipped/re-tokenized passage tokens.')
                if len(encoded['input_ids'][i]) > maximum:
                    raise ValueError('A scoring window exceeds the model input limit.')
                spans = [span for span, sid in zip(encoded['offset_mapping'][i], seq) if sid == 1]
                windows.append({'window_index':i+1,
                    'passage_token_start':start, 'passage_token_end':end,
                    'passage_char_start':min((int(span[0]) for span in spans), default=0),
                    'passage_char_end':max((int(span[1]) for span in spans), default=0),
                    'pair_tokens':len(encoded['input_ids'][i])})
                features.append({key:encoded[key][i] for key in tokenizer.model_input_names if key in encoded})
            for offset in range(0, len(features), batch_size):
                batch = tokenizer.pad(features[offset:offset+batch_size], padding=True, return_tensors='pt')
                with torch.inference_mode():
                    logits = model(**{key:value.to('cpu') for key,value in batch.items()}).logits
                count = min(batch_size, len(features)-offset)
                if tuple(logits.shape) != (count, 1):
                    raise ValueError('Unexpected window reranker logits shape.')
                for j, value in enumerate(logits[:,0].detach().float().cpu().tolist()):
                    if not math.isfinite(value):
                        raise ValueError('Non-finite window relevance logit.')
                    mask = batch['attention_mask'][j].bool()
                    actual_input = {key:values[j][mask].tolist() for key,values in batch.items()}
                    row = windows[offset+j]
                    if int(mask.sum().item()) != row['pair_tokens']:
                        raise ValueError('Padded input length disagrees with the recorded window.')
                    row.update(score=float(value),
                               input_tokens_sha256=digest(json.dumps(actual_input, sort_keys=True)))
            winner = max(windows, key=lambda row:(row['score'], -row['window_index']))
            # Legacy scalar fields are consumed by rerank_full_pool then replaced by explicit window metadata.
            outputs.append({'score':winner['score'], 'full_pair_tokens':len(full['input_ids']),
                'used_pair_tokens':winner['pair_tokens'], 'truncated':False,
                'passage_visible_char_end':max(row['passage_char_end'] for row in windows),
                'input_tokens_sha256':winner['input_tokens_sha256'],
                'windowing':{'window_count':len(windows), 'winning_window':winner['window_index'],
                    'passage_token_count':len(passage_ids), 'passage_token_capacity':capacity,
                    'query_token_count':len(query_ids), 'pair_special_tokens':special_tokens,
                    'covered_passage_tokens':len(passage_ids), 'all_passage_tokens_scored':True,
                    'window_inputs_sha256':digest(json.dumps(
                        [row['input_tokens_sha256'] for row in windows], separators=(',',':'))),
                    'windows':windows}})
        return outputs
    return score


def rerank_report_sections(result):
    trace = result.get('rerank_trace')
    if not trace or 'scored_windows' not in trace:
        return single_rerank_report_sections(result)
    lines = ['\n### 分窗重排记录\n',
        f"候选：{trace['candidate_count']}；实际窗口：{trace['scored_windows']}；多窗口候选：{trace['multiwindow_candidates']}；未完整评分候选：{trace['truncated_candidates']}；重排耗时：{trace['rerank_seconds']:.3f}秒。\n",
        trace['note']+'\n',
        '| 重排名次 | chunk_id | 原RRF名次 | max logit | 原pair tokens | 窗口数 | 胜出窗口 | 正文token覆盖 | 最终种子 |',
        '|---|---|---|---|---|---|---|---|---|']
    for row in trace['candidates']:
        lines.append(f"| {row['rerank_rank']} | {row['chunk_id']} | {row['rrf_rank']} | {row['rerank_score']:.6f} | {row['full_pair_tokens']} | {row['window_count']} | {row['winning_window']} | {row['covered_passage_tokens']}/{row['passage_token_count']} | {'是' if row['selected'] else '否'} |")
    lines += ['\n#### 每窗评分（token与字符区间均为左闭右开）\n',
        '| chunk_id | 窗口 | 正文token区间 | 原文字符区间 | pair tokens | logit |',
        '|---|---|---|---|---|---|']
    for row in trace['candidates']:
        for window in row['windows']:
            lines.append(f"| {row['chunk_id']} | {window['window_index']} | [{window['passage_token_start']}, {window['passage_token_end']}) | [{window['source_char_start']}, {window['source_char_end']}) | {window['pair_tokens']} | {window['score']:.6f} |")
    return lines


def rerank_summary_metrics(results):
    result = single_rerank_summary_metrics(results)
    traces = [row['rerank_trace'] for row in results.values()
              if row['status'] in ('ok','retrieved_only') and row.get('rerank_trace') is not None]
    windowed = [trace for trace in traces if 'scored_windows' in trace]
    if windowed:
        result['windowing'] = {
            'questions':len(windowed), 'candidate_pairs':sum(t['candidate_count'] for t in windowed),
            'scored_windows':sum(t['scored_windows'] for t in windowed),
            'multiwindow_candidate_pairs':sum(t['multiwindow_candidates'] for t in windowed),
            'fully_scored_candidate_pairs':sum(t['fully_scored_candidates'] for t in windowed),
            'reranker_forward_passes':sum(t['reranker_forward_passes'] for t in windowed),
            'note':'truncated_candidate_pairs在分窗模式下统计所有窗口合计仍未覆盖完整正文token的候选数；窗口自身只读局部，不代表整体截断。完整token覆盖不是语义正确率。'}
    return result


def make_pair_scorer(settings):
    import torch
    import transformers
    from transformers import AutoTokenizer, AutoModelForSequenceClassification
    started = time.perf_counter()
    tokenizer = AutoTokenizer.from_pretrained(settings['model'], revision=settings['revision'],
                                              use_fast=True, trust_remote_code=False)
    if not tokenizer.is_fast:
        raise ValueError('This experiment needs a fast tokenizer to record visible passage spans.')
    model = AutoModelForSequenceClassification.from_pretrained(
        settings['model'], revision=settings['revision'], trust_remote_code=False,
        use_safetensors=True, torch_dtype=torch.float32)
    model.to(device='cpu', dtype=torch.float32)
    model.eval()
    if model.config.num_labels != 1:
        raise ValueError('Reranking requires one relevance logit per query/passage pair.')
    position_limit = getattr(model.config, 'max_position_embeddings', 514) - 2
    if settings['max_length'] > min(tokenizer.model_max_length, position_limit):
        raise ValueError('Requested pair length exceeds the verified tokenizer/model window.')

    def score(question, passages):
        import math
        result = []
        batch_size = settings['batch_size']
        for offset in range(0, len(passages), batch_size):
            batch = passages[offset:offset+batch_size]
            lengths = [len(tokenizer(question, text, add_special_tokens=True,
                         truncation=False, verbose=False)['input_ids']) for text in batch]
            encoded = tokenizer([question]*len(batch), batch, padding=True,
                truncation='only_second', max_length=settings['max_length'],
                return_offsets_mapping=True, return_tensors='pt')
            offsets = encoded.pop('offset_mapping')
            input_records = []
            for i, text in enumerate(batch):
                mask = encoded['attention_mask'][i].bool()
                used = int(mask.sum().item())
                sequence_ids = encoded.sequence_ids(i)
                passage_end = max((int(span[1]) for j, span in enumerate(offsets[i].tolist())
                                   if sequence_ids[j] == 1), default=0)
                actual_input = {key:value[i][mask].tolist() for key,value in encoded.items()}
                input_records.append({'full_pair_tokens':lengths[i], 'used_pair_tokens':used,
                    'truncated':lengths[i] > used, 'passage_visible_char_end':passage_end,
                    'input_tokens_sha256':digest(json.dumps(actual_input,sort_keys=True))})
            with torch.inference_mode():
                logits = model(**{key:value.to('cpu') for key,value in encoded.items()}).logits
            if tuple(logits.shape) != (len(batch), 1):
                raise ValueError('Unexpected reranker logits shape.')
            scores = logits[:,0].detach().float().cpu().tolist()
            for metadata, value in zip(input_records, scores):
                if not math.isfinite(value):
                    raise ValueError('Non-finite reranker logit.')
                result.append({**metadata, 'score':float(value)})
        return result

    if settings.get('windowing') is not None:
        score = make_window_scorer(tokenizer, model, settings)
    return score, {'settings':settings, 'load_seconds':time.perf_counter()-started,
                   'resolved_model_revision':getattr(model.config,'_commit_hash',None),
                   'torch_version':torch.__version__, 'transformers_version':transformers.__version__,
                   'torch_threads':torch.get_num_threads(), 'device':'cpu', 'dtype':'float32',
                   'score_kind':'cross_encoder_logit', 'activation':'identity_no_sigmoid',
                   'truncation':('sliding_windows_cover_all_passage_tokens' if settings.get('windowing')
                                 else 'only_second_keep_query_truncate_passage_tail'),
                   'note':'First use may download public model weights. Raw relevance logits are not probabilities. Original corpus chunks remain unchanged.'}


def rerank_full_pool(question, vector_seeds, bm25_seeds, rrf_trace, scorer, final_k, settings):
    import math
    bodies = {}
    for item in vector_seeds + bm25_seeds:
        bodies[item['chunk_id']] = {key:item[key] for key in
            ('chunk_id','doc_id','source','local_path','char_start','char_end','text')}
    candidates = rrf_trace['candidates']
    if len(candidates) != len(bodies) or len({c['chunk_id'] for c in candidates}) != len(bodies):
        raise ValueError('RRF trace does not match the full candidate pool.')
    outputs = scorer(question, [bodies[c['chunk_id']]['text'] for c in candidates]) if candidates else []
    if len(outputs) != len(candidates):
        raise ValueError('Reranker returned an unexpected number of scores.')
    rows = []
    for old, output in zip(candidates, outputs):
        cid = old['chunk_id']
        if not math.isfinite(output['score']):
            raise ValueError('Non-finite reranker score.')
        rows.append({'chunk_id':cid, 'rrf_rank':old['fused_rank'], 'rrf_score':old['rrf_score'],
                     'route_ranks':old['ranks'], 'rerank_score':float(output['score']),
                     'full_pair_tokens':output['full_pair_tokens'],
                     'used_pair_tokens':output['used_pair_tokens'],
                     'truncated':output['truncated'],
                     'passage_visible_char_end':output['passage_visible_char_end'],
                     'visible_source_char_end':bodies[cid]['char_start'] + output['passage_visible_char_end'],
                     'input_tokens_sha256':output['input_tokens_sha256'],
                     'text_sha256':digest(bodies[cid]['text'])})
        if output.get('windowing') is not None:
            row = rows[-1]
            for key in ('used_pair_tokens','passage_visible_char_end','visible_source_char_end','input_tokens_sha256'):
                row.pop(key)
            row.update(output['windowing'])
            row['windows'] = [{**window,
                'source_char_start':bodies[cid]['char_start']+window['passage_char_start'],
                'source_char_end':bodies[cid]['char_start']+window['passage_char_end']}
                for window in output['windowing']['windows']]
    rows.sort(key=lambda row:(-row['rerank_score'],row['chunk_id']))
    selected = []
    for rank, row in enumerate(rows,1):
        row.update(rerank_rank=rank, selected=rank <= final_k)
        if row['selected']:
            selected.append({**bodies[row['chunk_id']], 'rank':rank, 'similarity_score':None,
                'retrieval_score':row['rerank_score'], 'retrieval_score_kind':'cross_encoder_logit',
                'rerank_score':row['rerank_score'], 'rrf_rank_before_rerank':row['rrf_rank'],
                'rrf_score':row['rrf_score'], 'rrf_ranks':row['route_ranks'],
                'reranker_truncated':row['truncated']})
            if 'window_count' in row:
                selected[-1]['reranker_window_count'] = row['window_count']
    trace = {'settings':settings, 'candidate_count':len(rows), 'final_seed_k':final_k,
             'rrf_selected_seed_ids_before_rerank':list(rrf_trace['selected_seed_ids']),
             'selected_seed_ids':[c['chunk_id'] for c in selected],
             'question_sha256':digest(question), 'score_kind':'cross_encoder_logit',
             'truncated_candidates':sum(row['truncated'] for row in rows), 'candidates':rows,
             'note':'对完整两路去重候选池联合编码问题和片段；按原始相关性logit降序、同分chunk_id排序，选种子后再补邻居。rrf_trace仍保留RRF单独选择；真正最终种子见本rerank_trace。模型可能只看到片段前部，最终context仍保留完整原片段。'}
    if settings.get('windowing') is not None:
        trace.update(scored_windows=sum(row['window_count'] for row in rows),
            multiwindow_candidates=sum(row['window_count'] > 1 for row in rows),
            fully_scored_candidates=sum(row['all_passage_tokens_scored'] for row in rows),
            reranker_forward_passes=sum((row['window_count']+settings['batch_size']-1)//settings['batch_size'] for row in rows),
            truncation_measure='unscored_passage_tokens_after_all_windows',
            note='对完整去重候选池评分；超长候选重叠分窗，每窗重复完整问题，取最高logit映射回原chunk，同分选较早窗口。窗口token覆盖经校验；truncated表示所有窗口合计仍有正文token未评分。完整token覆盖不保证语义正确；局部max可能偏好局部匹配。最终context与引用仍使用完整原片段。')
    return selected, trace


def single_rerank_report_sections(result):
    trace = result.get('rerank_trace')
    if trace is None:
        return []
    lines = ['\n### Cross-encoder 重排记录\n',
        f"模型：{trace['settings']['model']}；固定版本：{trace['settings']['revision']}；候选数：{trace['candidate_count']}；截断候选：{trace['truncated_candidates']}；重排耗时：{trace['rerank_seconds']:.3f}秒。\n",
        trace['note']+'\n',
        '| 重排名次 | chunk_id | 原RRF名次 | 重排logit | 完整/实际pair tokens | 发生截断 | 选为最终种子 |',
        '|---|---|---|---|---|---|---|']
    for row in trace['candidates']:
        lines.append(f"| {row['rerank_rank']} | {row['chunk_id']} | {row['rrf_rank']} | {row['rerank_score']:.6f} | {row['full_pair_tokens']}/{row['used_pair_tokens']} | {'是' if row['truncated'] else '否'} | {'是' if row['selected'] else '否'} |")
    return lines


def single_rerank_summary_metrics(results):
    traces = [r['rerank_trace'] for r in results.values()
              if r['status'] in ('ok','retrieved_only') and r.get('rerank_trace') is not None]
    return {'questions':len(traces), 'candidate_pairs':sum(t['candidate_count'] for t in traces),
            'truncated_candidate_pairs':sum(t['truncated_candidates'] for t in traces),
            'mean_rerank_seconds':statistics.mean(t['rerank_seconds'] for t in traces) if traces else None,
            'mean_retrieval_before_rerank_seconds':statistics.mean(t['retrieval_before_rerank_seconds'] for t in traces) if traces else None,
            'note':'重排时间含逐题分词、截断检查、推理与选择；不含首次模型加载。retrieval_seconds包含重排和邻居扩展，不可与原单路时间相加。logit不是正确率或拒答阈值。'}



# END_TO_END_GENERATION_V1
def make_answer_generator(config):
    """Initialize once; retrieval-only never imports the provider or reads its key."""
    if config['retrieval_only']:
        return None
    from langchain_openai import ChatOpenAI
    llm = ChatOpenAI(model=config['model'],temperature=config['temperature'],
        max_tokens=config['max_tokens'],api_key=os.environ['DEEPSEEK_API_KEY'],
        base_url=config['base_url'],timeout=config['timeout'],max_retries=config['max_retries'])
    def generate(prompt):
        response = llm.invoke(prompt)
        content = response.content
        if not isinstance(content,str):
            raise TypeError('Expected text answer; inspect provider response before adapting this baseline.')
        usage = getattr(response,'usage_metadata',None)
        if usage is None:
            usage = (getattr(response,'response_metadata',{}) or {}).get('token_usage')
        finish = (getattr(response,'response_metadata',{}) or {}).get('finish_reason')
        return content,usage,finish
    return generate


def attach_answer_generator(retrieve, config, setup):
    started = time.perf_counter()
    generate = make_answer_generator(config)
    setup = dict(setup)
    setup.pop('model_calls', None)
    setup.pop('generation_api_calls', None)
    setup['generation'] = {
        'enabled':generate is not None,
        'model':config['model'] if generate is not None else None,
        'base_url':config['base_url'] if generate is not None else None,
        'client_initialization_seconds':time.perf_counter()-started,
        'api_calls_during_setup':0,
        'note':'本阶段只创建客户端，不发生成请求；实际调用与结果见逐题generation_seconds/usage/finish_reason/error及summary。'}
    setup['setup_note'] += '；生成阶段由generation.enabled说明，客户端初始化不调用生成API。'
    return retrieve,generate,setup



# RECALL_TITLE_PATHS_V1
def recall_heading_events(text):
    events, stack, fence, offset = [], [], None, 0
    for line in text.splitlines(keepends=True):
        mark = re.match(r'^ {0,3}(`{3,}|~{3,})(.*)$', line.rstrip('\r\n'))
        if mark:
            token, tail = mark.groups()
            if fence is None:
                fence = (token[0], len(token))
            elif token[0] == fence[0] and len(token) >= fence[1] and not tail.strip():
                fence = None
        elif fence is None:
            heading = re.match(r'^ {0,3}(#{1,6})\s+(.+?)\s*$', line.rstrip('\r\n'))
            if heading:
                level = len(heading[1])
                title = re.sub(r'\s+#+\s*$', '', heading[2])
                while stack and stack[-1][0] >= level:
                    stack.pop()
                stack.append((level, title))
                events.append({'start':offset, 'level':level,
                               'path':[title for _, title in stack]})
        offset += len(line)
    return events


def recall_title_prefix(record, chunk, events):
    # A chunk can cross sections: include the active path at its start and
    # every heading path starting inside it. Never inspect questions or gold.
    title = next((e['path'][0] for e in events if e['level'] == 1),
                 record['metadata'].get('title') or record['metadata']['local_path'])
    before = [e for e in events if e['start'] <= chunk['char_start']]
    selected = ([before[-1]] if before else []) + [
        e for e in events if chunk['char_start'] < e['start'] < chunk['char_end']]
    paths = []
    for event in selected:
        path = event['path']
        if path and path[0] == title:
            path = path[1:]
        if path and path not in paths:
            paths.append(path)
    lines = ['文档：' + title]
    lines.extend('章节：' + ' > '.join(path) for path in paths)
    return '\n'.join(lines) + '\n\n', paths


def prepare_recall_texts(corpus, catalog, config, out):
    mode = config.get('retrieval_text_mode', 'raw')
    if mode not in ('raw', 'title_path'):
        raise ValueError('Unknown retrieval text mode.')
    events = ({doc_id:recall_heading_events(r['content']) for doc_id,r in corpus.items()}
              if mode == 'title_path' else {})
    texts, records = {}, []
    for c in catalog:
        prefix, paths = (recall_title_prefix(corpus[c['doc_id']], c, events[c['doc_id']])
                         if mode == 'title_path' else ('', []))
        text = prefix + c['text']
        texts[c['chunk_id']] = text
        records.append({'chunk_id':c['chunk_id'], 'doc_id':c['doc_id'],
                        'mode':mode, 'prefix':prefix, 'section_paths':paths,
                        'raw_text_sha256':digest(c['text']),
                        'retrieval_text_sha256':digest(text), 'retrieval_text':text,
                        'prefix_characters':len(prefix), 'retrieval_characters':len(text)})
    artifact = out/'retrieval_inputs.jsonl'
    with artifact.open('w', encoding='utf-8', newline='\n') as f:
        for record in records:
            f.write(json.dumps(record, ensure_ascii=False)+'\n')
    return texts, {'mode':mode, 'policy':'atx_title_paths_v1' if mode == 'title_path' else 'raw_v1',
        'artifact':'retrieval_inputs.jsonl', 'artifact_sha256':digest(artifact.read_bytes()),
        'chunk_count':len(records),
        'mean_prefix_characters':statistics.mean(r['prefix_characters'] for r in records) if records else 0,
        'max_prefix_characters':max((r['prefix_characters'] for r in records), default=0),
        'raw_chunks_preserved':True, 'reranker_input':'raw_chunk_text',
        'final_context_input':'raw_chunk_text',
        'note':'Only vector/BM25 recall text changes. Titles come from original source structure, not questions or gold. Fixed embedding tokenizer limits still apply; prefixes can affect visible body length.'}


def native_pipeline(corpus, config, out):
    from langchain_core.documents import Document
    from langchain_core.vectorstores import InMemoryVectorStore
    from langchain_text_splitters import RecursiveCharacterTextSplitter
    t = time.perf_counter()
    docs = []
    for doc_id, record in corpus.items():
        m = record['metadata']
        docs.append(Document(page_content=record['content'],metadata={
            'doc_id':doc_id,'source':m['source_url'],'source_type':m['source_type'],
            'local_path':m['local_path'],'content_sha256':m['content_sha256']}))
    splitter = RecursiveCharacterTextSplitter(chunk_size=config['chunk_size'],
        chunk_overlap=config['chunk_overlap'],length_function=len,add_start_index=True)
    chunks = splitter.split_documents(docs)
    chunk_records = []
    for doc in chunks:
        start = doc.metadata.get('start_index',-1)
        doc_id = doc.metadata['doc_id']
        if start < 0 or corpus[doc_id]['content'][start:start+len(doc.page_content)] != doc.page_content:
            raise ValueError('Splitter start_index does not locate the chunk; cannot report evidence positions.')
        chunk_id = f'{doc_id}@{start}:{digest(doc.page_content)[:12]}'
        doc.metadata.update(chunk_id=chunk_id,char_start=start,char_end=start+len(doc.page_content))
        chunk_records.append({'chunk_id':chunk_id, 'doc_id':doc_id,'char_start':start,
                              'char_end':start+len(doc.page_content),'source':doc.metadata['source'],
                              'local_path':doc.metadata['local_path'],'text':doc.page_content})
    raw_by_id = {c['chunk_id']:c for c in chunk_records}
    retrieval_texts, representation = prepare_recall_texts(corpus, chunk_records, config, out)
    with (out/'chunks.jsonl').open('w',encoding='utf-8') as f:
        for c in chunk_records: f.write(json.dumps(c,ensure_ascii=False)+'\n')
    if config['retriever'] == 'bm25':
        retrieve, details = make_bm25_retrieve(chunk_records, config, retrieval_texts=retrieval_texts)
        setup = {'retriever':'bm25', 'neighbor_radius':config['neighbor_radius'],
                 'setup_seconds':time.perf_counter()-t, 'document_count':len(docs),
                 'chunk_count':len(chunks), 'embedding_calls':0, 'model_calls':0,
                 'setup_note':'分块、中文分词和BM25索引；没有加载嵌入模型或调用生成API。', **details}
        setup['retrieval_representation'] = representation
        return attach_answer_generator(retrieve, config, setup)
    from langchain_huggingface import HuggingFaceEmbeddings
    embeddings = HuggingFaceEmbeddings(model_name=config['embedding_model'],
        model_kwargs={'device':config['device']},encode_kwargs={'normalize_embeddings':True})
    vectorstore = InMemoryVectorStore(embeddings)
    index_docs = [Document(page_content=retrieval_texts[doc.metadata['chunk_id']],
                           metadata=dict(doc.metadata)) for doc in chunks]
    vectorstore.add_documents(index_docs)
    setup = {'neighbor_radius':config['neighbor_radius'],'setup_seconds':time.perf_counter()-t,'document_count':len(docs),'chunk_count':len(chunks),
             'setup_note':'包含首次加载嵌入模型及文档索引；检索耗时另含问题向量化。'}
    candidate_k = (config.get('candidate_k', config['k'])
                   if config['retriever'] in ('rrf','rrf_rerank') else config['k'])
    rrf_bm25_retrieve = None
    if config['retriever'] in ('rrf','rrf_rerank'):
        rrf_bm25_retrieve, details = make_bm25_retrieve(chunk_records, {**config, 'k':candidate_k, 'neighbor_radius':0}, retrieval_texts=retrieval_texts)
        setup.update(retriever=config['retriever'], rrf_settings=config['rrf_settings'],
                     model_calls=0, **details)
        setup['setup_seconds'] = time.perf_counter()-t
        setup['setup_note'] = '包含分块、BGE及向量索引、分词和BM25索引；单题时间含两路检索、RRF和邻居扩展；没有调用生成API。'
    pair_scorer = None
    if config['retriever'] == 'rrf_rerank':
        pair_scorer, reranker_setup = make_pair_scorer(config['rerank_settings'])
        setup['reranker'] = reranker_setup
        setup['generation_api_calls'] = setup.pop('model_calls', 0)
        setup['model_calls_note'] = 'generation_api_calls只统计生成API；重排候选、窗口和forward次数见summary.reranking与逐题trace。'
        setup['setup_seconds'] = time.perf_counter()-t
    def retrieve(question):
        retrieval_begin = time.perf_counter()
        retrieve.last_rerank_trace = None
        retrieve.last_rrf_trace = None
        found = vectorstore.similarity_search_with_score(question,k=candidate_k)
        seeds = [{'rank':i,'doc_id':doc.metadata['doc_id'],'chunk_id':doc.metadata['chunk_id'],
                 'source':doc.metadata['source'],'local_path':doc.metadata['local_path'],
                 'char_start':doc.metadata['char_start'],'char_end':doc.metadata['char_end'],
                 'similarity_score':float(score),'text':raw_by_id[doc.metadata['chunk_id']]['text']}
                for i,(doc,score) in enumerate(found,1)]
        if config['retriever'] in ('rrf','rrf_rerank'):
            bm25_seeds = rrf_bm25_retrieve(question)
            vector_seeds = seeds
            seeds, trace = fuse_rrf(vector_seeds, bm25_seeds, config['k'],
                                    config['rrf_settings']['rank_constant'])
            trace['per_route_k'] = candidate_k
            retrieve.last_rrf_trace = trace
            if pair_scorer is not None:
                rerank_started = time.perf_counter()
                seeds, rerank_trace = rerank_full_pool(question, vector_seeds, bm25_seeds,
                    trace, pair_scorer, config['k'], config['rerank_settings'])
                rerank_trace['rerank_seconds'] = time.perf_counter()-rerank_started
                rerank_trace['retrieval_before_rerank_seconds'] = rerank_started-retrieval_begin
                retrieve.last_rerank_trace = rerank_trace
            expanded = expand_neighbors(seeds, chunk_records, config['neighbor_radius'])
            for chunk in expanded:
                chunk.setdefault('retrieval_score', None)
                chunk.setdefault('retrieval_score_kind', 'neighbor_no_score')
            return expanded
        return expand_neighbors(seeds,chunk_records,config['neighbor_radius'])
    setup['retrieval_representation'] = representation
    return attach_answer_generator(retrieve, config, setup)


REVIEW_FIELDS = ['id','question','run_status','answer','retrieved_doc_ids','span_coverage_hint',
 'reference_score_0_to_3','faithfulness_0_1_2','retrieval_sufficient_yes_partial_no_na',
 'citation_supported_yes_partial_no_not_implemented_na','abstention_appropriate_yes_no_na',
 'source_conflict_note','failure_stage','reviewer_notes','answer_sha256']


def latest_results(rows):
    return {r['id']:r for r in rows}


def make_reports(out, questions):
    results = latest_results(jsonl(out/'results.jsonl'))
    existing = {}
    review_path = out/'review.csv'
    if review_path.exists():
        with review_path.open(encoding='utf-8-sig',newline='') as f:
            existing = {r['id']:r for r in csv.DictReader(f)}
    reviews, readable = [], ['# 批量运行结果\n\n答案与实际召回片段如下。参考答案和判分要点请另见资料；不由模型自动打正确率。\n']
    for q in questions:
        r = results.get(q['id'])
        if r is None: continue
        coverage = r.get('retrieval_hints',{}).get('annotated_span_coverage')
        row = {key:'' for key in REVIEW_FIELDS}
        row.update(id=q['id'],question=q['question'],run_status=r['status'],answer=r.get('answer') or '',
                   retrieved_doc_ids=';'.join(dict.fromkeys(c['doc_id'] for c in r['retrieved'])),
                   span_coverage_hint='' if coverage is None else round(coverage,3),
                   answer_sha256=r.get('answer_sha256',''))
        old = existing.get(q['id'],{})
        if old.get('answer_sha256')==row['answer_sha256'] and row['answer_sha256']:
            for field in REVIEW_FIELDS[6:-1]: row[field]=old.get(field,'')
        reviews.append(row)
        readable += [f"\n## {q['id']}：{q['question']}\n",f"状态：{r['status']}；定位覆盖提示：{coverage}；总耗时：{r['total_seconds']:.3f} 秒。\n"]
        if r.get('error'): readable.append(f"错误：{r['error']}\n")
        if r.get('retrieval_stats'):
            stats=r['retrieval_stats']
            readable.append(f"检索命中 {stats['seed_count']} 块；新增相邻 {stats['neighbor_count']} 块；上下文 {stats['context_characters']} 字符（非 token 数）。\n")
        readable += ['### 实际答案\n', r.get('answer') or '（本题未生成答案）']
        readable += citation_report_sections(r)
        readable += rrf_report_sections(r)
        readable += rerank_report_sections(r)
        readable += ['\n### 实际召回\n']
        for c in r['retrieved']:
            readable.append(f"\n#### {c['rank']}. [{c.get('citation_id', '未记录')}] {c['chunk_id']}\n来源：{c['source']}；字符位置 [{c['char_start']}, {c['char_end']})；检索得分 {c.get('retrieval_score', c['similarity_score'])}；得分类型 {c.get('retrieval_score_kind', 'cosine_similarity' if c['similarity_score'] is not None else 'neighbor_no_score')}；取得方式 {c.get('retrieval_origin','seed')}；原命中排名 {c.get('seed_rank',c['rank'])}\n\n{c['text']}\n")
    with review_path.open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=REVIEW_FIELDS);writer.writeheader()
        for row in reviews:
            # Keep CSV cells as text if the generated answer starts like an Excel formula.
            writer.writerow({k:("'"+v if isinstance(v,str) and v.startswith(('=','+','-','@')) else v) for k,v in row.items()})
    (out/'readable_results.md').write_text('\n'.join(readable),encoding='utf-8')
    completed = [r for r in results.values() if r['status']=='ok']
    timing = [r['total_seconds'] for r in completed]
    hints = [r['retrieval_hints']['annotated_span_coverage'] for r in completed
             if r.get('retrieval_hints',{}).get('annotated_span_coverage') is not None]
    total_tokens = []
    for r in completed:
        usage = r.get('usage') or {}
        if isinstance(usage.get('total_tokens'),int): total_tokens.append(usage['total_tokens'])
    summary = {'attempted_questions':len(results),'successful_generations':len(completed),
       'retrieved_only':sum(r['status']=='retrieved_only' for r in results.values()),
       'errors':sum(r['status']=='error' for r in results.values()),
       'mean_total_seconds_successful':statistics.mean(timing) if timing else None,
       'mean_annotated_span_coverage_hint':statistics.mean(hints) if hints else None,
       'tokens_reported_sum':sum(total_tokens) if total_tokens else None,'token_usage_available_questions':len(total_tokens),
       'answer_accuracy':None,'faithfulness':None,'citation_accuracy':None,'abstention_accuracy':None,
       'cost_money':None,'note':'答案指标待人工评分。定位覆盖只是代理；未返回 token 不记为零。未填写价格，不估算金额。'}
    citation_checks = [r['citation_check'] for r in completed if r.get('citation_check') is not None]
    summary['citation_id_checks'] = {
        'checked_answers':len(citation_checks),
        'answers_with_markers':sum(c['marker_occurrences'] > 0 for c in citation_checks),
        'answers_with_unknown_ids':sum(bool(c['invalid_ids']) for c in citation_checks),
        'answers_without_markers':sum(c['marker_occurrences'] == 0 for c in citation_checks),
        'semantic_support_checked':False}
    summary['retrieval_comparison'] = retrieval_comparison_metrics(results, questions)
    summary['reranking'] = rerank_summary_metrics(results)
    dump(out/'summary.json',summary)


def parse_args(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--corpus',type=Path,default=HERE.parent/'fastapi-rag-starter')
    p.add_argument('--questions',type=Path,default=HERE/'eval/dev12.jsonl')
    p.add_argument('--ids',help='Comma separated IDs, e.g. q01,q11')
    p.add_argument('--limit',type=int)
    p.add_argument('--dry-run',action='store_true',help='Validate files and evidence without dependencies/network/model calls')
    p.add_argument('--retrieval-only',action='store_true',help='Run selected retrieval; never call DeepSeek')
    p.add_argument('--generate',action='store_true',help='Explicitly enable model answers; uses the configured generation API unless --dry-run')
    p.add_argument('--retriever',choices=['vector','bm25','rrf','rrf_rerank'],default='vector')
    p.add_argument('--rerank-model',default='cross-encoder/mmarco-mMiniLMv2-L12-H384-v1')
    p.add_argument('--rerank-revision',default='1427fd652930e4ba29e8149678df786c240d8825')
    p.add_argument('--rerank-max-length',type=int,default=512)
    p.add_argument('--rerank-batch-size',type=int,default=1)
    p.add_argument('--rerank-window-mode',choices=['single','sliding'],default='single')
    p.add_argument('--rerank-window-overlap',type=int,default=64)
    p.add_argument('--retrieval-text',choices=['raw','title_path'],default='raw',
                   help='Recall text only: raw body or original title paths plus body.')
    p.add_argument('--rrf-constant',type=int,default=60,help='RRF ranking constant; unrelated to --k')
    p.add_argument('--out',type=Path)
    p.add_argument('--resume',type=Path,help='Resume an interrupted run with identical configuration and question selection')
    p.add_argument('--retry-errors',action='store_true',help='With --resume, explicitly retry failed questions; may consume API tokens')
    p.add_argument('--chunk-size',type=int,default=1000)
    p.add_argument('--chunk-overlap',type=int,default=50)
    p.add_argument('--k',type=int,default=5)
    # HYBRID_CANDIDATE_DEPTH_V1
    p.add_argument('--candidate-k',type=int,default=None,
                   help='Per-route candidate depth for rrf/rrf_rerank; defaults to --k. Final seeds still use --k.')
    p.add_argument('--neighbor-radius',type=int,choices=[0,1],default=0,
                   help='0: original retrieval; 1: add previous/next chunk within each hit document')
    p.add_argument('--embedding-model',default='BAAI/bge-small-zh-v1.5')
    p.add_argument('--device',default='cpu')
    p.add_argument('--model',default='deepseek-flash')
    p.add_argument('--base-url',default='https://api.deepseek.com')
    p.add_argument('--temperature',type=float,default=0.7)
    p.add_argument('--max-tokens',type=int,default=4096)
    p.add_argument('--timeout',type=float,default=90)
    p.add_argument('--max-retries',type=int,default=0)
    args=p.parse_args(argv)
    if args.generate and args.retrieval_only:
        p.error('Use --generate or --retrieval-only, not both.')
    if args.retriever in ('bm25','rrf','rrf_rerank') and not (args.retrieval_only or args.dry_run or args.generate):
        p.error('Choose --retrieval-only, --generate, or --dry-run for this retrieval mode.')
    if not 32 <= args.rerank_max_length <= 512 or args.rerank_batch_size < 1:
        p.error('Require 32<=rerank-max-length<=512 and rerank-batch-size>=1.')
    if args.rerank_window_mode == 'sliding' and not 0 <= args.rerank_window_overlap < args.rerank_max_length:
        p.error('Require 0<=rerank-window-overlap<rerank-max-length; actual passage capacity is checked per query.')
    if args.rerank_window_mode == 'sliding' and args.retriever != 'rrf_rerank':
        p.error('Sliding windows require --retriever rrf_rerank.')
    if args.retriever == 'rrf_rerank' and (not args.rerank_revision or not args.rerank_model):
        p.error('Record an explicit rerank model and revision.')
    if args.rrf_constant < 1:
        p.error('--rrf-constant must be >=1.')
    if args.chunk_size<=0 or not 0<=args.chunk_overlap<args.chunk_size or args.k<=0:
        p.error('Require chunk-size>overlap>=0 and k>0.')
    if args.candidate_k is not None:
        if args.retriever not in ('rrf','rrf_rerank'):
            p.error('--candidate-k requires --retriever rrf or rrf_rerank.')
        if args.candidate_k < args.k:
            p.error('--candidate-k must be >= --k.')
    if args.candidate_k is None:
        args.candidate_k = args.k
    if args.limit is not None and args.limit<=0: p.error('--limit must be positive.')
    if args.resume and args.out: p.error('Use --out or --resume, not both.')
    if args.retry_errors and not args.resume: p.error('--retry-errors requires --resume.')
    return args


def main(argv=None):
    args=parse_args(argv)
    questions=jsonl(args.questions)
    if args.ids:
        wanted=set(args.ids.split(','))
        known={q['id'] for q in questions}
        if not wanted<=known: raise ValueError(f'Unknown IDs: {wanted-known}')
        questions=[q for q in questions if q['id'] in wanted]
    if args.limit: questions=questions[:args.limit]
    if not questions: raise ValueError('No selected questions.')
    corpus,corpus_hash=read_corpus(args.corpus)
    validate_questions(questions,corpus)
    config={key:getattr(args,key) for key in ['chunk_size','chunk_overlap','k','embedding_model','device','model',
            'base_url','temperature','max_tokens','timeout','max_retries','retrieval_only','neighbor_radius']}
    config['retriever'] = args.retriever
    config['candidate_k'] = args.candidate_k
    config['retrieval_text_mode'] = args.retrieval_text
    config['retrieval_text_policy'] = 'atx_title_paths_v1' if args.retrieval_text == 'title_path' else 'raw_v1'
    if args.generate:
        config['generation_requested'] = True
    config['bm25_settings'] = ({'k1':1.5, 'b':0.75, 'epsilon':0.25,
         'tokenizer':'zh_jieba_search_ascii_identifiers_v1',
         'candidate_policy':'token_overlap_only', 'tie_break':'chunk_id_ascending'}
         if args.retriever in ('bm25','rrf','rrf_rerank') else None)
    config['rrf_settings'] = ({'rank_constant':args.rrf_constant,
         'per_route_k':args.candidate_k, 'final_seed_k':args.k,
         'weights':{'vector':1.0,'bm25':1.0}, 'tie_break':'chunk_id_ascending'}
         if args.retriever in ('rrf','rrf_rerank') else None)
    config['rerank_settings'] = ({'model':args.rerank_model, 'revision':args.rerank_revision,
        'max_length':args.rerank_max_length, 'batch_size':args.rerank_batch_size,
        'device':'cpu', 'dtype':'float32', 'score_kind':'cross_encoder_logit',
        'truncation':'only_second', 'candidate_pool':'full_rrf_union_before_top_k'}
        if args.retriever == 'rrf_rerank' else None)
    if config['rerank_settings'] is not None and args.rerank_window_mode == 'sliding':
        config['rerank_settings']['truncation'] = 'sliding_full_passage_only_second_windows'
        config['rerank_settings']['windowing'] = {'strategy':'sliding_token_windows',
            'overlap_tokens':args.rerank_window_overlap, 'aggregation':'max', 'tie_break':'first_window'}
    config.update(corpus_manifest_sha256=corpus_hash,questions_sha256=digest(args.questions.read_bytes()),
                  question_ids=[q['id'] for q in questions],prompt_template_sha256=digest(PROMPT),
                  context_format='numbered_evidence',citation_id_policy='final_context_order_S',
                  dry_run=args.dry_run,
                  runner_sha256=digest(Path(__file__).read_bytes()))
    fingerprint=digest(json.dumps(config,sort_keys=True,ensure_ascii=False))
    out=args.resume or args.out or HERE/'runs'/('run-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+uuid.uuid4().hex[:6])
    out=out.resolve()
    if out.is_relative_to((args.corpus/'data/fastapi').resolve()):
        raise ValueError('Results must not be written into the corpus.')
    if args.resume:
        previous=json.loads((out/'run.json').read_text(encoding='utf-8'))
        if previous['fingerprint']!=fingerprint:
            raise ValueError('Resume configuration/source/questions differ. Start a new output directory.')
    else:
        out.mkdir(parents=True,exist_ok=True)
        if (out/'run.json').exists(): raise ValueError('Output directory already has a run; use --resume or a new directory.')
        versions={}
        for name in ['langchain-core','langchain-text-splitters','langchain-huggingface','langchain-openai','sentence-transformers','rank-bm25','jieba','torch','transformers','tokenizers','safetensors']:
            try: versions[name]=package_metadata.version(name)
            except package_metadata.PackageNotFoundError: versions[name]=None
        dump(out/'run.json',{'fingerprint':fingerprint,'created_at':datetime.now(timezone.utc).isoformat(),
                            'config':config,'python':platform.python_version(),'packages':versions})
    print(f'Output: {out}',flush=True)
    if args.dry_run:
        dump(out/'dry_run.json',{'status':'validated_only','questions':len(questions),'documents':len(corpus),
             'positive_evidence_groups':sum(len(q['evidence_groups']) for q in questions),
             'model_calls':0,'embedding_calls':0,'note':'只检查语料、哈希、题目和证据坐标，不证明真实检索或回答通过。'})
        print(f'Validated {len(questions)} questions and {len(corpus)} documents; no network/model calls.')
        return 0
    if not args.retrieval_only and not os.environ.get('DEEPSEEK_API_KEY'):
        raise ValueError('DEEPSEEK_API_KEY is not available in this terminal; do not paste it into the script.')
    existing=latest_results(jsonl(out/'results.jsonl'))
    pending=[q for q in questions if q['id'] not in existing or (args.retry_errors and existing[q['id']]['status']=='error')]
    if not pending:
        make_reports(out,questions)
        print('No pending questions; generated reports only.')
        return 1 if any(r['status']=='error' for r in existing.values()) else 0
    try:
        retrieve,generate,setup=native_pipeline(corpus,config,out)
    except Exception as exc:
        dump(out/'setup_error.json',safe_error(exc))
        raise
    dump(out/'setup.json',setup)
    # Line-buffer and fsync each result so a later error does not lose completed work.
    with (out/'results.jsonl').open('a',encoding='utf-8',buffering=1) as f:
        for q in pending:
            r=run_one(q,retrieve,generate,args.retrieval_only)
            r.update(run_fingerprint=fingerprint,recorded_at=datetime.now(timezone.utc).isoformat())
            f.write(json.dumps(r,ensure_ascii=False)+'\n');f.flush();os.fsync(f.fileno())
            make_reports(out,questions)
            print(f"{q['id']}: {r['status']} ({r['total_seconds']:.2f}s)",flush=True)
    return 1 if any(r['status']=='error' for r in latest_results(jsonl(out/'results.jsonl')).values()) else 0


if __name__=='__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps(safe_error(exc),ensure_ascii=False),file=sys.stderr)
        raise SystemExit(1)
