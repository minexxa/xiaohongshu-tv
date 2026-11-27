#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
小红书 TV 数据源验证脚本 (2026 实测版)

链路（2026 实测可用，免签名/免Cookie/免登录）：
  1. GET https://www.xiaohongshu.com/explore
     Header 必须带 Accept-Language: zh-CN  ← 关键！否则 SSR 返回空 feed
     → window.__INITIAL_STATE__ 的 feed.feeds[] (id/xsecToken/noteCard)
  2. GET /explore/{id}?xsec_token=...&xsec_source=pc_feed
     → note.noteDetailMap[].note.video.media.stream.h264[].masterUrl
     → 直链 video/mp4, 支持 Range

注意：SSR JSON 含 undefined/NaN，需替换为 null 才能解析。

用法：
  python3 xhs_probe.py feed [--json out.json]
  python3 xhs_probe.py detail <note_id> [xsec_token]
  python3 xhs_probe.py probe-url <url>
"""
import argparse
import json
import re
import requests

BASE = "https://www.xiaohongshu.com"
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"),
    "Accept-Language": "zh-CN,zh;q=0.9",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}
STATE_RE = re.compile(r"window\.__INITIAL_STATE__=(\{.*?\})</script>", re.S)


def parse_state(html):
    m = STATE_RE.search(html)
    if not m:
        return None
    raw = re.sub(r"\bundefined\b", "null", m.group(1))
    raw = re.sub(r"\bNaN\b", "null", raw)
    try:
        return json.loads(raw)
    except Exception:
        return None


def get_feed():
    html = requests.get(f"{BASE}/explore", headers=HEADERS, timeout=20).text
    state = parse_state(html)
    if not state:
        raise RuntimeError("SSR 数据缺失")
    feeds = ((state.get("feed") or {}).get("feeds")) or []
    out = []
    for f in feeds:
        card = f.get("noteCard") or {}
        out.append({
            "id": f.get("id"),
            "xsec_token": f.get("xsecToken") or "",
            "title": card.get("displayTitle") or card.get("title") or "",
            "author": (card.get("user") or {}).get("nickname") or "",
            "type": card.get("type"),
            "cover": ((card.get("cover") or {}).get("urlInfo") or {}).get("url"),
        })
    return out


def get_detail(note_id, xsec_token=""):
    url = f"{BASE}/explore/{note_id}"
    if xsec_token:
        url += f"?xsec_token={xsec_token}&xsec_source=pc_feed"
    html = requests.get(url, headers=HEADERS, timeout=20).text
    state = parse_state(html)
    if not state:
        return None
    ndm = ((state.get("note") or {}).get("noteDetailMap")) or {}
    if not ndm:
        return None
    note = list(ndm.values())[0].get("note") or {}
    video = note.get("video") or {}
    stream = ((video.get("media") or {}).get("stream")) or {}
    for codec in ("h264", "av1", "h265", "h266"):
        tracks = stream.get(codec) or []
        if tracks:
            t = tracks[0]
            return {
                "title": note.get("title") or note.get("desc") or "",
                "type": note.get("type"),
                "codec": codec,
                "width": t.get("width"), "height": t.get("height"),
                "duration_ms": t.get("duration"),
                "master_url": t.get("masterUrl"),
                "backup_urls": t.get("backupUrls") or [],
            }
    return None


def main():
    ap = argparse.ArgumentParser(description="小红书 TV 数据源验证")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p1 = sub.add_parser("feed", help="获取推荐流")
    p1.add_argument("--json", help="输出到 JSON")
    p2 = sub.add_parser("detail", help="获取视频详情直链")
    p2.add_argument("note_id")
    p2.add_argument("xsec_token", nargs="?", default="")
    p3 = sub.add_parser("probe-url", help="测试直链可播性")
    p3.add_argument("url")
    args = ap.parse_args()

    if args.cmd == "feed":
        items = get_feed()
        videos = [x for x in items if x["type"] == "video"]
        print(f"推荐流 {len(items)} 条，其中视频 {len(videos)} 条\n")
        for i, x in enumerate(videos[:10], 1):
            print(f"[{i}] {x['title'][:40]}")
            print(f"    id={x['id']} xsec={x['xsec_token'][:24]} 作者={x['author']}")
        if args.json:
            with open(args.json, "w", encoding="utf-8") as f:
                json.dump(items, f, ensure_ascii=False, indent=2)
            print(f"\n已写入 {args.json}")
    elif args.cmd == "detail":
        d = get_detail(args.note_id, args.xsec_token)
        if d:
            print(json.dumps(d, ensure_ascii=False, indent=2))
        else:
            print("无视频详情")
    elif args.cmd == "probe-url":
        r = requests.get(args.url, headers={**HEADERS, "Range": "bytes=0-1023"},
                         stream=True, timeout=15)
        print(f"status={r.status_code} content-type={r.headers.get('content-type')} "
              f"accept-ranges={r.headers.get('accept-ranges')}")
        r.close()


if __name__ == "__main__":
    main()
