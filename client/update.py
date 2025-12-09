from threading import Thread
import json
import pickle
import time
from io import BytesIO
from pathlib import Path

import requests
from PIL import Image

requests.packages.urllib3.disable_warnings()

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
COOKIE_PATH = BASE_DIR / "gzhcookies.cookie"
_CLIENT_CONFIG = None


HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/113.0.0.0 Safari/537.36",
    "Referer": "https://mp.weixin.qq.com/",
    "Host": "mp.weixin.qq.com",
}


class showpng(Thread):
    def __init__(self, data):
        super().__init__()
        self.data = data

    def run(self):
        img = Image.open(BytesIO(self.data))
        img.show()


def load_client_config(path: Path = CONFIG_PATH):
    if not path.exists():
        raise FileNotFoundError("config.json 未找到，请在执行目录下创建该文件")
    with path.open("r", encoding="utf-8") as file:
        data = json.load(file)
    required = ["keyword", "refresh_endpoint"]
    missing = [key for key in required if not data.get(key)]
    if missing:
        raise ValueError(f"config.json 缺少字段: {', '.join(missing)}")
    data.setdefault("fetch_count", 5)
    data.setdefault("cookie_monitor_enabled", False)
    data.setdefault("cookie_monitor_schedule", "interval")
    data.setdefault("cookie_monitor_interval_minutes", 5)
    if "cookie_monitor_daily_time" in data and "cookie_monitor_daily_hour" not in data:
        try:
            hour_str, minute_str = str(data["cookie_monitor_daily_time"]).split(":", 1)
            data["cookie_monitor_daily_hour"] = max(0, min(23, int(hour_str)))
            data["cookie_monitor_daily_minute"] = max(0, min(59, int(minute_str)))
        except (ValueError, TypeError):
            data["cookie_monitor_daily_hour"] = 0
            data["cookie_monitor_daily_minute"] = 0
    data.setdefault("cookie_monitor_daily_hour", 0)
    data.setdefault("cookie_monitor_daily_minute", 0)
    return data


def get_client_config():
    global _CLIENT_CONFIG
    if _CLIENT_CONFIG is None:
        _CLIENT_CONFIG = load_client_config()
    return _CLIENT_CONFIG


def resolve_fakeid(keyword: str, token: str, cookie: str, fetch_count: int) -> str:
    params = {
        "action": "search_biz",
        "begin": 0,
        "count": fetch_count,
        "query": keyword,
        "token": token,
        "lang": "zh_CN",
        "f": "json",
        "ajax": 1,
    }
    headers = {
        "Cookie": cookie,
        "User-Agent": HEADERS["User-Agent"],
        "Referer": "https://mp.weixin.qq.com/",
    }
    response = requests.get(
        "https://mp.weixin.qq.com/cgi-bin/searchbiz",
        headers=headers,
        params=params,
        timeout=15,
        verify=False,
    )
    response.raise_for_status()
    payload = response.json()
    accounts = payload.get("list") or []
    if not accounts:
        raise RuntimeError("未在搜索结果中找到公众号，检查 keyword 或登录状态")
    fakeid = accounts[0].get("fakeid")
    if not fakeid:
        raise RuntimeError("搜索结果缺少 fakeid")
    return fakeid


def send_refresh_request(
    endpoint: str, cookie: str, token: str, fakeid: str, count: int, keyword: str
):
    payload = {
        "cookie": cookie,
        "token": token,
        "fakeid": fakeid,
        "keyword": keyword,
        "count": count,
    }
    response = requests.post(endpoint, json=payload, timeout=20)
    response.raise_for_status()
    print(f"刷新接口响应: {response.json()}")


def islogin(session):
    try:
        session.cookies.load(ignore_discard=True)
    except Exception:
        pass
    loginurl = session.get(
        "https://mp.weixin.qq.com/cgi-bin/scanloginqrcode?action=ask&token=&lang=zh_CN&f=json&ajax=1"
    ).json()
    if loginurl["base_resp"]["ret"] == 0:
        print("Cookies值有效，无需扫码登录！")
        # print("loginurl:", loginurl)
        return session, True
    else:
        print("Cookies值已经失效，请重新扫码登录！")
        return session, False


