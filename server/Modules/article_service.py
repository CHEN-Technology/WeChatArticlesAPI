import json
from pathlib import Path
from typing import Literal, TypeAlias, cast

import requests


JsonObject: TypeAlias = dict[str, object]
QueryParams: TypeAlias = dict[str, str | int]
ArticleVersion = Literal["v1", "v2"]
DEFAULT_VERSION: ArticleVersion = "v2"


def _ensure_json_object(value: object) -> JsonObject:
    if not isinstance(value, dict):
        raise ValueError("JSON payload must be an object")
    return cast(JsonObject, value)


def _try_parse_json_text(candidate: object) -> object:
    """Best-effort decode for fields that contain JSON strings."""
    if not isinstance(candidate, str):
        return candidate
    text = candidate.strip()
    if not text:
        return candidate
    starts_with_brace = text[0] in "{["
    ends_with_brace = text[-1] in "]}"
    if not (starts_with_brace and ends_with_brace):
        return candidate
    try:
        parsed = cast(object, json.loads(text))
        return parsed
    except json.JSONDecodeError:
        return candidate


def _normalize_publish_page(payload: JsonObject) -> JsonObject:
    """Convert double-encoded publish_page/publish_info fields back to objects."""
    publish_page_obj = _try_parse_json_text(payload.get("publish_page"))
    if isinstance(publish_page_obj, dict):
        publish_page_dict = cast(JsonObject, publish_page_obj)
        publish_list = publish_page_dict.get("publish_list")
        if isinstance(publish_list, list):
            publish_entries = cast(list[object], publish_list)
            for entry in publish_entries:
                if isinstance(entry, dict):
                    entry_dict = cast(JsonObject, entry)
                    parsed_info = _try_parse_json_text(entry_dict.get("publish_info"))
                    if isinstance(parsed_info, dict):
                        entry_dict["publish_info"] = parsed_info
        payload["publish_page"] = publish_page_dict
    return payload


_MODULE_DIR = Path(__file__).resolve().parent
_SERVER_ROOT = _MODULE_DIR.parent
_DEFAULT_DATA_DIR = _SERVER_ROOT / "data"


def _ensure_directory(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def _normalize_keyword_component(keyword: str | None) -> str | None:
    if keyword is None:
        return None
    normalized = keyword.strip()
    if not normalized:
        return None
    if normalized in {".", ".."}:
        raise ValueError("keyword 不可为当前或父级目录名")
    if any(sep in normalized for sep in ("/", "\\")):
        raise ValueError("keyword 不可包含路径分隔符")
    return normalized


def _keyword_directory(keyword: str | None) -> Path:
    base_dir = _ensure_directory(_DEFAULT_DATA_DIR)
    normalized = _normalize_keyword_component(keyword)
    if normalized is None:
        return base_dir
    return _ensure_directory(base_dir / normalized)


def _default_output_path(version: ArticleVersion, keyword: str | None = None) -> Path:
    data_dir = _keyword_directory(keyword)
    return data_dir / f"json_data.{version}.json"


def _resolve_output_path(
    version: ArticleVersion,
    path: Path | None,
    keyword: str | None,
) -> Path:
    if path is not None:
        _ensure_directory(path.parent)
        return path
    return _default_output_path(version, keyword)


APP_MSG_URLS: dict[ArticleVersion, str] = {
    "v1": "https://mp.weixin.qq.com/cgi-bin/appmsg",
    "v2": "https://mp.weixin.qq.com/cgi-bin/appmsgpublish",
}
USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 10; YAL-AL00 Build/HUAWEIYAL-AL00) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/70.0.3538.64 "
    "HuaweiBrowser/10.0.1.335 Mobile Safari/537.36"
)


def _build_query_params(
    *,
    version: ArticleVersion,
    token: str,
    fakeid: str,
    count: int,
) -> QueryParams:
    params: QueryParams = {
        "token": token,
        "lang": "zh_CN",
        "f": "json",
        "ajax": "1",
        "begin": 0,
        "count": count,
        "fakeid": fakeid,
    }
    if version == "v2":
        params["sub_action"] = "list_ex"
    else:
        params["action"] = "list_ex"
        params["type"] = "9"
        params["query"] = ""
    return params


def fetch_articles(
    *,
    cookie: str,
    token: str,
    fakeid: str,
    count: int = 5,
    version: ArticleVersion = DEFAULT_VERSION,
) -> JsonObject:
    """Fetch latest articles for given fakeid using provided credentials."""

    headers = {
        "Cookie": cookie,
        "User-Agent": USER_AGENT,
        "Referer": "https://mp.weixin.qq.com/",
        "Accept": "application/json, text/plain, */*",
    }
    params = _build_query_params(
        version=version,
        token=token,
        fakeid=fakeid,
        count=count,
    )
    response = requests.get(
        APP_MSG_URLS[version],
        headers=headers,
        params=params,
        timeout=15,
    )
    response.raise_for_status()
    response_payload = cast(object, response.json())
    json_object = _ensure_json_object(response_payload)
    return _normalize_publish_page(json_object)


def save_articles(
    json_data: JsonObject,
    *,
    version: ArticleVersion = DEFAULT_VERSION,
    output_path: Path | None = None,
    keyword: str | None = None,
) -> None:
    normalized = _normalize_publish_page(json_data)
    target_path = _resolve_output_path(version, output_path, keyword)
    _ = target_path.write_text(
        json.dumps(normalized, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def load_saved_articles(
    *,
    version: ArticleVersion = DEFAULT_VERSION,
    output_path: Path | None = None,
    keyword: str | None = None,
) -> JsonObject:
    target_path = _resolve_output_path(version, output_path, keyword)
    if not target_path.exists():
        raise FileNotFoundError(
            f"{target_path.name} not found, please fetch data first"
        )
    saved_raw = cast(object, json.loads(target_path.read_text(encoding="utf-8")))
    json_object = _ensure_json_object(saved_raw)
    return _normalize_publish_page(json_object)
