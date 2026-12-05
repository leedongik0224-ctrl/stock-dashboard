import os
import sys
import json
import time
import re
import urllib.parse
import datetime
import subprocess
import webbrowser
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed

# ==============================================================================
# 0. 작업 경로 및 한국시간(KST) 설정
# ==============================================================================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE_DIR)
KST = datetime.timezone(datetime.timedelta(hours=9))
IS_CLOUD = os.getenv("GITHUB_ACTIONS", "").lower() == "true"

# ==============================================================================
# 1. 필수 패키지 자동 점검 (로컬 실행 시)
# ==============================================================================
REQUIRED_PACKAGES = [
    ("yaml", "pyyaml"),
    ("requests", "requests"),
    ("pydantic", "pydantic"),
    ("isodate", "isodate"),
    ("googleapiclient", "google-api-python-client"),
    ("youtube_transcript_api", "youtube-transcript-api"),
    ("google.genai", "google-genai"),
]

if not IS_CLOUD:
    missing = []
    for mod_name, pip_name in REQUIRED_PACKAGES:
        try:
            __import__(mod_name)
        except ImportError:
            missing.append(pip_name)
    if missing:
        print(f"[자동 설치] 필수 라이브러리({', '.join(missing)})를 설치합니다...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", *missing])

import yaml
import requests
import isodate
from typing import List, Literal
from pydantic import BaseModel, Field
from googleapiclient.discovery import build
from youtube_transcript_api import YouTubeTranscriptApi
from google import genai
from google.genai import types

# ==============================================================================
# 2. 전문가 10인 설정
# ==============================================================================
DEFAULT_CONFIG = {
    "api_keys": {
        "youtube_api_key": "",
        "gemini_api_key": "",
    },
    "general": {
        "lookback_days": 90,
        "videos_per_expert": 5,
        "min_duration_seconds": 360,
        "cache_dir": "cache_v3",
        "output_json": "data.json",
        "output_html": "dashboard.html",
    },
    "gemini": {
        "model": "gemini-3-flash-preview",
    },
    "youtube_filter": {
        "exclude_keywords": [
            "#shorts", "#쇼츠", "Shorts", "유료광고", "협찬",
            "맛집", "아프리카", "여행", "먹방", "골프", "연예", "드라마", "역사",
        ],
    },
    "experts": [
        {
            "name": "이선엽",
            "title_must_include": ["이선엽"],
            "own_channels": [],
            "group": "낙관론",
            "expected_bias": "긍정",
            "affiliation": "AFW파트너스 대표",
            "search_keywords": ["이선엽 대표", "이선엽 증시"],
        },
        {
            "name": "문홍철",
            "title_must_include": ["문홍철"],
            "own_channels": [],
            "group": "낙관론",
            "expected_bias": "긍정",
            "affiliation": "DB증권 연구위원 (파트장)",
            "search_keywords": ["문홍철 연구위원", "문홍철 금리"],
        },
        {
            "name": "박병창",
            "title_must_include": ["박병창"],
            "own_channels": [],
            "group": "중간론자",
            "expected_bias": "중립",
            "affiliation": "MP파트너스 대표",
            "search_keywords": ["박병창 대표", "박병창 시황"],
        },
        {
            "name": "김장열",
            "title_must_include": ["김장열"],
            "own_channels": [],
            "group": "중간론자",
            "expected_bias": "중립",
            "affiliation": "상상인증권 상무",
            "search_keywords": ["김장열 상무", "김장열 증시"],
        },
        {
            "name": "장우진",
            "title_must_include": ["장우진", "범송공자", "금시공"],
            "own_channels": ["범송공자"],
            "group": "신중론자",
            "expected_bias": "부정",
            "affiliation": "금시공 대표 ('범송공자 장우진' 채널 운영)",
            "search_keywords": ["범송공자 장우진", "범송공자"],
        },
        {
            "name": "김학균",
            "title_must_include": ["김학균"],
            "own_channels": [],
            "group": "신중론자",
            "expected_bias": "부정",
            "affiliation": "신영증권 리서치센터장",
            "search_keywords": ["김학균 센터장", "김학균 증시"],
        },
        {
            "name": "이지환",
            "title_must_include": ["이지환"],
            "own_channels": [],
            "group": "신중론자",
            "expected_bias": "부정",
            "affiliation": "오로라투자자문 대표",
            "search_keywords": ["이지환 대표", "오로라투자자문 이지환"],
        },
        {
            "name": "오건영",
            "title_must_include": ["오건영"],
            "own_channels": [],
            "group": "거시경제",
            "expected_bias": "중립",
            "affiliation": "신한은행 WM추진부 팀장",
            "search_keywords": ["오건영 팀장", "오건영 금리"],
        },
        {
            "name": "윤지호",
            "title_must_include": ["윤지호"],
            "own_channels": ["윤지호"],
            "group": "거시경제",
            "expected_bias": "중립",
            "affiliation": "경제평론가",
            "search_keywords": ["윤지호 평론가", "윤지호 증시"],
        },
        {
            "name": "이은택",
            "title_must_include": ["이은택"],
            "own_channels": [],
            "group": "거시경제",
            "expected_bias": "중립",
            "affiliation": "KB증권 주식전략팀장",
            "search_keywords": ["이은택 팀장", "KB증권 이은택"],
        },
    ],
}


def load_or_init_config() -> dict:
    cfg_path = os.path.join(BASE_DIR, "config.yaml")
    loaded = {}
    if os.path.exists(cfg_path):
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                loaded = yaml.safe_load(f) or {}
        except Exception:
            loaded = {}

    merged = {
        "api_keys": {**DEFAULT_CONFIG["api_keys"], **loaded.get("api_keys", {})},
        "general": {**DEFAULT_CONFIG["general"], **loaded.get("general", {})},
        "gemini": {**DEFAULT_CONFIG["gemini"], **loaded.get("gemini", {})},
        "youtube_filter": DEFAULT_CONFIG["youtube_filter"],
        "experts": DEFAULT_CONFIG["experts"],
    }
    merged["general"]["cache_dir"] = "cache_v3"
    os.makedirs(merged["general"]["cache_dir"], exist_ok=True)
    return merged


def resolve_api_keys(config: dict) -> tuple:
    gm_k = os.getenv("GEMINI_API_KEY", "").strip() or config.get("api_keys", {}).get("gemini_api_key", "").strip()
    yt_k = os.getenv("YOUTUBE_API_KEY", "").strip() or config.get("api_keys", {}).get("youtube_api_key", "").strip()

    if not gm_k or "여기에" in gm_k:
        if IS_CLOUD:
            raise RuntimeError("GitHub Secrets에 GEMINI_API_KEY가 등록되지 않았습니다.")
        gm_k = input("Gemini API 키를 붙여넣고 엔터를 누르세요: ").strip()
        config.setdefault("api_keys", {})["gemini_api_key"] = gm_k
        with open(os.path.join(BASE_DIR, "config.yaml"), "w", encoding="utf-8") as f:
            yaml.dump(config, f, allow_unicode=True, sort_keys=False)

    return gm_k, yt_k


# ==============================================================================
# 3. 원샷 통합 스키마
# ==============================================================================
class MarketStanceItem(BaseModel):
    stance: Literal["강한 긍정", "긍정", "중립", "부정", "강한 부정", "언급 없음"]
    one_line_summary: str
    timestamp: str = Field(description="발언 타임스탬프 MM:SS (없으면 00:00)")


class FactorWithTimestamp(BaseModel):
    point: str
    evidence: str
    timestamp: str = Field(description="발언 시점 MM:SS (없으면 00:00)")


class SummaryLineWithTimestamp(BaseModel):
    text: str
    timestamp: str = Field(description="발언 시점 MM:SS (없으면 00:00)")


class SectorStockMention(BaseModel):
    name: str = Field(description="섹터 또는 종목명 (예: 반도체, 조선, 삼성전자, 엔비디아)")
    category: Literal["섹터", "종목"]
    direction: Literal["긍정", "부정", "중립"]
    intensity: Literal["직접 추천", "긍정적 언급", "단순 언급", "부정적/경계"]
    reason: str
    timestamp: str = Field(description="발언 시점 MM:SS")