# 公众号扫码登陆
def gzhlogin():

    session = requests.session()
    session.get("https://mp.weixin.qq.com/", headers=HEADERS)
    session.post(
        "https://mp.weixin.qq.com/cgi-bin/bizlogin?action=startlogin",
        data="userlang=zh_CN&redirect_url=&login_type=3&sessionid={}&token=&lang=zh_CN&f=json&ajax=1".format(
            int(time.time() * 1000)
        ),
        headers=HEADERS,
    )
    loginurl = session.get(
        "https://mp.weixin.qq.com/cgi-bin/scanloginqrcode?action=getqrcode&random={}".format(
            int(time.time() * 1000)
        )
    )
    dateurl = "https://mp.weixin.qq.com/cgi-bin/scanloginqrcode?action=ask&token=&lang=zh_CN&f=json&ajax=1"
    t = showpng(loginurl.content)
    t.start()
    while 1:
        date = session.get(dateurl).json()
        if date["status"] == 0:
            print("二维码未失效，请扫码！")
        elif date["status"] == 6:
            print("已扫码，请确认！")
        if date["status"] == 1:
            print("已确认，登录成功！")
            url = session.post(
                "https://mp.weixin.qq.com/cgi-bin/bizlogin?action=login",
                data="userlang=zh_CN&redirect_url=&cookie_forbidden=0&cookie_cleaned=1&plugin_used=0&login_type=3&token=&lang=zh_CN&f=json&ajax=1",
                headers=HEADERS,
            ).json()
            print("url:", url)
            # 获取token，并保存到cookies
            redirect_url = url["redirect_url"]

            token = redirect_url[redirect_url.rfind("=") + 1 : len(redirect_url)]
            requests.utils.add_dict_to_cookiejar(session.cookies, {"token": token})
            break
        time.sleep(2)
    with COOKIE_PATH.open("wb") as f:
        pickle.dump(session.cookies, f)
    return session


def load_session_from_cookies(create_if_missing: bool = True) -> requests.Session:
    """Load cookies from disk into a requests session."""
    session = requests.session()
    if COOKIE_PATH.exists():
        with COOKIE_PATH.open("rb") as file:
            session.cookies = pickle.load(file)
        return session
    if not create_if_missing:
        raise FileNotFoundError("gzhcookies.cookie 未找到")
    with COOKIE_PATH.open("wb") as file:
        pickle.dump(session.cookies, file)
    return session


def check_cookie_status() -> tuple[bool, str]:
    """Return current cookie validity without mutating state."""
    try:
        session = load_session_from_cookies(create_if_missing=False)
    except FileNotFoundError:
        return False, "cookies 文件不存在，请先扫码登录"
    _, is_valid = islogin(session)
    if is_valid:
        return True, "Cookies 值有效"
    return False, "Cookies 值已失效，请重新扫码登录"


def checkSession():
    session = load_session_from_cookies()
    session, status = islogin(session)
    if not status:
        session = gzhlogin()
    return session


def extract_token_from_session(session: requests.Session) -> str:
    token = session.cookies.get("token")
    if not token:
        raise RuntimeError("cookie 中未包含 token，请重新登录")
    return token


def format_cookie_header(session: requests.Session) -> str:
    cookie_items = session.cookies.get_dict()
    if not cookie_items:
        raise RuntimeError("未能从本地会话中获取 cookie")
    return "; ".join(f"{key}={value}" for key, value in cookie_items.items())


def update():
    config = get_client_config()
    session = checkSession()
    token = extract_token_from_session(session)
    cookie_string = format_cookie_header(session)

    fakeid = resolve_fakeid(
        config["keyword"], token, cookie_string, config.get("fetch_count", 5)
    )
    print(f"获取 fakeid 成功: {fakeid}")

    send_refresh_request(
        config["refresh_endpoint"],
        cookie_string,
        token,
        fakeid,
        int(config.get("fetch_count", 5)),
        config["keyword"],
    )


if __name__ == "__main__":
    update()
    input("按任意键退出程序...")
