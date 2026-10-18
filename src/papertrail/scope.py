"""可复现的试点收录方案；它定义样本边界，不代表整个人工智能领域。"""
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path


@dataclass(frozen=True)
class SamplingPlan:
    """只保存非敏感采集参数，配置变化产生新的批次目录。"""
    version: str
    start_year: int
    cutoff: str
    queries: tuple[str, ...]
    per_query_per_year: int
    field_id: int
    subfield_id: int
    sort: str

    @classmethod
    def load(cls, path):
        """读取并校验JSON配置；无效范围或未知字段抛出ValueError。"""
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        expected = set(cls.__dataclass_fields__)
        if set(data) != expected:
            raise ValueError("采样配置字段不完整或含未知字段")
        if not isinstance(data["queries"], list):
            raise ValueError("queries必须是数组")
        integer_fields = ["start_year", "per_query_per_year", "field_id", "subfield_id"]
        if any(type(data[key]) is not int for key in integer_fields):
            raise ValueError("年份、配额和分类标识必须为整数")
        end = date.fromisoformat(data["cutoff"])
        if not 2020 <= data["start_year"] <= end.year or end > date.today():
            raise ValueError("日期范围无效或截止日期晚于今天")
        if not 1 <= data["per_query_per_year"] <= 100:
            raise ValueError("试点每组配额应为1—100，扩大采集另行规划")
        if data["field_id"] != 17 or data["subfield_id"] != 1702:
            raise ValueError("本试点限定计算机科学field17的人工智能subfield1702")
        if data["sort"] != "publication_date:desc,display_name:asc":
            raise ValueError("本轮仅支持明确的日期与标题排序")
        if not isinstance(data["version"], str) or not data["version"].strip():
            raise ValueError("需要规则版本")
        if not data["queries"] or any(not isinstance(q, str) or not q.strip() for q in data["queries"]):
            raise ValueError("检索词不能为空")
        if len(set(data["queries"])) != len(data["queries"]):
            raise ValueError("检索词不能重复")
        data["queries"] = tuple(data["queries"])
        return cls(**data)

    def strata(self):
        """每年每检索词形成一个分组；当前年只采到截止日。"""
        end = date.fromisoformat(self.cutoff)
        for year in range(self.start_year, end.year + 1):
            until = min(date(year, 12, 31), end).isoformat()
            for query in self.queries:
                yield year, query, until
