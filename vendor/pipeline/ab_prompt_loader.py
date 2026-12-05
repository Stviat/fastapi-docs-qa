"""Read user-edited v3 prompt literals without executing the source file."""
import ast
from pathlib import Path

NAMES={'ROLE_TEXT','DISCOVERY_POLICY','MERGE_POLICY','RECOVERY_POLICY'}


def parse_source(raw):
    tree=ast.parse(raw.decode('utf-8-sig'))
    values={}
    for node in list(tree.body):
        if isinstance(node,ast.Assign) and len(node.targets)==1 and isinstance(node.targets[0],ast.Name) and node.targets[0].id in NAMES:
            name=node.targets[0].id
            if name in values:raise ValueError('Duplicate prompt constant: '+name)
            try:values[name]=ast.literal_eval(node.value)
            except (ValueError,TypeError):raise ValueError('Prompt must be a literal: '+name) from None
            tree.body.remove(node)
    if set(values)!=NAMES:raise ValueError('Expected ROLE_TEXT, DISCOVERY_POLICY, MERGE_POLICY and RECOVERY_POLICY literal assignments.')
    role=values['ROLE_TEXT']
    if not isinstance(role,dict) or set(role)!={'A','B'}:raise ValueError('ROLE_TEXT must contain A and B.')
    texts=[*role.values(),*[values[k] for k in sorted(NAMES-{'ROLE_TEXT'})]]
    if any(not isinstance(t,str) or not t.strip() for t in texts):raise ValueError('Prompt text must be nonempty.')
    return values,ast.dump(tree)


def load_source(path):
    raw=Path(path).read_bytes()
    values,structure=parse_source(raw)
    _,reference=parse_source((Path(__file__).parent/'ab_prompt_reference.py').read_bytes())
    if structure!=reference:
        raise ValueError('ab_review.py changed outside the four prompt constants. Stop before API calls; preserve the file and inspect the extra code changes.')
    return raw,values


def install(module, values):
    for name,value in values.items():setattr(module,name,value)


DISCOVERY_V4='''
v4 程序协议补充（本节仅覆盖与旧输出/交付协议冲突的规则）：
finding 的 id 应唯一，checks.finding_ids 必须逐字对应同一分支实际 id。程序会统一分支前缀与连续编号；不得用数字位置代替已有字符串 id。
局部无法确认仍用 state=unconfirmed，精确定位到原稿句子并说明缺什么；不能为让整题通过改成 clear。结构有效的未决发现会进入 merge。
'''

MERGE_V4='''
v4 局部未决交付协议（优先于前文与此冲突的输出/交付规则，证据要求保持）：
A/B 中的 unconfirmed 是待核实意见，不是整题失败。仍逐项依据原 context 核实，不要投票。
若最终仍有 unconfirmed，decision 必须为 partial，answer 仍是完整可读回答，有依据的部分正常回答；不机械保留原稿的不可靠断言。
每条 unconfirmed evidence_assessment 仍用 action=defer、issue_indices=[]，明确 claim/basis/missing_information；answer_excerpt 不得为空，必须逐字出现在 answer，且以“【待确认】”开头，并包含该项 missing_information 的完整原文。该处说明确切未决事项，不能仅写泛泛免责声明。
finding_resolutions 中 disposition=unresolved 的项新增必填 assessment_index，指向上述 unconfirmed assessment 的 1 起始序号；issue_indices=[]。accepted/rejected 项不增加该字段。所有 finding 仍必须恰好处置一次。
将原本 unconfirmed 的发现改判 accepted/rejected，必须给出原 context 的实际引文支持该裁决；证据仍不足则保持 unresolved，不能通过拒绝来掩盖。
partial 可以只有未决项而无已确认 issues，也可以同时有已确认修订；确认的问题仍严格按原协议关联证据与修订句。部分交付不代表完整审核通过。
最终没有 unconfirmed 时只用 keep/revise 并遵守原规则。未决不等于已证明资料不存在；若核心问题仍不能确定，就在答案中明确无法确定，不能为了交付编答案。
'''
