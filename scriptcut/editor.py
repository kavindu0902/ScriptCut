"""Word-level edit decisions: fillers, retakes, silence gaps, padding, frames."""
import math
import re
from difflib import SequenceMatcher

FPS = {
    "23.976": {"key": "23.976", "fps": 24000 / 1001, "timebase": 24, "ntsc": True, "dropFrame": False, "frameDuration": "1001/24000s"},
    "24": {"key": "24", "fps": 24.0, "timebase": 24, "ntsc": False, "dropFrame": False, "frameDuration": "1/24s"},
    "25": {"key": "25", "fps": 25.0, "timebase": 25, "ntsc": False, "dropFrame": False, "frameDuration": "1/25s"},
    "29.97": {"key": "29.97", "fps": 30000 / 1001, "timebase": 30, "ntsc": True, "dropFrame": True, "frameDuration": "1001/30000s"},
    "30": {"key": "30", "fps": 30.0, "timebase": 30, "ntsc": False, "dropFrame": False, "frameDuration": "1/30s"},
    "50": {"key": "50", "fps": 50.0, "timebase": 50, "ntsc": False, "dropFrame": False, "frameDuration": "1/50s"},
    "60": {"key": "60", "fps": 60.0, "timebase": 60, "ntsc": False, "dropFrame": False, "frameDuration": "1/60s"},
}

STOPWORDS = frozenset({
    "a", "an", "the", "and", "or", "but", "if", "to", "of", "in", "on", "at", "for", "from", "by", "with",
    "is", "are", "was", "were", "be", "been", "being", "am",
    "i", "you", "he", "she", "it", "we", "they", "me", "him", "her", "us", "them",
    "my", "your", "his", "its", "our", "their",
    "this", "that", "these", "those",
    "so", "just", "then", "than", "too", "very", "really", "quite",
    "do", "does", "did", "done", "have", "has", "had",
    "not", "no", "yes", "ok", "okay", "um", "uh", "hmm", "mm",
})

GAP_SHOW_SEC = 0.05
MIN_RETAKE_WORDS = 4
MAX_RETAKE_WORDS = 14


def clamp(value, low, high):
    if value != value:
        return low
    return low if value < low else high if value > high else value


def fps_info(key):
    return FPS.get(str(key), FPS["30"])


def exact_fps(key):
    return fps_info(key)["fps"]


def normalize_word(text):
    text = str(text or "").lower().replace("'", "")
    return re.sub(r"[^\w]+", "", text, flags=re.UNICODE)


def is_gap(token):
    return isinstance(token, dict) and token.get("kind") == "gap"


def is_word(token):
    return isinstance(token, dict) and token.get("kind") != "gap"


def words_of(tokens):
    return [t for t in (tokens or []) if is_word(t)]


def nontrivial(text):
    word = normalize_word(text)
    return bool(word) and word not in STOPWORDS


def filler_lists(fillers):
    singles, phrases = set(), []
    for item in fillers or []:
        parts = [normalize_word(p) for p in str(item).split() if normalize_word(p)]
        if not parts:
            continue
        if len(parts) == 1:
            singles.add(parts[0])
        else:
            phrases.append(parts)
    phrases.sort(key=len, reverse=True)
    return singles, phrases


def apply_fillers(tokens, fillers):
    """Mark filler words as cut. Manual keep/cut decisions are left alone."""
    tokens = [dict(t) for t in (tokens or [])]
    singles, phrases = filler_lists(fillers)
    word_idx = [i for i, t in enumerate(tokens) if is_word(t)]
    used = set()

    def can_mark(i):
        t = tokens[i]
        return t.get("reason") != "manual"

    for phrase in phrases:
        n = len(phrase)
        for k in range(len(word_idx) - n + 1):
            ids = word_idx[k:k + n]
            if any(i in used for i in ids):
                continue
            got = [normalize_word(tokens[i].get("text")) for i in ids]
            if got == phrase and all(can_mark(i) for i in ids):
                for i in ids:
                    tokens[i]["status"] = "cut"
                    tokens[i]["reason"] = "filler"
                    used.add(i)

    for i in word_idx:
        if i in used or not can_mark(i):
            continue
        if normalize_word(tokens[i].get("text")) in singles:
            tokens[i]["status"] = "cut"
            tokens[i]["reason"] = "filler"
    return tokens


