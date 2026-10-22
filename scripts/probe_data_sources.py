"""低频数据源连通与协议探针；不采集全量、不下载PDF，也不创建账户或读取密钥。"""
import argparse
import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET
import zlib

MAX_BODY = 1024 * 1024
DOI = '10.1145/3546036'
HEADERS = {'User-Agent': 'PaperTrail/0.2 (academic metadata source evaluation)', 'Accept': 'application/json, application/xml, text/plain;q=0.8'}


def planned_probes():
    """返回固定的小请求清单，避免把可靠性检查变成大量抓取。"""
    return [
        ('dblp_search', 'dblp', 'GET', 'https://dblp.org/search/publ/api?' + urlencode({'q': 'machine learning', 'h': 3, 'format': 'json'}), 'dblp'),
        ('dblp_bulk_headers', 'dblp', 'HEAD', 'https://dblp.org/xml/dblp.xml.gz', 'head'),
        ('dblp_bulk_readme', 'dblp', 'GET', 'https://dblp.org/xml/README.txt', 'text'),
        ('dblp_bulk_prefix', 'dblp', 'GET', 'https://dblp.org/xml/dblp.xml.gz', 'gzip_prefix'),
        ('openalex_filtered_sample', 'openalex', 'GET', 'https://api.openalex.org/works?' + urlencode({
            'filter': 'from_publication_date:2020-01-01,to_publication_date:2026-10-22,primary_topic.field.id:17',
            'per_page': 3, 'select': 'id,doi,title,publication_year,primary_topic,abstract_inverted_index,cited_by_count,referenced_works,updated_date'}), 'openalex_list'),
        ('openalex_doi_lookup', 'openalex', 'GET', 'https://api.openalex.org/works/https://doi.org/' + DOI, 'openalex_work'),
        ('openalex_snapshot_headers', 'openalex_snapshot', 'HEAD', 'https://openalex.s3.amazonaws.com/data/jsonl/works/manifest.json', 'head'),
        ('openalex_snapshot_manifest', 'openalex_snapshot', 'GET', 'https://openalex.s3.amazonaws.com/data/jsonl/works/manifest.json', 'manifest'),
        ('arxiv_atom_sample', 'arxiv', 'GET', 'https://export.arxiv.org/api/query?' + urlencode({
            'search_query': 'cat:cs.LG AND submittedDate:[202001010000 TO 202610222359]',
            'max_results': 3, 'sortBy': 'lastUpdatedDate', 'sortOrder': 'descending'}), 'atom'),
        ('arxiv_oai_version_record', 'arxiv', 'GET', 'https://oaipmh.arxiv.org/oai?' + urlencode({
            'verb': 'GetRecord', 'metadataPrefix': 'arXivRaw', 'identifier': 'oai:arXiv.org:2005.11401'}), 'oai'),
        ('crossref_doi_lookup', 'crossref', 'GET', 'https://api.crossref.org/works/' + DOI, 'crossref'),
        ('semantic_scholar_doi_lookup', 'semantic_scholar', 'GET', 'https://api.semanticscholar.org/graph/v1/paper/DOI:' + DOI + '?' + urlencode({
            'fields': 'title,externalIds,year,abstract,citationCount,referenceCount,fieldsOfStudy,openAccessPdf'}), 's2'),
        ('semantic_scholar_release_index', 'semantic_scholar', 'GET', 'https://api.semanticscholar.org/datasets/v1/release/', 's2_releases'),
    ]


