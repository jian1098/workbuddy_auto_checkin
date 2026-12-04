#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""wb_auto.py —— 云端 runner 执行的每日自动化：WorkBuddy 签到 + 派猫猫旅行 + Trae 签到 + Qoder CN 领取 Credits + 豆包签到，结果推飞书。

设计要点：
  1. 一次运行把 WorkBuddy 签到、派猫、Trae 签到、Qoder 领取、豆包签到都做掉；
  2. 先领已到家的旅行积分，再判断能否派新一趟；今日名额已用则不派；
  3. 各项状态分开汇报；
  4. 猫猫失败不污染签到结论 —— 已配置的签到全部成功即整体成功；
  5. 每一项各自可选，未配置凭证的直接跳过。

凭证来自 GitHub Secret（由本机 refresh_buddy_token.py / refresh_trae_token.py / refresh_qoder_token.py / refresh_doubao_cookie.py 注入），只读环境变量，不落盘、不打日志。
"""

import json
import os
import platform
import ssl
import sys
import time
import urllib.error
import urllib.request

DEFAULT_ENDPOINT = "https://copilot.tencent.com"
REQUEST_TIMEOUT = 20
MAX_RETRY = 3

CODE_NO_NETWORK = -1

# Trae 签到配置
TRAE_UA = "Trae/0.1.43"
TRAE_REQ_SOURCE = 1


def log(msg):
    print(msg, flush=True)


def masked(text):
    """把返回体里的 token 类字段脱敏后再落日志。"""
    if isinstance(text, dict):
        out = {}
        for k, v in text.items():
            if isinstance(v, (dict, list)):
                out[k] = masked(v)
            elif isinstance(v, str) and len(v) > 24:
                out[k] = v[:6] + "***" + v[-4:]
            else:
                out[k] = v
        return out
    if isinstance(text, list):
        return [masked(x) for x in text]
    if isinstance(text, str) and len(text) > 200:
        return text[:200] + "..."
    return text


def dig(obj, *keys):
    """逐层取值，任一层缺失返回 None。"""
    for k in keys:
        if isinstance(obj, dict) and k in obj:
            obj = obj[k]
        else:
            return None
    return obj


def as_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def request(url, headers, method="GET", payload=None, retry=True):
    body = None
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    ctx = ssl.create_default_context()
    attempt = 0
    while True:
        attempt += 1
        try:
            with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT, context=ctx) as resp:
                raw = resp.read().decode("utf-8", "replace")
                try:
                    return resp.status, json.loads(raw)
                except ValueError:
                    return resp.status, {"raw": raw[:300]}
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            try:
                body = json.loads(raw)
            except ValueError:
                body = {"raw": raw[:300]}
            # 偶发 3xx（快速轮询时网关会短暂跳转）不是业务结论，退避后重试
            if 300 <= e.code < 400 and attempt < MAX_RETRY:
                log("  · 收到 %d 跳转，%.1fs 后重试（%d/%d）"
                    % (e.code, 2.0 * attempt, attempt, MAX_RETRY))
                import time
                time.sleep(2.0 * attempt)
                continue
            return e.code, body
        except Exception as e:
            # 只对网络抖动与 5xx 重试；写操作靠接口幂等，最多重试一次
            if not retry or attempt >= MAX_RETRY:
                return CODE_NO_NETWORK, {"error": "%s: %s" % (type(e).__name__, e)}
            log("  · 请求异常，%.1fs 后重试（%d/%d）" % (2.0, attempt, MAX_RETRY))
            import time
            time.sleep(2.0)


def get(url, headers):
    return request(url, headers, method="GET")


def post(url, headers, payload=None):
    return request(url, headers, method="POST", payload=payload)


def api_ok(code, body):
    return 200 <= code < 300 and (not isinstance(body, dict) or body.get("code", 0) == 0)


def unwrap(body):
    """真实返回统一是 {code,msg,data} 信封，业务字段都在 data 里。"""
    if isinstance(body, dict) and isinstance(body.get("data"), dict):
        return body["data"]
    return body if isinstance(body, dict) else {}


# ---------------------------------------------------------------- 签到

def run_checkin(headers, endpoint):
    """查状态 → 未签才领。返回 (ok, 汇报 dict)。"""
    scode, sbody = post(endpoint + "/v2/billing/meter/checkin-activity-status", headers)
    log("  [签到-状态] HTTP %s %s" % (scode, json.dumps(masked(sbody), ensure_ascii=False)))

    if scode == CODE_NO_NETWORK:
        return False, {"result": "NETWORK", "report": "网络不可达，签到未完成"}
    if scode in (401, 403):
        return False, {"result": "AUTH", "report": "认证被拒（HTTP %s），请重新运行 refresh_buddy_token.py 注入新 token" % scode}
    if not (200 <= scode < 300):
        return False, {"result": "ERROR", "report": "状态接口异常（HTTP %s）" % scode}

    status = unwrap(sbody)
    if dig(status, "active") is False:
        name = dig(status, "activity_name")
        return True, {"result": "INACTIVE", "report": "签到活动未开启" + ("（%s）" % name if name else "")}

    if dig(status, "today_checked_in") in (True, 1):
        return True, {"result": "ALREADY", "report": _fmt_already(status)}

    ccode, cbody = post(endpoint + "/v2/billing/meter/daily-checkin", headers)
    log("  [签到-领取] HTTP %s %s" % (ccode, json.dumps(masked(cbody), ensure_ascii=False)))

    if ccode == CODE_NO_NETWORK:
        return False, {"result": "NETWORK", "report": "领取请求未送达，签到未完成"}
    if ccode in (401, 403):
        return False, {"result": "AUTH", "report": "认证被拒（HTTP %s）" % ccode}

    if _already_checked_in(ccode, cbody):
        _, fresh = post(endpoint + "/v2/billing/meter/checkin-activity-status", headers)
        return True, {"result": "ALREADY",
                      "report": _fmt_already(unwrap(fresh), via="今日已签过（服务端判定已领取）")}

    credit = dig(unwrap(cbody), "credit")
    if credit is not None:
        _, fresh = post(endpoint + "/v2/billing/meter/checkin-activity-status", headers)
        s = unwrap(fresh)
        bonus = "，且为连签奖励日" if dig(s, "is_streak_day") else ""
        streak = dig(s, "streak_days")
        cum = dig(s, "total_credits")
        tail = ""
        if streak is not None:
            tail = "（连续 %s 天%s）" % (streak, "，累计 %s 积分" % cum if cum is not None else "")
        balance = _wb_balance(s)
        return True, {"result": "CLAIMED", "credit": credit,
                      "report": "成功领取 %s 积分%s%s%s" % (credit, bonus, tail, balance)}

    if isinstance(cbody, dict) and ("code" in cbody or "msg" in cbody):
        return False, {"result": "ERROR",
                       "report": "领取失败：%s（HTTP %s）" % (cbody.get("msg") or cbody.get("code"), ccode)}
    return False, {"result": "UNKNOWN", "report": "未识别的领取返回"}


def _already_checked_in(code, body):
    if isinstance(body, dict):
        msg = body.get("msg") or ""
        if body.get("code") == 10001 or "已签" in msg:
            return True
    return False


def _fmt_eta(arrive_at, server_now):
    """把秒级时间戳差格式化成人类可读文案；数据缺失时不编造。"""
    if arrive_at is None or server_now is None:
        return ""
    try:
        left = int(arrive_at) - int(server_now)
    except (TypeError, ValueError):
        return ""
    if left <= 0:
        return "，已到家待领"
    if left < 3600:
        return "，约 %d 分钟后到家" % max(1, left // 60)
    return "，约 %.1f 小时后到家" % (left / 3600)


def _wb_balance(status):
    """从 status 对象中提取余额信息。"""
    balance = dig(status, "balance") or dig(status, "available_credits") or dig(status, "credits")
    return "，当前余额 %s 积分" % balance if balance is not None else ""


def _fmt_already(status, via="今日已签过"):
    parts = []
    if dig(status, "today_credit") is not None:
        parts.append("今日 +%s" % dig(status, "today_credit"))
    if dig(status, "streak_days") is not None:
        parts.append("连续 %s 天" % dig(status, "streak_days"))
    if dig(status, "total_credits") is not None:
        parts.append("累计 %s 积分" % dig(status, "total_credits"))
    balance = _wb_balance(status)
    return "%s（%s）%s" % (via, "，".join(parts), balance) if parts else via


# ---------------------------------------------------------------- 猫猫

def run_buddy(headers, endpoint):
    """先领已到家的旅行积分，再判断能否派新一趟。猫猫失败不影响签到结论。"""
    base = endpoint + "/v2/activity/growth"
    notes = []
    try:
        scode, sbody = get(base + "/buddy/travel/status", headers)
        log("  [猫猫-状态] HTTP %s %s" % (scode, json.dumps(masked(sbody), ensure_ascii=False)))

        if scode == CODE_NO_NETWORK:
            return {"result": "NETWORK", "report": "网络不可达，猫猫未处理", "notes": notes}
        if scode in (401, 403):
            return {"result": "AUTH", "report": "猫猫认证被拒（HTTP %s）" % scode, "notes": notes}
        if not (200 <= scode < 300):
            return {"result": "ERROR", "report": "旅行状态接口异常（HTTP %s）" % scode, "notes": notes}

        raw_state = dig(unwrap(sbody), "state")
        travel = raw_state
        daily_limit = bool(dig(unwrap(sbody), "daily_limit_reached"))
        travel_body = unwrap(sbody)

        # 1) 已到家 → 先领积分
        if travel == "arrived":
            ccode, cbody = post(base + "/buddy/travel/claim", headers,
                                {"record_id": dig(travel_body, "record_id")})
            log("  [猫猫-领礼物] HTTP %s %s" % (ccode, json.dumps(masked(cbody), ensure_ascii=False)))
            got = dig(unwrap(cbody), "reward_credit")
            if api_ok(ccode, cbody) and got is not None:
                notes.append("领旅行礼物 +%s 积分" % got)
                travel = "idle"
            else:
                return {"result": "ERROR",
                        "report": "领旅行礼物失败：%s（HTTP %s）" % (dig(cbody, "msg") or "未知", ccode),
                        "notes": notes}
        elif travel == "traveling":
            loc = dig(travel_body, "location", "name") or "?"
            notes.append("旅行中（%s%s）" % (loc, _fmt_eta(dig(travel_body, "arrive_at"),
                                                          dig(travel_body, "server_now"))))

        # 2) 判断能否派新一趟
        if travel == "traveling":
            return {"result": "IN_TRIP", "notes": notes,
                    "report": "；".join(notes) if notes else "猫猫在旅行中，无需派出"}

        if travel == "idle":
            if daily_limit:
                return {"result": "LIMIT_REACHED",
                        "report": "；".join(notes + ["今日旅行名额已用完，不再派出"])}
            kcode, kbody = get(base + "/buddy/travel/config", headers)
            log("  [猫猫-目的地] HTTP %s %s" % (kcode, json.dumps(masked(kbody), ensure_ascii=False)))
            locs = dig(unwrap(kbody), "locations") if 200 <= kcode < 300 else None
            if not locs or not isinstance(locs[0], dict):
                return {"result": "ERROR", "report": "未取到可派目的地", "notes": notes}
            loc = locs[0]
            dcode, dbody = post(base + "/buddy/travel/depart", headers,
                                {"location_id": loc.get("id")})
            log("  [猫猫-派出] HTTP %s %s" % (dcode, json.dumps(masked(dbody), ensure_ascii=False)))
            if 200 <= dcode < 300:
                depart = unwrap(dbody)
                name = dig(depart, "location", "name") or loc.get("name") or "?"
                dur = dig(depart, "duration_hours") or dig(depart, "location", "duration_hours")
                notes.append("已派猫猫去%s%s" % (name, "（约 %s 小时后回）" % dur if dur else ""))
                return {"result": "DEPARTED", "notes": notes, "report": "；".join(notes)}
            msg = dig(unwrap(dbody), "msg") or dig(dbody, "msg") or ""
            # 名额已用完属于正常幂等结果，不算失败
            if "limit" in str(msg).lower() or dcode == 429:
                notes.append("今日旅行名额已用完，不再派出")
                return {"result": "LIMIT_REACHED", "notes": notes, "report": "；".join(notes)}
            return {"result": "ERROR",
                    "report": "派出失败：%s（HTTP %s）" % (msg or "未知", dcode), "notes": notes}

        # 兜底：state 不是已知取值。原样汇报、不做写操作，避免误派或误领。
        return {"result": "UNKNOWN_STATE",
                "report": "；".join(notes) if notes else "未识别的旅行状态：%s" % raw_state,
                "notes": notes}
    except Exception as e:
        return {"result": "ERROR", "report": "猫猫模块异常（%s: %s）" % (type(e).__name__, e), "notes": notes}


# ---------------------------------------------------------------- Trae

TRAE_API = "https://api.trae.cn"
TRAE_AUTH = "https://api.trae.com.cn"
TRAE_CLIENT_ID = "en1oxy7wnw8j9n"
TRAE_CODE_AUTH_FAIL = 1001
TRAE_CODE_RATE_LIMIT = 9074


def _trae_data(body):
    """Trae 接口有的字段平铺，有的包在 data / Result 里，统一取业务字段。"""
    if not isinstance(body, dict):
        return {}
    for k in ("data", "Result"):
        if isinstance(body.get(k), dict):
            return body[k]
    return body


def _trae_auth_failed(code, body):
    return code in (401, 403) or (isinstance(body, dict) and body.get("code") == TRAE_CODE_AUTH_FAIL)


def _trae_ug_headers(token, device_id):
    """Trae UG 接口请求头。"""
    headers = {
        "Authorization": "Cloud-IDE-JWT %s" % token,
        "X-User-Region": "CN",
        "User-Agent": TRAE_UA,
        "Content-Type": "application/json",
    }
    if device_id:
        headers["x-device-id"] = device_id
    return headers


def trae_exchange_token(refresh_token, user_id):
    """refreshToken 换 accessToken。返回 (access_token, bound_device_id, new_refresh_token, 失败原因)。"""
    code, body = post(TRAE_AUTH + "/cloudide/api/v3/trae/oauth/ExchangeToken",
                      {"Content-Type": "application/json", "User-Agent": TRAE_UA},
                      {"ClientID": TRAE_CLIENT_ID, "RefreshToken": refresh_token,
                       "ClientSecret": "-", "UserID": user_id or ""})
    log("  [Trae-换token] HTTP %s %s" % (code, json.dumps(masked(body), ensure_ascii=False)))
    if code == CODE_NO_NETWORK:
        return None, None, None, "网络不可达"
    result = _trae_data(body)
    access = result.get("Token") or result.get("AccessToken")
    if access:
        return access, result.get("BoundDeviceID"), result.get("RefreshToken"), ""
    err = dig(body, "ResponseMetadata", "Error", "Code")
    if err:
        return None, None, None, "refreshToken 被拒（%s）" % err
    return None, None, None, "换 token 失败（HTTP %s）" % code


def _trae_credits(headers):
    """查当前积分（尽力而为，失败返回空串）：从权益包列表汇总 credits_limit。"""
    try:
        code, body = post(TRAE_API + "/trae/api/v2/pay/ide_user_ent_usage", headers, {})
        if not (200 <= code < 300) or not isinstance(body, dict):
            return ""
        total = 0
        for pk in body.get("user_entitlement_pack_list") or []:
            quota = dig(pk, "entitlement_base_info", "quota") or pk.get("quota") or {}
            total += as_int(quota.get("credits_limit"))
        return "，当前积分 %s" % total if total else ""
    except Exception:
        return ""


def _trae_claim_already(body):
    text = json.dumps(body, ensure_ascii=False) if isinstance(body, dict) else str(body)
    return any(kw in text for kw in ("已签到", "已领取", "明日再来", "already", "claimed"))


def run_trae(refresh_token, device_id, user_id):
    """refreshToken 换 token → 查状态 → 未领才领。返回 (ok, 汇报 dict)。"""
    access, bound_device, new_refresh, reason = trae_exchange_token(refresh_token, user_id)
    if not access:
        if reason == "网络不可达":
            return False, {"result": "NETWORK", "report": "网络不可达，Trae 签到未完成"}
        return False, {"result": "AUTH",
                       "report": "%s，请本机重跑 refresh_trae_token.py 更新 Secret TRAE_REFRESH_TOKEN" % reason}
    if new_refresh and new_refresh != refresh_token:
        log("  [Trae] 服务端下发了新的 refreshToken；若之后报 refreshToken 被拒，请本机重跑 refresh_trae_token.py")

    # 签到按设备去重，必须用客户端真实设备号；未配置时退回服务端绑定的设备号
    device_id = device_id or bound_device
    if not device_id:
        return False, {"result": "ERROR", "report": "缺少设备号，请配置 Secret TRAE_DEVICE_ID"}

    headers = _trae_ug_headers(access, device_id)
    status_url = TRAE_API + "/trae/api/v2/ug/checkin_credits/status"

    scode, sbody = post(status_url, headers, {})
    log("  [Trae-状态] HTTP %s %s" % (scode, json.dumps(masked(sbody), ensure_ascii=False)))
    if scode == CODE_NO_NETWORK:
        return False, {"result": "NETWORK", "report": "网络不可达，Trae 签到未完成"}
    if _trae_auth_failed(scode, sbody):
        return False, {"result": "AUTH", "report": "Trae 认证被拒（HTTP %s）" % scode}
    if not (200 <= scode < 300):
        return False, {"result": "ERROR", "report": "Trae 状态接口异常（HTTP %s）" % scode}

    status = _trae_data(sbody)
    if status.get("checked_in"):
        cr = status.get("credits")
        return True, {"result": "ALREADY",
                      "report": "今日已领取%s%s" % ("（+%s）" % cr if cr else "", _trae_credits(headers))}

    # 服务端高峰期会限流返回 9074，退避重试；重试前再查一次状态，已领则收手
    # 请求体必须带 req_source，否则会被服务端拒成 9074
    claim_body = {"req_source": TRAE_REQ_SOURCE}
    ccode, cbody = None, None
    for attempt in range(1, MAX_RETRY + 1):
        if attempt > 1:
            _, again = post(status_url, headers, {})
            if _trae_data(again).get("checked_in"):
                return True, {"result": "ALREADY", "report": "今日已领取%s" % _trae_credits(headers)}
        ccode, cbody = post(TRAE_API + "/trae/api/v2/ug/checkin_credits/claim", headers, claim_body)
        log("  [Trae-领取] HTTP %s %s" % (ccode, json.dumps(masked(cbody), ensure_ascii=False)))
        if isinstance(cbody, dict) and cbody.get("code") == TRAE_CODE_RATE_LIMIT and attempt < MAX_RETRY:
            wait = 20 * attempt
            log("  [Trae] 服务端限流（9074），%ds 后重试（%d/%d）" % (wait, attempt, MAX_RETRY))
            time.sleep(wait)
            continue
        break

    if ccode == CODE_NO_NETWORK:
        return False, {"result": "NETWORK", "report": "领取请求未送达，Trae 签到未完成"}
    if _trae_auth_failed(ccode, cbody):
        return False, {"result": "AUTH", "report": "Trae 认证被拒（HTTP %s）" % ccode}

    bcode = cbody.get("code") if isinstance(cbody, dict) else None
    msg = (cbody.get("message") or cbody.get("msg") or "") if isinstance(cbody, dict) else ""
    if 200 <= ccode < 300 and (bcode in (0, 200) or dig(cbody, "success") or _trae_data(cbody).get("success")):
        return True, {"result": "CLAIMED", "report": "领取成功%s" % _trae_credits(headers)}
    if bcode == TRAE_CODE_RATE_LIMIT:
        return False, {"result": "RATE_LIMIT",
                       "report": "服务端限流，重试 %d 次仍未领到（%s）" % (MAX_RETRY, msg or "9074")}
    if _trae_claim_already(cbody):
        return True, {"result": "ALREADY", "report": "今日已领取%s" % _trae_credits(headers)}
    return False, {"result": "ERROR",
                   "report": "领取失败：code=%s %s（HTTP %s）" % (bcode, msg, ccode)}


# ---------------------------------------------------------------- Qoder CN
# 协议细节参考 auto-signin-kit（MIT，github.com/hiclaw168-163/auto-signin-kit）的 qoder 域实现。

QODER_API = "https://openapi.qoder.com.cn"


def _qoder_headers(token):
    return {
        "Accept": "application/json",
        "User-Agent": "Qoder/claim",
        "Cosy-ClientType": "10",  # 缺这个头，服务端返回空的活动列表
        "Authorization": "Bearer %s" % token,
    }


def _qoder_ts(value):
    """秒/毫秒时间戳统一成秒；非数字返回 None。"""
    if isinstance(value, (int, float)):
        return value / 1000.0 if value > 10**12 else value
    return None


def _qoder_active(campaign, now):
    """活动窗口是否包含 now；缺字段视为生效。"""
    start = _qoder_ts(campaign.get("startAt"))
    end = _qoder_ts(campaign.get("endAt"))
    if start is not None and now < start:
        return False
    return not (end is not None and now >= end)


def _qoder_campaigns(payload):
    rows = payload.get("campaigns") if isinstance(payload, dict) else None
    return [c for c in rows if isinstance(c, dict)] if isinstance(rows, list) else []


def _qoder_key(campaign):
    return str(campaign.get("campaignKey") or campaign.get("campaignId") or "?")


def _qoder_amount(campaign):
    benefit = campaign.get("benefit")
    amount = benefit.get("amount") if isinstance(benefit, dict) else None
    return amount if isinstance(amount, (int, float)) else None


def _qoder_balance(headers, base_url):
    """查当前 Credits 余额（尽力而为，失败返回空串）：套餐与加量的 remaining 求和。"""
    try:
        code, body = get(base_url + "/sash/api/v2/me/usage", headers)
        if not (200 <= code < 300) or not isinstance(body, dict):
            return ""
        usage = body.get("qoderUsage")
        if not isinstance(usage, dict):
            return ""
        remaining, has = 0, False
        for key in ("userQuota", "addOnQuota"):
            quota = usage.get(key)
            if isinstance(quota, dict) and isinstance(quota.get("remaining"), (int, float)):
                remaining += quota["remaining"]
                has = True
        return "，当前余额 %s Credits" % remaining if has else ""
    except Exception:
        return ""


def run_qoder(token, base_url):
    """查活动 → 只领 CLAIMABLE 的（服务端幂等，重复领返回 CLAIMED）。返回 (ok, 汇报 dict)。"""
    headers = _qoder_headers(token)
    code, payload = get(base_url + "/sash/api/v1/me/campaigns", headers)
    log("  [Qoder-活动] HTTP %s %s" % (code, json.dumps(masked(payload), ensure_ascii=False)))

    if code == CODE_NO_NETWORK:
        return False, {"result": "NETWORK", "report": "网络不可达，Qoder 领取未完成"}
    if code in (401, 403):
        return False, {"result": "AUTH",
                       "report": "登录态被拒（HTTP %s），请本机重跑 refresh_qoder_token.py "
                                 "更新 Secret QODER_TOKEN（令牌只对签发它的端点有效，"
                                 "CN/国际版不匹配时需配 QODER_BASE_URL）" % code}
    if not (200 <= code < 300) or not isinstance(payload, dict):
        return False, {"result": "ERROR", "report": "查询活动失败（HTTP %s）" % code}

    benefit = [c for c in _qoder_campaigns(payload) if c.get("actionType") == "CLAIM_BENEFIT"]
    active = [c for c in benefit if _qoder_active(c, time.time())]
    todo = [c for c in active if c.get("claimStatus") == "CLAIMABLE"]
    claimed = [c for c in active if c.get("claimStatus") == "CLAIMED"]

    if todo:
        total, keys, failures = None, [], []
        for campaign in todo:
            key = _qoder_key(campaign)
            # 领取接口没有请求体；写操作不做网络重试，靠服务端幂等（重复领返回 CLAIMED）
            ccode, cbody = request(base_url + "/sash/api/v1/me/campaigns/%s/claim"
                                   % campaign.get("campaignId"),
                                   headers, method="POST", retry=False)
            log("  [Qoder-领取] %s HTTP %s %s"
                % (key, ccode, json.dumps(masked(cbody), ensure_ascii=False)))
            if ccode in (401, 403):
                return False, {"result": "AUTH",
                               "report": "领取被拒（HTTP %s，%s），请本机重跑 refresh_qoder_token.py"
                                         % (ccode, key)}
            data = cbody.get("data") if isinstance(cbody, dict) and isinstance(cbody.get("data"), dict) else cbody
            ok = ccode == 200 and isinstance(data, dict) and data.get("status") == "CLAIMED"
            if not ok:
                failures.append("%s: HTTP %s" % (key, ccode))
                continue
            amount = _qoder_amount(data)
            if amount is None:
                amount = _qoder_amount(campaign)
            total = amount if total is None else (total + (amount or 0))
            keys.append(key)
        if failures:
            return False, {"result": "ERROR",
                           "report": "领取失败：%s" % "；".join(failures)}
        validity = ""
        benefit0 = todo[0].get("benefit")
        v = benefit0.get("validity") if isinstance(benefit0, dict) else None
        if isinstance(v, dict) and v.get("mode") == "RELATIVE_DAYS" and v.get("days"):
            validity = "，领取后 %s 天有效" % v["days"]
        report = "成功领取 %s Credits" % ("" if total is None else total)
        if keys:
            report += "（%s）" % "、".join(keys)
        return True, {"result": "CLAIMED", "credits": total,
                      "report": report + validity + _qoder_balance(headers, base_url)}

    if claimed:
        amounts = [_qoder_amount(c) for c in claimed if _qoder_amount(c) is not None]
        report = "本周期已领取%s（%s）" % (
            " %s Credits" % sum(amounts) if amounts else "",
            "、".join(_qoder_key(c) for c in claimed))
        return True, {"result": "ALREADY", "report": report + _qoder_balance(headers, base_url)}
    if active:
        rows = "；".join("%s status=%s" % (_qoder_key(c), c.get("claimStatus") or "?") for c in active)
        return False, {"result": "PENDING",
                       "report": "活动存在但当前不可领取：%s%s" % (rows, _qoder_balance(headers, base_url))}
    return True, {"result": "INACTIVE",
                  "report": "当前没有可领取的 Credits 活动（活动可能已结束）%s"
                            % _qoder_balance(headers, base_url)}


# ---------------------------------------------------------------- 豆包
# 接口契约参考 auto-signin-kit（MIT，github.com/hiclaw168-163/auto-signin-kit）的 doubao 域取证（NOTE-04）：
# 鉴权只靠 Cookie（sessionid 等会话 cookie），无请求签名；公共查询参数缺了会报 invalid param。

DOUBAO_API = "https://www.doubao.com"
DOUBAO_QUERY = ("version_code=20800&language=zh&device_platform=web"
                "&doubao_device_platform=web&aid=497858&real_aid=497858"
                "&pkg_type=release_version")
#: 签到活动的 scene 标识（活动换季时服务端会返回 campaign not found，届时更新此常量）。
DOUBAO_SCENE = "pc_incentive_task_mvp_v3"


def _doubao_headers(cookie):
    return {
        "Cookie": cookie,
        "Content-Type": "application/json",
        "Origin": DOUBAO_API,
        "Referer": DOUBAO_API + "/pc/agent-explore",
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36"),
    }


def run_doubao(cookie):
    """POST 签到（服务端幂等，重复运行返回已签状态）。返回 (ok, 汇报 dict)。"""
    code, body = post(DOUBAO_API + "/alice/ug/campaign/landing/checkin/?" + DOUBAO_QUERY,
                      _doubao_headers(cookie), {"scene": DOUBAO_SCENE})
    log("  [豆包-签到] HTTP %s %s" % (code, json.dumps(masked(body), ensure_ascii=False)))

    if code == CODE_NO_NETWORK:
        return False, {"result": "NETWORK", "report": "网络不可达，豆包签到未完成"}
    payload = body if isinstance(body, dict) else {}
    bcode = payload.get("code")
    if code in (401, 403) or str(bcode or "").startswith("710012"):
        return False, {"result": "AUTH",
                       "report": "登录已过期（code=%s），请本机重跑 refresh_doubao_cookie.py "
                                 "更新 Secret DOUBAO_COOKIE" % bcode}
    if bcode == 2:
        return True, {"result": "INACTIVE",
                      "report": "活动已下线或换季（campaign not found），需更新脚本内置的 scene"}
    if str(bcode) == "710010702":
        # 含义：Cookie 有效但服务端判定当前账号暂不可领取。2026-12-04 实测官方客户端
        # 带签名请求同样失败并 toast「签到失败」，属服务端/活动状态问题；接口幂等，
        # 活动恢复或换季后由后续 cron 自动补签。
        return True, {"result": "INACTIVE",
                      "report": "服务端判定当前账号暂不可领取（710010702）：常见于活动换季、"
                                "服务端故障或账号风控，此时官方客户端签到同样失败；"
                                "接口幂等，后续运行会自动补签"}
    if code != 200 or bcode != 0:
        return False, {"result": "ERROR",
                       "report": "签到失败：code=%s %s（HTTP %s）"
                                 % (bcode, payload.get("msg") or payload.get("message") or "未知", code)}

    data = payload.get("data") or {}
    amount = data.get("reward_amount")
    days = data.get("continuous_days")
    tail = "（连签 %s 天）" % days if days is not None else ""
    gain = " +%s 额度" % amount if amount is not None else ""
    if data.get("idempotent"):
        return True, {"result": "ALREADY", "report": "今日已签到%s%s" % (gain, tail)}
    return True, {"result": "CLAIMED", "report": "签到成功%s%s" % (gain, tail)}


# ---------------------------------------------------------------- 飞书

def push_feishu(webhook, sections, overall_ok):
    """推送到飞书自定义机器人。返回 (ok, reason)。

    重试策略与业务请求、WPS 版保持一致：
      - 网络异常 / HTTP 5xx → 自动重试（最多 MAX_RETRY 次，退避），瞬时故障自愈
      - 飞书业务拒绝（19001 地址无效、机器人开启签名校验等）→ 不重试（重试无用），
        原因带改法返回，写入结果供 step summary 展示
    兜底：脚本幂等，当天 cron 有多个时段时，下一次运行会自动再推一遍当天结果。
    """
    color = "green" if overall_ok else "red"
    lines = []
    for name, line in sections:
        if lines:
            lines.append("")
        lines += ["**%s**" % name, line]
    payload = {
        "msg_type": "interactive",
        "card": {
            "config": {"wide_screen_mode": True},
            "header": {
                "template": color,
                "title": {"tag": "plain_text",
                          "content": "WorkBuddy & Trae & Qoder & 豆包 每日签到 · %s" % ("成功" if overall_ok else "部分失败")},
            },
            "elements": [{"tag": "div", "text": {"tag": "lark_md", "content": "\n".join(lines)}}],
        },
    }
    data = json.dumps(payload).encode("utf-8")
    attempt = 0
    while True:
        attempt += 1
        try:
            req = urllib.request.Request(webhook, data=data, method="POST",
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=15, context=ssl.create_default_context()) as resp:
                body = json.loads(resp.read().decode("utf-8", "replace"))
                log("  [飞书] HTTP %s %s" % (resp.status, json.dumps(body, ensure_ascii=False)))
                if body.get("code") == 0:
                    return True, ""
                return False, ("飞书返回码 %s（19001 多为地址不对；机器人若开了签名校验也会失败。"
                               "这是配置问题，重试无用：检查 Secret FEISHU_WEBHOOK，或建机器人时"
                               "不要勾选签名校验）" % body.get("code", "未知"))
        except urllib.error.HTTPError as e:
            if e.code >= 500 and attempt < MAX_RETRY:
                log("  [飞书] HTTP %s，退避后重试（%d/%d）" % (e.code, attempt, MAX_RETRY))
                time.sleep(2.0 * attempt)
                continue
            if e.code >= 500:
                return False, "重试 %d 次后仍 HTTP %s" % (MAX_RETRY, e.code)
            return False, "HTTP %s" % e.code
        except Exception as e:
            if attempt < MAX_RETRY:
                log("  [飞书] 请求异常，退避后重试（%d/%d）：%s: %s"
                    % (attempt, MAX_RETRY, type(e).__name__, e))
                time.sleep(2.0 * attempt)
                continue
            return False, "重试 %d 次后仍异常：%s: %s" % (MAX_RETRY, type(e).__name__, e)


# ---------------------------------------------------------------- 主流程

def main():
    token = os.environ.get("WB_ACCESS_TOKEN")
    trae_refresh = os.environ.get("TRAE_REFRESH_TOKEN")
    qoder_token = os.environ.get("QODER_TOKEN")
    doubao_cookie = os.environ.get("DOUBAO_COOKIE")
    webhook = os.environ.get("FEISHU_WEBHOOK")
    endpoint = os.environ.get("WB_ENDPOINT") or DEFAULT_ENDPOINT

    if not token and not trae_refresh and not qoder_token and not doubao_cookie:
        log("缺少环境变量：WB_ACCESS_TOKEN、TRAE_REFRESH_TOKEN、QODER_TOKEN 与 DOUBAO_COOKIE 至少配置一个")
        return 2
    if not webhook:
        log("缺少环境变量 FEISHU_WEBHOOK")

    log("=== 1/5 WorkBuddy 签到 ===")
    if token:
        headers = {
            "Accept": "application/json",
            "Authorization": "Bearer %s" % token,
            "Content-Type": "application/json",
            "User-Agent": "WorkBuddy",
        }
        checkin_ok, checkin = run_checkin(headers, endpoint)
        log("  结论：%s" % checkin["report"])

        # 猫猫独立 try：任何异常都不影响签到结论
        log("=== 2/5 WorkBuddy 猫猫旅行 ===")
        try:
            buddy = run_buddy(headers, endpoint)
        except Exception as e:
            buddy = {"result": "ERROR", "report": "猫猫模块异常（%s: %s）" % (type(e).__name__, e)}
    else:
        skipped = "未配置 WB_ACCESS_TOKEN，跳过"
        checkin_ok, checkin = None, {"result": "SKIPPED", "report": skipped}
        log("  结论：%s" % skipped)
        log("=== 2/5 WorkBuddy 猫猫旅行 ===")
        buddy = {"result": "SKIPPED", "report": skipped}
    log("  结论：%s" % buddy.get("report", ""))

    log("=== 3/5 Trae 签到 ===")
    if trae_refresh:
        try:
            trae_ok, trae = run_trae(trae_refresh, os.environ.get("TRAE_DEVICE_ID"),
                                     os.environ.get("TRAE_USER_ID"))
        except Exception as e:
            trae_ok, trae = False, {"result": "ERROR",
                                    "report": "Trae 模块异常（%s: %s）" % (type(e).__name__, e)}
    else:
        trae_ok, trae = None, {"result": "SKIPPED", "report": "未配置 TRAE_REFRESH_TOKEN，跳过"}
    log("  结论：%s" % trae["report"])

    log("=== 4/5 Qoder CN 领取 Credits ===")
    if qoder_token:
        try:
            qoder_ok, qoder = run_qoder(qoder_token,
                                        os.environ.get("QODER_BASE_URL") or QODER_API)
        except Exception as e:
            qoder_ok, qoder = False, {"result": "ERROR",
                                      "report": "Qoder 模块异常（%s: %s）" % (type(e).__name__, e)}
    else:
        qoder_ok, qoder = None, {"result": "SKIPPED", "report": "未配置 QODER_TOKEN，跳过"}
    log("  结论：%s" % qoder["report"])

    log("=== 5/5 豆包签到 ===")
    if doubao_cookie:
        try:
            doubao_ok, doubao = run_doubao(doubao_cookie)
        except Exception as e:
            doubao_ok, doubao = False, {"result": "ERROR",
                                        "report": "豆包模块异常（%s: %s）" % (type(e).__name__, e)}
    else:
        doubao_ok, doubao = None, {"result": "SKIPPED", "report": "未配置 DOUBAO_COOKIE，跳过"}
    log("  结论：%s" % doubao["report"])

    # 整体成败看已配置的签到项（None = 未配置跳过）；猫猫不计入
    overall_ok = (checkin_ok is not False and trae_ok is not False
                  and qoder_ok is not False and doubao_ok is not False)
    mark = {True: "✅ ", False: "❌ ", None: "⏭️ "}
    checkin_line = mark[checkin_ok] + checkin["report"]
    buddy_line = ("🐱 " + buddy.get("report", "")) if buddy.get("report") else "🐱 无结论"
    trae_line = mark[trae_ok] + trae["report"]
    qoder_line = mark[qoder_ok] + qoder["report"]
    doubao_line = mark[doubao_ok] + doubao["report"]

    # 推送状态与业务结论分开呈现：失败原因可诊断，但不污染签到结论
    push_ok, push_reason = None, "未配置（缺少 FEISHU_WEBHOOK，本次不推送）"
    if webhook:
        push_ok, push_reason = push_feishu(webhook, [("WorkBuddy 签到", checkin_line),
                                                     ("WorkBuddy 猫猫旅行", buddy_line),
                                                     ("Trae 签到", trae_line),
                                                     ("Qoder CN 领取 Credits", qoder_line),
                                                     ("豆包签到", doubao_line)], overall_ok)

    result = {
        "checkin": {"ok": checkin_ok, **checkin},
        "buddy": {k: v for k, v in buddy.items() if k != "notes"},
        "trae": {"ok": trae_ok, **trae},
        "qoder": {"ok": qoder_ok, **qoder},
        "doubao": {"ok": doubao_ok, **doubao},
        "push": {"ok": push_ok, "reason": push_reason},
        "overall_ok": overall_ok,
    }
    print("RESULT_JSON " + json.dumps(result, ensure_ascii=False))

    # 结果文件只含结论文案，不含 token，供 Actions 写入 step summary
    result_file = os.environ.get("WB_RESULT_FILE")
    if result_file:
        try:
            push_line = ("✅ 已推送到飞书" if push_ok
                         else "❌ 推送失败：%s" % push_reason)
            with open(result_file, "w", encoding="utf-8") as f:
                f.write("| 项目 | 结论 |\n| --- | --- |\n")
                f.write("| WorkBuddy 签到 | %s |\n" % checkin_line)
                f.write("| WorkBuddy 猫猫旅行 | %s |\n" % buddy_line)
                f.write("| Trae 签到 | %s |\n" % trae_line)
                f.write("| Qoder CN 领取 Credits | %s |\n" % qoder_line)
                f.write("| 豆包签到 | %s |\n" % doubao_line)
                f.write("| 飞书推送 | %s |\n" % push_line)
                f.write("| 整体 | %s |\n" % ("成功（已配置的签到均已达成）" if overall_ok
                                            else "失败（有签到未达成）"))
        except OSError as e:
            log("结果文件写入失败：%s" % e)

    return 0 if overall_ok else 1


if __name__ == "__main__":
    sys.exit(main())