def _keep_words(tokens):
    return [(i, t) for i, t in enumerate(tokens or []) if is_word(t) and t.get("status") == "keep"]


def _window_text(words):
    return " ".join(normalize_word(w.get("text")) for w in words if normalize_word(w.get("text")))


def _nontrivial_count(words):
    return sum(1 for w in words if nontrivial(w.get("text")))


def detect_retakes(tokens, threshold=0.82, window_sec=8.0):
    """Flag earlier failed restarts. Does not cut. Merges overlapping matches."""
    tokens = [dict(t) for t in (tokens or [])]
    for t in tokens:
        if t.get("reason") == "retake" and t.get("status") == "keep":
            t["reason"] = None
            t["retakeGroupId"] = None
        elif t.get("retakeGroupId") and t.get("reason") != "retake":
            t["retakeGroupId"] = None

    kept = _keep_words(tokens)
    n = len(kept)
    matches = []  # (earlier_start, earlier_end, later_start, later_end) indices into kept
    threshold = float(threshold or 0.82)
    window_sec = float(window_sec or 8.0)

    for length in range(MIN_RETAKE_WORDS, MAX_RETAKE_WORDS + 1):
        if n < length * 2:
            continue
        for i in range(0, n - length + 1):
            earlier = [kept[k][1] for k in range(i, i + length)]
            if _nontrivial_count(earlier) < MIN_RETAKE_WORDS:
                continue
            earlier_text = _window_text(earlier)
            if not earlier_text:
                continue
            t0 = earlier[0]["start"]
            for j in range(i + length, n - length + 1):
                later = [kept[k][1] for k in range(j, j + length)]
                if later[0]["start"] - t0 > window_sec + 1e-9:
                    break
                if later[0]["start"] + 1e-9 < earlier[-1]["end"]:
                    continue
                if _nontrivial_count(later) < MIN_RETAKE_WORDS:
                    continue
                later_text = _window_text(later)
                if not later_text:
                    continue
                ratio = SequenceMatcher(None, earlier_text, later_text).ratio()
                if ratio + 1e-12 >= threshold:
                    matches.append((i, i + length - 1, j, j + length - 1, ratio))

    if not matches:
        return tokens

    # Flag only earlier windows. Words that also sit in a later matching window
    # belong to the restart and must not be pulled into the earlier take.
    earlier_idx = set()
    later_idx = set()
    for a0, a1, b0, b1, _ratio in matches:
        earlier_idx.update(range(a0, a1 + 1))
        later_idx.update(range(b0, b1 + 1))
    flag = sorted(earlier_idx - later_idx)
    if not flag:
        return tokens

    groups = []
    start = prev = flag[0]
    for k in flag[1:]:
        if k <= prev + 1:
            prev = k
        else:
            groups.append((start, prev))
            start = prev = k
    groups.append((start, prev))

    for g, (a0, a1) in enumerate(groups, 1):
        gid = f"r{g}"
        words = [kept[k][1] for k in range(a0, a1 + 1)]
        if _nontrivial_count(words) < MIN_RETAKE_WORDS:
            continue
        for k in range(a0, a1 + 1):
            idx = kept[k][0]
            if tokens[idx].get("reason") == "manual":
                continue
            tokens[idx]["retakeGroupId"] = gid
            tokens[idx]["reason"] = "retake"
    return tokens


def cut_earlier_take(tokens, group_id):
    tokens = [dict(t) for t in (tokens or [])]
    for t in tokens:
        if t.get("retakeGroupId") == group_id and is_word(t):
            t["status"] = "cut"
            t["reason"] = "retake"
    return tokens


def keep_take(tokens, group_id):
    tokens = [dict(t) for t in (tokens or [])]
    for t in tokens:
        if t.get("retakeGroupId") == group_id and is_word(t):
            t["status"] = "keep"
            t["reason"] = "manual"
            t["retakeGroupId"] = None
    return tokens


