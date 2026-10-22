/** 真实业务API适配层：此处不生成演示论文，不把失败请求替换成虚构结果。 */
export async function request(path, data) {
  const response = await fetch(path, data === undefined ? {} : {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data),
  });
  const value = await response.json();
  if (!response.ok) throw Error(value.error || '请求失败，请稍后重试');
  return value;
}
export const api = {
  papers: filters => request('/api/papers?' + new URLSearchParams(filters)),
  paperReferences: (id, offset = 0, limit = 20) => request('/api/paper-references?' + new URLSearchParams({id, offset, limit})),
  paperDetails: id => request('/api/paper-details?id=' + encodeURIComponent(id)),
  collections: () => request('/api/collections'),
  createCollection: name => request('/api/collections', {name}),
  collectionItems: id => request('/api/collection-items?id=' + encodeURIComponent(id)),
  addPaper: (collectionId, paperId) => request('/api/collection-items', {collection_id: Number(collectionId), paper_id: paperId}),
  report: () => request('/api/trends'),
};