class SingleVideoExtracted(BaseModel):
    video_id: str
    core_summary_3lines: List[SummaryLineWithTimestamp]


class ExpertOneShotBatchSchema(BaseModel):
    current_kr_short_1_3m: MarketStanceItem
    current_kr_mid_6_12m: MarketStanceItem
    current_us_short_1_3m: MarketStanceItem
    current_us_mid_6_12m: MarketStanceItem
    headline_quote: str = Field(description="이 전문가의 현재 시장 뷰를 대표하는 핵심 한 줄 정의")
    stance_trajectory: str = Field(description="수집된 영상들에 걸친 시간순 견해 변화 흐름 요약")
    recent_shift: str = Field(description="가장 최근 영상에서 새롭게 강조하거나 달라진 포인트")
    key_signals_watched: List[str] = Field(description="주시하고 있는 핵심 지표/시그널 3~4개")
    defection_detected: bool = Field(description="원래 진영 성향과 최근 발언 톤이 반대로 바뀌었는지 여부")
    defection_explanation: str = Field(description="진영 이탈 시 구체적 설명, 아니면 '기존 성향 유지'")
    positive_factors: List[FactorWithTimestamp] = Field(description="최신 영상 기준 주요 긍정 논거 2~4개")
    negative_factors: List[FactorWithTimestamp] = Field(description="최신 영상 기준 주요 부정/리스크 논거 2~4개")
    sector_stock_mentions: List[SectorStockMention] = Field(description="언급한 주요 섹터 및 종목 리스트")
    per_video_summaries: List[SingleVideoExtracted] = Field(description="입력된 각 영상(video_id)별 핵심 3줄 요약")


class GroupSynthesisCard(BaseModel):
    group_name: Literal["낙관론", "중간론자", "신중론자", "거시경제"]
    one_line_verdict: str
    common_rationale: List[str]
    internal_nuance: str
    key_watch_factors: List[str]


class CoreKeywordItem(BaseModel):
    keyword: str
    importance_score: int
    context: str


class OverallSynthesisSchema(BaseModel):
    executive_headline: str
    group_syntheses: List[GroupSynthesisCard]
    top_keywords: List[CoreKeywordItem]
    strategic_insights: List[str]
    consensus_points: List[str]
    major_debates: List[str]


