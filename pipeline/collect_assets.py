"""국회공보 정기·수시 재산공개 PDF 수집 → data/raw/assets/

국회 홈페이지 '국회공보' 목록에서 제목에 '재산'이 들어간 호를 찾아,
가장 최근 정기재산공개 호와 그 이후 발행된 수시재산공개 호(최대 12건)를 내려받는다.
국회공보는 국회공직자윤리위원회가 공직자윤리법 제10조에 따라 공개하는 공고다(국회사무처 저작물, 자유이용).
"""
import hashlib
import html
import json
import re
import sys
from datetime import datetime, timezone, timedelta

import requests

from common import RAW, ROOT
from source_status import atomic_bytes, check_source

KST = timezone(timedelta(hours=9))
OUT = RAW / "assets"
BASE = "https://www.assembly.go.kr"
LIST = BASE + "/portal/cnts/cntsNamgzn/gongbo.do"
MAX_OCCASIONAL = 12


def classify_issue(title):
    text = (title or "").strip()
    if "정기재산공개" in text or ("정기" in text and "재산" in text and "공개" in text):
        return "regular"
    if "수시재산공개" in text or ("수시" in text and "재산" in text and "공개" in text):
        return "occasional"
    return None


def list_issues(session, page=1, title="재산"):
    r = session.get(
        LIST,
        params={"cntsDivCd": "NAMGZN", "pdfClsCd": "CPR", "menuNo": "601019", "pageIndex": page, "pdfSj": title},
        timeout=60,
    )
    r.raise_for_status()
    issues = []
    for row in re.findall(r"<tr>.*?</tr>", r.text, re.S):
        subj = re.search(r'class="board_subject100"[^>]*>\s*(.*?)\s*</a>', row, re.S)
        down = re.search(r'href="(/portal/cmmn/file/fileDown\.do\?atchFileId=[0-9a-f]+&amp;fileSn=\d+)"', row)
        date = re.search(r'<td title="(\d{4}-\d{2}-\d{2})"', row)
        if subj and down and date:
            issues.append({
                "title": html.unescape(subj.group(1)).strip(),
                "date": date.group(1),
                "url": BASE + html.unescape(down.group(1)),
            })
    return issues


def issue_filename(issue):
    no = re.search(r"제(\d{4}-\d+)호", issue["title"])
    if no:
        return f"gongbo_{no.group(1)}.pdf"
    slug = hashlib.sha256(issue["url"].encode()).hexdigest()[:10]
    return f"gongbo_{issue['date']}_{slug}.pdf"


def main():
    s = requests.Session()
    s.headers["User-Agent"] = "Mozilla/5.0 (Macintosh) robinhood-collector"
    OUT.mkdir(parents=True, exist_ok=True)
    manifest_path = OUT / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else []
    for entry in manifest:
        entry.setdefault("kind", classify_issue(entry.get("title")) or "regular")
    have = {m["title"] for m in manifest}

    all_issues, seen = [], set()
    for page in (1, 2):
        batch = list_issues(s, page=page)
        if not batch:
            break
        for item in batch:
            kind = classify_issue(item["title"])
            if kind and item["title"] not in seen:
                seen.add(item["title"])
                all_issues.append({**item, "kind": kind})

    regulars = [i for i in all_issues if i["kind"] == "regular"]
    if not regulars:
        raise ValueError("국회공보 정기재산공개 목록 없음")
    latest_regular = max(regulars, key=lambda i: i["date"])
    occasionals = sorted(
        (i for i in all_issues if i["kind"] == "occasional" and i["date"] >= latest_regular["date"]),
        key=lambda i: i["date"],
        reverse=True,
    )[:MAX_OCCASIONAL]

    saved = 0
    for issue in [latest_regular, *occasionals]:
        if issue["title"] in have:
            continue
        r = s.get(issue["url"], timeout=120)
        r.raise_for_status()
        if not r.content.startswith(b"%PDF"):
            raise RuntimeError(f"PDF가 아님: {issue['url']}")
        name = issue_filename(issue)
        atomic_bytes(OUT / name, r.content)
        manifest.append({
            **issue,
            "file": name,
            "sha256": hashlib.sha256(r.content).hexdigest(),
            "bytes": len(r.content),
            "fetched_at": datetime.now(KST).isoformat(timespec="seconds"),
            "list_page": LIST + "?cntsDivCd=NAMGZN&pdfClsCd=CPR&menuNo=601019",
        })
        have.add(issue["title"])
        saved += 1
        print(f"saved {name} ({issue['kind']}, {len(r.content) / 1e6:.1f} MB) to {OUT.relative_to(ROOT)}", file=sys.stderr)

    atomic_bytes(manifest_path, json.dumps(manifest, ensure_ascii=False, indent=1).encode())
    if saved == 0:
        print(f"이미 받음: {latest_regular['title']}", file=sys.stderr)


if __name__ == "__main__":
    check_source("assets", main)
