/** 真实业务API适配层：此处不生成演示论文，不把失败请求替换成虚构结果。 */
export async function request(path, data) {
  const response = await fetch(path, data === undefined ? {} : {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data),
  });
  const value = await response.json();
  if (!response.ok) {
    const error=Error(value.error || '请求失败，请稍后重试');
    error.status=response.status; error.code=value.code; throw error;
  }
  return value;
}
export const api = {
  papers: filters => request('/api/papers?' + new URLSearchParams(filters)),
  paperReferences: (id, offset = 0, limit = 20) => request('/api/paper-references?' + new URLSearchParams({id, offset, limit})),
  paperDetails: id => request('/api/paper-details?id=' + encodeURIComponent(id)),
  paperClassification: id => request('/api/paper-classification?id=' + encodeURIComponent(id)),
  collections: () => request('/api/collections'),
  collectionDeletePreview: id => request('/api/collections/delete-preview?' + new URLSearchParams({id})),
  deleteCollection: data => request('/api/collections/delete', data),
  createCollection: (name, details={}) => request('/api/collections', {...details,name}),
  collectionWorkspace: (id, offset=0, limit=20) => request('/api/collection-workspace?' + new URLSearchParams({id,offset,limit})),
  editCollection: data => request('/api/collection-workspace', data),
  generateCollectionDescription: data => request('/api/collection-description/generate', data),
  editEntry: data => request('/api/collection-entry', data),
  collectionItems: id => request('/api/collection-items?id=' + encodeURIComponent(id)),
  addPaper: (collectionId, paperId, context=null) => request('/api/collection-items', {collection_id: Number(collectionId), paper_id: paperId,...(context?{expected_branch_id:context.active_branch_id,expected_branch_generation:context.branch_generation}:{})}),
  history: (id,offset=0,limit=20,scope='active') => request('/api/collection-history?'+new URLSearchParams({id,offset,limit,scope})),
  saveHistory: data => request('/api/collection-history/save',data),
  historySnapshot: (id,commit,offset=0,all=false) => request('/api/collection-history/snapshot?'+new URLSearchParams({id,commit,offset,all:all?'1':'0'})),
  compareHistory: (id,commit,to='current',offset=0) => request('/api/collection-history/compare?'+new URLSearchParams({id,commit,to,offset})),
  restoreHistoryPreview: (id,commit) => request('/api/collection-history/restore-preview?'+new URLSearchParams({id,commit})),
  restoreHistory: data => request('/api/collection-history/restore',data),
  branches: id => request('/api/collection-branches?'+new URLSearchParams({id})),
  createBranch: data => request('/api/collection-branches/create',data),
  switchBranch: data => request('/api/collection-branches/switch',data),
  branchDeletePreview: (id,branch) => request('/api/collection-branches/delete-preview?'+new URLSearchParams({id,branch})),
  deleteBranch: data => request('/api/collection-branches/delete',data),
  mergePreview: (id,source,offset=0,limit=20) => request('/api/collection-branches/preview?'+new URLSearchParams({id,source,offset,limit})),
  checkMerge: data => request('/api/collection-branches/check',data),
  mergeBranches: data => request('/api/collection-branches/merge',data),
  report: () => request('/api/trends'),
};