def inspect_payload(kind, body, content_type):
    """验证业务结构，返回字段摘要；HTTP200的HTML验证页不能算成功数据。"""
    prefix = body.lstrip().lower()[:500]
    if 'html' in content_type.lower() or b'<!doctype html' in prefix or b'<html' in prefix:
        return {'semantic_status': 'html_instead_of_data'}
    if kind == 'gzip_prefix':
        if not body.startswith(b'\x1f\x8b\x08'):
            return {'semantic_status': 'not_gzip'}
        # 只解压前缀验证XML起始，不声称已校验完整归档或压缩包CRC。
        xml_prefix = zlib.decompressobj(31).decompress(body, 65536)
        return {'semantic_status': 'gzip_xml_prefix' if b'<dblp' in xml_prefix else 'unconfirmed_gzip_prefix',
                'decompressed_prefix_bytes': len(xml_prefix)}
    if kind == 'text':
        return {'semantic_status': 'text_received', 'mentions_dblp': b'dblp' in body.lower()}
    if kind in ('atom', 'oai'):
        root = ET.fromstring(body)
        local = lambda tag: tag.rsplit('}', 1)[-1]
        errors = [node for node in root.iter() if local(node.tag) == 'error']
        if errors:
            return {'semantic_status': 'protocol_error', 'error_codes': [node.get('code') for node in errors]}
        if kind == 'atom':
            entries = root.findall('{http://www.w3.org/2005/Atom}entry')
            return {'semantic_status': 'valid_atom' if entries else 'empty_atom', 'records': len(entries),
                    'fields': sorted({local(node.tag) for item in entries for node in item})}
        records = [node for node in root.iter() if local(node.tag) == 'record']
        versions = [node for node in root.iter() if local(node.tag) == 'version']
        return {'semantic_status': 'valid_oai' if records else 'empty_oai', 'records': len(records),
                'versions': len(versions), 'fields': sorted({local(node.tag) for node in root.iter()})}
    value = json.loads(body)
    if kind == 'manifest':
        if not isinstance(value, dict):
            return {'semantic_status': 'unconfirmed_manifest_schema'}
        # 新清单使用files，旧清单使用entries；显式识别两者，不能默默视作零文件。
        key = 'files' if isinstance(value.get('files'), list) else 'entries'
        files = value.get(key)
        return {'semantic_status': 'valid_manifest' if isinstance(files, list) else 'unconfirmed_manifest_schema',
                'fields': sorted(value.keys()), 'manifest_layout': key,
                'date': value.get('date'), 'entity': value.get('entity'), 'format': value.get('format'),
                'files': len(files) if isinstance(files, list) else None,
                'record_count': value.get('record_count'), 'content_length': value.get('content_length'),
                'file_fields': sorted(files[0].keys()) if files and isinstance(files[0], dict) else []}
    if kind == 'dblp':
        hits = value['result']['hits']
        items = hits.get('hit') or []
        return {'semantic_status': 'valid_json', 'records': len(items), 'total_matches': hits.get('@total'),
                'fields': sorted({key for item in items for key in item.get('info', {})})}
    if kind in ('openalex_list', 'openalex_work'):
        items = value['results'] if kind == 'openalex_list' else [value]
        if not isinstance(items, list) or any(not row.get('id') for row in items):
            raise ValueError('来源身份缺失')
        return {'semantic_status': 'valid_json', 'records': len(items), 'total_matches': value.get('meta', {}).get('count'),
                'doi_present': sum(bool(row.get('doi')) for row in items),
                'abstract_present': sum(bool(row.get('abstract_inverted_index')) for row in items),
                'references_present': sum(bool(row.get('referenced_works')) for row in items),
                'citation_count_present': sum(type(row.get('cited_by_count')) is int and row['cited_by_count'] >= 0 for row in items),
                'topic_present': sum(bool(row.get('primary_topic')) for row in items),
                'sample_doi': items[0].get('doi') if len(items) == 1 else None}
    if kind == 'crossref':
        row = value['message']
        return {'semantic_status': 'valid_json', 'records': 1, 'sample_doi': row['DOI'],
                'title_present': bool(row.get('title')), 'reference_records': len(row.get('reference') or []),
                'cited_by_count': row.get('is-referenced-by-count'), 'abstract_present': bool(row.get('abstract'))}
    if kind == 's2':
        return {'semantic_status': 'valid_json' if value.get('paperId') else 'invalid_schema', 'records': int(bool(value.get('paperId'))),
                'fields': sorted(value.keys()), 'citation_count_present': type(value.get('citationCount')) is int and value['citationCount'] >= 0,
                'abstract_present': bool(value.get('abstract'))}
    if kind == 's2_releases':
        return {'semantic_status': 'valid_release_index' if isinstance(value, list) else 'invalid_schema',
                'releases': len(value) if isinstance(value, list) else None,
                'latest_release': max(value) if isinstance(value, list) and value else None}
    raise ValueError('未知协议')


