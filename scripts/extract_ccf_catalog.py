"""从CCF官方PDF提取场所事实表；依赖pdfplumber与pypdf，仅用于目录维护。"""
import argparse
import hashlib
import json
import re
from datetime import date
from pathlib import Path

AREAS = {
    "计算机体系结构/并行与分布计算/存储系统", "计算机网络", "网络与信息安全",
    "软件工程/系统软件/程序设计语言", "数据库/数据挖掘/内容检索", "计算机科学理论",
    "计算机图形学与多媒体", "人工智能", "人机交互与普适计算", "交叉/综合/新兴",
}
OFFICIAL_PAGE = "https://www.ccf.org.cn/Academic_Evaluation/By_category/"
OFFICIAL_PDF = "https://www.ccf.org.cn/ccf/contentcore/resource/download?ID=112CF3BF7E1140ACEB271ADAED12A67ADFABB8FF099E40C2759502A85C8A281F"


def extract(pdf_path, output):
    """提取并检查681项、领域、分类和连续序号；任何结构偏差直接失败，不能静默入库。"""
    import pdfplumber
    from pypdf import PdfReader

    pdf_path = Path(pdf_path)
    reader = PdfReader(pdf_path)
    field = kind = rank = None
    entries, serials = [], {}
    with pdfplumber.open(pdf_path) as pdf:
        for page_number, page in enumerate(pdf.pages, 1):
            text = reader.pages[page_number - 1].extract_text()
            heading = re.search("中国计算机学会推荐国际学术(期刊|会议)(?!和)", text)
            if heading:
                kind = {"期刊": "journal", "会议": "conference"}[heading.group(1)]
                # 正式PDF混用中文和ASCII括号，且含“原刊名”脚注；只从十个已知领域识别标题。
                candidates = {re.sub(r"\s+", "", item)
                              for item in re.findall(r"[（(]([^（）()]+)[）)]", text)}
                areas = candidates & AREAS
                if len(areas) != 1:
                    raise ValueError(f"第{page_number}页领域标题无法唯一识别")
                field = areas.pop()
            category = re.search(r"[一二三]、\s*([ABC])\s*类", text)
            if category:
                rank = category.group(1)
            for table in page.extract_tables({"text_x_tolerance": 1}):
                for row in table:
                    if not row or not str(row[0] or "").strip().isdigit():
                        continue
                    if len(row) != 5 or not all((field, kind, rank)):
                        raise ValueError(f"第{page_number}页表格结构不符合约定")
                    number = int(row[0])
                    group = (field, kind, rank)
                    if number != serials.get(group, 0) + 1:
                        raise ValueError(f"第{page_number}页序号不连续：{group}")
                    serials[group] = number
                    entries.append({
                        "entry_id": f"ccf2026:{len(entries) + 1}",
                        "name": " ".join((row[2] or "").split()),
                        "abbr": " ".join((row[1] or "").split()),
                        "rank": rank, "field": field, "kind": kind, "source_page": page_number,
                        "venue_url": re.sub(r"\s+", "", row[4] or ""),
                    })
    if len(entries) != 681 or {entry["field"] for entry in entries} != AREAS:
        raise ValueError("正式第七版条目数或十领域覆盖检查未通过")
    catalog = {
        "edition": "CCF2026-v7-20260409", "official_page": OFFICIAL_PAGE,
        "official_pdf": OFFICIAL_PDF, "retrieved_on": date.today().isoformat(),
        "pdf_sha256": hashlib.sha256(pdf_path.read_bytes()).hexdigest(),
        "entries_count": len(entries), "entries": entries,
        "notice": "场所推荐级别；当前版回溯标注，不代表论文发表当年的评级或单篇质量",
    }
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已提取{len(entries)}项、{len(AREAS)}个领域、{len(serials)}个分类分组")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf")
    parser.add_argument("output")
    args = parser.parse_args()
    extract(args.pdf, args.output)
