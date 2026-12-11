"""解析小型車費率：從 FareInfo 結構化規則與官方 payex 文字保守推算時費與每日上限。

本模組僅負責顯示字串，不會影響推薦排序，也不需要任何網路或資料庫連線。
"""

import json
import re
from datetime import datetime
from zoneinfo import ZoneInfo

TAIPEI = ZoneInfo("Asia/Taipei")

SMALL_CAR_TYPES = {"C", "CM"}
CAP_PHRASES = ("當日最高", "每日最高", "24 小時最高", "24小時最高", "上限")
# 費用數字若與這些字眼同一段，通常是月租／計次／溢時費率，不得視為每日上限。
# 「當日最高上限20小時計」等數字是時數或次數，不能顯示成金額。
NON_MONEY_UNITS = ("小時", "時", "次", "分", "天", "日", "格")
SKIP_CAP_TOKENS = (
    "月租", "月票", "每月", "月繳", "月費", "雙月",
    "每次", "計次", "每小時", "半小時", "加收", "逾時",
)

HALF_HOUR_RE = re.compile(r"每半小時\s*(\d+(?:\.\d+)?)\s*元?")
HOUR_RE = re.compile(r"每小時\s*(\d+(?:\.\d+)?)\s*元?")
PER_HOUR_RE = re.compile(r"(\d+(?:\.\d+)?)\s*元?\s*[／/]\s*(?:每?小)?時")
# 官方金額可能寫成「1,200」；千分位要整段吃下，否則只會讀到 1。
NUMBER_RE = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")
# 「上限100元/次」「100元（每次）」「100元/每次」是每次收費，不是每日上限。
PER_ENTRY_RE = re.compile(r"元?\s*[/／（(]?\s*每?次")
CLAUSE_SEPARATOR_RE = re.compile(r"[，,；;。\n]")

UNKNOWN_LABEL = "官方未標示"
UNPARSED_LABEL = "請查看官方費率"
AMBIGUITY_NOTE = "依日期、活動或現場公告"
UNPARSED_NOTE = "官方費率格式較複雜"
# FareInfo 沒有星期欄位；週末／假日查詢遇到這些詞時，結構化單價可能是平日價。
HOLIDAY_FEE_TOKENS = ("週六", "週日", "假日", "放假", "例假")

# 只有獨立段落開頭的「機車／重機」才切換車種；「含大型重型機車」仍屬小型車說明。
MOTORCYCLE_SECTION_RE = re.compile(
    r"(?:^|[，,；;。\n])\s*(?:機車|重機)\s*(?=[:：每計月\d])")
# 依官方常見寫法切出平日、週末與假日條件；時段內若仍有多種價格就保守顯示範圍。
DAY_MARKER_RE = re.compile(
    r"(?:週|周|星期)一\s*(?:至|到|[-~～])\s*(?:(?:週|周|星期)?五)|平日|"
    r"(?:週|周|星期)六\s*(?:至|到|[-~～])\s*(?:(?:週|周|星期)?日)|週末|"
    r"國定假日|例假日|假日")
OFFICIAL_FEE_HINT_RE = re.compile(
    r"費率|計時|計次|每小時|半小時|免費|\d+(?:\.\d+)?\s*元")


def _normalize_rules(fare_rules_json):
    """把 FareInfo JSON 轉成 FareRule 清單；格式無效時回傳空清單。"""
    if not fare_rules_json:
        return []
    try:
        data = json.loads(fare_rules_json)
    except (ValueError, TypeError):
        return []
    if not isinstance(data, dict):
        return []
    rules = data.get("FareRule")
    if rules is None:
        return []
    if isinstance(rules, dict):
        rules = [rules]
    if not isinstance(rules, list):
        return []
    return rules


def _parse_minutes(value):
    """把 0800／2400 四碼或 08／24 兩碼（官方 XML，整點）時刻轉成分鐘數；格式不符時回傳 None。"""
    digits = re.sub(r"\D", "", str(value or ""))
    if len(digits) == 2:
        digits += "00"
    if len(digits) != 4:
        return None
    minutes = int(digits[:2]) * 60 + int(digits[2:])
    if minutes > 24 * 60:
        return None
    return minutes


def _in_range(minute, start, end):
    """判斷分鐘是否落在費率時段；跨越午夜（如 2200–0800）或 2400 終點皆支援。"""
    if start == end:
        return False
    if start < end:
        return start <= minute < end
    return minute >= start or minute < end


