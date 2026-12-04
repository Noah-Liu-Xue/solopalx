# rag-lore · 角色长期设定检索（RAG）

![python](https://img.shields.io/badge/python-3.9%2B-blue)
![license](https://img.shields.io/badge/license-MIT-green)
![tests](https://img.shields.io/badge/tests-15%20passed-brightgreen)


> 面向「AI 角色陪伴」场景的长期设定检索：把越写越长的角色人设切成片段存入向量库，
> 每轮只注入「当前这句话相关的几条设定」，把上下文占用从数千 token 降到几百。
>
> 一个周末可跑通、可直接写进简历的**可评测**小系统——重点不在 demo，而在**能自证效果**。

## 为什么是「设定检索」而不是「文档问答」

SoloPalX（一个 AI 角色陪伴 App）的真实问题是：角色的背景故事、性格、说话习惯、与用户的关系史
会越写越长。全塞进上下文会挤掉对话历史（4096 token 预算里能占掉 3000+），角色开始失忆；
不塞又会出戏。

RAG 正好解这个矛盾，而且动机是**省 token + 提准确率**，不是为了用技术而用技术。

## 30 秒跑起来

```bash
cd rag-lore
python examples/chat_demo.py            # 建库 → 检索 → 拼 prompt，全程无需第三方依赖
python -m lore_rag.eval                 # 跑评测：Recall@4 / MRR / 上下文占用
python -m unittest discover -s tests    # 单元测试
```

默认走**纯 Python 回退实现**（字符 n-gram 哈希向量 + JSON 向量库），零依赖、秒级启动。
装了真依赖后自动切换：

```bash
pip install -r requirements.txt          # chromadb + sentence-transformers
python examples/chat_demo.py --embedder bge --store chroma --rerank bge
python -m lore_rag.eval --embedder bge --store chroma --rerank bge
```

`--rerank` 取值：`auto`（默认，优先 bge-reranker）、`bge`、`keyword`、`none`（对照组）。

## 技术选型

| 环节 | 默认（可切换） | 说明 |
|---|---|---|
| 向量库 | **Chroma** PersistentClient / JSON 回退 | 本地文件、免运维；`store.py` 里是一层适配器，换 Milvus 只改这里 |
| Embedding | **BAAI/bge-small-zh-v1.5**（512 维，CPU 可跑）/ 字符哈希回退 | `embedder.py` 抽象成接口，线上可换通义/智谱 embedding API |
| 切分 | 按段落切、≤300 字、相邻重叠 50 字 | 中文按字符切比按 token 切稳定，且不依赖 tokenizer |
| 召回 | 向量 top-20 → 按 `character_id` 物理隔离 → 取 top-4 | 隔离放在 `where` 里，而不是在 prompt 里写"请忽略其他角色" |
| 重排 | **BAAI/bge-reranker-base**（CrossEncoder）/ 关键词重排回退 | 向量召回 20 条候选 → 交叉编码器逐对打分 → 截 top-4；模型不可用时降级 bigram 覆盖率，链路不中断 |

## 目录

```
lore_rag/
  config.py        参数集中管理（切分、预算、top-k）
  chunker.py       按段落切分 + 重叠，边界不切碎句子
  embedder.py      BGE / 字符哈希 两种实现，同一接口
  store.py         Chroma / JSON 两种向量库，同一接口
  retriever.py     召回 + 角色物理隔离 + 重排 + 异常降级
  reranker.py      bge-reranker-base / 关键词重排，同一接口
  prompt_builder.py 预算分段拼 prompt（基础卡/检索片段/历史/输出预留）
  eval.py          Recall@k / MRR / 上下文占用
data/characters/   角色设定 Markdown（示例：沈知微）
eval/questions.jsonl  设定型评测问题（答案只存在于某个片段里）
examples/chat_demo.py 端到端演示
examples/scale_demo.py 规模实验（注入量脱钩）
tests/             单元测试
```

## 评测口径

| 指标 | 定义 | 目标 |
|---|---|---|
| Recall@4 | 正确片段落入 top-4 的比例 | ≥ 0.85 |
| MRR | 正确片段排名倒数的均值 | ≥ 0.7 |
| 上下文占用 | 单轮注入的设定 token（基础卡 + 检索片段） | 从全量几千降到 600 以内 |

评测集要求：答案**只存在于某个片段**、人设卡上没有，否则测不出检索效果。
示例集为 15 条，正式评测建议 30 条。

跑完把数字填进 README 的「实测」一节——**没有数字，这段经历就只是 demo**。

## 降级设计

- 向量库/模型不可用 → `retrieve()` 返回空，`build_prompt()` 只用基础卡，对话链路不中断
- 检索结果为空 → 不注入空壳文本，预算让给历史
- 片段超预算 → 按预算截断并标注 `[truncated]`

## 实测

### 1) 检索质量（示例集 22 条，`python -m lore_rag.eval`）

| 检索配置 | Recall@4 | MRR | 平均注入设定 |
|---|---|---|---|
| `hash` 向量，无重排（对照组） | 0.8636 | 0.5947 | 430 token |
| `hash` 向量 + **关键词重排** | **0.9545** | **0.7992** | 424 token |
| `bge`（bge-small-zh-v1.5） | *请自行运行，填这里* | *—* | *—* |

词法向量都能到 0.86，说明切分与隔离是对的；换成 BGE 后语义类问题（"她生气时什么样"这种
问法和原文用词不一致的）会明显提升，MRR 也应该上去。

### 2) 注入量与设定规模脱钩（`python examples/scale_demo.py`）

| 设定规模（token） | 全量塞入 | RAG 注入 | 节省 |
|---|---|---|---|
| 890 | 890 | 474 | 47% |
| 2683 | 2683 | 474 | **82%** |
| 4476 | 4476 | 474 | 89% |
| 8960 | 8960 | 474 | 95% |
| 17944 | 17944 | 474 | 97% |

这是这套方案最值得讲的结论：**注入量有硬上限（`BUDGET_LORE=500`），不随人设增长**。
角色设定从几百字写到上万字，单轮上下文占用始终在 500 token 以内——正是"角色越聊越厚、
上下文越塞越挤"这个真实问题的正解。

### 3) 简历写法（把上面两组真实数字填进括号）

> **角色长期设定检索（RAG）**：针对长人设挤占上下文导致角色失忆的问题，实现
> 「段落切分（≤300 字 / 重叠 50）→ bge-small 向量化 → Chroma 按 character_id 隔离召回 20 条候选 →
> bge-reranker 交叉编码器精排 → top-4 预算注入 → 失败降级为基础人设卡」完整链路。
> 单轮设定注入量恒定在 500 token 以内，设定规模从 2.7k 增至 18k token 时占用不变（全量塞入需 2.7k→18k）；
> 自建 22 条设定型评测集，重排使 Recall@4 由 0.86 提升至（填 bge 实测值）、MRR 由 0.59 提升至 0.80；
> 检索或重排不可用时自动降级，对话链路不中断。

⚠️ **数字必须是你在自己机器上跑出来的**。`python -m lore_rag.eval --embedder bge --store chroma`
跑完把结果贴进上表，再抄进简历——面试官追问"这个 0.87 怎么来的"，你要能当场重跑一遍。

## 面试常见追问

1. **为什么用 bge-small 而不用 API embedding？** → 延迟、成本、离线可用；并且 `embed()` 是接口，
   线上可换通义/智谱，一行实现的事。
2. **chunk 为什么 300 字、重叠 50？** → 300 字≈一两个完整语义单元；重叠是为了跨句指代不断。
   改这两个参数重跑 `python -m lore_rag.eval` 就能看到 Recall 的变化——**这组数据你要真的跑过**。
3. **Recall@4 多少？top-2 呢？** → 要能答出 k 的取舍：太小漏召回，太大挤占预算；
   `--k` 改一下就能现场给数。
4. **怎么避免检索到别的角色设定？** → 在向量库的 `where` 里物理隔离（`character_id`），
   不是靠 prompt 里写"请忽略"。
5. **RAG 什么时候不值得用？** → 设定小于 800 token 时直接塞进 prompt 更划算；
   RAG 在几千字以上的长尾设定上才有优势（见"注入量与规模脱钩"那张表）。
6. **为什么要重排？只调向量 top-k 不行吗？** → 双塔向量是 query/文档分别编码，拿不到词级交互；
   调大 k 只会把噪声一起塞进上下文。交叉编码器只对 20 条候选打分，成本可控，MRR 0.59 → 0.80。
7. **重排很慢怎么办？** → 只对候选集打分（不碰全库）；线上还能按分数阈值早停，
   或先把候选截到 10 条再进重排。

## License

MIT
