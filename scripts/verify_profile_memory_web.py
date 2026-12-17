"""Playwright desktop (1440x900) and mobile (390x844) regression for M05 UI flows."""

from __future__ import annotations

import argparse
import json
import urllib.request
from functools import partial
from pathlib import Path
from typing import Any
from uuid import uuid4

from playwright.sync_api import Error, Page, expect, sync_playwright


def _api_json(
    api_url: str,
    path: str,
    *,
    user_id: int,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
) -> Any:
    url = api_url.rstrip("/") + path
    headers = {"X-User-ID": str(user_id), "Accept": "application/json"}
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def record_error(errors: list[str], error: Error) -> None:
    errors.append(str(error))


def navigate_view(page: Page, label: str) -> None:
    top_nav = page.get_by_role("navigation", name="主导航", exact=True)
    if top_nav.is_visible():
        top_nav.get_by_role("button", name=label, exact=True).click()
        return
    page.get_by_role("navigation", name="底部导航", exact=True).get_by_role(
        "button", name=label, exact=True
    ).click()


def assert_no_horizontal_overflow(page: Page) -> None:
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), (
        "Horizontal overflow detected"
    )


def start_new_chat(page: Page) -> None:
    """Click new chat and wait for the fresh ChatSession DOM subtree to commit."""
    chat_layout = page.locator(".chat-layout")
    previous_thread = chat_layout.get_attribute("data-thread-id")
    page.get_by_role("button", name="新对话", exact=True).click()
    if previous_thread:
        expect(chat_layout).not_to_have_attribute("data-thread-id", previous_thread)
    expect(page.locator(".message-user")).to_have_count(0)
    expect(page.locator(".message-assistant")).to_have_count(0)
    composer = page.get_by_role("textbox", name="发送给 NutriPilot 的消息")
    expect(composer).to_be_enabled()
    expect(composer).to_have_value("")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:15205")
    parser.add_argument("--api-url", default="http://127.0.0.1:18035")
    parser.add_argument(
        "--output-dir", type=Path, default=Path(".runtime/profile-memory-web")
    )
    parser.add_argument("--executable", type=Path)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    report: dict[str, object] = {"viewports": []}

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=True,
            executable_path=str(args.executable) if args.executable else None,
        )
        try:
            for width, height in ((1440, 900), (390, 844)):
                user_id = 1
                context = browser.new_context(viewport={"width": width, "height": height})
                page = context.new_page()
                page.add_init_script("sessionStorage.setItem('nutripilot.userId', '1');")
                errors: list[str] = []
                page.on("pageerror", partial(record_error, errors))
                checks: list[str] = []
                suffix = uuid4().hex[:6]
                mem_v1 = f"家里有空气炸锅-{width}-{suffix}"
                mem_v2 = f"家里有双篮空气炸锅-{width}-{suffix}"
                city_draft = f"杭州-{width}-{suffix}"
                city_remote = f"北京-{width}-{suffix}"
                fb_reason = f"口味太淡-{width}-{suffix}"

                try:
                    _api_json(
                        args.api_url,
                        "/api/v1/profile",
                        user_id=user_id,
                        method="PUT",
                        payload={"display_name": f"测试用户-{suffix}"},
                    )
                    page.goto(args.base_url + "/#chat")
                    page.wait_for_load_state("networkidle")

                    # 1. #profile: provenance, 409 conflict, memories CRUD + guard, feedback
                    navigate_view(page, "饮食偏好")
                    expect(
                        page.get_by_role("heading", name="饮食偏好与记忆", exact=True)
                    ).to_be_visible()
                    prov = page.locator("[data-provenance-field='display_name']")
                    expect(prov).to_be_visible()
                    expect(prov).to_contain_text("手动编辑")
                    assert_no_horizontal_overflow(page)
                    checks.append("profile provenance rendered without overflow")

                    # Concurrent conflict (409) recovery
                    page.get_by_label("所在城市", exact=True).fill(city_draft)
                    _api_json(
                        args.api_url,
                        "/api/v1/profile",
                        user_id=user_id,
                        method="PUT",
                        payload={"location": city_remote},
                    )
                    page.get_by_role("button", name="保存修改", exact=True).click()
                    expect(
                        page.get_by_role("dialog", name="确认更新饮食偏好", exact=True)
                    ).to_be_visible()
                    page.get_by_role("button", name="确认保存", exact=True).click()
                    alert = page.get_by_role("alert")
                    expect(alert).to_contain_text("并发版本冲突")
                    page.get_by_role("button", name="加载最新档案", exact=True).click()
                    expect(page.get_by_label("所在城市", exact=True)).to_have_value(city_remote)
                    checks.append("409 conflict banner and latest reload verified")

                    # Long-term memory boundary guard & CRUD + soft delete/restore
                    mem_sec = page.locator("section[aria-label='长期记忆条目']")
                    mem_sec.get_by_label("长期记忆内容", exact=True).fill("花生过敏不能吃")
                    mem_sec.get_by_role("button", name="新增记忆", exact=True).click()
                    expect(mem_sec).to_contain_text("过敏原信息不能保存在长期记忆中")
                    checks.append("allergen memory boundary guard enforced in UI")

                    mem_sec.get_by_label("长期记忆内容", exact=True).fill(mem_v1)
                    mem_sec.get_by_role("button", name="新增记忆", exact=True).click()
                    card = mem_sec.locator(".memory-card", has_text=mem_v1)
                    expect(card).to_be_visible()

                    card.get_by_role("button", name="编辑", exact=True).click()
                    mem_sec.get_by_label("编辑记忆内容", exact=True).fill(mem_v2)
                    mem_sec.get_by_role("button", name="保存", exact=True).click()
                    card_v2 = mem_sec.locator(".memory-card", has_text=mem_v2)
                    expect(card_v2).to_be_visible()

                    card_v2.get_by_role("button", name="删除", exact=True).click()
                    mem_sec.get_by_label("显示已删除", exact=True).check()
                    expect(card_v2).to_contain_text("已删除")
                    card_v2.get_by_role("button", name="恢复", exact=True).click()
                    mem_sec.get_by_label("显示已删除", exact=True).uncheck()
                    expect(card_v2).to_contain_text("生效中")

                    # Delete again so #diet purge check sees it
                    card_v2.get_by_role("button", name="删除", exact=True).click()
                    expect(card_v2).to_have_count(0)
                    checks.append("long-term memory CRUD, soft-delete and restore verified")

                    # Feedback list + one-click revoke
                    _api_json(
                        args.api_url,
                        "/api/v1/feedback",
                        user_id=user_id,
                        method="POST",
                        payload={"meal_id": 5, "feedback_type": "dislike", "reason": fb_reason},
                    )
                    page.get_by_role("button", name="刷新", exact=True).click()
                    fb_sec = page.locator("section[aria-label='已反馈菜品']")
                    fb_row = fb_sec.locator(".feedback-row", has_text=fb_reason)
                    expect(fb_row).to_be_visible(timeout=10000)
                    fb_row.get_by_role("button", name="恢复推荐", exact=True).click()
                    expect(fb_row).to_contain_text("已恢复推荐", timeout=10000)
                    checks.append("feedback revoke button restores dish recommendation")
                    assert_no_horizontal_overflow(page)
                    page.screenshot(
                        path=str(args.output_dir / f"profile-{width}.png"),
                        full_page=True,
                        animations="disabled",
                    )

                    # 2. #chat: incremental confirmation diffs + memory drawer forget/purge
                    navigate_view(page, "对话")
                    start_new_chat(page)
                    composer = page.get_by_role("textbox", name="发送给 NutriPilot 的消息")

                    composer.fill("记住我不吃香菜")
                    page.get_by_role("button", name="发送消息", exact=True).click()
                    panel = page.locator(".confirmation-panel")
                    expect(panel).to_be_visible(timeout=15000)
                    expect(panel.locator(".confirmation-diff-list")).to_contain_text("+ 新增")
                    expect(panel.locator(".confirmation-diff-list")).to_contain_text("不喜欢的食物")
                    panel.get_by_role("button", name="确认执行", exact=True).click()
                    expect(panel).not_to_be_visible(timeout=15000)
                    expect(page.get_by_role("button", name="发送消息", exact=True)).to_be_visible(
                        timeout=15000
                    )
                    checks.append("incremental profile confirmation diff rendered and executed")

                    composer.fill("记住我家里有空气炸锅")
                    page.get_by_role("button", name="发送消息", exact=True).click()
                    expect(panel).to_be_visible(timeout=15000)
                    expect(panel.locator(".confirmation-diff-list")).to_contain_text("新增长期记忆")
                    expect(panel.locator(".confirmation-diff-list")).to_contain_text("厨房设备")
                    panel.get_by_role("button", name="确认执行", exact=True).click()
                    expect(panel).not_to_be_visible(timeout=15000)
                    expect(page.get_by_role("button", name="发送消息", exact=True)).to_be_visible(
                        timeout=15000
                    )
                    checks.append("long-term memory confirmation card rendered and executed")

                    page.get_by_role("button", name="会话记忆", exact=True).click()
                    drawer = page.locator("#chat-memory")
                    expect(drawer).to_be_visible(timeout=10000)
                    expect(drawer).to_contain_text("记忆版次 v1")
                    assert_no_horizontal_overflow(page)
                    page.screenshot(
                        path=str(args.output_dir / f"chat-memory-{width}.png"),
                        full_page=True,
                        animations="disabled",
                    )

                    turn1 = drawer.locator(".memory-turn-card").first
                    turn1.get_by_role("button", name="忘掉这段", exact=True).click()
                    expect(drawer).to_contain_text("记忆版次 v2", timeout=10000)
                    expect(turn1).to_contain_text("已逻辑遗忘")
                    expect(page.locator(".messages")).to_contain_text("记住我不吃香菜")

                    turn1.get_by_role("button", name="彻底擦除", exact=True).click()
                    turn1.get_by_role("button", name="确认擦除", exact=True).click()
                    expect(drawer).to_contain_text("记忆版次 v3", timeout=10000)
                    expect(page.locator(".messages")).not_to_contain_text("记住我不吃香菜")
                    drawer.get_by_role("button", name="关闭会话记忆", exact=True).click()
                    checks.append("chat memory drawer logical forget and physical purge verified")

                    # 3. #settings DataManagement: export scope & long-term memory purge
                    page.get_by_role("button", name="设置", exact=True).click()
                    page.get_by_role("tab", name="数据与隐私", exact=True).click()
                    dm = page.locator("section[aria-label='数据管理']")
                    expect(dm).to_be_visible(timeout=10000)
                    expect(dm).to_contain_text("长期记忆")
                    mem_row = dm.locator(".diet-trash-row", has_text=mem_v2)
                    expect(mem_row).to_be_visible(timeout=10000)
                    mem_row.locator("input[type='checkbox']").check()
                    dm.get_by_role("button", name="核对永久清除（1）", exact=True).click()
                    dlg = page.get_by_role("dialog", name="确认永久清除", exact=True)
                    expect(dlg).to_be_visible()
                    dlg.get_by_label("我了解此操作不可恢复", exact=True).check()
                    dlg.get_by_role("button", name="永久清除", exact=True).click()
                    expect(dm).to_contain_text("所选数据已永久清除", timeout=10000)
                    assert_no_horizontal_overflow(page)
                    page.screenshot(
                        path=str(args.output_dir / f"diet-purge-{width}.png"),
                        full_page=True,
                        animations="disabled",
                    )
                    checks.append("diet DataManagement purges deleted long-term memory cleanly")

                    assert not errors, errors
                    viewports = report["viewports"]
                    assert isinstance(viewports, list)
                    viewports.append(
                        {
                            "viewport": f"{width}x{height}",
                            "user_id": user_id,
                            "checks": checks,
                            "page_errors": errors,
                        }
                    )
                except Exception:
                    page.screenshot(
                        path=str(args.output_dir / f"failure-{width}.png"),
                        full_page=True,
                    )
                    (args.output_dir / f"failure-{width}.html").write_text(
                        page.content(), encoding="utf-8"
                    )
                    raise
                finally:
                    context.close()
        finally:
            browser.close()

    (args.output_dir / "result.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