def _price_from_rate(value):
    """從 ParkingRates 取出第一個金額；無法解析或非正值時回傳 None。"""
    match = NUMBER_RE.search(str(value or ""))
    if not match:
        return None
    price = round(float(match.group(0).replace(",", "")))
    return price if price > 0 else None


def _is_hourly_rate_type(rate_type):
    """只有 RateType 1（計時）可作為每小時費率；相容 1.0／01 等資料寫法。"""
    try:
        return float(str(rate_type or "")) == 1.0
    except ValueError:
        return False


def _structured_hourly_prices(fare_rules_json, arrival_time):
    """回傳抵達時段內適用的小型車計時費率，去重複後依序排列。"""
    if arrival_time.tzinfo is not None:
        local = arrival_time.astimezone(TAIPEI)
    else:
        local = arrival_time
    minute = local.hour * 60 + local.minute
    prices = []
    for rule in _normalize_rules(fare_rules_json):
        if not isinstance(rule, dict):
            continue
        if rule.get("ParkingType") not in SMALL_CAR_TYPES:
            continue  # 機車／月租規則一律不列入。
        if not _is_hourly_rate_type(rule.get("RateType")):
            continue  # 只有 RateType 1（計時）可作為每小時費率。
        start = _parse_minutes(rule.get("ChargeableSTime"))
        end = _parse_minutes(rule.get("ChargeableETime"))
        if start is None or end is None:
            continue
        if not _in_range(minute, start, end):
            continue
        price = _price_from_rate(rule.get("ParkingRates"))
        if price is None:
            continue
        prices.append(price)
    return list(dict.fromkeys(prices))


def _small_car_segment(fee_info):
    """切出獨立機車費率段落前的小型車文字，不誤切「大型重型機車」。"""
    if not fee_info:
        return ""
    text = str(fee_info)
    match = MOTORCYCLE_SECTION_RE.search(text)
    if match:
        return text[:match.start()]
    return text


def _hourly_prices_from_segment(segment):
    """從已確認的小型車文字段解析時費；每半小時價格換算成一小時。"""
    if not segment:
        return []
    prices = []
    for match in HOUR_RE.finditer(segment):
        price = _price_from_rate(match.group(1))
        if price is not None:
            prices.append(price)
    for match in PER_HOUR_RE.finditer(segment):
        price = _price_from_rate(match.group(1))
        if price is not None:
            prices.append(price)
    for match in HALF_HOUR_RE.finditer(segment):
        price = _price_from_rate(match.group(1))
        if price is not None:
            prices.append(price * 2)
    return list(dict.fromkeys(prices))


def _hourly_prices_from_text(fee_info):
    """從小型車文字段解析所有可能時費，供無日期條件時保守顯示範圍。"""
    return _hourly_prices_from_segment(_small_car_segment(fee_info))


def _day_marker_kind(marker):
    """把官方日期標題歸類成平日、週末、泛假日或國定假日。"""
    compact = re.sub(r"\s", "", marker)
    if compact == "平日" or compact.startswith(("週一", "周一", "星期一")):
        return "weekday"
    if compact == "週末" or compact.startswith(("週六", "周六", "星期六")):
        return "weekend"
    if compact in {"假日", "例假日"}:
        return "nonweekday"
    return "holiday"


def _day_kind_matches(marker_kind, clause, day_kind):
    """判斷日期條件是否適用；週末條款明列放假日時也可套用國定假日。"""
    if day_kind == "weekday":
        return marker_kind == "weekday"
    if day_kind == "weekend":
        return marker_kind in {"weekend", "nonweekday"}
    if day_kind == "holiday":
        if marker_kind in {"holiday", "nonweekday"}:
            return True
        return marker_kind == "weekend" and any(
            token in clause for token in HOLIDAY_FEE_TOKENS)
    return False


def _hourly_prices_for_day_from_text(fee_info, day_kind):
    """只取符合抵達日條件的文字時費；沒有明確日期標題時回傳空清單。"""
    segment = _small_car_segment(fee_info)
    markers = list(DAY_MARKER_RE.finditer(segment))
    prices = []
    for index, marker in enumerate(markers):
        end = markers[index + 1].start() if index + 1 < len(markers) else len(segment)
        clause = segment[marker.start():end]
        if _day_kind_matches(_day_marker_kind(marker.group(0)), clause, day_kind):
            prices.extend(_hourly_prices_from_segment(clause))
    return list(dict.fromkeys(prices))


def _has_official_fee_description(fee_info):
    """官方有費率相關原文但無法安全換算時，避免誤稱官方沒有標示。"""
    return bool(fee_info and OFFICIAL_FEE_HINT_RE.search(str(fee_info)))


