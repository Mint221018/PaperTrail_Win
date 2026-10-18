# CCF映射与相关性初查

日期：2026年10月18日。自动映射与Agent初查已执行，人工确认仍待完成。

## 正式目录与映射规则

从[CCF正式发布页](https://www.ccf.org.cn/Academic_Evaluation/By_category/)获取2026年第七版、4月9日勘误后的官方PDF。
提取出681项，覆盖十个领域与60个分类分组，逐组校验连续序号。
原文件SHA-256及下载链接保存在[参考表](../../../config/reference/ccf2026.json)。
自动提取代码见scripts/extract_ccf_catalog.py；已对关键匹配页进行文字核对，并视觉核对人工智能B/C类相关页面。

仅按规范化全名匹配：统一大小写、连接符和标点；不使用模糊相似度、缩写或刊名包含关系自动赋级。
同名不同等级或场所类型按歧义处理。未匹配不等于D类，也不能直接断言未收录。
非拉丁文字产生的空英文匹配键单列unsupported_name，不能误报为缺失刊名。

每条映射保留目录版本、条目、页码与场所类型，场所推荐级别为ccf_venue_rank。
单篇论文资格ccf_paper_eligibility统一保持not_checked：Full/Regular、Short、Workshop、Findings等需进一步核查。
使用当前2026版回溯标注，不声称表示论文发表当年的评级。

## 252篇样本映射结果

| 状态 | 数量 |
| --- | --- |
| 规范化全名匹配 | 9 |
| 本次规则未匹配 | 234 |
| 缺失场所名称 | 5 |
| 当前匹配规则不支持的非拉丁名称 | 4 |

匹配场所等级为B类3篇、C类6篇，无A类匹配。这反映当前近期截取样本的组成与保守匹配覆盖，不能作为全领域分布。
匹配项涉及IEEE Transactions on Cybernetics、Knowledge-Based Systems等场所，完整结果存HDFS的/user/tonylizt/papertrail/enriched/iteration001/ccf03/。
报告见[evidence/yearly02-ccf.json](evidence/yearly02-ccf.json)。

CCF映射不会自动删除应用研究或预印本。没有评级不表示没有研究价值。

## 21条Agent初步相关性抽查

每年按来源标识选3条，基于题名和已有摘要分类；没有读取论文全文。

| 初步类别 | 数量 | 含义 |
| --- | --- | --- |
| 方法候选 | 6 | 有明确方法、算法或方法综述线索，贡献仍需全文核查 |
| 应用或相邻研究 | 9 | 医疗、地学、游戏、用户体验等场景中的AI应用或研究 |
| 信息不足 | 6 | 缺少有效摘要或不足以确认具体研究内容 |

逐条理由见[evidence/yearly01-agent-review.json](evidence/yearly01-agent-review.json)。
reviewer_type明确为agent，human_review_status仍为pending。这不是人工金标准，不据21条估计总体准确率，不据题名判断论文真假或质量。
建议后续让用户选择“方法研究／应用研究／全部”，并补充人工或用户确认，不能把应用研究简单当作噪声删除。

## 抽查引出的数据修正

发现1篇唯一来源的摘要为“No description provided”占位文本。
已将明确占位摘要归为空值，并让采集适配与Spark共用规则；真实正文中含类似句子不按模糊前缀删除。
重新处理后，350条来源中缺失有效摘要19条；252篇去重论文中缺失有效摘要17篇。
此前报告的18条/16篇仅统计空值，作为历史结果保留。本次是明确的口径修正，不是论文数据被删掉。

## 验证与剩余工作

14项测试通过，覆盖场所冲突、Workshop不得靠名称包含误匹配、非拉丁名称、占位摘要及原有采集与Spark流程。
测试见[evidence/ccf02-tests.txt](evidence/ccf02-tests.txt)。

仍需：场所稳定标识/别名确认、论文类型确认、人工相关性核验、完整检索标注集与算法效果实验。
当前网页仍为原100条演示数据；本次结果留在HDFS及报告中，尚未发布到查询投影。
