from typing import TypeAlias, cast

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from .article_service import (
    ArticleVersion,
    fetch_articles,
    load_saved_articles,
    save_articles,
)


app = FastAPI(
    title="微信公众号文章接口",
    description=(
        "接口说明：\n"
        "- GET /articles/v1 与 /articles/v2 需传 keyword，用于定位对应的数据缓存；v1/v2 均要求 count ≥ 1。\n"
        "- POST /refresh 同步 v1/v2 最新文章：v1 最大只可请求 5 条，v2 最大 20 条，超出后仍按官方限制返回。\n"
        "- 说明：微信同一天推送的多条文章视为一组，可能导致 fetched_count 超过设定的 count。"
    ),
    version="0.1.0",
    swagger_ui_parameters={
        "lang": "zh-cn",
    },
)


JsonDict: TypeAlias = dict[str, object]


class RefreshPayload(BaseModel):
    cookie: str = Field(..., description="完整的 Cookie 字符串")
    token: str = Field(..., description="公众号后台 token")
    fakeid: str = Field(..., description="公众号 fakeid")
    keyword: str = Field(..., min_length=1, description="客户端配置的 keyword")
    count: int = Field(5, description="拉取的文章数量（1-20）")


SUPPORTED_VERSIONS: tuple[ArticleVersion, ArticleVersion] = ("v1", "v2")
MIN_COUNT_LIMIT = 1
VERSION_MAX_LIMITS: dict[ArticleVersion, int] = {
    "v1": 5,
    "v2": 20,
}


def _normalize_keyword(keyword: str | None, *, required: bool = False) -> str | None:
    if keyword is None:
        if required:
            raise HTTPException(status_code=422, detail="keyword 不能为空")
        return None
    normalized = keyword.strip()
    if not normalized:
        if required:
            raise HTTPException(status_code=422, detail="keyword 不能为空")
        return None
    if normalized in {".", ".."}:
        raise HTTPException(status_code=422, detail="keyword 不可为 '.' 或 '..'")
    if any(sep in normalized for sep in ("/", "\\")):
        raise HTTPException(status_code=422, detail="keyword 不可包含路径分隔符")
    return normalized


def _extract_total_count(json_data: JsonDict) -> int | None:
    publish_page = json_data.get("publish_page")
    if isinstance(publish_page, dict):
        publish_page_dict = cast(JsonDict, publish_page)
        total_count = publish_page_dict.get("total_count")
        if isinstance(total_count, int):
            return total_count
        if isinstance(total_count, str):
            try:
                return int(total_count)
            except ValueError:
                return None
    return None


def _extract_article_aids(json_data: JsonDict) -> set[str]:
    """Collect unique article ids by traversing the payload recursively."""

    aids: set[str] = set()

    def _add_aid(value: object) -> None:
        if isinstance(value, str):
            normalized = value.strip()
            if normalized:
                aids.add(normalized)
        elif isinstance(value, int):
            aids.add(str(value))

    def _walk(node: object) -> None:
        if isinstance(node, dict):
            node_dict = cast(JsonDict, node)
            if "aid" in node_dict:
                _add_aid(node_dict.get("aid"))
            for child in node_dict.values():
                _walk(child)
        elif isinstance(node, list):
            child_list = cast(list[object], node)
            for item in child_list:
                _walk(item)

    _walk(json_data)
    return aids


@app.get("/")
def redirect_root():
    return RedirectResponse(url="/docs", status_code=307)


@app.get("/articles/v1")
def get_articles_v1(
    keyword: str = Query(..., description="客户端配置的 keyword，必须", min_length=1)
):
    normalized_keyword = _normalize_keyword(keyword, required=True)
    try:
        return load_saved_articles(version="v1", keyword=normalized_keyword)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/articles/v2")
def get_articles_v2(
    keyword: str = Query(..., description="客户端配置的 keyword，必须", min_length=1)
):
    normalized_keyword = _normalize_keyword(keyword, required=True)
    try:
        return load_saved_articles(version="v2", keyword=normalized_keyword)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/refresh")
def refresh_articles(payload: RefreshPayload):
    results: list[dict[str, object]] = []
    keyword = _normalize_keyword(payload.keyword, required=True)
    if payload.count < MIN_COUNT_LIMIT:
        raise HTTPException(
            status_code=422,
            detail=(
                f"count 不可小于 {MIN_COUNT_LIMIT}，"
                f"v1/v2 最小值均为 {MIN_COUNT_LIMIT}"
            ),
        )
    for version in SUPPORTED_VERSIONS:
        try:
            json_data = fetch_articles(
                cookie=payload.cookie,
                token=payload.token,
                fakeid=payload.fakeid,
                count=payload.count,
                version=version,
            )
        except Exception as exc:  # noqa: BLE001 - surface root cause to client
            raise HTTPException(
                status_code=502,
                detail=f"拉取文章失败（{version}）: {exc}",
            ) from exc
        save_articles(json_data, version=version, keyword=keyword)
        total_count = _extract_total_count(json_data)
        fetched_count = len(_extract_article_aids(json_data))
        result_entry: dict[str, object] = {
            "version": version,
            "total_count": (
                total_count if total_count is not None else json_data.get("app_msg_cnt")
            ),
            "fetched_count": fetched_count,
        }
        results.append(result_entry)

    return {
        "status": "ok",
        "message": "文章已更新",
        "keyword": keyword,
        "expected_count": payload.count,
        "min_count_limit": MIN_COUNT_LIMIT,
        "v1_count_limit": VERSION_MAX_LIMITS["v1"],
        "v2_count_limit": VERSION_MAX_LIMITS["v2"],
        "results": results,
    }
