"""
L3 GUI E2E：Playwright 无头 Chromium 全流程测试。

前置条件：
- 后端已启动（http://127.0.0.1:8080）
- 前端已构建部署（npm run deploy:local）
- 存在可登录账号（默认 admin/admin123，可用环境变量覆盖）

运行：python -m pytest e2e/ -q
"""
import os
import sys
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).parent.parent))

BASE_URL = os.environ.get("ZEUS_E2E_BASE", "http://127.0.0.1:8080")
USERNAME = os.environ.get("ZEUS_E2E_USER", "admin")
PASSWORD = os.environ.get("ZEUS_E2E_PASSWORD", "admin123")

HEADLESS = os.environ.get("ZEUS_E2E_HEADLESS", "1") != "0"

# headless shell 可能未下载（网络慢），回退到完整 chromium 的 headless 模式
_MS_PLAYWRIGHT = Path.home() / "AppData/Local/ms-playwright"


def _launch_kwargs():
    kwargs = {"headless": HEADLESS}
    # headless shell 可能未下载（网络慢），直接用版本匹配的完整 chromium
    full = sorted(
        _MS_PLAYWRIGHT.glob("chromium-*/chrome-win*/chrome.exe")
    )
    if full:
        kwargs["executable_path"] = str(full[-1])
    return kwargs


@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as p:
        browser = p.chromium.launch(**_launch_kwargs())
        yield browser
        browser.close()


@pytest.fixture()
def page(browser):
    context = browser.new_context(viewport={"width": 1440, "height": 900})
    page = context.new_page()
    page.goto(BASE_URL, wait_until="domcontentloaded")
    yield page
    context.close()


def open_login_modal(page):
    """点击右上角「登录」打开模态。"""
    page.locator(".login-topbar .ghost-btn").click()
    page.locator(".modal-card").wait_for()


def login(page, username=USERNAME, password=PASSWORD):
    """在登录页完成登录（从任意状态开始）。"""
    page.goto(BASE_URL, wait_until="domcontentloaded")
    page.wait_for_timeout(500)
    open_login_modal(page)
    page.locator(".modal-card").get_by_label("用户名").fill(username)
    page.locator(".modal-card").get_by_label("密码").fill(password)
    page.locator(".modal-card button.primary").click()
    page.get_by_role("heading", name="创作总览").wait_for(timeout=10000)


def logout(page):
    page.locator("button.profile").click()
    page.wait_for_timeout(500)


# ---------------------------------------------------------------- 登录页

class TestLoginPage:
    def test_hero_page_renders(self, page):
        """英雄页关键元素渲染。"""
        assert page.get_by_text("从文案到数字人").is_visible()
        assert page.locator(".login-topbar .ghost-btn").is_visible()
        assert page.get_by_text("本地部署 · 数据私有").is_visible()

    def test_modal_opens_and_closes(self, page):
        """登录按钮打开模态，遮罩/X 可关闭。"""
        open_login_modal(page)
        assert page.get_by_role("heading", name="登录工作台").is_visible()
        # X 关闭
        page.locator(".modal-close").click()
        assert not page.locator(".modal-card").is_visible()

    def test_register_tab_switches(self, page):
        """模态内登录/注册 Tab 切换。"""
        open_login_modal(page)
        page.locator(".login-tabs").get_by_role("button", name="注册").click()
        assert page.get_by_role("heading", name="创建账号").is_visible()
        assert page.locator(".modal-card").get_by_label("确认密码").is_visible()

    def test_login_wrong_password_shows_error(self, page):
        """错误密码显示错误提示。"""
        open_login_modal(page)
        page.locator(".modal-card").get_by_label("用户名").fill(USERNAME)
        page.locator(".modal-card").get_by_label("密码").fill("wrong-password-123")
        page.locator(".modal-card button.primary").click()
        page.locator(".form-error").wait_for()
        assert page.locator(".form-error").is_visible()

    def test_full_login_flow(self, page):
        """完整登录 → Dashboard。"""
        login(page)
        assert page.get_by_role("heading", name="创作总览").is_visible()


# ---------------------------------------------------------------- 导航