def run_probe(name, group, method, url, kind, last_request):
    """执行一次请求，保存状态、限流头与结构摘要，不保存响应正文、令牌或个人信息。"""
    interval = 3.1 if group == 'arxiv' else 2.1
    pause = interval - (time.monotonic() - last_request.get(group, 0))
    if pause > 0:
        time.sleep(pause)
    result = {'probe': name, 'source': group, 'method': method, 'url': url,
              'checked_at': datetime.now(timezone.utc).isoformat(), 'authenticated': False}
    start = time.monotonic()
    try:
        headers = {**HEADERS, **({'Range': 'bytes=0-65535'} if kind == 'gzip_prefix' else {})}
        with urlopen(Request(url, headers=headers, method=method), timeout=20) as response:
            result['http_status'] = response.status
            result['final_url'] = response.url
            result['headers'] = {key: value for key, value in response.headers.items() if key.lower() in {
                'content-type', 'content-length', 'content-range', 'last-modified', 'etag', 'accept-ranges',
                'retry-after', 'x-ratelimit-limit', 'x-ratelimit-remaining', 'x-ratelimit-reset',
                'x-ratelimit-credits-used', 'x-rate-limit-limit', 'x-rate-limit-interval', 'x-concurrency-limit', 'x-api-pool'}}
            if method == 'HEAD':
                result['semantic_status'] = 'headers_only_not_bulk_verified'
            else:
                # 即使源站忽略Range返回200，也只读取64KiB，避免意外全量下载。
                body = response.read(65536 if kind == 'gzip_prefix' else MAX_BODY + 1)
                result['bytes_read'] = len(body)
                result['body_sha256'] = hashlib.sha256(body).hexdigest()
                result.update({'semantic_status': 'body_exceeds_probe_limit'} if len(body) > MAX_BODY else
                              inspect_payload(kind, body, response.headers.get('Content-Type', '')))
    except HTTPError as error:
        result.update(http_status=error.code, semantic_status='http_error')
        if error.headers.get('Retry-After'):
            result['retry_after'] = error.headers['Retry-After']
    except (URLError, TimeoutError, OSError) as error:
        result.update(semantic_status='network_error', error_type=type(error).__name__)
    except (ValueError, KeyError, TypeError, ET.ParseError, zlib.error) as error:
        result.update(semantic_status='invalid_payload', error_type=type(error).__name__)
    finally:
        # arXiv的Atom和OAI共用节流组；不同主机不能借此并行绕过来源限制。
        last_request[group] = time.monotonic()
        result['elapsed_seconds'] = round(time.monotonic() - start, 3)
    return result


def main():
    """输出一次观测报告；目标已存在时拒绝覆盖，以保留检查历史。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--only', nargs='+', choices=[probe[0] for probe in planned_probes()])
    args = parser.parse_args()
    if args.output.exists():
        parser.error('输出已存在，请为本次检查指定新文件')
    report = {'scope': 'single_low_volume_observation_not_uptime_or_coverage_benchmark',
              'started_at': datetime.now(timezone.utc).isoformat(), 'anonymous_only': True, 'probes': []}
    last_request = {}
    for probe in planned_probes():
        if args.only and probe[0] not in args.only:
            continue
        result = run_probe(*probe, last_request)
        report['probes'].append(result)
        print(result['probe'] + ': HTTP ' + str(result.get('http_status', '-')) + ' / ' + result['semantic_status'], flush=True)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        # 每次成功或失败都写观测，网络中断也保留已完成部分。
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    report['finished_at'] = datetime.now(timezone.utc).isoformat()
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
