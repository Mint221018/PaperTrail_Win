export const domains = ['人工智能', '信息系统', '计算机网络与通信'] as const
export const tiers = ['CCF A类', 'CCF B类', 'CCF C类', 'CCF未匹配'] as const

export type Domain = (typeof domains)[number]
export type Tier = (typeof tiers)[number]
export type Paper = {
  id: number
  title: string
  authors: string
  year: number
  venue: string
  domain: Domain
  tier: Tier
  citations: number
  summary: string
}

export type Filters = {
  domain: Domain | ''
  tier: Tier | ''
  year: number | ''
}

export const initialFilters = (): Filters => ({ domain: '', tier: '', year: '' })

// 纯虚构界面样本，标题、摘要和数值仅用于比较布局。
export const papers: Paper[] = [
  {
    id: 1,
    title: 'Learning to Route Queries in Retrieval-Augmented Language Models',
    authors: 'A. Lin, T. Zhou, M. Chen',
    year: 2026,
    venue: 'SIGIR',
    domain: '信息系统',
    tier: 'CCF A类',
    citations: 24,
    summary: '按查询难度在关键词检索和向量检索之间选择路径。实验比较了回答质量、检索调用次数与响应延迟。',
  },
  {
    id: 2,
    title: 'When Should Language Models Retrieve? A Study of Evidence Coverage',
    authors: 'S. Rao, Y. Wang, H. Liu',
    year: 2026,
    venue: 'ACL',
    domain: '人工智能',
    tier: 'CCF A类',
    citations: 16,
    summary: '研究模型在长文档问答中何时需要补充外部证据，并比较不同证据覆盖率下的回答一致性。',
  },
  {
    id: 3,
    title: 'A Reproducible Benchmark for Scholarly Paper Recommendation',
    authors: 'M. Taylor, J. Li, P. Weber',
    year: 2025,
    venue: 'CIKM',
    domain: '信息系统',
    tier: 'CCF B类',
    citations: 57,
    summary: '基于论文题名、摘要和引用图构建推荐基准，分别测试新论文、跨学科论文和小样本文献集。',
  },
  {
    id: 4,
    title: 'Traffic-Aware Scheduling for Shared Inference Clusters',
    authors: 'R. Kumar, H. Xu, S. Park',
    year: 2026,
    venue: 'INFOCOM',
    domain: '计算机网络与通信',
    tier: 'CCF A类',
    citations: 9,
    summary: '在共享推理集群中根据流量变化调整请求队列，衡量高峰时段的尾延迟和资源利用率。',
  },
  {
    id: 5,
    title: 'Citation-Aware Retrieval for Survey Writing',
    authors: 'Y. Sun, A. Lin, K. Zhou',
    year: 2025,
    venue: 'ECIR',
    domain: '信息系统',
    tier: 'CCF C类',
    citations: 13,
    summary: '比较直接引用、共引和文本相似度在综述写作场景下对候选论文的排序影响。',
  },
  {
    id: 6,
    title: 'Calibrating Confidence in Multilingual Question Answering',
    authors: 'L. Nguyen, F. Costa, Y. Wu',
    year: 2025,
    venue: 'EMNLP',
    domain: '人工智能',
    tier: 'CCF B类',
    citations: 33,
    summary: '使用多语种问答样本评估置信度校准，对比仅有题名、具备摘要和具备正文时的判断表现。',
  },
  {
    id: 7,
    title: 'Resilient Edge Routing with Delayed Network Measurements',
    authors: 'N. Patel, H. Ma, E. Berg',
    year: 2024,
    venue: 'ICNP',
    domain: '计算机网络与通信',
    tier: 'CCF B类',
    citations: 20,
    summary: '分析网络测量延迟对路由决策的影响，比较链路拥塞下的吞吐率和恢复时间。',
  },
  {
    id: 8,
    title: 'Comparing Sparse and Dense Retrieval on Technical Literature',
    authors: 'V. Ivanov, L. Zhou, K. He',
    year: 2025,
    venue: 'WSDM',
    domain: '信息系统',
    tier: 'CCF B类',
    citations: 42,
    summary: '在技术文献中对比稀疏与稠密检索，分别评估领域缩写、精确短语和自然语言查询。',
  },
  {
    id: 9,
    title: 'Detecting Inconsistent Metadata Across Open Paper Indexes',
    authors: 'J. Liu, A. Garcia, M. Ito',
    year: 2024,
    venue: 'JCDL',
    domain: '信息系统',
    tier: 'CCF C类',
    citations: 17,
    summary: '使用 DOI、规范化题名和作者序列识别多来源书目冲突，记录字段采信的依据。',
  },
  {
    id: 10,
    title: 'Evaluation Protocols for Small Domain-Specific Language Models',
    authors: 'Q. Li, P. Adeyemi, J. Smith',
    year: 2026,
    venue: 'arXiv',
    domain: '人工智能',
    tier: 'CCF未匹配',
    citations: 4,
    summary: '整理面向特定研究领域的小模型评估流程，讨论抽样规模、标注一致率和数据分布的影响。',
  },
]

export const monthlyCounts = [
  { month: '2026-05', count: 128 },
  { month: '2026-06', count: 162 },
  { month: '2026-07', count: 151 },
  { month: '2026-08', count: 194 },
  { month: '2026-09', count: 216 },
  { month: '2026-10', count: 241 },
]

export const tasks = [
  { id: 'PT-024', name: 'OpenAlex 论文更新', scope: '人工智能 · 2026-10', status: '已完成', detail: '已收录 1,246 条书目' },
  { id: 'PT-025', name: 'OpenSearch 索引同步', scope: '新增与更新的书目', status: '运行中', detail: '已同步 720 / 1,246 条' },
  { id: 'PT-026', name: '参考文献题名补全', scope: '生成式检索论文集', status: '待复核', detail: '3 条来源记录需要核实' },
]
