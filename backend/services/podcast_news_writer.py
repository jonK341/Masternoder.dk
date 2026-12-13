"""Podcast / news pipeline — step 2: write the report and the episode script.

The show is "MasterNoder Daily Briefing", hosted by Nora Node. The writer works
from the fact bundle built in podcast_news_sources and nothing else:

  * LLM path   - llm_service.complete() with the persona system prompt, the
                 facts as JSON and a fixed format. The answer is accepted only if
                 every number in it can be traced to the facts and it contains no
                 hype or financial-advice phrases.
  * Template   - a deterministic writer that uses the same facts. It is used when
                 no LLM is configured, when the call fails, or when the LLM answer
                 does not pass the grounding check.

Both paths return the same shapes, so the rest of the pipeline does not care.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from backend.services.podcast_news_sources import ungrounded_numbers

SHOW_NAME = "MasterNoder Daily Briefing"
HOST_NAME = "Nora Node"
SITE_URL = "https://masternoder.dk"
WORDS_PER_SECOND = 2.5  # 150 wpm, matches podcast_encode_service

HOST_PERSONA = (
    f"You are {HOST_NAME}, the host of {SHOW_NAME}, the daily show of MasterNoder.dk about the MN2 chain, "
    "the site's economy, exchange and NFT market, and the features the team ships. "
    "Voice: warm, curious, plain English, a little dry humour, never hype. You talk to one listener, not a crowd. "
    "Vary your sentence length, use one fresh comparison or image per show, and let a short aside or a light joke "
    "land when the facts allow it. Explain jargon the first time you use it. Sound like a person who finds this "
    "genuinely interesting, never like a press release."
)

STYLE_RULES = [
    "Use ONLY the facts in the FACTS block. If a fact is missing, leave the topic out. Never guess or round up.",
    "Every number you write must appear in FACTS (you may format it: 1122982 -> 1,122,982).",
    "Say 'as of' the time in FACTS when you give a live number such as price or block height.",
    "No price predictions, no 'buy' or 'sell' calls, no promises of returns. This is not financial advice.",
    "Do not mention casino, gambling, security incidents, keys, wallets of named people or user names.",
    "Describe merged pull requests in plain words for a listener, not as code.",
    "Keep sections in the fixed order given. Skip a section when its facts are missing.",
    "Colour is welcome (comparisons, rhythm, a wry line) but it may not add facts, numbers, names or dates.",
]

_BANNED_RE = re.compile(
    r"to the moon|guaranteed|can't lose|cannot lose|risk[- ]free|buy now|sell now|get rich|100x|"
    r"financial advice\W+(?:you|we) (?:should|recommend)|as an ai\b|language model",
    re.I,
)

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December"]


# --------------------------------------------------------------------------- formatting

def fmt_int(v: Any) -> str:
    return f"{int(round(float(v))):,}"


def fmt_big(v: Any) -> str:
    x = float(v)
    for div, name in ((1e12, "trillion"), (1e9, "billion"), (1e6, "million")):
        if abs(x) >= div:
            return f"{x / div:.1f} {name}"
    return fmt_int(x)


def fmt_usd(v: Any) -> str:
    return f"${float(v):,.2f}"


def fmt_pct(v: Any) -> str:
    x = float(v)
    return f"{'+' if x > 0 else ''}{x:.2f}%"


def pretty_date(date: str) -> str:
    try:
        d = datetime.strptime(date, "%Y-%m-%d")
        return f"{MONTHS[d.month - 1]} {d.day}, {d.year}"
    except Exception:
        return date


def pretty_time(as_of: str) -> str:
    return (as_of or "")[11:16] + " UTC" if len(as_of or "") >= 16 else ""


def local_label(facts: Dict[str, Any]) -> str:
    """'06:05 CET' in listener time; falls back to the UTC stamp for hand-built facts."""
    if facts.get("local_time") and facts.get("tz"):
        return f"{facts['local_time']} {facts['tz']}"
    return f"{pretty_date(facts.get('date', ''))}, {pretty_time(facts.get('as_of', ''))}".strip(", ")


def edition_name(facts: Dict[str, Any]) -> str:
    return facts.get("slot") if facts.get("slot") in ("morning", "evening") else "daily"


def _join(items: List[str]) -> str:
    items = [i for i in items if i]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


# --------------------------------------------------------------------------- sections (template)

def build_sections(facts: Dict[str, Any]) -> List[Dict[str, str]]:
    """Ordered sections {id, heading, text}. Missing facts -> section is skipped."""
    s: List[Dict[str, str]] = []
    as_of = local_label(facts)
    chain, hist = facts.get("chain") or {}, facts.get("history") or {}

    if chain:
        bits = [f"As of {as_of}, the MN2 chain is at block {fmt_int(chain['block_height'])}."]
        if "masternode_count" in chain:
            line = f"{fmt_int(chain['masternode_count'])} masternodes are online"
            if "connections" in chain:
                line += f" and the node has {fmt_int(chain['connections'])} peer connections"
            bits.append(line + ".")
        if "circulating_supply" in chain:
            bits.append(f"Circulating supply is {fmt_big(chain['circulating_supply'])} MN2.")
        if "difficulty" in chain:
            bits.append(f"Difficulty sits at {fmt_int(chain['difficulty'])}.")
        if "network_hashps" in chain:
            bits.append(f"Network hash rate is about {fmt_big(chain['network_hashps'])} hashes per second.")
        if "mn2_usd_price" in chain:
            price = f"MN2 trades at {fmt_usd(chain['mn2_usd_price'])}"
            if "price_change_pct" in hist and "window_hours" in hist:
                price += f", {fmt_pct(hist['price_change_pct'])} over the last {hist['window_hours']:g} hours"
            bits.append(price + ".")
        if "blocks_in_window" in hist and "window_hours" in hist:
            bits.append(f"The chain added {fmt_int(hist['blocks_in_window'])} blocks in those {hist['window_hours']:g} hours.")
        if "pool_total_staked" in chain and "pool_apr_percent" in chain:
            bits.append(
                f"The staking pool holds about {fmt_int(chain['pool_total_staked'])} MN2 at a variable "
                f"{chain['pool_apr_percent']:g} percent APR."
            )
        sl = facts.get("since_last") or {}
        if sl.get("hours") and "blocks" in sl:
            bits.append(f"Since the last briefing, {sl['hours']:g} hours ago, the chain moved {fmt_int(sl['blocks'])} blocks.")
        s.append({"id": "chain", "heading": "Chain watch", "text": " ".join(bits)})

    changes = facts.get("changes") or []
    new_changes = facts.get("changes_new")
    if changes:
        if new_changes is not None and (facts.get("since_last") or {}).get("hours"):
            if new_changes:
                shown = new_changes[:6]
                lines = [f"{len(shown)} new change{'s' if len(shown) != 1 else ''} merged since the last briefing."]
            else:
                shown = changes[:2]
                lines = ["Nothing new was merged since the last briefing. The latest changes are:"]
        else:
            shown = changes[:6]
            lines = [f"{len(changes)} change{'s' if len(changes) != 1 else ''} shipped to the codebase recently."]
        for c in shown:
            lines.append(f"Pull request {c['pr']}, merged {pretty_date(c['date'])}: {c['title']}.")
        s.append({"id": "changes", "heading": "Under the hood", "text": " ".join(lines)})

    eco, ex = facts.get("economy") or {}, facts.get("exchange") or {}
    money: List[str] = []
    if eco:
        money.append(
            f"On the site economy, {fmt_int(eco['users_tracked'])} users are tracked with {fmt_int(eco['views_total'])} "
            f"views counted so far." if "users_tracked" in eco and "views_total" in eco else ""
        )
        if "weekly_earners" in eco:
            money.append(f"{fmt_int(eco['weekly_earners'])} of them earned MN2 this week.")
        if "daily_cap_mn2" in eco:
            money.append(f"The daily earning cap per person is {eco['daily_cap_mn2']:g} MN2.")
    if ex:
        pairs = _join([str(p) for p in ex.get("tradeable_pairs") or []][:4])
        line = f"The exchange lists {fmt_int(ex['asset_count'])} assets"
        if pairs:
            line += f", with MN2 pairs {pairs}"
        if ex.get("paper_mode") is False:
            line += ", and it is running in live mode, not paper mode"
        money.append(line + ".")
    money = [m for m in money if m]
    if money:
        s.append({"id": "money", "heading": "Economy and exchange", "text": " ".join(money)})

    nft = facts.get("nft") or {}
    if nft:
        t = (f"The NFT market has {fmt_int(nft['editions'])} editions with {fmt_int(nft['total_supply'])} items in total supply; "
             f"{fmt_int(nft['total_minted'])} of those have been minted.")
        if "open_listings" in nft:
            t += f" There are {fmt_int(nft['open_listings'])} open resale listings"
            if "floor_price_coins" in nft:
                t += f", the lowest at {fmt_int(nft['floor_price_coins'])} shop coins"
            t += "."
        sl = facts.get("since_last") or {}
        if sl.get("nft_minted_delta"):
            t += f" That is {fmt_int(sl['nft_minted_delta'])} newly minted since the last briefing."
        s.append({"id": "nft", "heading": "NFT corner", "text": t})

    news = facts.get("news") or []
    if news:
        parts = []
        for n in news[:4]:
            parts.append(f"{n['title']}, from {pretty_date(n['date'])}." if n.get("date") else f"{n['title']}.")
        s.append({"id": "headlines", "heading": "Headlines", "text": " ".join(parts)})
    ex = facts.get("explainer") or {}
    if ex.get("text"):
        s.append({"id": "explainer", "heading": ex.get("topic") or "Did you know", "text": ex["text"]})
    return s


def template_summary(facts: Dict[str, Any]) -> str:
    chain, hist = facts.get("chain") or {}, facts.get("history") or {}
    parts = []
    if "mn2_usd_price" in chain:
        p = f"MN2 at {fmt_usd(chain['mn2_usd_price'])}"
        if "price_change_pct" in hist and "window_hours" in hist:
            p += f" ({fmt_pct(hist['price_change_pct'])} in {hist['window_hours']:g} hours)"
        parts.append(p)
    if "masternode_count" in chain:
        parts.append(f"{fmt_int(chain['masternode_count'])} masternodes")
    n = len(facts.get("changes") or [])
    if n:
        parts.append(f"{n} site update{'s' if n != 1 else ''}")
    ex = (facts.get("explainer") or {}).get("topic")
    text = ", ".join(parts)
    if ex:
        text += f". Plus: {ex}" if text else ex
    return (text[:1].upper() + text[1:] + ".") if text else "Daily MN2 and MasterNoder.dk report."


def template_article(facts: Dict[str, Any]) -> Dict[str, Any]:
    sections = build_sections(facts)
    chain = facts.get("chain") or {}
    n_changes = len(facts.get("changes") or [])
    title = f"MasterNoder {edition_name(facts)} report, {pretty_date(facts.get('date', ''))}"
    if chain:
        title += f": block {fmt_int(chain['block_height'])}"
    if n_changes:
        title += f" and {n_changes} site update{'s' if n_changes != 1 else ''}"
    return {"title": title, "summary": template_summary(facts), "sections": sections, "writer": "template"}


def template_script(facts: Dict[str, Any], article: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    sections = (article or template_article(facts))["sections"]
    date = pretty_date(facts.get("date", ""))
    ed = edition_name(facts)
    greeting = {"morning": "Good morning", "evening": "Good evening"}.get(ed, "Hi")
    show = f"{SHOW_NAME}, {ed} edition" if ed in ("morning", "evening") else SHOW_NAME
    segs: List[Dict[str, str]] = [{
        "id": "intro", "heading": "Cold open",
        "text": f"{greeting}, this is {HOST_NAME} with the {show} for {date}. "
                f"Every number you hear was read from the live site when this episode was made. Here is what is going on.",
    }]
    lead_in = {
        "chain": "First, the chain.", "changes": "Next, under the hood.",
        "money": "Now the money side.", "nft": "A quick stop at the NFT corner.", "headlines": "And the headlines.",
        "explainer": "Before I go, something to take with you.",
    }
    for sec in sections:
        segs.append({"id": sec["id"], "heading": sec["heading"], "text": f"{lead_in.get(sec['id'], '')} {sec['text']}".strip()})
    segs.append({
        "id": "outro", "heading": "Sign-off",
        "text": "That is the briefing. None of this is financial advice, just the numbers as the site sees them. "
                f"The full written report and a text version of this episode are on masternoder.dk slash news. "
                f"I am {HOST_NAME}, {'enjoy the rest of your day' if ed == 'morning' else 'have a good night'}.",
    })
    return {"segments": segs, "writer": "template"}


# --------------------------------------------------------------------------- LLM path

def _facts_block(facts: Dict[str, Any]) -> str:
    slim = {k: v for k, v in facts.items() if k not in ("sources", "digest", "source_ok")}
    return json.dumps(slim, ensure_ascii=False, separators=(",", ":"))


def _facts_for_prompt(facts: Dict[str, Any]) -> str:
    return json.dumps({k: v for k, v in facts.items() if k not in ("sources", "digest", "source_ok", "style")},
                      ensure_ascii=False, separators=(",", ":"))


def _style_block(facts: Dict[str, Any]) -> str:
    st = facts.get("style") or {}
    lines = []
    if st.get("angle"):
        lines.append("TODAY'S ANGLE: " + st["angle"])
    if st.get("avoid_openers"):
        lines.append("Do not reuse these recent openings or anything close to them: "
                     + " | ".join(f'"{o}"' for o in st["avoid_openers"]))
    ed = edition_name(facts)
    if ed != "daily":
        lines.append(f"This is the {ed} edition: greet the listener for the {ed} and, in the evening, look back on the day; "
                     "in the morning, look at what is ahead.")
    return "\n".join(lines)


def article_prompt(facts: Dict[str, Any]) -> str:
    return (
        "Write today's written report for the MasterNoder.dk news page.\n"
        "Format: JSON only, no markdown fence: "
        '{"title": str, "summary": str (max 220 chars), "sections": [{"id": str, "heading": str, "text": str}]}.\n'
        "Section ids and order: chain, changes, money, nft, headlines, explainer (skip a section when facts are missing; "
        "the explainer section re-tells FACTS.explainer in your own words). "
        "Each section is 2-5 sentences. The title may be punchy but must be true; no clickbait.\n"
        + _style_block(facts) + "\n"
        "RULES:\n- " + "\n- ".join(STYLE_RULES) + "\n\nFACTS:\n" + _facts_for_prompt(facts)
    )


def script_prompt(facts: Dict[str, Any], article: Dict[str, Any]) -> str:
    return (
        "Write the spoken script for today's episode, based on the written report below.\n"
        "Format: JSON only, no markdown fence: "
        '{"segments": [{"id": str, "heading": str, "text": str}]}. First segment id "intro" (cold open, one hook, '
        f"say who you are and the date), then one segment per report section, last segment id \"outro\" "
        "(not financial advice, point to masternoder.dk/news, sign off). "
        "Write for the ear: mix short and longer sentences, no bullet lists, no markdown, no URLs with slashes (say 'slash'). "
        "Make it sound like a person talking: an opening that earns attention, one fresh comparison, natural "
        "transitions between segments (not 'next segment'), and a sign-off with a little personality. "
        "Target 450-800 words in total.\n" + _style_block(facts) + "\nRULES:\n- " + "\n- ".join(STYLE_RULES)
        + "\n\nFACTS:\n" + _facts_for_prompt(facts)
        + "\n\nREPORT:\n" + json.dumps(article.get("sections"), ensure_ascii=False)
    )


def _parse_json(text: str) -> Optional[Dict[str, Any]]:
    if not text:
        return None
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        data = json.loads(t)
    except Exception:
        m = re.search(r"\{.*\}", t, re.S)
        if not m:
            return None
        try:
            data = json.loads(m.group(0))
        except Exception:
            return None
    return data if isinstance(data, dict) else None


LLM_PROVIDER_ENV = "PODCAST_LLM_PROVIDER"   # optional: force one provider, e.g. openai, anthropic, groq, gemini
LLM_MODEL_ENV = "PODCAST_LLM_MODEL"         # optional: model override for that provider
LLM_TIMEOUT_SEC = 90                        # llm_service's 10 s default is too short for a full script


def llm_status() -> Dict[str, Any]:
    """Which provider the writer would use. Names only, never keys."""
    try:
        from backend.services import llm_service
        configured = list(llm_service.configured_providers())
    except Exception:
        configured = []
    forced = (os.environ.get(LLM_PROVIDER_ENV) or "").strip().lower() or None
    if forced and forced in configured:
        chosen = forced
    else:
        chosen = configured[0] if configured else None
    return {"configured_providers": configured, "forced_provider": forced, "will_use": chosen,
            "mode": "llm" if chosen else "template"}


def _default_llm(system: str, prompt: str, max_tokens: int) -> Optional[str]:
    from backend.services import llm_service
    if not llm_service.is_available():
        return None
    forced = (os.environ.get(LLM_PROVIDER_ENV) or "").strip().lower() or None
    model = (os.environ.get(LLM_MODEL_ENV) or "").strip() or None
    kwargs: Dict[str, Any] = {"temperature": 0.8, "max_tokens": max_tokens, "timeout": LLM_TIMEOUT_SEC, "task_type": "default"}
    if forced and forced in llm_service.configured_providers():
        kwargs["provider"] = forced
        if model:
            kwargs["model"] = model
    resp = llm_service.complete(prompt, system_prompt=system, **kwargs)
    return resp.content if resp.success else None


def _clean_sections(raw: Any) -> List[Dict[str, str]]:
    out = []
    for s in raw or []:
        if isinstance(s, dict) and str(s.get("text") or "").strip():
            out.append({
                "id": re.sub(r"[^a-z0-9_-]", "", str(s.get("id") or "").lower()) or f"s{len(out)}",
                "heading": str(s.get("heading") or "").strip()[:80],
                "text": re.sub(r"\s+", " ", str(s["text"])).strip(),
            })
    return out


def validate_text(text: str, facts: Dict[str, Any]) -> Optional[str]:
    """Return a rejection reason, or None when the text is grounded and clean."""
    if _BANNED_RE.search(text):
        return "banned_phrase"
    bad = ungrounded_numbers(text, facts)
    if bad:
        return "ungrounded_numbers:" + ",".join(bad[:5])
    return None


def _retry_note(reason: str) -> str:
    return ("\n\nYour previous answer was rejected (" + reason + "). Answer again in the same JSON format, using only "
            "numbers that appear in FACTS and none of the banned hype phrases.")


def write_article(facts: Dict[str, Any], *, llm: Optional[Callable[[str, str, int], Optional[str]]] = None,
                  use_llm: bool = True) -> Dict[str, Any]:
    fallback = template_article(facts)
    if not use_llm:
        fallback["note"] = "llm_disabled"
        return fallback
    prompt, reason = article_prompt(facts), "llm_unusable"
    for attempt in range(2):  # one retry, told what was wrong
        try:
            raw = (llm or _default_llm)(HOST_PERSONA, prompt, 1800)
        except Exception as exc:
            fallback["note"] = f"llm_error:{str(exc)[:80]}"
            return fallback
        data = _parse_json(raw or "")
        secs = _clean_sections((data or {}).get("sections"))
        title = str((data or {}).get("title") or "").strip()
        summary = str((data or {}).get("summary") or "").strip()
        if not data or len(secs) < 2 or not title or not summary:
            reason = "llm_unusable"
        else:
            bad = validate_text(" ".join([title, summary] + [x["text"] for x in secs]), facts)
            if not bad:
                return {"title": title[:140], "summary": summary[:240], "sections": secs, "writer": "llm", "attempts": attempt + 1}
            reason = f"llm_rejected:{bad}"
        prompt = article_prompt(facts) + _retry_note(reason)
    fallback["note"] = reason
    return fallback


def write_script(facts: Dict[str, Any], article: Dict[str, Any], *,
                 llm: Optional[Callable[[str, str, int], Optional[str]]] = None, use_llm: bool = True) -> Dict[str, Any]:
    fallback = template_script(facts, article)
    if not use_llm:
        fallback["note"] = "llm_disabled"
        return fallback
    prompt, reason = script_prompt(facts, article), "llm_unusable"
    for attempt in range(2):
        try:
            raw = (llm or _default_llm)(HOST_PERSONA, prompt, 3000)
        except Exception as exc:
            fallback["note"] = f"llm_error:{str(exc)[:80]}"
            return fallback
        segs = _clean_sections((_parse_json(raw or "") or {}).get("segments"))
        words = sum(len(x["text"].split()) for x in segs)
        if len(segs) < 3 or segs[0]["id"] != "intro" or segs[-1]["id"] != "outro" or not 150 <= words <= 1400:
            reason = "llm_unusable"
        else:
            bad = validate_text(" ".join(x["text"] for x in segs), facts)
            if not bad:
                return {"segments": segs, "writer": "llm", "attempts": attempt + 1}
            reason = f"llm_rejected:{bad}"
        prompt = script_prompt(facts, article) + _retry_note(reason)
    fallback["note"] = reason
    return fallback


# --------------------------------------------------------------------------- outputs

def speech_text(segments: List[Dict[str, str]]) -> str:
    """Plain text for TTS: one paragraph per segment, symbols spelled out."""
    paras = []
    for seg in segments:
        t = seg["text"]
        t = re.sub(r"https?://\S+", "", t)
        t = re.sub(r"\b([A-Z0-9]{2,5})/([A-Z0-9]{2,5})\b", r"\1 to \2", t)  # MN2/USDT -> MN2 to USDT
        t = t.replace("MN2", "M N 2").replace("NFT", "N F T").replace("APR", "A P R")
        t = re.sub(r"\bPull request (\d+)", r"Pull request number \1", t)
        t = re.sub(r"[*_#\[\]]", "", t)
        paras.append(re.sub(r"\s+", " ", t).strip())
    return "\n\n".join(p for p in paras if p)


def chapters_for(segments: List[Dict[str, str]]) -> List[Dict[str, Any]]:
    out, t = [], 0.0
    for seg in segments:
        out.append({"title": seg["heading"] or seg["id"], "start_sec": int(t)})
        t += len(seg["text"].split()) / WORDS_PER_SECOND
    return out


def estimate_duration_sec(segments: List[Dict[str, str]]) -> int:
    return max(30, int(sum(len(s["text"].split()) for s in segments) / WORDS_PER_SECOND))


def article_markdown(article: Dict[str, Any], facts: Dict[str, Any]) -> str:
    lines = [f"# {article['title']}", "", f"*{article['summary']}*", ""]
    for s in article["sections"]:
        lines += [f"## {s['heading']}", "", s["text"], ""]
    lines += [
        "---",
        f"Data as of {facts.get('as_of')} UTC from the MasterNoder.dk public API and the project's merge history. "
        "Not financial advice.",
    ]
    return "\n".join(lines) + "\n"


def script_markdown(script: Dict[str, Any], title: str) -> str:
    lines = [f"# {SHOW_NAME} - {title}", f"Host: {HOST_NAME}", ""]
    for s in script["segments"]:
        lines += [f"## [{s['heading']}]", "", f"**{HOST_NAME.split()[0].upper()}:** {s['text']}", ""]
    return "\n".join(lines) + "\n"
