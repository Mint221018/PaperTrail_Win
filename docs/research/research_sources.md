# 调研来源与核查记录

> 查询日期：**2026-10-17（Asia/Shanghai）**。本台账列出支撑重要结论的原始论文、产品官方资料、项目仓库和 API 文档。链接是可复查入口，不表示已登录所有付费产品或已运行所有开源代码。动态功能、价格、配额、Stars 和许可在使用前应复核。

## A. 真实用户流程与研究方法

| 来源 | 支持的结论/使用位置 | 限制 |
|---|---|---|
| [Writing the Literature Review: Graduate Student Experiences](https://eric.ed.gov/?id=EJ1262618) | 研究生对大量信息管理和综述写作有困难；01/07 | 加拿大个案研究，不能推断北邮发生率 |
| [Meeting graduate student needs](https://www.tandfonline.com/doi/full/10.1080/15228959.2020.1818663) | 查找、评估、获取研究资料的障碍；01 | 跨学科样本，非本项目用户访谈 |
| [Keeping up to date: An academic researcher's information journey](https://onlinelibrary.wiley.com/doi/10.1002/asi.23623/full) | 持续跟进文献是有负担的实际工作；01/07 | 发表时间较早，需访谈更新 |
| [Wohlin: Guidelines for Snowballing](https://www.wohlin.eu/ease14.pdf) | 前后向引文追踪是正式检索步骤；01 | 软件工程综述方法，不等于所有学科标准 |
| [BMJ Rapid reviews: Guidance on literature search](https://ebm.bmj.com/content/ebmed/early/2023/04/19/bmjebm-2022-112079.full.pdf?with-ds=yes) | 检索、去重、筛选与全文获取的工作量；01 | 偏快速系统综述流程 |

## B. 竞品官方来源

| 来源 | 支持的结论/使用位置 | 访问状态 |
|---|---|---|
| [ResearchRabbit Features](https://www.researchrabbit.ai/features)、[Pricing](https://www.researchrabbit.ai/pricing)、[Database](https://learn.researchrabbit.ai/en/articles/12454605-the-researchrabbit-database) | 交互地图、推荐、集合、免费/Plus 及官方称 310M+；02/07 | 可访问；未登录实测 |
| [Connected Papers 官网](https://www.connectedpapers.com/)、[About/算法](https://www.connectedpapers.com/about)、[Pricing](https://www.connectedpapers.com/pricing) | 相似图基于共引/文献耦合，不是引文树；免费图次数；02 | 可访问；未登录实测 |
| [Litmaps Introduction](https://docs.litmaps.com/en/articles/7240465-introduction-to-litmaps)、[Visualization](https://docs.litmaps.com/en/articles/9181490-use-and-edit-litmaps-visualization)、[Monitor](https://docs.litmaps.com/en/articles/9126249-monitor-get-alerts-for-important-research)、[Database](https://docs.litmaps.com/en/articles/7212085-litmaps-database-coverage-open-access-and-article-indexing) | 引文地图、免费提醒、多源 270M+、周更新、缺失与版本说明；02/07 | 官方帮助中心可访问 |
| [Semantic Scholar Product](https://webflow.semanticscholar.org/product) | TLDR、Research Feeds、引用提醒、S2ORC；02 | 官方产品页可访问 |
| [Elicit current workflows](https://support.elicit.com/en/articles/14757543-getting-started-with-elicit-which-workflow-should-i-use) | 2026-09-30 后 Agent/Report/Systematic Review 工作流；02 | 官方帮助中心可访问；未测付费版 |
| [Consensus Research Agent](https://consensus.app/home/features/research-agent/)、[Responsible AI](https://consensus.app/home/resources/consensus-responsible-ai/) | 引文链、按年整理、来源指引；02 | 官网声明，逐边可靠性未测试 |
| [SciSpace Literature Review](https://scispace.com/literature-review) | 文献搜索/阅读辅助；02 | 官网可访问，付费边界未逐项核实 |
| [scite Getting Started](https://scite.ai/getting-started)、[Smart Citation Badge](https://scite.ai/badge) | 引文语境、支持/反驳/提及；02/05 | 官方可访问，API 成本未核实 |
| [Open Knowledge Maps About](https://openknowledgemaps.org/about) | 主题知识地图与开源 Headstart；02 | 官方可访问 |
| [VOSviewer Features](https://www.vosviewer.com/features) | 共引、耦合、主题及时间叠加等；02 | 官方可访问；源代码授权未核实 |
| [CiteSpace Home](https://citespace.podia.com/)、[Gallery](https://citespace.podia.com/gallery) | 2026 版本、时间线与突现视图；02 | 官方可访问 |
| [Biblioshiny](https://www.bibliometrix.org/biblioshiny/) | 多源导入、主题演化；02/03 | 官方可访问 |
| [Zotero Features](https://www.zotero.org/features) | 文献收藏/阅读/管理；02/06 | 官方可访问 |
| [Inciteful](https://inciteful.xyz/) | 竞品检索入口；02 | 本轮未取得足够功能证据，功能标未核实 |
| [CNKI](https://www.cnki.net/)、[万方数据](https://www.wanfangdata.com.cn/) | 中文学术生态候选；02 | 本轮未核实具体 API/授权与竞品细节 |

## C. 数据源官方文档

| 来源 | 支持的结论/使用位置 | 特别注意 |
|---|---|---|
| [OpenAlex API](https://help.openalex.org/api/)、[Pricing](https://help.openalex.org/access/pricing/)、[Sync](https://help.openalex.org/access/sync/) | 跨学科图、免费 key 当前预算、增量同步；04 | 旧“每日 10 万请求”资料已不宜直接沿用 |
| [Semantic Scholar Academic Graph API](https://api.semanticscholar.org/api-docs/)、[Datasets](https://api.semanticscholar.org/api-docs/datasets)、[API License](https://api.semanticscholar.org/license/) | API 字段与批量下载、使用限制；04 | 用途、署名和再分发须核对 |
| [Crossref REST](https://www.crossref.org/documentation/retrieve-metadata/rest-api/)、[rate limit 变更](https://www.crossref.org/blog/announcing-changes-to-rest-api-rate-limits/) | DOI 元数据与 2025-12 限流变动；04 | 单条记录字段完整度不同 |
| [arXiv API manual](https://github.com/arXiv/arxiv-docs/blob/develop/source/help/api/user-manual.md)、[OAI-PMH](https://github.com/arXiv/arxiv-docs/blob/develop/source/help/oa/index.md) | 查询、批量/增量与 datestamp 限制；04 | 全文许可随论文变化 |
| [DBLP XML dump](https://dblp.org/faq/How%2Bcan%2BI%2Bdownload%2Bthe%2Bwhole%2Bdblp%2Bdataset.html) | CS 书目批量数据、CC0；04 | 不作为全文/引文主源 |
| [OpenReview retrieving notes](https://docs.openreview.net/how-to-guides/data-retrieval-and-modification/how-to-get-all-notes-for-submissions-reviews-rebuttals-etc)、[API versions](https://docs.openreview.net/how-to-guides/data-retrieval-and-modification/how-to-check-the-api-version-of-a-venue) | venue 投稿/评审 API 与版本差异；04 | 仅处理公开 note |
| [OpenCitations API](https://api.opencitations.net/)、[dump](https://download.opencitations.net/) | DOI 引文补全与批量下载；04 | 覆盖不完整 |
| [Europe PMC REST](https://europepmc.org/RestfulWebService) | 生医领域可选源；04 | 不是 CS 样本首选 |

## D. 论文方法与仓库原始材料

| 来源 | 支持的结论/使用位置 |
|---|---|
| [SciCite paper](https://aclanthology.org/anthology-files/anthology-files/pdf/N/N19/N19-1361.pdf)、[仓库 README](https://github.com/allenai/scicite/blob/master/README.md) | 引文意图差异与旧依赖；03/05 |
| [Dynamic Topic Models 原论文](https://www.cs.cmu.edu/afs/cs/usr/lafferty/www/pub/dtm.pdf) | 时间主题建模；05 |
| [GROBID README](https://github.com/grobidOrg/grobid)、[服务 API](https://github.com/grobidOrg/grobid/blob/master/doc/Grobid-service.md) | PDF→TEI、服务 API；03 |
| [SPECTER2 GitHub](https://github.com/allenai/SPECTER2)、[Hugging Face 模型卡](https://huggingface.co/allenai/specter2) | 标题摘要向量与任务 adapter；03/05 |
| [BERTopic 核心实现](https://github.com/MaartenGr/BERTopic/blob/master/bertopic/_bertopic.py) | `topics_over_time` 不是逐边方法继承；03/05 |
| [bibliometrix thematicEvolution 源码](https://github.com/massimoaria/bibliometrix/blob/master/R/thematicEvolution.R)、[COPYING](https://github.com/massimoaria/bibliometrix/blob/master/COPYING) | 主题演化已有实现，GPL-2-or-later；03 |
| [Headstart README](https://github.com/OpenKnowledgeMaps/Headstart)、[search-flow](https://github.com/OpenKnowledgeMaps/search-flow) | 主题地图客户端和数据处理流程；03 |
| [Cytoscape.js README](https://github.com/cytoscape/cytoscape.js)、[getting started](https://github.com/cytoscape/cytoscape.js/blob/unstable/documentation/md/getting-started.md) | 图模型、渲染/交互 API；03 |
| [PaperQA2 README](https://github.com/Future-House/paper-qa)、[agent 环境源码](https://github.com/Future-House/paper-qa/blob/main/src/paperqa/agents/env.py) | 证据检索→带引文回答；03 |
| [Gitee 毕业论文系统](https://gitee.com/z2x_dev/bs/blob/master/README.md)、[DeepKE 镜像](https://gitee.com/johntao/deepke/blob/main/README_CN.md) | 单独检索 Gitee；与学术演化底座关联弱；03 |

其余 25 个候选的仓库原始链接、Stars/提交日期、许可核查状态与评价见 `open_source_projects.csv`。GitLab 搜索未获得可验证的高相关独立仓库，本轮不以此推论 GitLab 没有相关项目。

## E. 未完成核验与访问障碍

1. **GitHub REST API**：请求仓库元数据返回 403 rate limit exceeded；改查公开 GitHub 页面与默认分支 Atom。PyAlex、D3、BERTopic 等部分默认分支提交日期未取到；CSV 写“未核实”，不推断停更。
2. **部分 GitHub 页面 SSL 中断**：若首次请求失败，已用网页搜索核实仓库存在；仍未取得的 Stars/许可留空或“未核实”。
3. **竞品实测不足**：未登录商业付费版，无法验证未公开的更新稳定性、逐边技术关系精度、实际覆盖率和价格地域差异。
4. **许可核查不足**：CSV 中“未核实”项目在实际复制/修改/再分发代码前，必须读取最新 LICENSE；开源仓库存在不等于授予再分发许可。模型权重、训练数据、API 数据与论文 PDF 各有独立条款。
5. **用户需求未本地访谈**：公开论文不替代北邮用户访谈；01/07 的优先级属于产品假设。
