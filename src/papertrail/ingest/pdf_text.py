"""隔离执行单篇PDF解析；只提取文本，不把PDF时间或内容变化当作论文版本。"""
import json
import sys
from pathlib import Path
from pypdf import PdfReader


def clean_pdf_text(value):
    """PDF字体映射可能产生孤立代理字符；替换无法编码的字符，原始PDF始终保留。"""
    return value.encode("utf-8", errors="replace").decode("utf-8")


def extract(pdf_path, text_path):
    """验证页数并提取各页文本；输出UTF-8文本和页数/字符数，损坏PDF抛出异常。"""
    reader = PdfReader(pdf_path)
    if reader.is_encrypted or not 0 < len(reader.pages) <= 500:
        raise ValueError("加密或页数超出本轮解析限制")
    path = Path(text_path)
    temporary = path.with_suffix(".txt.partial")
    characters = 0
    try:
        with temporary.open("w", encoding="utf-8") as target:
            for page in reader.pages:
                value = clean_pdf_text(page.extract_text() or "")
                characters += len(value)
                target.write(value + "\n\f\n")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return {"pages": len(reader.pages), "text_characters": characters}


if __name__ == "__main__":
    print(json.dumps(extract(sys.argv[1], sys.argv[2])))
