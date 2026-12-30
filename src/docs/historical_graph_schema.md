# 历史事件证据图 · 最小结构 v0.1

[总体方案](research_architecture.md) · 提议采用查询内记录，先以 JSON 交换，必要时再落 SQLite。下列字段属于实验协议，不能据此宣称已有完整历史知识图谱。

## 四层和主键

| 层 | 记录与必需字段 | 约束 |
|---|---|---|
| 文献 | Document(doc_id, corpus, book_id, page_id, revision_id, source_sha256, title, source_url, license) | 同一书的不同版本分开。标点本沿用现有四项身份字段，另加 corpus 命名空间。底本需独立适配，不能伪填标点本修订号 |
| 证据 | Span(span_id, doc_id, ranges, quote, layer, quote_sha256) | 每段只属一份文献，ranges 按正文顺序，不允许跨版本拼接 |
| 事件 | Event(event_id, action, time_raw, place_raw, alignment_state)，Entity(entity_id, kind, label)，Mention(mention_id, span_id, surface, candidates) | 事件是供匹配的假设。称谓对应可有多解，实体类型含人、地、政权和组织 |
| 观点 | Account(account_id, event_id, doc_id, narrator, speaker, modality, polarity, span_ids)，Claim(claim_id, text, required_slots, status) | Account 是一本书中的一次陈述，区分史家、引语与转述。Claim 是待审说法，不能回写成史实 |

文献 ID 由来源标识元组确定。片段 ID 再绑定原始区间与原文摘要。其余 ID 在 run_id 内唯一。E1 等短编号只在本包有效。按原始 Unicode 字符计数，区间为 [start,end)，不在简体显示文字上计算。若前端使用 UTF-16，必须通过原文位置映射定位，不能直接套用 Python 字符下标。

## 关系如何存

- 记载指向事件，证据指向记载。角色关系 Role(account_id, role, mention_id, support_span_ids) 落在具体记载上。角色可取行动者、受事、受益者、发言者、听者和闻讯者。身份跨段时附上身份依据，不能从篇名推断全部句子的主语。
- 时间、地点同样挂在记载上，保留史书纪年和相对时序。事件层只存检索提示，发生冲突时不挑一个日期覆盖另一个。
- Link(from_id, relation, to_id, span_ids, method, review) 表示候选同一事件、支持、补充、冲突、转引或待定。每条非待定边至少一处可定位依据。method 区分直接抽取、规则推断、模型候选和人工核定。自动候选不得充当人工标签。
- 一项主张可以需要多个条件同时成立，每个条件又可有多套替代证据。用“全部条件满足，且每个条件至少一组依据齐备”表达。循环引用不得作为独立来源；转引关系不明时标为未知。

## 贯穿示例：同一人名不等于同一事件

下面仅示范节点之间的连接，省略原文与版本字段，不作为可导入数据。取自[已曝光的任昉案例](local_rag_semantic_pilot.md)。

```json
{
  "event_id": "dream",
  "accounts": [
    {"account_id":"a","book":"梁書","event_id":"dream","span_ids":["s1"]},
    {"account_id":"b","book":"南史","event_id":"dream","span_ids":["s2"]}
  ],
  "required_slots": [
    {"id":"梁書梦境","alternatives":[["s1"]]},
    {"id":"南史梦境","alternatives":[["s2"]]}
  ],
  "target":"梦发生的年月",
  "date_evidence":[],
  "status":"insufficient"
}
```

原快照只有 s1 在包内。示例展示假如补齐 s2 后的状态。《南史》卷59同段的纪年涉及亲属获罪，不能移给梦境。即便两份材料都找齐，仍可缺少目标属性。只有正文能将纪年明确绑定到该动作，才能回答日期。

## 合并、撤销与最低验收

先以参与人、动作及时间地点生成候选对，再逐项核对角色、前后关系与相容性。硬冲突先拆成候选事件，只有能确认叙述的是同一事件且同一属性互斥时才标异说。一本未提不构成反证。无法区分时保留两条待定记录。

每次使用前以 [Sources.check](../search/polity_evidence.py) 重建标点本引文，核对版本和摘要。位置越界、引文变化、来源缺失或角色指向其他版本时使依赖边失效，重新计算所有下游结论。保留旧快照用于复核。最小测试包括删除身份句、替换版本、反转受事、同人换事和同源转引去重。验收看结论是否相应变化，不以节点数或图形外观评判。
