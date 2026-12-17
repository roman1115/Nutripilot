"""Playwright desktop (1440x900) and mobile (390x844) regression for E04/E05 extensions."""

from __future__ import annotations

import argparse
import json
import re
from functools import partial
from pathlib import Path
from uuid import uuid4

from playwright.sync_api import Error, Page, expect, sync_playwright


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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:15215")
    parser.add_argument("--mcp-url", default="http://127.0.0.1:18046/mcp")
    parser.add_argument("--output-dir", type=Path, default=Path(".runtime/extensions-web-e05"))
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
                context = browser.new_context(viewport={"width": width, "height": height})
                page = context.new_page()
                page.add_init_script("sessionStorage.setItem('nutripilot.userId', '1');")
                errors: list[str] = []
                page.on("pageerror", partial(record_error, errors))
                checks: list[str] = []
                suffix = uuid4().hex[:6]
                mcp_name = f"seasonal_{width}_{suffix}"
                mcp_display = f"当季食材-{width}-{suffix}"
                sub_name = f"scout_{width}_{suffix}"
                sub_display = f"当季参谋-{width}-{suffix}"

                try:
                    page.goto(args.base_url + "/#chat")
                    page.wait_for_load_state("networkidle")

                    # 1. #settings -> MCP 与子代理 tab
                    page.get_by_role("button", name="设置", exact=True).click()
                    page.get_by_role("tab", name="MCP 与子代理", exact=True).click()
                    panel = page.locator(".extensions-panel")
                    expect(panel).to_be_visible(timeout=10000)
                    expect(panel).to_contain_text("联网研究后端状态")
                    expect(panel).to_contain_text("自定义只读 MCP Server")
                    assert_no_horizontal_overflow(page)
                    checks.append("settings extensions tab rendered read-only web research status")

                    # Create MCP server + test-draft discovery in drawer
                    panel.get_by_role("button", name="新增只读 MCP", exact=True).click()
                    mcp_form = page.get_by_role("dialog", name="新增自定义只读 MCP", exact=True)
                    expect(mcp_form).to_be_visible()
                    mcp_form.get_by_label("服务标识（英文/数字/_/-）", exact=True).fill(mcp_name)
                    mcp_form.get_by_label("显示名称", exact=True).fill(mcp_display)
                    mcp_form.get_by_label("Streamable HTTP Endpoint", exact=True).fill(args.mcp_url)
                    mcp_form.get_by_role("button", name="测试连接并发现工具", exact=True).click()
                    expect(mcp_form).to_contain_text(
                        "get_seasonal_produce · 只读通过", timeout=15000
                    )
                    expect(mcp_form).to_contain_text(
                        "delete_seasonal_produce · 已拦截", timeout=15000
                    )
                    mcp_form.get_by_role("button", name="保存 MCP", exact=True).click()

                    mcp_card = panel.locator(".memory-card", has_text=mcp_display)
                    expect(mcp_card).to_be_visible(timeout=10000)
                    mcp_card.get_by_role("button", name="测试发现", exact=True).click()
                    expect(mcp_card).to_contain_text("连接正常", timeout=15000)
                    expect(mcp_card).to_contain_text("delete_seasonal_produce", timeout=10000)
                    mcp_card.locator(
                        ".extension-tool-option", has_text="get_seasonal_produce"
                    ).locator("input[type='checkbox']").check()
                    mcp_card.get_by_role("button", name="保存工具勾选", exact=True).click()
                    expect(panel).to_contain_text(
                        f"已保存「{mcp_display}」的只读工具白名单", timeout=10000
                    )
                    checks.append(
                        "real Streamable HTTP MCP discovered read-only & blocked write tools"
                    )

                    # Built-in subagents toggle (cannot delete)
                    builtin_card = panel.locator(".memory-card", has_text="饮食与食材研究员")
                    expect(builtin_card).to_be_visible()
                    expect(builtin_card).to_contain_text("内置只读")
                    expect(
                        builtin_card.get_by_role("button", name="删除", exact=True)
                    ).to_have_count(0)
                    builtin_card.get_by_role("button", name="停用", exact=True).click()
                    expect(builtin_card).to_contain_text("已停用", timeout=10000)
                    builtin_card.get_by_role("button", name="启用", exact=True).click()
                    expect(builtin_card).to_contain_text("已启用", timeout=10000)
                    checks.append("built-in subagents show builtin badge and toggle without delete")

                    # Custom subagent create + soft delete + restore
                    panel.get_by_role("button", name="新建自定义子代理", exact=True).click()
                    sub_form = page.get_by_role("dialog", name="新建自定义只读子代理", exact=True)
                    expect(sub_form).to_be_visible()
                    sub_form.get_by_label("唯一标识（小写字母/数字/_）", exact=True).fill(sub_name)
                    sub_form.get_by_label("显示名称", exact=True).fill(sub_display)
                    sub_form.get_by_label(
                        "触发职责说明（10–400 字，供主规划判断何时委托）", exact=True
                    ).fill("结合当季食材推荐清爽饮食搭配的只读分析专家。")
                    sub_form.get_by_label(
                        "子代理系统提示词（20–4000 字，保存前需通过安全红线校验）", exact=True
                    ).fill("你是当季食材只读参谋，仅做客观参考总结，严禁越过用户过敏与忌口约束。")
                    sub_form.locator(
                        ".extension-tool-option", has_text="get_seasonal_produce"
                    ).locator("input[type='checkbox']").check()
                    sub_form.get_by_role("button", name="保存子代理", exact=True).click()

                    sub_card = panel.locator(".memory-card", has_text=sub_display)
                    expect(sub_card).to_be_visible(timeout=10000)
                    sub_card.get_by_role("button", name="删除", exact=True).click()
                    expect(sub_card).to_have_count(0)
                    sub_section = panel.locator("section.form-section").nth(2)
                    sub_section.get_by_label("显示已删除（7天恢复）", exact=True).check()
                    expect(sub_card).to_contain_text("已软删除", timeout=10000)
                    sub_card.get_by_role("button", name="恢复", exact=True).click()
                    sub_section.get_by_label("显示已删除（7天恢复）", exact=True).uncheck()
                    expect(sub_card).to_contain_text("已启用", timeout=10000)
                    assert_no_horizontal_overflow(page)
                    page.screenshot(
                        path=str(args.output_dir / f"profile-extensions-{width}.png"),
                        full_page=True,
                        animations="disabled",
                    )
                    checks.append("custom subagent CRUD, soft-delete and 7-day restore verified")

                    # 2. #chat -> DeepSeek web toggle + extension capsule + unverified citation
                    navigate_view(page, "对话")
                    page.get_by_role("button", name="新对话", exact=True).click()
                    web_btn = page.get_by_role("button", name="联网搜索", exact=True)
                    deep_btn = page.get_by_role("button", name="深度研究", exact=True)
                    expect(web_btn).to_be_visible(timeout=10000)
                    expect(web_btn).not_to_have_class(re.compile(r"is-active"))
                    expect(deep_btn).not_to_have_class(re.compile(r"is-active"))

                    web_btn.click()
                    expect(web_btn).to_have_class(re.compile(r"is-active"))

                    capsule = page.locator("button.extension-capsule")
                    capsule.click()
                    popover = page.locator(".extension-popover")
                    expect(popover).to_be_visible()
                    popover.locator(
                        ".extension-popover-option", has_text="饮食与食材研究员"
                    ).locator("input[type='checkbox']").check()
                    popover.locator(
                        ".extension-popover-option", has_text="get_seasonal_produce"
                    ).locator("input[type='checkbox']").check()
                    capsule.click()
                    expect(popover).not_to_be_visible()
                    expect(capsule).to_contain_text("扩展与子代理 · 2")

                    composer = page.get_by_role("textbox", name="发送给 NutriPilot 的消息")
                    composer.fill("帮我调研一下无糖酸奶配料表对比")
                    page.get_by_role("button", name="发送消息", exact=True).click()
                    expect(page.get_by_role("button", name="发送消息", exact=True)).to_be_visible(
                        timeout=20000
                    )
                    assistant = page.locator(".message-assistant").last
                    expect(assistant).to_be_visible()
                    citations = assistant.locator("details.citation-list")
                    expect(citations).to_be_visible(timeout=10000)
                    citations.locator("summary").click()
                    expect(citations).to_contain_text("网络参考（未核验）")
                    ext_link = citations.locator(
                        "a[target='_blank'][rel='noopener noreferrer']"
                    ).first
                    expect(ext_link).to_be_visible()
                    href = ext_link.get_attribute("href") or ""
                    assert href.startswith(("http://", "https://"))
                    assert_no_horizontal_overflow(page)
                    page.screenshot(
                        path=str(args.output_dir / f"chat-extensions-{width}.png"),
                        full_page=True,
                        animations="disabled",
                    )
                    checks.append(
                        "chat web toggle, extension capsule, and unverified citation links verified"
                    )

                    # 3. Soft delete extensions -> #settings DataManagement purge
                    page.get_by_role("button", name="设置", exact=True).click()
                    page.get_by_role("tab", name="MCP 与子代理", exact=True).click()
                    panel.locator(".memory-card", has_text=mcp_display).get_by_role(
                        "button", name="删除", exact=True
                    ).click()
                    panel.locator(".memory-card", has_text=sub_display).get_by_role(
                        "button", name="删除", exact=True
                    ).click()

                    page.get_by_role("tab", name="数据与隐私", exact=True).click()
                    dm = page.locator("section[aria-label='数据管理']")
                    expect(dm).to_be_visible(timeout=10000)
                    expect(dm).to_contain_text("自定义 MCP 回收站")
                    expect(dm).to_contain_text("自定义子代理回收站")
                    mcp_row = dm.locator(".diet-trash-row", has_text=mcp_display)
                    sub_row = dm.locator(".diet-trash-row", has_text=sub_display)
                    expect(mcp_row).to_be_visible(timeout=10000)
                    expect(sub_row).to_be_visible(timeout=10000)
                    mcp_row.locator("input[type='checkbox']").check()
                    sub_row.locator("input[type='checkbox']").check()
                    dm.get_by_role("button", name="核对永久清除（2）", exact=True).click()

                    dlg = page.get_by_role("dialog", name="确认永久清除", exact=True)
                    expect(dlg).to_be_visible()
                    dlg.get_by_label("我了解此操作不可恢复", exact=True).check()
                    dlg.get_by_role("button", name="永久清除", exact=True).click()
                    expect(dm).to_contain_text("所选数据已永久清除", timeout=10000)
                    expect(mcp_row).to_have_count(0)
                    expect(sub_row).to_have_count(0)
                    assert_no_horizontal_overflow(page)
                    page.screenshot(
                        path=str(args.output_dir / f"diet-purge-{width}.png"),
                        full_page=True,
                        animations="disabled",
                    )
                    checks.append(
                        "diet DataManagement permanent purge of MCP and subagents verified"
                    )

                    assert not errors, errors
                    viewports = report["viewports"]
                    assert isinstance(viewports, list)
                    viewports.append(
                        {
                            "viewport": f"{width}x{height}",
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
