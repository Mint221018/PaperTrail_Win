"""Scaled paper maps over the frozen members of a public analysis release."""

from collections import Counter
from functools import lru_cache
import json
import re
from threading import Lock

from .admin_store import effective_view
from .collection_service import integer
from .monthly_hotspots import MonthlyHotspots, window
from .topic_service import TopicService

DEFAULT_LIMIT = 2000
MAX_LIMIT = 5000
MIN_TOPIC_SHARE = 8
MAX_TERMS = 600
TOKEN = re.compile(r"[a-z][a-z0-9-]{2,}|[\u4e00-\u9fff]{2,}")
STOP = frozenset(
    "the and for from with using are this that those these our have has was were "
    "also not which can such between during their based study results paper "
    "show work new used use more than proposed".split()
)
projection_lock = Lock()


def allocate_topics(populations, limit):
    """Reserve room for smaller topics, then allocate the rest proportionally."""
    active = {topic: size for topic, size in populations.items() if size > 0}
    total = sum(active.values())
    if total <= limit:
        return active
    if limit < len(active):
        return {topic: 1 for topic in sorted(active, key=lambda t: (-active[t], t))[:limit]}
    minimum = min(MIN_TOPIC_SHARE, limit // len(active))
    quotas = {topic: min(size, minimum) for topic, size in active.items()}
    remaining = limit - sum(quotas.values())
    capacity = total - sum(quotas.values())
    remainders = {}
    for topic, size in active.items():
        extra, remainder = divmod(remaining * (size - quotas[topic]), capacity)
        quotas[topic] += extra
        remainders[topic] = remainder
    spare = limit - sum(quotas.values())
    by_remainder = sorted(active, key=lambda topic: (-remainders[topic], topic))
    for topic in by_remainder[:spare]:
        quotas[topic] += 1
    return quotas


def sample_positions(population, count):
    """Take the midpoint of each equal-sized section of the frozen member order."""
    return [(2 * index + 1) * population // (2 * count) for index in range(count)]


@lru_cache(maxsize=2)
def _project(documents):
    """Project normalized TF-IDF with a seeded, low-rank SVD sketch."""
    import numpy as np

    counters = [
        Counter(term for term in TOKEN.findall(text.lower()) if term not in STOP)
        for text in documents
    ]
    frequency = Counter(term for counter in counters for term in counter)
    size = len(counters)
    terms = [term for term, count in frequency.most_common(MAX_TERMS) if count > 1]
    if size < 2 or not terms:
        return (), ()
    columns = {term: index for index, term in enumerate(terms)}
    matrix = np.zeros((size, len(terms)), dtype=np.float32)
    weights = {term: 1 + np.log((1 + size) / (1 + frequency[term])) for term in terms}
    for row, counter in enumerate(counters):
        for term, count in counter.items():
            if term in columns:
                matrix[row, columns[term]] = (1 + np.log(count)) * weights[term]
    norms = np.linalg.norm(matrix, axis=1)
    matrix /= np.where(norms > 0, norms, 1)[:, None]
    matrix -= matrix.mean(axis=0)
    energy = float(np.sum(matrix ** 2))
    if not energy:
        return (), ()

    random = np.random.default_rng(0)
    sketch_size = min(size, len(terms), 16)
    sketch = matrix @ random.standard_normal((len(terms), sketch_size), dtype=np.float32)
    q = np.linalg.qr(sketch, mode="reduced")[0]
    for _ in range(2):
        right = np.linalg.qr(matrix.T @ q, mode="reduced")[0]
        q = np.linalg.qr(matrix @ right, mode="reduced")[0]
    _, scale, vectors = np.linalg.svd(q.T @ matrix, full_matrices=False)
    tolerance = scale[0] * max(matrix.shape) * np.finfo(np.float32).eps
    dimensions = min(3, int(np.count_nonzero(scale > tolerance)))
    coords = matrix @ vectors[:dimensions].T
    for index in range(dimensions):
        column = coords[:, index]
        if column[np.argmax(np.abs(column))] < 0:
            column *= -1
    explained = tuple(round(float(value) / energy, 6) for value in np.sum(coords ** 2, axis=0))
    return tuple(tuple(round(float(value), 5) for value in row) for row in coords), explained


def project(documents):
    """Serialize map computation so concurrent requests share the cached results."""
    with projection_lock:
        return _project(documents)


def populations_for(topics, job, reading_window, monthly_report=None):
    if monthly_report is not None:
        first, last = reading_window
        return dict(topic_counts_in_window(monthly_report["groups"], "month", first, last))
    if not reading_window:
        return {row["topic_no"]: row["member_count"] for row in topics.repository.topics(job["id"])}
    first, last = reading_window
    groups = json.loads(job["report"] or "{}").get("annual", {}).get("groups", [])
    return dict(topic_counts_in_window(groups, "year", first, last))


def topic_counts_in_window(groups, field, first, last):
    counts = Counter()
    for row in groups:
        if first <= row[field] <= last:
            counts[row["topic_no"]] += row["count"]
    return counts


def sample_rows(database, topics, job, topic, reading_window, published_run, population, quota):
    """Choose member IDs first. Read title and abstract only for sampled rows."""
    if published_run:
        first, last = reading_window
        source = (
            " FROM monthly_inputs i WHERE i.run_id=? AND i.topic_no=? AND i.excluded=0 "
            "AND i.month BETWEEN ? AND ?"
        )
        args = (published_run, topic, first, last)
        member, order = "i.paper_id", "i.month,i.paper_id"
    else:
        table, where, args = topics.repository.member_scope(job["id"], topic, reading_window)
        source, member, order = table + where, "m.paper_id", "m.position,m.paper_id"

    prefix = ""
    if quota >= population:
        selection = "SELECT " + member + source + " ORDER BY " + order + " LIMIT ?"
        args = (*args, quota)
    else:
        positions = json.dumps(sample_positions(population, quota))
        if not published_run and not reading_window:
            # Full releases have contiguous per-topic positions and a matching index.
            selection = (
                "SELECT " + member + source + " AND m.position IN (SELECT value FROM json_each(?))"
            )
        else:
            prefix = (
                "ordered AS (SELECT " + member + " AS paper_id, "
                "ROW_NUMBER() OVER (ORDER BY " + order + ")-1 AS position" + source + "), "
            )
            selection = "SELECT paper_id FROM ordered WHERE position IN (SELECT value FROM json_each(?))"
        args = (*args, positions)
    return database.execute(
        "WITH " + prefix + "sample AS MATERIALIZED (" + selection + ") "
        "SELECT p.paper_id,p.title,substr(p.abstract,1,1100) AS abstract "
        "FROM sample s JOIN " + effective_view(database) + " p ON p.paper_id=s.paper_id ORDER BY p.paper_id",
        args,
    ).fetchall()


def paper_landscape(database, user, query):
    """Return at most 5000 plotted members and the effective projection rank."""
    limit = integer(query.get("limit", DEFAULT_LIMIT), "地图样本上限")
    if limit > MAX_LIMIT:
        raise ValueError("单张论文地图最多显示5000篇")
    topics = TopicService(database, user)
    published_run = None
    monthly_report = None
    if query.get("stats_run"):
        series, job, run, monthly_report = MonthlyHotspots(database, user).public_run(query)
        first, last, _, _ = window(query.get("month_to"), query.get("months", 1))
        months = monthly_report["months"]
        if not months or first < months[0]["month"] or last > months[-1]["month"]:
            raise ValueError("月份超出统计范围")
        display_window = reading_window = (first, last)
        published_run = run["id"]
    else:
        series, job = topics.public_job(query.get("series"), query.get("release"))
        display_window, reading_window = topics.member_window(job, query)
    populations = populations_for(topics, job, reading_window, monthly_report)
    quotas = allocate_topics(populations, limit)
    points, documents = [], []
    for topic, quota in sorted(quotas.items()):
        for row in sample_rows(database, topics, job, topic, reading_window, published_run, populations[topic], quota):
            title = row["title"]
            documents.append((title[:400] + " ") * 2 + (row["abstract"] or ""))
            points.append(dict(paper_id=row["paper_id"], title=title, topic_no=topic))
    base = dict(
        series_id=series["id"], release=job["id"], stats_run=published_run, window=display_window,
        population_size=sum(populations.values()), sample_size=len(points), limit=limit,
    )
    coordinates, explained = project(tuple(documents))
    if not explained:
        return dict(**base, items=[], dimensions=0, explained_variance=[],
                    reason="当前窗口的样本文本不足以生成可区分的地图。")
    for point, values in zip(points, coordinates):
        point.update(zip(("x", "y", "z"), (*values, 0, 0)))
    return dict(**base, items=points, dimensions=len(explained), explained_variance=explained)
