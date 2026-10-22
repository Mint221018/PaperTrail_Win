/** 标签展示规则与文案。未知、不满足条件和已确认是不同状态，界面不自行推断热度。 */
const translations = {
  'Explainable Artificial Intelligence (XAI)': '可解释人工智能',
  'Machine Learning and Algorithms': '机器学习与算法',
  'Privacy-Preserving Technologies in Data': '数据隐私保护',
  'Artificial Intelligence Applications': '人工智能应用',
  'Computational Drug Discovery Methods': '计算药物发现',
  'AI in cancer detection': '癌症检测中的人工智能',
  'Network Security and Intrusion Detection': '网络安全与入侵检测',
};
export const topicLabel = topic => translations[topic] || topic || '来源未分类';

/** 返回题名下的信号标签；正向分析标签必须带已发布状态，未知数据不能显示0。 */
export function paperBadges(paper) {
  const signals = paper.signals || {}, ccf = signals.ccf || {};
  const hot = signals.hot || {}, citation = signals.citation || {};
  const badges = [{text: topicLabel(paper.topic), kind: 'category', reason: '来源主题：' + (paper.topic || '未提供')}];
  badges.push(hot.state === 'confirmed' && hot.batch_id ?
    {text: '热点论文', kind: 'hot', reason: hot.reason || '查看标签依据'} :
    {text: hot.state === 'not_hot' ? '未达热点条件' : '热点待分析', kind: 'gray', reason: hot.reason || '尚无热度分析结果'});
  if (citation.state === 'confirmed_high' && citation.batch_id) {
    badges.push({text: '高引用', kind: 'citation', reason: citation.reason || '查看比较范围与截止时间'});
  } else if (citation.count !== null && citation.count !== undefined) {
    badges.push({text: '引用' + citation.count + '次', kind: 'gray', reason: citation.reason || '引用量须结合来源与统计时间理解'});
  } else badges.push({text: '引用数据待补充', kind: 'gray', reason: citation.reason || '未提供引用统计，不代表0引用'});
  const labels = {not_matched: 'CCF未匹配', missing_venue: 'CCF缺少场所', ambiguous: 'CCF匹配待确认',
    unsupported_name: 'CCF匹配待确认', not_checked: 'CCF待匹配'};
  badges.push({text: ccf.state === 'matched_full_name' && ['A', 'B', 'C'].includes(ccf.rank) ? 'CCF ' + ccf.rank + '类场所' : (labels[ccf.state] || 'CCF待匹配'),
    kind: ccf.rank && ccf.state === 'matched_full_name' ? 'ccf' : 'gray', reason: ccf.reason || '缺少匹配依据'});
  return badges;
}
