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


def list_issues(session, max_pages=2):
    issues, seen = [], set()
    for page in range(1, max_pages + 1):
        r = session.get(
            LIST,
            params={"cntsDivCd": "NAMGZN", "pdfClsCd": "CPR", "menuNo": "601019", "pageIndex": page, "pdfSj": "재산"},
            timeout=60,
        )
        r.raise_for_status()
        added = 0
        for row in re.findall(r"<tr>.*?</tr>", r.text, re.S):
            title = re.search(r'class="board_subject100"[^>]*>\s*(.*?)\s*</a>', row, re.S)
            down = re.search(r'href="(/portal/cmmn/file/fileDown\.do\?atchFileId=[0-9a-f]+&amp;fileSn=\d+)"', row)
            date = re.search(r'<td title="(\d{4}-\d{2}-\d{2})"', row)
            if title and down and date:
                clean_title = html.unescape(title.group(1)).strip()
                url = BASE + html.unescape(down.group(1))
                kind = classify_issue(clean_title)
                if not kind or clean_title in seen:
                    continue
                seen.add(clean_title)
                issues.append({"title": clean_title, "date": date.group(1), "url": url, "kind": kind})
                added += 1
        if added == 0:
            break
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

    all_issues = list_issues(s, max_pages=2)
    regulars = [i for i in all_issues if i["kind"] == "regular"]
    if not regulars:
        print("국회공보 정기재산공개 목록을 찾지 못함", file=sys.stderr)
        return
    latest_regular = max(regulars, key=lambda i: i["date"])
    occasionals = sorted(
        (i for i in all_issues if i["kind"] == "occasional" and i["date"] >= latest_regular["date"]),
        key=lambda i: i["date"],
        reverse=True,
    )[:MAX_OCCASIONAL]

    targets = [latest_regular, *occasionals]
    saved = 0
    for issue in targets:
        if issue["title"] in have:
            continue
        r = s.get(issue["url"], timeout=120)
        r.raise_for_status()
        if not r.content.startswith(b"%PDF"):
            raise RuntimeError(f"PDF가 아님: {issue['url']}")
        name = issue_filename(issue)
        (OUT / name).write_bytes(r.content)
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

    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1))
    if saved == 0:
        print(f"새 재산공개 호 없음 (최신 정기: {latest_regular['title']})", file=sys.stderr)


if __name__ == "__main__":
    main()