def make_gap(index, start, end, min_silence):
    duration = max(0.0, end - start)
    cut = duration + 1e-9 >= float(min_silence)
    return {
        "id": f"g{index}",
        "kind": "gap",
        "text": "",
        "start": start,
        "end": end,
        "duration": duration,
        "status": "cut" if cut else "keep",
        "reason": "silence" if cut else None,
        "retakeGroupId": None,
    }


def make_word(index, raw):
    start = float(raw.get("start") or 0)
    end = float(raw.get("end") or start)
    if end < start:
        end = start
    return {
        "id": f"w{index}",
        "text": str(raw.get("text") or "").strip(),
        "start": start,
        "end": end,
        "prob": float(raw.get("prob") or 0),
        "status": "keep",
        "reason": None,
        "retakeGroupId": None,
    }


def interleave_gaps(words, duration, min_silence):
    duration = max(0.0, float(duration or 0))
    tokens = []
    t = 0.0
    gid = wid = 0
    ordered = sorted((make_word(i, w) for i, w in enumerate(words or [])), key=lambda w: (w["start"], w["end"]))
    for word in ordered:
        if not word["text"]:
            continue
        if word["start"] - t >= GAP_SHOW_SEC:
            tokens.append(make_gap(gid, t, word["start"], min_silence))
            gid += 1
        word["id"] = f"w{wid}"
        wid += 1
        tokens.append(word)
        t = max(t, word["end"])
    if duration - t >= GAP_SHOW_SEC or (not ordered and duration > 0):
        tokens.append(make_gap(gid, t if ordered else 0.0, duration, min_silence if ordered else duration + 1))
        # silent / no-speech: one full-duration gap, default keep so the clip can still be exported
        if not ordered:
            tokens[-1]["status"] = "keep"
            tokens[-1]["reason"] = None
    return tokens


def apply_silence_status(tokens, min_silence):
    tokens = [dict(t) for t in (tokens or [])]
    for t in tokens:
        if not is_gap(t) or t.get("reason") == "manual":
            continue
        duration = max(0.0, float(t.get("end", 0) - t.get("start", 0)))
        t["duration"] = duration
        if duration + 1e-9 >= float(min_silence):
            t["status"] = "cut"
            t["reason"] = "silence"
        else:
            t["status"] = "keep"
            t["reason"] = None
    return tokens


def rms_hops(pcm_s16le, sample_rate=8000, hop_sec=0.02):
    """Return (rms_db list, hop_sec) from little-endian 16-bit mono PCM."""
    if not pcm_s16le:
        return [], hop_sec
    hop = max(1, int(round(sample_rate * hop_sec)))
    n = len(pcm_s16le) // 2
    hops = []
    i = 0
    while i < n:
        end = min(n, i + hop)
        acc = 0.0
        count = end - i
        for s in range(i, end):
            sample = int.from_bytes(pcm_s16le[s * 2:s * 2 + 2], "little", signed=True) / 32768.0
            acc += sample * sample
        rms = math.sqrt(acc / count) if count else 0.0
        db = 20 * math.log10(rms) if rms > 1e-12 else -120.0
        hops.append(db if db == db else -120.0)
        i = end
    return hops, hop / float(sample_rate)


def peaks_from_pcm(pcm_s16le, buckets):
    buckets = max(1, int(buckets or 1))
    n = len(pcm_s16le) // 2
    peaks = []
    if n <= 0:
        return [0.0] * (buckets * 2)
    for b in range(buckets):
        a = int(b * n / buckets)
        z = int((b + 1) * n / buckets)
        if z <= a:
            z = min(n, a + 1)
        mn = 0
        mx = 0
        for s in range(a, z):
            v = int.from_bytes(pcm_s16le[s * 2:s * 2 + 2], "little", signed=True)
            if v < mn:
                mn = v
            if v > mx:
                mx = v
        peaks.append(mn / 32768.0)
        peaks.append(mx / 32768.0)
    return peaks