# ==============================================================================
# 4. 원샷 배치 엔진 (클라우드 최적화: YouTube API 우선 + 직접검색 백업 + Fail-Fast)
# ==============================================================================
class OneShotIntelligenceEngine:
    def __init__(self, gemini_key: str, yt_key: str, config: dict):
        self.config = config
        self.yt_key = yt_key
        self.yt_quota_exceeded = False
        self.failures = []
        self.cache_dir = config["general"].get("cache_dir", "cache_v3")
        self.client = genai.Client(api_key=gemini_key)
        self.model_candidates = ["gemini-3-flash-preview"]
        self.model_name = "gemini-3-flash-preview"
        self._detect_best_model()

    def _detect_best_model(self):
        preferred = ["gemini-3-flash-preview", "gemini-2.5-flash", "gemini-3.8-flash", "gemini-3.1-pro-preview"]
        discovered = []
        try:
            for m in self.client.models.list():
                clean = getattr(m, "name", "").replace("models/", "")
                if clean.startswith("gemini-") and not any(
                    skip in clean for skip in ["embedding", "imagen", "veo", "aqa", "1.0", "1.5", "2.0"]
                ):
                    discovered.append(clean)
        except Exception:
            pass

        merged = []
        for c in preferred + sorted(discovered, reverse=True):
            if c and c not in merged and (not discovered or c in discovered):
                merged.append(c)

        if merged:
            self.model_candidates = merged
            self.model_name = merged[0]
        print(f"⚡ [원샷 배치 엔진] 후보 모델: {', '.join(self.model_candidates[:4])}")

    def _call_gemini_fast(self, contents, schema):
        last_err = None
        for round_idx in range(3):
            for m_name in list(self.model_candidates):
                try:
                    resp = self.client.models.generate_content(
                        model=m_name,
                        contents=contents,
                        config=types.GenerateContentConfig(
                            response_mime_type="application/json",
                            response_schema=schema,
                            temperature=0.15,
                        ),
                    )
                    if self.model_candidates[0] != m_name:
                        self.model_candidates.remove(m_name)
                        self.model_candidates.insert(0, m_name)
                        print(f"   ✅ [최적 모델 고정] '{m_name}' 정상 확인 -> 이후 즉시 적용")
                    self.model_name = m_name
                    return json.loads(resp.text)
                except Exception as e:
                    last_err = e
                    err_str = str(e)
                    if "404" in err_str or "NOT_FOUND" in err_str or "no longer available" in err_str:
                        if m_name in self.model_candidates and len(self.model_candidates) > 1:
                            self.model_candidates.remove(m_name)
                        continue
                    is_transient = any(
                        code in err_str
                        for code in ["503", "UNAVAILABLE", "overloaded", "high demand", "429", "RESOURCE_EXHAUSTED", "500", "504", "INTERNAL"]
                    )
                    if is_transient:
                        if m_name in self.model_candidates and len(self.model_candidates) > 1:
                            self.model_candidates.remove(m_name)
                            self.model_candidates.append(m_name)
                        print(f"   🔄 [즉시 전환] '{m_name}' 혼잡 -> 다음 모델로 즉시 시도")
                        continue
                    raise e
            print(f"   ⏳ 모든 모델 일시 혼잡 -> 5초 후 재시도 ({round_idx + 1}/3)...")
            time.sleep(5)
        raise last_err

    @staticmethod
    def _parse_relative_date(rel_text: str) -> str:
        today = datetime.datetime.now(KST).date()
        if not rel_text:
            return today.strftime("%Y-%m-%d")
        m = re.search(r"(\d+)\s*(초|분|시간|일|주|개월|달|년|day|week|month|year)", rel_text, re.IGNORECASE)
        if not m:
            return today.strftime("%Y-%m-%d")
        val, unit = int(m.group(1)), m.group(2).lower()
        days = 0
        if unit in ("일", "day"):
            days = val
        elif unit in ("주", "week"):
            days = val * 7
        elif unit in ("개월", "달", "month"):
            days = val * 30
        elif unit in ("년", "year"):
            days = val * 365
        return (today - datetime.timedelta(days=days)).strftime("%Y-%m-%d")

    @staticmethod
    def _parse_length_text(len_str: str) -> int:
        parts = [int(p) for p in re.findall(r"\d+", len_str or "")]
        if len(parts) == 2:
            return parts[0] * 60 + parts[1]
        if len(parts) == 3:
            return parts[0] * 3600 + parts[1] * 60 + parts[2]
        return 0

    def _search_via_youtube_api(self, expert: dict) -> list:
        """클라우드 서버(GitHub Actions)에서 가장 안정적인 YouTube Data API v3 검색"""
        if not self.yt_key or "여기에" in self.yt_key or self.yt_quota_exceeded:
            return []

        lookback = self.config["general"].get("lookback_days", 90)
        pub_after = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=lookback)).strftime("%Y-%m-%dT%H:%M:%SZ")
        yt = build("youtube", "v3", developerKey=self.yt_key)
        c_ids, seen = [], set()

        for q in expert.get("search_keywords", [expert["name"]]):
            try:
                res = (
                    yt.search()
                    .list(
                        q=q, part="id,snippet", type="video", order="date",
                        publishedAfter=pub_after, maxResults=15, regionCode="KR", relevanceLanguage="ko"
                    )
                    .execute()
                )
                for it in res.get("items", []):
                    vid = it["id"].get("videoId")
                    if vid and vid not in seen:
                        seen.add(vid)
                        c_ids.append(vid)
            except Exception as e:
                err_str = str(e)
                if "quota" in err_str.lower() or "403" in err_str:
                    self.yt_quota_exceeded = True
                    print("   ⚠️ YouTube API 할당량 초과 -> 직접 검색으로 자동 전환")
                    return []
                self.failures.append(f"[{expert['name']}] YouTube API 검색 오류: {e}")

        if not c_ids:
            return []

        items_out = []
        for i in range(0, len(c_ids), 50):
            try:
                v_res = yt.videos().list(part="snippet,contentDetails", id=",".join(c_ids[i : i + 50])).execute()
                for it in v_res.get("items", []):
                    vid = it["id"]
                    sn, cd = it.get("snippet", {}), it.get("contentDetails", {})
                    try:
                        dur_sec = int(isodate.parse_duration(cd.get("duration", "PT0S")).total_seconds())
                    except Exception:
                        dur_sec = 0
                    items_out.append({
                        "video_id": vid,
                        "title": sn.get("title", ""),
                        "description": sn.get("description", "")[:3500],
                        "channel": sn.get("channelTitle", ""),
                        "published_at": sn.get("publishedAt", "")[:10],
                        "duration_sec": dur_sec,
                        "duration_min": round(dur_sec / 60.0, 1),
                        "url": f"https://www.youtube.com/watch?v={vid}",
                    })
            except Exception as e:
                self.failures.append(f"[{expert['name']}] 영상 상세 조회 오류: {e}")
        return items_out

    def _scrape_youtube_search_primary_only(self, query: str) -> list:
        encoded_q = urllib.parse.quote(query)
        url = f"https://www.youtube.com/results?search_query={encoded_q}"
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "Accept-Language": "ko-KR,ko;q=0.9",
        }
        r = requests.get(url, headers=headers, timeout=12)
        m = re.search(r"var ytInitialData\s*=\s*(\{.*?\});</script>", r.text, re.DOTALL)
        if not m:
            return []
        data = json.loads(m.group(1))
        videos = []

        sections = (
            data.get("contents", {})
            .get("twoColumnSearchResultsRenderer", {})
            .get("primaryContents", {})
            .get("sectionListRenderer", {})
            .get("contents", [])
        )
        for sec in sections:
            for item in sec.get("itemSectionRenderer", {}).get("contents", []):
                if "videoRenderer" not in item:
                    continue
                vr = item["videoRenderer"]
                vid = vr.get("videoId", "")
                title = "".join(x.get("text", "") for x in vr.get("title", {}).get("runs", []))
                ch_runs = vr.get("ownerText", {}).get("runs", []) or vr.get("longBylineText", {}).get("runs", [])
                channel = ch_runs[0].get("text", "") if ch_runs else "YouTube"
                dur_sec = self._parse_length_text(vr.get("lengthText", {}).get("simpleText", ""))
                pub_txt = vr.get("publishedTimeText", {}).get("simpleText", "")
                if "년 전" in pub_txt or "year" in pub_txt.lower():
                    continue
                pub_date = self._parse_relative_date(pub_txt)
                desc_parts = []
                for s in vr.get("detailedMetadataSnippets", []):
                    for run in s.get("snippetText", {}).get("runs", []):
                        desc_parts.append(run.get("text", ""))
                if vid and title:
                    videos.append({
                        "video_id": vid, "title": title, "description": "".join(desc_parts),
                        "channel": channel, "published_at": pub_date,
                        "duration_sec": dur_sec, "duration_min": round(dur_sec / 60.0, 1),
                        "url": f"https://www.youtube.com/watch?v={vid}",
                    })
        return videos

    def collect_videos_strict(self, expert: dict) -> list:
        name = expert["name"]
        title_must = expert.get("title_must_include", [name])
        own_channels = expert.get("own_channels", [])
        max_v = self.config["general"].get("videos_per_expert", 5)
        min_sec = self.config["general"].get("min_duration_seconds", 360)
        ex_kws = self.config["youtube_filter"].get("exclude_keywords", [])

        raw_items = self._search_via_youtube_api(expert)
        if not raw_items:
            for q in expert.get("search_keywords", [name]):
                try:
                    raw_items.extend(self._scrape_youtube_search_primary_only(q))
                except Exception as e:
                    self.failures.append(f"[{name}] 직접 검색 오류: {e}")

        seen_ids = set()
        verified_videos = []
        for item in raw_items:
            vid = item["video_id"]
            if vid in seen_ids or item["duration_sec"] < min_sec:
                continue
            title, channel = item["title"], item["channel"]
            if any(ex.lower() in title.lower() for ex in ex_kws):
                continue
            is_in_title = any(kw in title for kw in title_must)
            is_own_channel = any(ch in channel for ch in own_channels)
            if not (is_in_title or is_own_channel):
                continue
            seen_ids.add(vid)
            verified_videos.append(item)

        verified_videos.sort(key=lambda x: (x["published_at"], x["duration_sec"]), reverse=True)
        return verified_videos[:max_v]

    def _fetch_video_rich_text(self, v_meta: dict) -> str:
        vid = v_meta["video_id"]
        try:
            ytt = YouTubeTranscriptApi()
            t_list = ytt.list(vid)
            tr = None
            for candidate in t_list:
                tr = candidate
                if "ko" in getattr(candidate, "language_code", ""):
                    break
            if tr:
                fetched = tr.fetch()
                raw_items = fetched.to_raw_data() if hasattr(fetched, "to_raw_data") else list(fetched)
                lines = []
                step = max(1, len(raw_items) // 180)
                for x in raw_items[::step]:
                    s_val = x.get("start", 0) if isinstance(x, dict) else getattr(x, "start", 0)
                    t_val = x.get("text", "") if isinstance(x, dict) else getattr(x, "text", "")
                    sec = int(float(s_val))
                    lines.append(f"[{sec // 60:02d}:{sec % 60:02d}] {t_val.replace(chr(10), ' ')}")
                txt = "\n".join(lines)
                if len(txt) > 100:
                    return f"[자막 발췌]\n{txt[:6500]}"
        except Exception:
            pass

        # API에서 이미 확보한 상세 설명글(챕터 타임라인 포함)이 충분하면 즉시 활용
        if len(v_meta.get("description", "")) > 80:
            return f"[영상 상세 설명 및 챕터 타임라인]\n{v_meta['description'][:3500]}"

        try:
            headers = {"User-Agent": "Mozilla/5.0"}
            r = requests.get(v_meta["url"], headers=headers, timeout=8)
            m = re.search(r'"shortDescription":"((?:\\.|[^"\\])*)"', r.text)
            if m:
                full_desc = json.loads(f'"{m.group(1)}"')
                return f"[영상 상세 설명 및 챕터 타임라인]\n{full_desc[:3500]}"
        except Exception:
            pass

        return f"[기본 요약]\n{v_meta.get('description', '')}"

    def analyze_expert_oneshot(self, expert: dict, videos: list) -> dict:
        name = expert["name"]
        if not videos:
            return None

        vids_sig = "_".join(v["video_id"] for v in videos)
        cache_path = os.path.join(self.cache_dir, f"batch_{name}_{vids_sig[:35]}.json")
        if os.path.exists(cache_path):
            try:
                with open(cache_path, "r", encoding="utf-8") as f:
                    cached = json.load(f)
                if cached and cached.get("headline_quote"):
                    print(f"   ⚡ [캐시즉시로드] [{expert['group']}] {name} (영상 {len(videos)}개)")
                    return cached
            except Exception:
                pass

        with ThreadPoolExecutor(max_workers=5) as ex:
            rich_texts = list(ex.map(self._fetch_video_rich_text, videos))

        bundle_blocks = []
        for idx, (v, r_txt) in enumerate(zip(videos, rich_texts), start=1):
            bundle_blocks.append(
                f"=== [영상 {idx}] video_id: {v['video_id']} | 날짜: {v['published_at']} | 채널: {v['channel']} | 제목: {v['title']} ===\n"
                f"{r_txt}\n"
            )

        prompt = (
            f"당신은 한국 및 미국 증시 수석 애널리스트입니다.\n"
            f"아래는 증시 전문가 '{name}' ({expert['affiliation']} / 분류 진영: {expert['group']}, 기대성향: {expert['expected_bias']})의 실제 출연 영상 {len(videos)}개 모음입니다.\n"
            f"오직 '{name}' 전문가 본인의 경제·증시 관점만 추출하여 다음을 한 번에 구조화하세요:\n"
            f"1. 한국/미국 단기(1~3M)·중기(6~12M) 전망 및 발언 타임스탬프(MM:SS)\n"
            f"2. 현재 시장 뷰를 대표하는 핵심 한 줄 정의(headline_quote) 및 시간순 견해 변화(stance_trajectory)\n"
            f"3. 원래 분류 진영({expert['group']})과 최근 실제 발언 톤이 달라졌는지 진영 이탈(defection_detected) 판정\n"
            f"4. 최신 영상 기준 긍정 논거(positive_factors), 부정/리스크 논거(negative_factors), 언급 섹터/종목(sector_stock_mentions) 및 각각의 타임스탬프(MM:SS)\n"
            f"5. 입력된 각 영상(video_id)마다 핵심 3줄 요약(per_video_summaries)\n\n"
            + "\n".join(bundle_blocks)
        )

        res = self._call_gemini_fast(contents=prompt, schema=ExpertOneShotBatchSchema)
        with open(cache_path, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2)
        print(f"   🚀 [원샷분석완료] [{expert['group']}] {name} (모델: {self.model_name})")
        return res

    def synthesize_overall(self, experts_out: list) -> dict:
        payload = [
            {
                "name": e["name"],
                "affiliation": e["affiliation"],
                "group": e["group"],
                "video_count": e["video_count"],
                "synthesis": e["synthesis"],
                "signals": e["latest_video"]["analysis"]["key_signals_watched"] if e["latest_video"] else [],
            }
            for e in experts_out
        ]
        prompt = (
            "당신은 대한민국 수석 투자전략가입니다. 아래 10명의 증시 전문가(4대 진영: 낙관론, 중간론자, 신중론자, 거시경제)의 분석 데이터를 바탕으로 다음을 작성하세요.\n"
            "1. executive_headline: 10명의 뷰를 압축한 최상단 헤드라인 결론\n"
            "2. group_syntheses: '낙관론', '중간론자', '신중론자', '거시경제' 4개 진영 각각의 종합 분석 (한 줄 결론, 공통 논거, 내부 시각차, 주시 지표)\n"
            "3. top_keywords: 전체 전문가를 관통하는 핵심 키워드 6~8개와 중요도(1~10), 맥락 해설\n"
            "4. strategic_insights: 투자 판단에 직결되는 전체 종합 인사이트 4가지\n"
            "5. consensus_points (다수 합의점 3개) & major_debates (최대 격전지 쟁점 3개)\n\n"
            f"[입력 데이터]\n{json.dumps(payload, ensure_ascii=False)}"
        )
        try:
            return self._call_gemini_fast(contents=prompt, schema=OverallSynthesisSchema)
        except Exception as e:
            self.failures.append(f"전체 종합 분석 오류: {e}")
            return {
                "executive_headline": "전문가 10인 분석 리포트",
                "group_syntheses": [],
                "top_keywords": [],
                "strategic_insights": [f"전체 종합 생성 오류: {e}"],
                "consensus_points": [],
                "major_debates": [],
            }


# ==============================================================================
# 5. PC · 모바일 완벽 호환 고시인성 대시보드 HTML 템플릿
# ==============================================================================
HTML_TEMPLATE_LINES = [
    '<!DOCTYPE html><html lang="ko" data-theme="dark"><head><meta charset="UTF-8"/>',
    '<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=5.0"/>',
    '<title>증시 전문가 10인 인텔리전스 대시보드</title>',
    '<link rel="stylesheet" as="style" crossorigin href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/static/pretendard.min.css" />',
    '<style>',
    ':root[data-theme="dark"] {',
    '  --bg-base: #090d16; --bg-surface: #111827; --bg-elevated: #1e293b;',
    '  --text-primary: #f8fafc; --text-secondary: #cbd5e1; --text-muted: #64748b;',
    '  --border: #1f2937; --border-strong: #334155; --accent: #38bdf8; --accent-bg: rgba(56, 189, 248, 0.14);',
    '  --bull: #10b981; --bull-bg: rgba(16, 185, 129, 0.14); --bull-bd: rgba(16, 185, 129, 0.4);',
    '  --mid: #f59e0b; --mid-bg: rgba(245, 158, 11, 0.14); --mid-bd: rgba(245, 158, 11, 0.4);',
    '  --bear: #f43f5e; --bear-bg: rgba(244, 63, 94, 0.14); --bear-bd: rgba(244, 63, 94, 0.4);',
    '  --macro: #818cf8; --macro-bg: rgba(129, 140, 248, 0.14); --macro-bd: rgba(129, 140, 248, 0.4);',
    '}',
    ':root[data-theme="light"] {',
    '  --bg-base: #f1f5f9; --bg-surface: #ffffff; --bg-elevated: #f8fafc;',
    '  --text-primary: #0f172a; --text-secondary: #334155; --text-muted: #64748b;',
    '  --border: #e2e8f0; --border-strong: #cbd5e1; --accent: #0284c7; --accent-bg: rgba(2, 132, 199, 0.1);',
    '  --bull: #059669; --bull-bg: rgba(5, 150, 105, 0.1); --bull-bd: rgba(5, 150, 105, 0.35);',
    '  --mid: #d97706; --mid-bg: rgba(217, 119, 6, 0.1); --mid-bd: rgba(217, 119, 6, 0.35);',
    '  --bear: #e11d48; --bear-bg: rgba(225, 29, 72, 0.1); --bear-bd: rgba(225, 29, 72, 0.35);',
    '  --macro: #4f46e5; --macro-bg: rgba(79, 70, 229, 0.1); --macro-bd: rgba(79, 70, 229, 0.35);',
    '}',
    '* { box-sizing: border-box; }',
    'body { margin: 0; font-family: "Pretendard Variable", Pretendard, -apple-system, BlinkMacSystemFont, "Malgun Gothic", sans-serif; background: var(--bg-base); color: var(--text-primary); line-height: 1.6; letter-spacing: -0.01em; -webkit-tap-highlight-color: transparent; }',
    'a { color: var(--accent); text-decoration: none; font-weight: 600; } a:hover { text-decoration: underline; }',
    '.wrap { max-width: 1440px; margin: 0 auto; padding: 24px 18px 60px; }',
    '.topbar { display: flex; justify-content: space-between; align-items: flex-end; flex-wrap: wrap; gap: 14px; padding-bottom: 18px; border-bottom: 1px solid var(--border-strong); margin-bottom: 24px; }',
    '.brand-badge { display: inline-block; font-size: 0.72rem; font-weight: 800; letter-spacing: 0.06em; padding: 4px 10px; border-radius: 6px; background: var(--macro-bg); color: var(--macro); border: 1px solid var(--macro-bd); margin-bottom: 8px; }',
    '.topbar h1 { margin: 0; font-size: 1.65rem; font-weight: 800; letter-spacing: -0.03em; }',
    '.meta-line { margin-top: 6px; color: var(--text-muted); font-size: 0.85rem; }',
    '.btn-theme { cursor: pointer; background: var(--bg-surface); color: var(--text-primary); border: 1px solid var(--border-strong); padding: 9px 14px; border-radius: 10px; font-weight: 700; font-size: 0.84rem; }',
    'section { margin-bottom: 36px; }',
    '.sec-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 14px; }',
    '.sec-head h2 { margin: 0; font-size: 1.24rem; font-weight: 800; }',
    '.hero-banner { background: linear-gradient(135deg, var(--bg-surface) 0%, var(--bg-elevated) 100%); border: 1px solid var(--border-strong); border-left: 5px solid var(--accent); border-radius: 16px; padding: 20px 22px; margin-bottom: 24px; box-shadow: 0 10px 30px rgba(0,0,0,0.18); }',
    '.hero-headline { font-size: 1.2rem; font-weight: 800; margin-bottom: 14px; line-height: 1.45; }',
    '.kw-cloud { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 16px; }',
    '.kw-chip { background: var(--bg-base); border: 1px solid var(--border-strong); border-radius: 99px; padding: 6px 12px; font-size: 0.83rem; display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap; }',
    '.kw-chip b { color: var(--accent); }',
    '.kw-score { font-size: 0.7rem; padding: 2px 6px; border-radius: 99px; background: var(--macro-bg); color: var(--macro); font-weight: 800; }',
    '.insight-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 10px; }',
    '.insight-item { background: var(--bg-base); border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; font-size: 0.88rem; color: var(--text-secondary); }',
    '.group-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; }',
    '@media (max-width: 1200px) { .group-grid { grid-template-columns: repeat(2, 1fr); } }',
    '@media (max-width: 680px) { .group-grid { grid-template-columns: 1fr; } .topbar h1 { font-size: 1.38rem; } }',
    '.group-card { background: var(--bg-surface); border: 1px solid var(--border-strong); border-radius: 16px; padding: 18px; display: flex; flex-direction: column; justify-content: space-between; }',
    '.group-card.g-bull { border-top: 4px solid var(--bull); }',
    '.group-card.g-mid { border-top: 4px solid var(--mid); }',
    '.group-card.g-bear { border-top: 4px solid var(--bear); }',
    '.group-card.g-macro { border-top: 4px solid var(--macro); }',
    '.g-badge { display: inline-flex; align-items: center; gap: 5px; font-size: 0.78rem; font-weight: 800; padding: 4px 10px; border-radius: 99px; margin-bottom: 10px; }',
    '.gb-bull { background: var(--bull-bg); color: var(--bull); border: 1px solid var(--bull-bd); }',
    '.gb-mid { background: var(--mid-bg); color: var(--mid); border: 1px solid var(--mid-bd); }',
    '.gb-bear { background: var(--bear-bg); color: var(--bear); border: 1px solid var(--bear-bd); }',
    '.gb-macro { background: var(--macro-bg); color: var(--macro); border: 1px solid var(--macro-bd); }',
    '.g-verdict { font-size: 1rem; font-weight: 800; margin-bottom: 10px; line-height: 1.45; }',
    '.g-list { margin: 0 0 10px; padding-left: 18px; font-size: 0.86rem; color: var(--text-secondary); }',
    '.g-list li { margin-bottom: 5px; }',
    '.g-nuance { font-size: 0.81rem; color: var(--text-muted); background: var(--bg-elevated); padding: 10px 12px; border-radius: 8px; }',
    '.consensus-strip { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; margin-bottom: 16px; }',
    '@media (max-width: 800px) { .consensus-strip { grid-template-columns: 1fr; } }',
    '.meter-card { background: var(--bg-surface); border: 1px solid var(--border-strong); border-radius: 14px; padding: 15px 18px; }',
    '.meter-bar { display: flex; height: 12px; border-radius: 99px; overflow: hidden; margin: 10px 0; background: var(--bg-elevated); }',
    '.table-card { background: var(--bg-surface); border: 1px solid var(--border-strong); border-radius: 16px; overflow-x: auto; -webkit-overflow-scrolling: touch; }',
    'table { width: 100%; border-collapse: collapse; font-size: 0.88rem; min-width: 760px; }',
    'th, td { padding: 12px 13px; border-bottom: 1px solid var(--border); text-align: left; vertical-align: middle; }',
    'th { background: var(--bg-elevated); font-weight: 800; color: var(--text-secondary); font-size: 0.8rem; }',
    'tr:last-child td { border-bottom: none; }',
    '.st-pill { display: inline-block; padding: 4px 9px; border-radius: 6px; font-weight: 800; font-size: 0.78rem; white-space: nowrap; }',
    '.st-pos { background: var(--bull-bg); color: var(--bull); border: 1px solid var(--bull-bd); }',
    '.st-neg { background: var(--bear-bg); color: var(--bear); border: 1px solid var(--bear-bd); }',
    '.st-neu { background: var(--mid-bg); color: var(--mid); border: 1px solid var(--mid-bd); }',
    '.st-none { background: var(--bg-elevated); color: var(--text-muted); }',
    '.defect-pill { display: inline-flex; align-items: center; gap: 4px; background: var(--bear); color: #fff; font-weight: 800; font-size: 0.75rem; padding: 4px 8px; border-radius: 6px; }',
    '.yt-btn { display: inline-flex; align-items: center; gap: 4px; padding: 4px 9px; border-radius: 6px; font-size: 0.76rem; font-weight: 800; background: var(--accent-bg); color: var(--accent); border: 1px solid rgba(56,189,248,0.4); margin: 2px 0 2px 4px; white-space: nowrap; transition: 0.15s; }',
    '.yt-btn:hover { background: var(--accent); color: #fff; text-decoration: none; }',
    '.filter-tabs { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 14px; }',
    '.f-tab { cursor: pointer; background: var(--bg-surface); color: var(--text-secondary); border: 1px solid var(--border-strong); padding: 8px 14px; border-radius: 99px; font-weight: 700; font-size: 0.84rem; }',
    '.f-tab.active { background: var(--accent); color: #fff; border-color: var(--accent); }',
    '.expert-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(380px, 1fr)); gap: 16px; }',
    '@media (max-width: 600px) { .expert-grid { grid-template-columns: 1fr; } }',
    '.exp-card { background: var(--bg-surface); border: 1px solid var(--border-strong); border-radius: 16px; padding: 18px; display: flex; flex-direction: column; gap: 12px; }',
    '.exp-card.defected { border: 2px solid var(--bear); }',
    '.exp-quote { font-size: 0.98rem; font-weight: 800; color: var(--accent); background: var(--bg-elevated); padding: 12px 14px; border-radius: 10px; border-left: 3px solid var(--accent); }',
    '.factor-cols { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }',
    '@media (max-width: 520px) { .factor-cols { grid-template-columns: 1fr; } }',
    '.f-box { background: var(--bg-elevated); border-radius: 10px; padding: 11px 13px; font-size: 0.83rem; }',
    '.f-box ul { margin: 6px 0 0; padding-left: 16px; } .f-box li { margin-bottom: 6px; }',
    'details { background: var(--bg-elevated); border-radius: 10px; padding: 10px 14px; font-size: 0.84rem; }',
    'summary { cursor: pointer; font-weight: 700; }',
    'select { background: var(--bg-surface); color: var(--text-primary); border: 1px solid var(--border-strong); padding: 8px 12px; border-radius: 8px; font-weight: 600; }',
    '</style></head><body><div class="wrap">',
    '<div class="topbar">',
    '  <div>',
    '    <span class="brand-badge">☁️ DAILY 07:30 KST AUTO-SYNC × YOUTUBE TIMESTAMP DEEP-LINK</span>',
    '    <h1>증시 전문가 10인 뷰 & 4대 진영 종합 대시보드</h1>',
    '    <div class="meta-line" id="meta-info"></div>',
    '  </div>',
    '  <button class="btn-theme" onclick="toggleTheme()">🌓 다크 / 라이트 모드</button>',
    '</div>',
    '<section>',
    '  <div class="sec-head"><h2>1. 전체 종합 핵심 키워드 & 전략 인사이트</h2></div>',
    '  <div class="hero-banner">',
    '    <div class="hero-headline" id="exec-headline"></div>',
    '    <div class="kw-cloud" id="kw-cloud"></div>',
    '    <div class="insight-grid" id="insight-grid"></div>',
    '  </div>',
    '</section>',
    '<section>',
    '  <div class="sec-head"><h2>2. 4대 진영별 종합 분석 (낙관론 · 중간론 · 신중론 · 거시경제)</h2></div>',
    '  <div class="group-grid" id="group-synth-grid"></div>',
    '</section>',
    '<section>',
    '  <div class="sec-head"><h2>3. 전문가 10인 시장 방향성 매트릭스 (터치 시 해당 영상 시간 이동)</h2></div>',
    '  <div class="consensus-strip" id="consensus-strip"></div>',
    '  <div class="table-card">',
    '    <table id="matrix-table">',
    '      <thead><tr><th>진영</th><th>전문가 (소속)</th><th>분석 영상</th><th>🇰🇷 한국 단기(1~3M)</th><th>🇰🇷 한국 중기(6~12M)</th><th>🇺🇸 미국 단기(1~3M)</th><th>🇺🇸 미국 중기(6~12M)</th><th>진영 이탈 시그널</th><th>핵심 한 줄 정의 & 원본 영상 링크</th></tr></thead>',
    '      <tbody></tbody>',
    '    </table>',
    '  </div>',
    '</section>',
    '<section>',
    '  <div class="sec-head"><h2>4. 시장 컨센서스(합의) vs 최대 격전지(쟁점)</h2></div>',
    '  <div class="consensus-strip" id="debate-strip"></div>',
    '</section>',
    '<section>',
    '  <div class="sec-head"><h2>5. 전문가별 심층 분석 카드 (▶ 터치 시 해당 발언 시간대로 이동)</h2></div>',
    '  <div class="filter-tabs">',
    '    <button class="f-tab active" onclick="filterExpertCards(\'ALL\', this)">전체 (10인)</button>',
    '    <button class="f-tab" onclick="filterExpertCards(\'낙관론\', this)">🟢 낙관론 (이선엽·문홍철)</button>',
    '    <button class="f-tab" onclick="filterExpertCards(\'중간론자\', this)">🟡 중간론자 (박병창·김장열)</button>',
    '    <button class="f-tab" onclick="filterExpertCards(\'신중론자\', this)">🔴 신중론자 (장우진·김학균·이지환)</button>',
    '    <button class="f-tab" onclick="filterExpertCards(\'거시경제\', this)">🟣 거시경제 (오건영·윤지호·이은택)</button>',
    '  </div>',
    '  <div class="expert-grid" id="expert-cards"></div>',
    '</section>',
    '<section>',
    '  <div class="sec-head"><h2>6. 섹터 · 종목 언급 집계표 (다수 전문가 언급 순 · 영상 시점 직결)</h2></div>',
    '  <div style="display:flex; gap:10px; flex-wrap:wrap; margin-bottom:14px;">',
    '    <select id="sel-group" onchange="renderMentions()"><option value="ALL">전체 진영</option><option value="낙관론">낙관론</option><option value="중간론자">중간론자</option><option value="신중론자">신중론자</option><option value="거시경제">거시경제</option></select>',
    '    <select id="sel-dir" onchange="renderMentions()"><option value="ALL">전체 방향</option><option value="긍정">긍정</option><option value="부정">부정</option></select>',
    '    <select id="sel-int" onchange="renderMentions()"><option value="ALL">전체 강도</option><option value="직접 추천">직접 추천</option><option value="긍정적 언급">긍정적 언급</option><option value="단순 언급">단순 언급</option><option value="부정적/경계">부정적/경계</option></select>',
    '  </div>',
    '  <div class="table-card">',
    '    <table id="mentions-table">',
    '      <thead><tr><th>섹터 / 종목명</th><th>구분</th><th>언급 전문가</th><th>긍정 / 부정</th><th>전문가별 발언 논리 및 타임스탬프 영상 보기</th></tr></thead>',
    '      <tbody></tbody>',
    '    </table>',
    '  </div>',
    '</section>',
    '<footer style="border-top:1px solid var(--border-strong); padding-top:20px; color:var(--text-muted); font-size:0.84rem;">',
    '  ⚠️ <strong>정확성 및 투자 유의 고지:</strong> 본 대시보드의 모든 내용은 각 전문가의 공개 유튜브 출연 발언을 Gemini AI로 구조화한 기록이며, 특정 종목에 대한 매수·매도 추천이 아닙니다. 각 내역 우측의 <strong>[▶ MM:SS 영상보기]</strong> 버튼을 클릭하면 PC 브라우저 및 모바일 유튜브 앱의 해당 발언 시점으로 즉시 이동합니다.',
    '  <div id="fail-log" style="margin-top:8px;"></div>',
    '</footer>',
    '</div>',
    '<script id="payload" type="application/json">__PAYLOAD__</script>',
    '<script>',
    'const D = JSON.parse(document.getElementById("payload").textContent);',
    'let activeGroupFilter = "ALL";',
    'function toggleTheme(){ const h=document.documentElement; h.setAttribute("data-theme", h.getAttribute("data-theme")==="dark"?"light":"dark"); }',
    'function tsSec(t){ if(!t||!t.includes(":")) return 0; const p=t.split(":").map(Number); return p.length===2 ? p[0]*60+p[1] : p[0]*3600+p[1]*60+p[2]; }',
    'function ytLink(url, ts, label){',
    '  if(!url) return "";',
    '  const sec = tsSec(ts);',
    '  const disp = label || (ts && ts !== "00:00" ? `▶ ${ts} 영상보기` : "▶ 원본영상");',
    '  return `<a class="yt-btn" href="${url}${sec>0 ? "&t="+sec+"s" : ""}" target="_blank" rel="noopener noreferrer">${disp}</a>`;',
    '}',
    'function gMeta(g){',
    '  if(g==="낙관론") return {cls:"g-bull", badge:"gb-bull", icon:"🟢"};',
    '  if(g==="중간론자") return {cls:"g-mid", badge:"gb-mid", icon:"🟡"};',
    '  if(g==="신중론자") return {cls:"g-bear", badge:"gb-bear", icon:"🔴"};',
    '  return {cls:"g-macro", badge:"gb-macro", icon:"🟣"};',
    '}',
    'function stCls(s){ if(!s) return "st-none"; if(s.includes("긍정")) return "st-pos"; if(s.includes("부정")) return "st-neg"; if(s==="중립") return "st-neu"; return "st-none"; }',
    'function stanceCell(item, url){',
    '  if(!item || !item.stance || item.stance==="언급 없음") return `<span class="st-pill st-none">언급 없음</span>`;',
    '  const sec = tsSec(item.timestamp);',
    '  const href = url ? `${url}${sec>0?"&t="+sec+"s":""}` : "#";',
    '  return `<a href="${href}" target="_blank" rel="noopener noreferrer" style="text-decoration:none;" title="${item.one_line_summary || ""}"><span class="st-pill ${stCls(item.stance)}">${item.stance} ${item.timestamp && item.timestamp!=="00:00" ? "▶"+item.timestamp : ""}</span></a>`;',
    '}',
    'function init(){',
    '  document.getElementById("meta-info").innerText = `마지막 업데이트(KST): ${D.generated_at}  |  최근 ${D.lookback_days}일 출연 영상  |  AI 모델: ${D.models.extraction}`;',
    '  const ov = D.overall || {};',
    '  document.getElementById("exec-headline").innerText = `💡 ${ov.executive_headline || "전문가 10인 종합 인텔리전스 리포트"}`;',
    '  document.getElementById("kw-cloud").innerHTML = (ov.top_keywords || []).map(k => `<span class="kw-chip" title="${k.context}"><b>${k.keyword.startsWith("#")?k.keyword:"#"+k.keyword}</b><span>${k.context}</span><span class="kw-score">중요도 ${k.importance_score}/10</span></span>`).join("");',
    '  document.getElementById("insight-grid").innerHTML = (ov.strategic_insights || []).map((ins, idx) => `<div class="insight-item"><strong>인사이트 ${idx+1}.</strong> ${ins}</div>`).join("");',
    '  const gOrder = ["낙관론", "중간론자", "신중론자", "거시경제"];',
    '  const gMap = {}; (ov.group_syntheses || []).forEach(x => gMap[x.group_name] = x);',
    '  document.getElementById("group-synth-grid").innerHTML = gOrder.map(gn => {',
    '    const gm = gMeta(gn); const item = gMap[gn] || {one_line_verdict:"데이터 집계 중", common_rationale:[], internal_nuance:"-", key_watch_factors:[]};',
    '    const members = D.experts.filter(e=>e.group===gn).map(e=>e.name).join(" · ");',
    '    return `<div class="group-card ${gm.cls}"><div><div style="display:flex;justify-content:space-between;align-items:center;"><span class="g-badge ${gm.badge}">${gm.icon} ${gn} 종합</span><span style="font-size:0.78rem;color:var(--text-muted);font-weight:700;">${members}</span></div><div class="g-verdict">${item.one_line_verdict}</div><ul class="g-list">${(item.common_rationale||[]).map(r=>`<li>${r}</li>`).join("")}</ul></div><div><div class="g-nuance"><strong>내부 시각차:</strong> ${item.internal_nuance}</div><div style="margin-top:8px;font-size:0.78rem;color:var(--text-muted);"><strong>핵심 주시 지표:</strong> ${(item.key_watch_factors||[]).join(", ")}</div></div></div>`;',
    '  }).join("");',
    '  renderConsensusMeters();',
    '  renderMatrixTable();',
    '  document.getElementById("debate-strip").innerHTML = `<div class="meter-card"><h3 style="margin:0 0 10px;color:var(--bull);">🤝 다수 전문가가 동의하는 합의점 (Consensus)</h3><ul class="g-list">${(ov.consensus_points||[]).map(p=>`<li>${p}</li>`).join("")}</ul></div><div class="meter-card"><h3 style="margin:0 0 10px;color:var(--bear);">⚔️ 가장 첨예하게 대립하는 핵심 쟁점 (Debates)</h3><ul class="g-list">${(ov.major_debates||[]).map(p=>`<li>${p}</li>`).join("")}</ul></div>`;',
    '  renderExpertCards();',
    '  renderMentions();',
    '  if(D.failures && D.failures.length){ document.getElementById("fail-log").innerText = `참고 로그 (${D.failures.length}건): ` + D.failures.slice(0, 5).join(" / "); }',
    '}',
    'function renderConsensusMeters(){',
    '  const kr = D.consensus.kr, us = D.consensus.us;',
    '  const makeBar = (title, c) => {',
    '    const tot = Math.max(1, c.pos + c.neu + c.neg + c.none);',
    '    return `<div class="meter-card"><div style="display:flex;justify-content:space-between;font-weight:800;"><span>${title}</span><span style="font-size:0.84rem;"><span style="color:var(--bull)">긍정 ${c.pos}</span> · <span style="color:var(--mid)">중립 ${c.neu}</span> · <span style="color:var(--bear)">부정 ${c.neg}</span> <small style="color:var(--text-muted)">(미언급 ${c.none})</small></span></div><div class="meter-bar"><div style="width:${(c.pos/tot)*100}%;background:var(--bull);"></div><div style="width:${(c.neu/tot)*100}%;background:var(--mid);"></div><div style="width:${(c.neg/tot)*100}%;background:var(--bear);"></div></div></div>`;',
    '  };',
    '  document.getElementById("consensus-strip").innerHTML = makeBar("🇰🇷 한국 증시 10인 합의도", kr) + makeBar("🇺🇸 미국 증시 10인 합의도", us);',
    '}',
    'function renderMatrixTable(){',
    '  document.querySelector("#matrix-table tbody").innerHTML = D.experts.map(e => {',
    '    const gm = gMeta(e.group); const lv = e.latest_video?.analysis; const m = e.latest_video?.meta; const u = m?.url || "";',
    '    return `<tr><td><span class="g-badge ${gm.badge}">${gm.icon} ${e.group}</span></td><td><strong>${e.name}</strong><br><small style="color:var(--text-muted)">${e.affiliation}</small></td><td><strong>${e.video_count}개</strong> 분석</td><td>${stanceCell(lv?.kr_short_term_1_3m, u)}</td><td>${stanceCell(lv?.kr_mid_term_6_12m, u)}</td><td>${stanceCell(lv?.us_short_term_1_3m, u)}</td><td>${stanceCell(lv?.us_mid_term_6_12m, u)}</td><td>${e.synthesis.defection_detected ? `<span class="defect-pill">⚡ 진영 이탈</span><div style="font-size:0.75rem;color:var(--bear);margin-top:3px;">${e.synthesis.defection_explanation}</div>` : `<span style="color:var(--text-muted);font-size:0.82rem;">성향 유지</span>`}</td><td><strong>${e.synthesis.headline_quote}</strong> ${m ? ytLink(u, "00:00", `▶ 최신영상 (${m.published_at})`) : ""}</td></tr>`;',
    '  }).join("");',
    '}',
    'function filterExpertCards(g, btn){',
    '  activeGroupFilter = g;',
    '  document.querySelectorAll(".f-tab").forEach(b => b.classList.remove("active"));',
    '  btn.classList.add("active");',
    '  renderExpertCards();',
    '}',
    'function renderExpertCards(){',
    '  const list = D.experts.filter(e => activeGroupFilter==="ALL" || e.group===activeGroupFilter);',
    '  document.getElementById("expert-cards").innerHTML = list.map(e => {',
    '    const gm = gMeta(e.group); const syn = e.synthesis; const lv = e.latest_video?.analysis; const m = e.latest_video?.meta; const u = m?.url || "";',
    '    const sum3Html = lv && lv.core_summary_3lines?.length ? lv.core_summary_3lines.map(item => {',
    '      const txt = typeof item === "object" ? item.text : item;',
    '      const ts = typeof item === "object" ? item.timestamp : "00:00";',
    '      return `<li style="margin-bottom:5px;">${txt} ${ytLink(u, ts)}</li>`;',
    '    }).join("") : "<li>최근 요약 없음</li>";',
    '    const posList = lv && lv.positive_factors?.length ? lv.positive_factors.map(f=>`<li><b>${f.point}:</b> ${f.evidence} ${ytLink(u, f.timestamp)}</li>`).join("") : "<li>언급 없음</li>";',
    '    const negList = lv && lv.negative_factors?.length ? lv.negative_factors.map(f=>`<li><b>${f.point}:</b> ${f.evidence} ${ytLink(u, f.timestamp)}</li>`).join("") : "<li>언급 없음</li>";',
    '    return `<div class="exp-card ${syn.defection_detected?"defected":""}"><div style="display:flex;justify-content:space-between;align-items:flex-start;"><div><span class="g-badge ${gm.badge}">${gm.icon} ${e.group}</span><h3 style="margin:4px 0 0;font-size:1.2rem;">${e.name} <small style="font-size:0.84rem;color:var(--text-muted);font-weight:500;">${e.affiliation}</small></h3></div><span class="st-pill st-none">${e.video_count}개 영상 분석</span></div>${syn.defection_detected?`<div class="defect-pill">⚡ 진영 이탈 감지: ${syn.defection_explanation}</div>`:""}<div class="exp-quote">“${syn.headline_quote}” ${m ? ytLink(u, "00:00", "▶ 최신 방송 보기") : ""}</div><div class="f-box"><strong style="color:var(--accent);">📌 최신 출연 방송 핵심 3줄 요약 ${m ? `(${m.published_at} · ${m.channel})` : ""}</strong><ul style="margin:6px 0 0;padding-left:18px;">${sum3Html}</ul></div><div style="font-size:0.86rem;color:var(--text-secondary);"><div><strong>📈 견해 추이:</strong> ${syn.stance_trajectory}</div><div style="margin-top:4px;"><strong>🔄 최근 변화:</strong> ${syn.recent_shift}</div><div style="margin-top:4px;"><strong>🔭 핵심 주시 시그널:</strong> ${lv && lv.key_signals_watched?.length ? lv.key_signals_watched.join(", ") : "-"}</div></div><div class="factor-cols"><div class="f-box"><strong style="color:var(--bull);">➕ 긍정 논거 (터치 시 영상 이동)</strong><ul>${posList}</ul></div><div class="f-box"><strong style="color:var(--bear);">➖ 부정/리스크 논거 (터치 시 영상 이동)</strong><ul>${negList}</ul></div></div><details><summary>🎬 최근 분석한 유튜브 영상 전체 목록 (${e.video_count}개)</summary><div style="margin-top:10px;display:flex;flex-direction:column;gap:8px;">${e.videos.map(v=>{ const vu=v.meta.url; const vs=(v.analysis.core_summary_3lines||[]).map(s=>typeof s==="object"?`${s.text} ${ytLink(vu,s.timestamp)}`:s).join("<br>• "); return `<div style="padding:8px 10px;background:var(--bg-surface);border-radius:8px;border:1px solid var(--border);"><div><a href="${vu}" target="_blank" rel="noopener noreferrer"><strong>[${v.meta.published_at}] ${v.meta.title}</strong></a> <span style="color:var(--text-muted);font-size:0.8rem;">(${v.meta.channel}, ${v.meta.duration_min}분)</span> ${ytLink(vu,"00:00","▶ 풀영상 보기")}</div><div style="font-size:0.8rem;color:var(--text-secondary);margin-top:4px;">• ${vs}</div></div>`; }).join("")}</div></details></div>`;',
    '  }).join("");',
    '}',
    'function renderMentions(){',
    '  const fg = document.getElementById("sel-group").value;',
    '  const fd = document.getElementById("sel-dir").value;',
    '  const fi = document.getElementById("sel-int").value;',
    '  const rows = [];',
    '  (D.mentions || []).forEach(it => {',
    '    const det = it.details.filter(d => (fg==="ALL"||d.group===fg) && (fd==="ALL"||d.direction===fd) && (fi==="ALL"||d.intensity===fi));',
    '    if(!det.length) return;',
    '    rows.push(`<tr><td><strong style="font-size:0.96rem;">${it.name}</strong></td><td><span class="st-pill st-none">${it.category}</span></td><td><strong>${it.expert_count}명</strong> (${it.total_mentions}회)</td><td><span style="color:var(--bull);font-weight:700;">긍정 ${it.pos}</span> / <span style="color:var(--bear);font-weight:700;">부정 ${it.neg}</span></td><td>${det.map(d=>`<div style="margin-bottom:6px;"><strong>${d.expert}</strong>(${d.group}) <span class="st-pill ${stCls(d.direction)}">${d.direction} · ${d.intensity}</span> ${d.reason} ${ytLink(d.video_url, d.timestamp, `▶ ${d.published_at} @ ${d.timestamp} 영상보기`)}</div>`).join("")}</td></tr>`);',
    '  });',
    '  document.querySelector("#mentions-table tbody").innerHTML = rows.join("") || `<tr><td colspan="5" style="text-align:center;color:var(--text-muted);">해당 조건의 섹터·종목 언급이 없습니다.</td></tr>`;',
    '}',
    'init();',
    '</script></body></html>',
]


# ==============================================================================
# 6. 메인 파이프라인 실행
# ==============================================================================
def main():
    start_time = time.time()
    config = load_or_init_config()
    gm_key, yt_key = resolve_api_keys(config)

    engine = OneShotIntelligenceEngine(gemini_key=gm_key, yt_key=yt_key, config=config)
    experts_cfg = config["experts"]

    print("\n[1/3 단계] 전문가별 '제목에 본인 이름이 명시된' 영상 수집 중...")
    expert_videos_map = {}
    with ThreadPoolExecutor(max_workers=5) as ex:
        fut_map = {ex.submit(engine.collect_videos_strict, exp): exp for exp in experts_cfg}
        for fut in as_completed(fut_map):
            exp = fut_map[fut]
            v_list = fut.result()
            expert_videos_map[exp["name"]] = v_list
            sample_title = v_list[0]["title"][:35] if v_list else "없음"
            print(f"   -> [{exp['group']}] {exp['name']}: {len(v_list)}개 확보 (최신: {sample_title}...)")

    print("\n[2/3 단계] 전문가별 검증된 영상 원샷 분석 중...")
    experts_out = []
    mention_map = defaultdict(lambda: {"name": "", "category": "", "mentions": []})
    kr_cons = {"pos": 0, "neu": 0, "neg": 0, "none": 0}
    us_cons = {"pos": 0, "neu": 0, "neg": 0, "none": 0}

    def count_bucket(st: str, target: dict):
        if "긍정" in st:
            target["pos"] += 1
        elif "부정" in st:
            target["neg"] += 1
        elif st == "중립":
            target["neu"] += 1
        else:
            target["none"] += 1

    for exp in experts_cfg:
        name = exp["name"]
        v_list = expert_videos_map.get(name, [])
        try:
            batch_res = engine.analyze_expert_oneshot(exp, v_list)
        except Exception as e:
            engine.failures.append(f"[{name}] 원샷 분석 오류: {e}")
            batch_res = None

        if not batch_res or not v_list:
            continue

        sum_by_vid = {item["video_id"]: item["core_summary_3lines"] for item in batch_res.get("per_video_summaries", [])}
        v_analyzed = []
        for idx, vm in enumerate(v_list):
            vid = vm["video_id"]
            s3 = sum_by_vid.get(vid) or [{"text": batch_res["headline_quote"], "timestamp": "00:00"}]
            v_analyzed.append({
                "meta": {k: v for k, v in vm.items() if k != "description"},
                "analysis": {
                    "kr_short_term_1_3m": batch_res["current_kr_short_1_3m"],
                    "kr_mid_term_6_12m": batch_res["current_kr_mid_6_12m"],
                    "us_short_term_1_3m": batch_res["current_us_short_1_3m"],
                    "us_mid_term_6_12m": batch_res["current_us_mid_6_12m"],
                    "positive_factors": batch_res["positive_factors"] if idx == 0 else [],
                    "negative_factors": batch_res["negative_factors"] if idx == 0 else [],
                    "key_signals_watched": batch_res["key_signals_watched"],
                    "core_summary_3lines": s3,
                },
            })

        latest_vm = v_list[0]
        for m in batch_res.get("sector_stock_mentions", []):
            k = m["name"].strip().upper()
            if k and k != "언급 없음":
                mention_map[k]["name"] = m["name"].strip()
                mention_map[k]["category"] = m.get("category", "섹터")
                mention_map[k]["mentions"].append({
                    "expert": name,
                    "group": exp["group"],
                    "direction": m.get("direction", "중립"),
                    "intensity": m.get("intensity", "단순 언급"),
                    "reason": m.get("reason", ""),
                    "timestamp": m.get("timestamp", "00:00"),
                    "video_url": latest_vm["url"],
                    "published_at": latest_vm["published_at"],
                })

        syn = {
            "current_kr_stance": batch_res["current_kr_short_1_3m"]["stance"],
            "current_us_stance": batch_res["current_us_short_1_3m"]["stance"],
            "headline_quote": batch_res["headline_quote"],
            "stance_trajectory": batch_res["stance_trajectory"],
            "recent_shift": batch_res["recent_shift"],
            "defection_detected": batch_res["defection_detected"],
            "defection_explanation": batch_res["defection_explanation"],
        }
        count_bucket(syn["current_kr_stance"], kr_cons)
        count_bucket(syn["current_us_stance"], us_cons)

        experts_out.append({
            "name": name,
            "group": exp["group"],
            "affiliation": exp["affiliation"],
            "video_count": len(v_analyzed),
            "synthesis": syn,
            "latest_video": v_analyzed[0] if v_analyzed else None,
            "videos": v_analyzed,
        })

    print("\n[3/3 단계] 4대 진영 비교 및 전체 종합 인사이트 생성 중...")
    overall = engine.synthesize_overall(experts_out)

    leaderboard = []
    for k, v in mention_map.items():
        u_exp = sorted(list({x["expert"] for x in v["mentions"]}))
        leaderboard.append({
            "name": v["name"],
            "category": v["category"],
            "expert_count": len(u_exp),
            "total_mentions": len(v["mentions"]),
            "pos": sum(1 for x in v["mentions"] if x["direction"] == "긍정"),
            "neg": sum(1 for x in v["mentions"] if x["direction"] == "부정"),
            "details": v["mentions"],
        })
    leaderboard.sort(key=lambda x: (x["expert_count"], x["total_mentions"]), reverse=True)

    elapsed = round(time.time() - start_time, 1)
    now_kst = datetime.datetime.now(KST).strftime("%Y-%m-%d %H:%M")
    payload = {
        "generated_at": f"{now_kst} (소요시간 {elapsed}초)",
        "lookback_days": config["general"].get("lookback_days", 90),
        "models": {"extraction": engine.model_name, "synthesis": engine.model_name},
        "overall": overall,
        "consensus": {"kr": kr_cons, "us": us_cons},
        "experts": experts_out,
        "mentions": leaderboard,
        "failures": engine.failures,
    }

    with open(os.path.join(BASE_DIR, "data.json"), "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    html_str = "\n".join(HTML_TEMPLATE_LINES).replace("__PAYLOAD__", json.dumps(payload, ensure_ascii=False))

    # GitHub Pages 배포용 public/index.html 저장
    os.makedirs(os.path.join(BASE_DIR, "public"), exist_ok=True)
    pages_index = os.path.join(BASE_DIR, "public", "index.html")
    with open(pages_index, "w", encoding="utf-8") as f:
        f.write(html_str)

    # 로컬 확인용 dashboard.html도 동시 저장
    local_html = os.path.join(BASE_DIR, config["general"].get("output_html", "dashboard.html"))
    with open(local_html, "w", encoding="utf-8") as f:
        f.write(html_str)

    print(f"\n🎉 완료! (총 {elapsed}초 소요) -> {pages_index}")
    if not IS_CLOUD:
        webbrowser.open(local_html)


if __name__ == "__main__":
    main()
