"""End-to-end Playwright regression for personal recipes (#recipes) and linked diet views."""

from __future__ import annotations

import argparse
import json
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
    parser.add_argument("--base-url", default="http://127.0.0.1:15195")
    parser.add_argument(
        "--output-dir", type=Path, default=Path(".runtime/personal-recipes-web")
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
                context = browser.new_context(viewport={"width": width, "height": height})
                page = context.new_page()
                errors: list[str] = []
                page.on("pageerror", partial(record_error, errors))
                checks: list[str] = []
                suffix = uuid4().hex[:6]
                recipe_name = f"私房嫩煎鸡排-{width}-{suffix}"
                adapted_name = f"改编菜谱-{width}-{suffix}"

                try:
                    page.goto(args.base_url + "/#chat")
                    page.wait_for_load_state("networkidle")
                    navigate_view(page, "私人食谱")
                    expect(page.get_by_role("heading", name="私人食谱", exact=True)).to_be_visible()
                    assert_no_horizontal_overflow(page)
                    checks.append("navigated to #recipes without horizontal overflow")

                    # 1. Create recipe + live calculate + allergen contradiction + confirm
                    page.get_by_role("button", name="新建食谱", exact=True).first.click()
                    editor = page.get_by_role("dialog", name="新建私人食谱", exact=True)
                    editor.get_by_label("食谱名称", exact=True).fill(recipe_name)
                    editor.get_by_label("整批产出份数（可选，如 2）", exact=True).fill("2")
                    editor.get_by_label("原料名称", exact=True).fill("鸡")
                    editor.get_by_role("button", name="匹配原料1", exact=True).click()
                    hit_buttons = editor.locator(".diet-food-results button")
                    expect(hit_buttons.first).to_be_visible(timeout=10000)
                    hit_buttons.first.click()
                    editor.get_by_label("原文用量描述", exact=True).fill("200g")
                    editor.get_by_label("原料1计量口径", exact=True).select_option("mass")
                    editor.get_by_label("克重 (g)", exact=True).fill("200")
                    editor.get_by_label("操作说明", exact=True).fill("平底锅两面煎熟后切块。")

                    editor.get_by_role("button", name="试算营养与合规", exact=True).click()
                    calc_box = editor.get_by_role("region", name="实时试算结果", exact=True)
                    expect(calc_box).to_be_visible(timeout=10000)
                    expect(calc_box).to_contain_text("kcal")
                    checks.append("live calculate-preview renders nutrition and compliance")

                    # Add contradicting ingredient + known_absent allergen -> hard block at prepare
                    editor.get_by_role("button", name="添加原料", exact=True).click()
                    editor.get_by_label("原料名称", exact=True).nth(1).fill("花生碎")
                    editor.get_by_label("原文用量描述", exact=True).nth(1).fill("10g")
                    editor.get_by_role("button", name="添加过敏原", exact=True).click()
                    editor.get_by_label("过敏原名称", exact=True).fill("花生")
                    editor.get_by_role("group", name="过敏原 1", exact=True).get_by_role(
                        "combobox"
                    ).select_option("known_absent")
                    editor.get_by_label("依据引用", exact=True).fill("manual")
                    editor.get_by_role("button", name="查看食谱预览", exact=True).click()
                    expect(editor).to_contain_text("明确不含", timeout=10000)
                    expect(
                        page.get_by_role("dialog", name="确认新建私人食谱", exact=True)
                    ).not_to_be_visible()
                    checks.append("tier-1 allergen contradiction hard-blocked before preview")

                    # Remove contradiction and save cleanly
                    editor.get_by_role("button", name="移除此过敏原", exact=True).click()
                    editor.get_by_role("button", name="删除原料2", exact=True).click()
                    editor.get_by_role("button", name="查看食谱预览", exact=True).click()
                    create_preview = page.get_by_role("dialog", name="确认新建私人食谱", exact=True)
                    expect(create_preview).to_be_visible(timeout=10000)
                    page.screenshot(
                        path=str(args.output_dir / f"{width}-recipe-create-preview.png"),
                        full_page=True,
                    )
                    create_preview.get_by_role("button", name="确认保存", exact=True).click()
                    expect(create_preview).not_to_be_visible(timeout=10000)
                    card = page.locator(".diet-recipe-card").filter(has_text=recipe_name)
                    expect(card).to_have_count(1)
                    assert_no_horizontal_overflow(page)
                    page.screenshot(
                        path=str(args.output_dir / f"{width}-recipes-list.png"),
                        full_page=True,
                    )
                    checks.append("recipe created via preview confirmation and rendered in list")

                    # 2. Adapt from catalog recipe
                    page.get_by_role("button", name="从公共菜谱改编", exact=True).first.click()
                    adapt_dialog = page.get_by_role("dialog", name="从公共菜谱改编", exact=True)
                    expect(adapt_dialog.locator(".diet-food-results button").first).to_be_visible(
                        timeout=10000
                    )
                    adapt_dialog.locator(".diet-food-results button").first.click()
                    adapt_editor = page.get_by_role(
                        "dialog", name="改编并保存为私人食谱", exact=True
                    )
                    expect(adapt_editor).to_be_visible(timeout=10000)
                    expect(adapt_editor).to_contain_text("原菜谱引用")
                    adapt_editor.get_by_label("食谱名称", exact=True).fill(adapted_name)
                    adapt_editor.get_by_role("button", name="查看食谱预览", exact=True).click()
                    adapt_preview = page.get_by_role("dialog", name="确认新建私人食谱", exact=True)
                    expect(adapt_preview).to_be_visible(timeout=10000)
                    adapt_preview.get_by_role("button", name="确认保存", exact=True).click()
                    expect(adapt_preview).not_to_be_visible(timeout=10000)
                    expect(page.locator(".diet-recipe-card").filter(has_text=adapted_name)).to_have_count(1)
                    checks.append("catalog recipe adapted with retained provenance and saved")

                    # 3. Detail view + cooking multiplier 2x + edit v1 -> v2
                    card.get_by_role("button", name="查看做法", exact=True).click()
                    detail = page.locator(".diet-recipe-detail")
                    expect(detail).to_be_visible(timeout=10000)
                    detail.get_by_role("button", name="2x", exact=True).click()
                    expect(detail).to_contain_text("当前按 2x 展示")
                    expect(detail).to_contain_text("400 g")
                    assert_no_horizontal_overflow(page)
                    page.screenshot(
                        path=str(args.output_dir / f"{width}-recipe-detail-2x.png"),
                        full_page=True,
                    )
                    checks.append("detail cooking multiplier scales display without mutation")

                    detail.get_by_role("button", name="编辑食谱", exact=True).click()
                    edit_dialog = page.get_by_role(
                        "dialog", name=f"编辑私人食谱 · {recipe_name}", exact=True
                    )
                    edit_dialog.get_by_label("准备耗时（分钟，可选）", exact=True).fill("15")
                    edit_dialog.get_by_role("button", name="查看食谱预览", exact=True).click()
                    update_preview = page.get_by_role(
                        "dialog", name="确认更新私人食谱", exact=True
                    )
                    expect(update_preview).to_contain_text("v1 → v2")
                    update_preview.get_by_role("button", name="确认保存", exact=True).click()
                    expect(update_preview).not_to_be_visible(timeout=10000)
                    expect(detail).to_contain_text("v2")
                    checks.append("editing recipe bumps version v1 -> v2 via preview confirmation")

                    # 4. Log intake from detail & verify personal_recipe quantity options in #diet
                    detail.get_by_role("button", name="记入饮食", exact=True).click()
                    intake_dialog = page.get_by_role("dialog", name="记录已吃", exact=True)
                    intake_dialog.get_by_label("餐次", exact=True).select_option("lunch")
                    basis_select = (
                        intake_dialog.locator(".diet-item-fields")
                        .first.get_by_role("combobox")
                        .first
                    )
                    option_values = basis_select.locator("option").evaluate_all(
                        "opts => opts.map(o => o.value)"
                    )
                    assert "recipe_fraction" in option_values
                    assert "cooked_mass" in option_values
                    assert "servings" in option_values
                    assert "mass" not in option_values
                    assert "mass_range" not in option_values
                    intake_dialog.get_by_role("button", name="查看预览", exact=True).click()
                    intake_preview = page.get_by_role("dialog", name="确认饮食记录", exact=True)
                    intake_preview.get_by_role("button", name="确认保存", exact=True).click()
                    expect(intake_preview).not_to_be_visible(timeout=10000)
                    checks.append("quick log intake enforces personal_recipe quantity kinds")

                    # 5. Add to meal plan from detail
                    plan_meal_type = "dinner" if width == 1440 else "breakfast"
                    detail.get_by_role("button", name="加入餐单", exact=True).click()
                    plan_dialog = page.get_by_role("dialog", name="添加计划餐次", exact=True)
                    plan_dialog.get_by_label("餐次", exact=True).select_option(plan_meal_type)
                    plan_dialog.get_by_role("button", name="查看预览", exact=True).click()
                    plan_preview = page.get_by_role("dialog", name="确认餐单安排", exact=True)
                    plan_preview.get_by_role("button", name="确认保存", exact=True).click()
                    expect(plan_preview).not_to_be_visible(timeout=10000)
                    checks.append("quick add to week plan saves personal recipe into meal plan")

                    # Verify #diet search shows personal_recipe badge and #plans shows planned meal
                    navigate_view(page, "饮食记录")
                    expect(page.locator(".diet-event").filter(has_text=recipe_name)).to_have_count(1)
                    navigate_view(page, "周餐单")
                    expect(
                        page.locator(".diet-plan-slot li").filter(has_text=recipe_name)
                    ).to_have_count(1)
                    checks.append("#diet and #plans reflect saved personal recipe references")

                    # 6. Delete -> restore -> delete -> permanent purge in DataManagement
                    navigate_view(page, "私人食谱")
                    card = page.locator(".diet-recipe-card").filter(has_text=recipe_name)
                    card.get_by_role("button", name=f"删除 {recipe_name}", exact=True).click()
                    del_preview = page.get_by_role("dialog", name="确认移入回收站", exact=True)
                    del_preview.get_by_role("button", name="确认删除", exact=True).click()
                    expect(del_preview).not_to_be_visible(timeout=10000)
                    expect(card).to_have_count(0)

                    page.get_by_label("显示已删除", exact=True).check()
                    expect(card).to_have_count(1)
                    card.get_by_role("button", name="恢复", exact=True).click()
                    restore_preview = page.get_by_role(
                        "dialog", name="确认恢复私人食谱", exact=True
                    )
                    restore_preview.get_by_role("button", name="确认保存", exact=True).click()
                    expect(restore_preview).not_to_be_visible(timeout=10000)
                    expect(card).not_to_contain_text("已删除")

                    card.get_by_role("button", name=f"删除 {recipe_name}", exact=True).click()
                    del_preview2 = page.get_by_role("dialog", name="确认移入回收站", exact=True)
                    del_preview2.get_by_role("button", name="确认删除", exact=True).click()
                    expect(del_preview2).not_to_be_visible(timeout=10000)

                    page.get_by_role("button", name="设置", exact=True).click()
                    page.get_by_role("tab", name="数据与隐私", exact=True).click()
                    management = page.get_by_role("region", name="数据管理", exact=True)
                    expect(management).to_have_attribute("aria-busy", "false", timeout=10000)
                    trash_row = management.locator(".diet-trash-row").filter(has_text=recipe_name)
                    expect(trash_row).to_be_visible(timeout=10000)
                    trash_row.get_by_role("checkbox").check()
                    management.get_by_role("button", name="核对永久清除（1）", exact=True).click()
                    purge_dialog = page.get_by_role("dialog", name="确认永久清除", exact=True)
                    purge_dialog.get_by_label("我了解此操作不可恢复", exact=True).check()
                    purge_dialog.get_by_role("button", name="永久清除", exact=True).click()
                    expect(purge_dialog).not_to_be_visible(timeout=10000)
                    expect(trash_row).to_have_count(0)
                    assert_no_horizontal_overflow(page)
                    page.screenshot(
                        path=str(args.output_dir / f"{width}-data-purge.png"),
                        full_page=True,
                    )
                    checks.append("soft delete, restore, and permanent purge verified end-to-end")

                    assert not errors, errors
                    viewports = report["viewports"]
                    assert isinstance(viewports, list)
                    viewports.append(
                        {"width": width, "height": height, "checks": checks, "page_errors": errors}
                    )
                except Exception:
                    page.screenshot(
                        path=str(args.output_dir / f"{width}-failure.png"), full_page=True
                    )
                    (args.output_dir / f"{width}-failure.html").write_text(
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