def silence_spans_from_rms(rms_db, hop_sec, duration, threshold_db=-35.0, min_silence=0.4):
    spans = []
    n = len(rms_db or [])
    i = 0
    duration = max(0.0, float(duration or 0))
    while i < n:
        if not (rms_db[i] < threshold_db):
            i += 1
            continue
        j = i + 1
        while j < n and rms_db[j] < threshold_db:
            j += 1
        start = clamp(i * hop_sec, 0, duration)
        end = duration if j >= n else clamp(j * hop_sec, 0, duration)
        if end - start + 1e-9 >= min_silence:
            spans.append({"start": start, "end": end})
        i = j
    return spans


def refine_gaps_with_rms(tokens, rms_db, hop_sec, duration, threshold_db=-35.0, min_silence=0.4):
    """Cut keep gaps that are mostly silent by RMS. Do not undo existing silence cuts."""
    if not rms_db:
        return tokens
    tokens = [dict(t) for t in tokens]
    min_silence = float(min_silence or 0.4)
    for t in tokens:
        if not is_gap(t) or t.get("reason") == "manual" or t.get("status") != "keep":
            continue
        start, end = t["start"], t["end"]
        if end <= start or hop_sec <= 0:
            continue
        if (end - start) + 1e-9 < min_silence:
            continue
        i0 = int(clamp(math.floor(start / hop_sec), 0, max(0, len(rms_db) - 1)))
        i1 = int(clamp(math.ceil(end / hop_sec), i0 + 1, len(rms_db)))
        window = rms_db[i0:i1]
        if not window:
            continue
        silent = sum(1 for db in window if db < threshold_db) / len(window)
        if silent >= 0.6:
            t["status"] = "cut"
            t["reason"] = "silence"
    return tokens


def merge_spans(spans):
    if not spans:
        return []
    ordered = sorted(({"start": s["start"], "end": s["end"]} for s in spans), key=lambda s: (s["start"], s["end"]))
    out = [ordered[0]]
    for cur in ordered[1:]:
        prev = out[-1]
        if cur["start"] <= prev["end"] + 1e-9:
            prev["end"] = max(prev["end"], cur["end"])
        else:
            out.append(cur)
    return out


def merge_micro_gaps(spans, min_gap):
    if not spans:
        return []
    min_gap = max(0.0, float(min_gap or 0))
    out = [{"start": spans[0]["start"], "end": spans[0]["end"]}]
    for cur in spans[1:]:
        prev = out[-1]
        if cur["start"] - prev["end"] <= min_gap + 1e-9:
            prev["end"] = max(prev["end"], cur["end"])
        else:
            out.append({"start": cur["start"], "end": cur["end"]})
    return out


def frame_align(spans, duration, fps_key):
    info = fps_info(fps_key)
    fps = info["fps"]
    duration = max(0.0, float(duration or 0))
    file_frames = max(1, round(duration * fps)) if duration > 0 else 0
    if file_frames <= 0:
        return []
    out = []
    prev_end = 0
    for span in spans:
        sf = int(round(clamp(span["start"], 0, duration) * fps))
        ef = int(round(clamp(span["end"], 0, duration) * fps))
        sf = int(clamp(sf, 0, file_frames))
        ef = int(clamp(ef, 0, file_frames))
        if sf < prev_end:
            sf = prev_end
        if ef <= sf:
            continue
        out.append({
            "start": 0.0 if sf == 0 else clamp(sf / fps, 0, duration),
            "end": duration if ef == file_frames else clamp(ef / fps, 0, duration),
            "startFrame": sf,
            "endFrame": ef,
        })
        prev_end = ef
    return out


def kept_segments(tokens, duration, padding=None, min_gap=0.12, fps_key="30"):
    duration = max(0.0, float(duration or 0))
    padding = padding or {}
    pre = max(0.0, float(padding.get("preMs") or 0) / 1000.0)
    post = max(0.0, float(padding.get("postMs") or 0) / 1000.0)
    if duration <= 0:
        return []
    keeps = []
    for t in tokens or []:
        if t.get("status") != "keep":
            continue
        start = clamp(float(t.get("start") or 0) - pre, 0, duration)
        end = clamp(float(t.get("end") or 0) + post, 0, duration)
        if end > start:
            keeps.append({"start": start, "end": end})
    if not keeps:
        return []
    merged = merge_spans(keeps)
    merged = merge_micro_gaps(merged, min_gap)
    return frame_align(merged, duration, fps_key)


