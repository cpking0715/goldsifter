import asyncio

from src.services.item_analysis_dispatcher import (
    ItemAnalysisDispatcher,
    ItemAnalysisJob,
)


def test_item_analysis_dispatcher_uses_bounded_concurrency():
    active_ai_calls = 0
    max_active_ai_calls = 0
    saved_records = []
    notifications = []

    async def seller_loader(user_id: str):
        await asyncio.sleep(0.005)
        return {"卖家ID": user_id}

    async def image_downloader(product_id: str, image_urls: list[str], task_name: str):
        return []

    async def ai_analyzer(record: dict, image_paths: list[str], prompt_text: str):
        nonlocal active_ai_calls, max_active_ai_calls
        active_ai_calls += 1
        max_active_ai_calls = max(max_active_ai_calls, active_ai_calls)
        await asyncio.sleep(0.03)
        active_ai_calls -= 1
        return {
            "analysis_source": "ai",
            "is_recommended": True,
            "reason": f"推荐 {record['商品信息']['商品ID']}",
            "keyword_hit_count": 0,
        }

    async def notifier(item_data: dict, reason: str):
        notifications.append((item_data["商品ID"], reason))

    async def saver(record: dict, keyword: str):
        saved_records.append((keyword, record))
        return True

    async def run():
        dispatcher = ItemAnalysisDispatcher(
            concurrency=2,
            skip_ai_analysis=False,
            seller_loader=seller_loader,
            image_downloader=image_downloader,
            ai_analyzer=ai_analyzer,
            notifier=notifier,
            saver=saver,
        )
        for index in range(3):
            dispatcher.submit(
                ItemAnalysisJob(
                    keyword="demo",
                    task_name="Demo",
                    decision_mode="ai",
                    analyze_images=False,
                    prompt_text="prompt",
                    keyword_rules=(),
                    final_record={
                        "商品信息": {"商品ID": str(index), "商品图片列表": []},
                        "卖家信息": {},
                    },
                    seller_id=f"seller-{index}",
                    zhima_credit_text="优秀",
                    registration_duration_text="来闲鱼1年",
                )
            )
        await dispatcher.join()
        return dispatcher

    dispatcher = asyncio.run(run())
    assert dispatcher.completed_count == 3
    assert len(saved_records) == 3
    assert len(notifications) == 3
    assert max_active_ai_calls == 2
    assert saved_records[0][1]["卖家信息"]["卖家ID"].startswith("seller-")


def test_item_analysis_dispatcher_supports_keyword_mode_without_ai():
    saved_records = []

    async def seller_loader(user_id: str):
        return {"卖家标签": "个人闲置"}

    async def image_downloader(product_id: str, image_urls: list[str], task_name: str):
        raise AssertionError("关键词模式不应下载图片")

    async def ai_analyzer(record: dict, image_paths: list[str], prompt_text: str):
        raise AssertionError("关键词模式不应调用 AI")

    async def notifier(item_data: dict, reason: str):
        return None

    async def saver(record: dict, keyword: str):
        saved_records.append(record)
        return True

    async def run():
        dispatcher = ItemAnalysisDispatcher(
            concurrency=1,
            skip_ai_analysis=False,
            seller_loader=seller_loader,
            image_downloader=image_downloader,
            ai_analyzer=ai_analyzer,
            notifier=notifier,
            saver=saver,
        )
        dispatcher.submit(
            ItemAnalysisJob(
                keyword="demo",
                task_name="Demo",
                decision_mode="keyword",
                analyze_images=False,
                prompt_text="",
                keyword_rules=("个人闲置",),
                final_record={
                    "商品信息": {"商品ID": "1", "商品标题": "演示商品"},
                    "卖家信息": {},
                },
                seller_id="seller-1",
                zhima_credit_text="优秀",
                registration_duration_text="来闲鱼1年",
            )
        )
        await dispatcher.join()

    asyncio.run(run())
    assert saved_records[0]["ai_analysis"]["analysis_source"] == "keyword"
    assert saved_records[0]["ai_analysis"]["is_recommended"] is True


def _build_image_cap_job(image_count: int) -> ItemAnalysisJob:
    return ItemAnalysisJob(
        keyword="demo",
        task_name="demo",
        decision_mode="ai",
        analyze_images=True,
        prompt_text="prompt",
        keyword_rules=(),
        final_record={
            "商品信息": {
                "商品ID": "1",
                "商品图片列表": [f"https://img.example.com/{i}.jpg" for i in range(image_count)],
            },
            "卖家信息": {},
        },
        seller_id="seller-1",
        zhima_credit_text="优秀",
        registration_duration_text="来闲鱼1年",
    )


def _run_image_cap_dispatcher(job: ItemAnalysisJob, captured_urls: list[str]):
    async def seller_loader(user_id: str):
        return {}

    async def image_downloader(product_id: str, image_urls: list[str], task_name: str):
        captured_urls.extend(image_urls)
        return [f"local-{url}" for url in image_urls]

    async def ai_analyzer(record: dict, image_paths: list[str], prompt_text: str):
        return {
            "analysis_source": "ai",
            "is_recommended": False,
            "reason": "ok",
            "keyword_hit_count": 0,
        }

    async def notifier(item_data: dict, reason: str):
        return None

    async def saver(record: dict, keyword: str):
        return True

    async def run():
        dispatcher = ItemAnalysisDispatcher(
            concurrency=1,
            skip_ai_analysis=False,
            seller_loader=seller_loader,
            image_downloader=image_downloader,
            ai_analyzer=ai_analyzer,
            notifier=notifier,
            saver=saver,
        )
        dispatcher.submit(job)
        await dispatcher.join()

    asyncio.run(run())


def test_item_analysis_dispatcher_caps_images_by_default(monkeypatch):
    """复现：曾把商品全部图片（10+张）发给供应商，触发智谱 1210 图片超限。"""
    monkeypatch.delenv("AI_MAX_IMAGES_PER_REQUEST", raising=False)
    captured: list[str] = []
    _run_image_cap_dispatcher(_build_image_cap_job(10), captured)
    assert len(captured) == 4
    assert captured == [f"https://img.example.com/{i}.jpg" for i in range(4)]


def test_item_analysis_dispatcher_caps_images_respects_env_override(monkeypatch):
    monkeypatch.setenv("AI_MAX_IMAGES_PER_REQUEST", "2")
    captured: list[str] = []
    _run_image_cap_dispatcher(_build_image_cap_job(10), captured)
    assert len(captured) == 2

    monkeypatch.setenv("AI_MAX_IMAGES_PER_REQUEST", "0")  # 非法值回退默认
    captured2: list[str] = []
    _run_image_cap_dispatcher(_build_image_cap_job(10), captured2)
    assert len(captured2) == 4


def test_item_analysis_dispatcher_keeps_all_images_below_cap(monkeypatch):
    monkeypatch.delenv("AI_MAX_IMAGES_PER_REQUEST", raising=False)
    captured: list[str] = []
    _run_image_cap_dispatcher(_build_image_cap_job(3), captured)
    assert len(captured) == 3