def _cap_amount(text):
    """取上限詞後的第一個數字；數字前出現跳過字眼或後接非金額單位時不是每日上限。"""
    match = NUMBER_RE.search(text)
    rest = text[match.end():].lstrip() if match else ""
    if not match or rest.startswith(NON_MONEY_UNITS) or PER_ENTRY_RE.match(rest):
        return None
    # 只看數字之前：「當日最高200元，月租4000元」後段的月租不影響前面的上限。
    if any(token in text[:match.start()] for token in SKIP_CAP_TOKENS):
        return None
    return _price_from_rate(match.group(0))


def _daily_cap_from_text(fee_info):
    """只在小型車段且含認可上限詞時取上限金額；月租、計次、溢時等不得使用。

    上限詞前只看同一句（逗號、分號後才開始），例如「月租上限 3000」「每次停車上限 100」；
    前一句的「每小時40元，」不能讓後面的「當日最高」失效。
    """
    segment = _small_car_segment(fee_info)
    if not segment:
        return None
    before_window = 6
    after_window = 12
    for phrase in CAP_PHRASES:
        pos = segment.find(phrase)
        while pos != -1:
            before = CLAUSE_SEPARATOR_RE.split(
                segment[max(0, pos - before_window): pos])[-1]
            after = segment[pos + len(phrase): pos + len(phrase) + after_window]
            if not any(token in before for token in SKIP_CAP_TOKENS):
                cap = _cap_amount(after)
                if cap is not None:
                    return cap
            pos = segment.find(phrase, pos + 1)
    return None


def _describe_hourly(prices):
    """依費率清單組出顯示標籤與信心等級；單一金額精確，多個金額回傳區間。"""
    unique = sorted(set(prices))
    if len(unique) == 1:
        return f"{unique[0]} 元／時", "exact"
    return f"{unique[0]}～{unique[-1]} 元／時", "range"


def build_fee_summary(fare_rules_json: str | None, fee_info: str | None,
                      arrival_time: datetime, day_kind: str) -> dict:
    """組合小型車時費與每日上限的顯示字串；資料不足時絕不臆測金額。

    結構化 FareInfo 規則有效時以規則為準，官方文字僅用於每日上限與歧異備註；
    day_kind 保留給後續推薦排序使用，本任務（純顯示）不納入推算。
    """
    if day_kind == "makeup_workday":
        # 補班日依平日費率收費，避免同時套用平日與假日條款而顯示區間。
        day_kind = "weekday"
    structured = _structured_hourly_prices(fare_rules_json, arrival_time)
    text_prices = _hourly_prices_from_text(fee_info)
    day_prices = _hourly_prices_for_day_from_text(fee_info, day_kind)
    cap = _daily_cap_from_text(fee_info)

    hourly_label = UNKNOWN_LABEL
    # 只有單一確定時費才提供比較值；區間與未知費率保持 None，避免誤標最便宜。
    hourly_value = None
    selected_prices = []
    confidence = "unknown"
    note = None
    if day_prices:
        # 文字有明確平假日條件時，依抵達日選價；多個時段仍以範圍誠實呈現。
        hourly_label, confidence = _describe_hourly(day_prices)
        selected_prices = day_prices
        if confidence == "range":
            note = AMBIGUITY_NOTE
    elif structured:
        day_dependent = day_kind in {"weekend", "holiday"} and any(
            token in str(fee_info or "") for token in HOLIDAY_FEE_TOKENS)
        if day_dependent and len(set(text_prices)) > 1:
            # 官方結構化規則不含星期，改顯示官方文字中的價格範圍，避免報出錯誤單價。
            hourly_label, confidence = _describe_hourly(text_prices)
            selected_prices = text_prices
            note = AMBIGUITY_NOTE
        else:
            hourly_label, confidence = _describe_hourly(structured)
            selected_prices = structured
            if len(set(text_prices)) > 1:
                note = AMBIGUITY_NOTE
    elif text_prices:
        hourly_label, confidence = _describe_hourly(text_prices)
        selected_prices = text_prices
        if confidence == "range":
            note = AMBIGUITY_NOTE
    elif _has_official_fee_description(fee_info):
        hourly_label = UNPARSED_LABEL
        confidence = "unparsed"
        note = UNPARSED_NOTE

    if confidence == "exact" and selected_prices:
        hourly_value = sorted(set(selected_prices))[0]

    return {
        "hourly_fee_label": hourly_label,
        "hourly_fee_value": hourly_value,
        "daily_cap_label": f"{cap} 元" if cap is not None else UNKNOWN_LABEL,
        "fee_note": note,
        "fee_confidence": confidence,
    }