def kept_duration_frames(kept):
    return sum(max(0, int(s["endFrame"]) - int(s["startFrame"])) for s in (kept or []))


def stats_for(kept, duration):
    duration = max(0.0, float(duration or 0))
    kept_dur = 0.0
    for s in kept or []:
        kept_dur += max(0.0, float(s.get("end") or 0) - float(s.get("start") or 0))
    kept_dur = min(duration, kept_dur) if duration else 0.0
    cut_dur = max(0.0, duration - kept_dur)
    pct = (cut_dur / duration) * 100 if duration > 0 else 0.0
    if pct != pct:
        pct = 0.0
    return {
        "original": duration,
        "keptDuration": kept_dur,
        "cutDuration": cut_dur,
        "cutPercent": pct,
        "keptCount": len(kept or []),
    }


def containing_segment(kept, start, end):
    mid = (float(start) + float(end)) / 2.0
    for i, seg in enumerate(kept or []):
        if seg["start"] - 1e-4 <= mid <= seg["end"] + 1e-4:
            return i, seg
        if start < seg["end"] and end > seg["start"]:
            return i, seg
    return None, None


def retime_kept_words(tokens, kept, fps_key):
    """Map kept words onto the compressed, frame-rounded output timeline."""
    fps = exact_fps(fps_key)
    kept = list(kept or [])
    out = []
    if not kept or fps <= 0:
        return out
    offsets = []
    acc = 0
    for seg in kept:
        offsets.append(acc / fps)
        acc += max(0, int(seg["endFrame"]) - int(seg["startFrame"]))
    total_out = acc / fps

    for token in tokens or []:
        if not is_word(token) or token.get("status") != "keep":
            continue
        i, seg = containing_segment(kept, token["start"], token["end"])
        if seg is None:
            continue
        src_dur = max(1e-9, float(seg["end"]) - float(seg["start"]))
        out_dur = max(0.0, (int(seg["endFrame"]) - int(seg["startFrame"])) / fps)
        seg_out_start = offsets[i]
        seg_out_end = seg_out_start + out_dur
        rel_start = clamp(float(token["start"]), seg["start"], seg["end"])
        rel_end = clamp(float(token["end"]), seg["start"], seg["end"])
        out_start = seg_out_start + ((rel_start - seg["start"]) / src_dur) * out_dur
        out_end = seg_out_start + ((rel_end - seg["start"]) / src_dur) * out_dur
        out_start = clamp(out_start, seg_out_start, seg_out_end)
        out_end = clamp(out_end, seg_out_start, seg_out_end)
        if out_end < out_start:
            out_end = out_start
        out_start = clamp(out_start, 0, total_out)
        out_end = clamp(out_end, 0, total_out)
        out.append({
            "id": token.get("id"),
            "text": token.get("text") or "",
            "start": out_start,
            "end": out_end,
            "sourceStart": token["start"],
            "sourceEnd": token["end"],
        })
    return out


def toggle_token(tokens, token_id):
    tokens = [dict(t) for t in (tokens or [])]
    for t in tokens:
        if t.get("id") == token_id:
            if t.get("status") == "keep":
                t["status"] = "cut"
            else:
                t["status"] = "keep"
            t["reason"] = "manual"
            break
    return tokens


def derive(data):
    data = data or {}
    tokens = list(data.get("tokens") or [])
    duration = data.get("duration") or 0
    if not tokens and duration > 0:
        tokens = [{
            "id": "g0", "kind": "gap", "text": "", "start": 0.0, "end": float(duration),
            "duration": float(duration), "status": "keep", "reason": None, "retakeGroupId": None,
        }]
    kept = kept_segments(
        tokens,
        duration,
        data.get("padding") or {},
        data.get("minGapToCutSec") or 0,
        data.get("fps") or "30",
    )
    return {
        "keptSegments": kept,
        "stats": stats_for(kept, data.get("duration") or 0),
        "captions": retime_kept_words(data.get("tokens") or [], kept, data.get("fps") or "30"),
    }