class TestNavigation:
    def test_all_nav_pages_reachable(self, page):
        """六个导航页面全部可达。"""
        login(page)
        nav_targets = {
            "创建视频": "创建视频",
            "数字人资产": "数字人资产",
            "我的作品": "我的作品",
            "系统设置": "系统设置",
            "创作总览": "创作总览",
        }
        if USERNAME == "admin" or True:  # 管理后台对 admin 可见
            nav_targets["管理后台"] = "管理后台"
        for button, heading in nav_targets.items():
            page.get_by_role("button", name=button).click()
            page.get_by_role("heading", name=heading).wait_for(timeout=8000)

    def test_create_page_steps_flow(self, page):
        """创建页 5 步骤可逐级前进/后退。"""
        login(page)
        page.get_by_role("button", name="创建视频").click()
        page.get_by_role("heading", name="创建视频").wait_for()
        # 步骤 1 → 2 → 3 → 4 → 5（实际标题：从文案开始/选择画面来源/配置配音/字幕与音乐/确认制作清单）
        for expected in ["选择画面来源", "配置配音", "字幕与音乐", "确认制作清单"]:
            page.get_by_role("button", name="下一步").click()
            page.get_by_role("heading", name=expected).wait_for(timeout=5000)
        # 返回
        page.get_by_role("button", name="上一步").click()
        page.get_by_role("heading", name="字幕与音乐").wait_for(timeout=5000)

    def test_works_page_restore_config(self, page):
        """作品页「加载配置」把任务参数恢复到创建页。"""
        login(page)
        page.get_by_role("button", name="我的作品").click()
        page.get_by_role("heading", name="我的作品").wait_for()
        # 有作品才测：找到第一个「加载配置」按钮
        restore = page.locator("button[title='加载配置']").first
        if restore.count() == 0:
            pytest.skip("暂无作品可测加载配置")
        restore.click()
        page.get_by_role("heading", name="创建视频").wait_for(timeout=8000)
        # 进入创建页且第一步是文案（脚本/主题输入框存在）
        assert page.locator(".creation-main").is_visible()


# ---------------------------------------------------------------- 设置

class TestSettings:
    def test_settings_sections_switch(self, page):
        """设置页 7 个分节全部可切换。"""
        login(page)
        page.get_by_role("button", name="系统设置").click()
        page.get_by_role("heading", name="系统设置").wait_for()
        # 等待配置加载完成（section 标题出现）
        page.locator(".settings-main h2").first.wait_for(timeout=10000)
        sections = ["大模型", "素材服务", "语音服务", "数字人服务", "视频合成", "缓存与存储", "界面设置"]
        for section in sections:
            page.locator(".settings-nav").get_by_role("button", name=section).click()
            # 该分节激活态出现即切换成功
            page.locator(".settings-nav button.active").filter(has_text=section).wait_for(timeout=8000)

    def test_settings_save_bar_visible(self, page):
        """设置页保存栏可用（测试连接按钮不再是无操作）。"""
        login(page)
        page.get_by_role("button", name="系统设置").click()
        page.locator(".settings-nav").get_by_role("button", name="大模型").click()
        assert page.get_by_role("button", name="保存设置").is_visible()
        # 素材服务没有测试连接按钮（隐藏死按钮）
        page.locator(".settings-nav").get_by_role("button", name="素材服务").click()
        assert page.get_by_role("button", name="测试连接").count() == 0


# ---------------------------------------------------------------- 管理后台

class TestAdmin:
    def test_admin_tabs(self, page):
        """管理后台 4 个 Tab 全部可切换（admin 权限）。"""
        login(page)
        page.get_by_role("button", name="管理后台").click()
        page.get_by_role("heading", name="管理后台").wait_for()
        page.locator(".settings-main h2, .admin-metrics").first.wait_for(timeout=10000)
        tabs = page.locator(".page-command").get_by_role("button")
        for tab in ["用户管理", "平台任务", "运行统计", "平台设置"]:
            tabs.filter(has_text=tab).click()
            page.wait_for_timeout(400)
        # 平台设置包含开放注册开关
        page.locator(".page-command").get_by_role("button", name="平台设置").click()
        assert page.get_by_text("开放用户注册").is_visible()


# ---------------------------------------------------------------- 登出

class TestLogout:
    def test_logout_returns_to_login(self, page):
        """登出后回到英雄登录页。"""
        login(page)
        logout(page)
        page.get_by_text("从文案到数字人").wait_for(timeout=8000)
