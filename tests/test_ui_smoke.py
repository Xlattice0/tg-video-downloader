"""全量界面与交互集成测试：矢量图标插画、遥测顶栏、链接胶囊流与迷你队列、画廊排序/Shift连选/检视器、波形仪表盘、模板构建器。"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, QSize, Qt
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QStyleOptionViewItem

from tgdl import APP_USER_MODEL_ID

from tgdl.context import AppContext
from tgdl.core import media as M
from tgdl.core.paths import Paths
from tgdl.core.storage import STATUS_DONE, STATUS_FAILED, STATUS_QUEUED, STATUS_RUNNING, Task
from tgdl.core.tg_client import DialogInfo
from tgdl.core.updater import ReleaseInfo
from tgdl.ui.icons import brand_icon, export_brand_assets, illustration_pixmap, render_brand_image
from tgdl.ui.login_dialog import LoginDialog, qr_pixmap
from tgdl.ui.main_window import MainWindow
from tgdl.ui.pages.chats_page import CheckedRole, SelectedBasketDialog, SelectedCountRole, VideoInspectorDialog, VideoRole
from tgdl.ui.pages.settings_page import apply_app_theme
from tgdl.ui.update_dialog import UpdateDialog


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_vector_brand_icons_and_illustrations(tmp_path: Path) -> None:
    _app()
    img = render_brand_image(128)
    assert not img.isNull() and img.width() == 128
    assert not brand_icon().isNull()

    export_brand_assets(tmp_path)
    assert (tmp_path / "app-icon.ico").stat().st_size > 5000
    assert (tmp_path / "app-icon-256.png").stat().st_size > 5000

    for theme in ("light", "dark"):
        apply_app_theme(theme)
        for kind in ("links", "chats", "downloads"):
            pm = illustration_pixmap(kind, 180, 120)
            assert not pm.isNull() and pm.width() == 180


def test_pro_titlebar_telemetry_and_theme_toggle(tmp_path: Path) -> None:
    app = _app()
    ctx = AppContext(Paths(tmp_path))
    win = MainWindow(ctx)
    try:
        win.show()
        app.processEvents()

        # 顶栏实时网速胶囊随遥测信号显隐
        assert not win.pro_title.speed_pill.isVisible()
        win.downloads_page.telemetryChanged.emit(15 * 1024 * 1024, 2)
        assert win.pro_title.speed_pill.isVisible()
        win.downloads_page.telemetryChanged.emit(0.0, 0)
        assert not win.pro_title.speed_pill.isVisible()

        # 顶栏按钮区域不触发窗口拖拽，空白区域允许拖拽
        btn_pos = win.pro_title.theme_btn.mapTo(win.pro_title, QPoint(10, 10))
        assert not win.pro_title.canDrag(btn_pos)

        # 一键主题热切换联动配置与设置页下拉框
        apply_app_theme("light")
        win._toggle_theme()
        assert ctx.cfg.get("theme") == "dark"
        win._toggle_theme()
        assert ctx.cfg.get("theme") == "light"
    finally:
        win._really_quit = True
        win.close()
        ctx.shutdown()


def test_links_studio_chips_and_mini_feed(tmp_path: Path) -> None:
    app = _app()
    ctx = AppContext(Paths(tmp_path))
    win = MainWindow(ctx)
    try:
        win.show()
        lp = win.links_page
        lp.editor.setPlainText(
            "看这条 https://t.me/telegram/10 和私密 https://t.me/c/123456/99?comment=7 以及无效 https://t.me/+invite"
        )
        app.processEvents()
        valid, invalid = lp.extract_valid_links()
        assert len(valid) == 2 and len(invalid) == 1
        assert len(lp._chips) == 2

        # 点击第一枚胶囊的移除按钮应精确剔除该链接
        lp._chips[0].removed.emit(valid[0])
        app.processEvents()
        valid2, _ = lp.extract_valid_links()
        assert valid2 == [valid[1]]
        assert len(lp._chips) == 1

        # 迷你最近传输动态最多保留最新 3 条，无残留孤儿控件
        for i in range(5):
            ctx.task_changed.emit(f"t{i}", Task(id=f"t{i}", peer_id=-1001, message_id=i, title=f"视频 {i}", status=STATUS_RUNNING, total=1000, done_bytes=300))
        app.processEvents()
        assert lp.feed_list_lay.count() == 3
        assert len(lp._mini_rows) == 3
    finally:
        win._really_quit = True
        win.close()
        ctx.shutdown()


def test_cinema_chats_sorting_filtering_shift_select_and_inspector(tmp_path: Path) -> None:
    app = _app()
    ctx = AppContext(Paths(tmp_path))
    win = MainWindow(ctx)
    try:
        win.show()
        cp = win.chats_page
        win.switchTo(cp)
        cp.dialog_model.set_items([DialogInfo(-1001, "4K 测试频道", "channel", None)])
        cp.current_dialog = cp.dialog_model.items[0]

        vids = [
            M.VideoInfo(-1001, 10, datetime(2026, 5, 1, tzinfo=timezone.utc), "video", "短视频 A", "a.mp4",
                        30, 20 * 1024 * 1024, 1920, 1080, [M.Quality("1080p", 1920, 1080, 20 * 1024 * 1024, SimpleNamespace(id=1))]),
            M.VideoInfo(-1001, 11, datetime(2026, 5, 2, tzinfo=timezone.utc), "video", "长纪录片 B", "b.mp4",
                        900, 300 * 1024 * 1024, 3840, 2160, [M.Quality("2160p", 3840, 2160, 300 * 1024 * 1024, SimpleNamespace(id=2))]),
            M.VideoInfo(-1001, 12, datetime(2026, 5, 3, tzinfo=timezone.utc), "video", "中等样片 C", "c.mp4",
                        120, 80 * 1024 * 1024, 1920, 1080, [M.Quality("1080p", 1920, 1080, 80 * 1024 * 1024, SimpleNamespace(id=3))],
                        downloaded=True),
            M.VideoInfo(-1001, 13, datetime(2026, 5, 4, tzinfo=timezone.utc), "video", "花絮 D", "d.mp4",
                        50, 35 * 1024 * 1024, 1280, 720, [M.Quality("720p", 1280, 720, 35 * 1024 * 1024, SimpleNamespace(id=4))]),
        ]
        cp.video_model.append_items(vids)
        cp._sync_stage_view()
        app.processEvents()
        assert cp.stage_stack.currentWidget() is cp.video_view

        # 排序验证：默认最新优先 (13, 12, 11, 10) → 按体积最大 (11, 12, 13, 10) → 按时长最长 (11, 12, 13, 10)
        assert [cp.video_proxy.index(r, 0).data(VideoRole).message_id for r in range(4)] == [13, 12, 11, 10]
        cp.video_proxy.set_sort_mode("size_desc")
        assert [cp.video_proxy.index(r, 0).data(VideoRole).message_id for r in range(4)] == [11, 12, 13, 10]

        # Shift + 左键范围连选：先点第 0 行选中，再 Shift+点第 2 行，应连选 0..2 共 3 项
        opt = QStyleOptionViewItem()
        ev0 = QMouseEvent(QEvent.MouseButtonRelease, QPointF(20, 20), QPointF(20, 20), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        cp.video_delegate.editorEvent(ev0, cp.video_proxy, opt, cp.video_proxy.index(0, 0))
        ev2 = QMouseEvent(QEvent.MouseButtonRelease, QPointF(20, 20), QPointF(20, 20), Qt.LeftButton, Qt.LeftButton, Qt.ShiftModifier)
        cp.video_delegate.editorEvent(ev2, cp.video_proxy, opt, cp.video_proxy.index(2, 0))
        assert cp.video_model.checked == {11, 12, 13}

        # 反选
        cp.video_model.invert_ids(cp._visible_ids())
        assert cp.video_model.checked == {10}

        # 隐藏已下载过滤
        cp.hide_dl_chk.setChecked(True)
        assert cp.video_proxy.rowCount() == 3

        # 切换列表/画廊视图并实例化视频详情检视弹窗
        cp._set_view_mode(False)
        assert ctx.cfg.get("chat_view_mode") == "list"
        cp._set_view_mode(True)
        picked: list[str] = []
        insp = VideoInspectorDialog(vids[1], "4K 测试频道", None, None, on_download_quality=picked.append, parent=win)
        insp.close()
    finally:
        win._really_quit = True
        win.close()
        ctx.shutdown()


def test_downloads_telemetry_settings_tokens_and_login_wizard(tmp_path: Path) -> None:
    app = _app()
    ctx = AppContext(Paths(tmp_path))
    win = MainWindow(ctx)
    try:
        win.show()
        dp = win.downloads_page
        win.switchTo(dp)
        # 空状态栈默认展示插画页
        assert dp.stack.currentWidget() is dp.empty

        ctx.task_changed.emit("a1", Task(id="a1", peer_id=-1001, message_id=1, chat_title="频道甲", title="样片一",
                                         status=STATUS_RUNNING, total=10_000_000, done_bytes=5_000_000, speed=2_500_000))
        ctx.task_changed.emit("a2", Task(id="a2", peer_id=-1002, message_id=2, chat_title="频道乙", title="样片二",
                                         status=STATUS_DONE, total=8_000_000, done_bytes=8_000_000))
        ctx.task_changed.emit("a3", Task(id="a3", peer_id=-1002, message_id=3, chat_title="频道乙", title="失败项",
                                         status=STATUS_FAILED, error="超时"))
        dp._sample_speed()
        app.processEvents()
        assert dp.stack.currentWidget() is dp.view
        assert "(3)" in dp.seg.items["all"].text()

        # 关键词搜索过滤任务
        dp.search_box.setText("频道甲")
        app.processEvents()
        assert dp.proxy.rowCount() == 1

        # 设置页：点击插入命名模板变量胶囊实时更新预览与配置
        sp = win.settings_page
        win.switchTo(sp)
        sp.tpl_edit.setText("{chat}_{msg_id}")
        sp._insert_tpl_token("{quality}")
        assert sp.tpl_edit.text() == "{chat}_{msg_id}_{quality}"
        assert ctx.cfg.get("name_template") == "{chat}_{msg_id}_{quality}"
        assert "2160p" in sp.tpl_preview_lbl.text()

        # 登录向导：默认内置凭据直达连接/扫码，不强制先填 API，且支持切换 3 套内置预设与自定义 API
        dlg = LoginDialog(ctx, "acc_test", win)
        assert dlg.steps.step == 0
        assert dlg.stack.currentWidget() is dlg.p_conn
        assert dlg.api_mode_combo.count() == 4
        assert hasattr(dlg, "qr_api_btn")
        pm = qr_pixmap("tg://login?token=demo")
        assert not pm.isNull()
        dlg.close()

        # 设置页 ApiDialog：可在内置预设与自定义凭据之间自由切换
        from tgdl.ui.pages.settings_page import ApiDialog
        adlg = ApiDialog(ctx, win)
        assert adlg.mode_combo.count() == 4
        assert adlg.custom_box.isHidden()
        adlg.mode_combo.setCurrentIndex(1)  # tandroid
        assert adlg.validate() is True
        assert ctx.cfg.api_mode == "tandroid"
        adlg.mode_combo.setCurrentIndex(3)  # custom
        assert not adlg.custom_box.isHidden()
        adlg.api_id.setText("bad")
        assert adlg.validate() is False
        adlg.api_id.setText("112233")
        adlg.api_hash.setText("0123456789abcdef0123456789abcdef")
        assert adlg.validate() is True
        assert ctx.cfg.api_mode == "custom"
        adlg.close()
    finally:
        win._really_quit = True
        win.close()
        ctx.shutdown()


def test_smooth_scroll_tuning_instant_switch_and_cross_channel_basket(tmp_path: Path) -> None:
    app = _app()
    ctx = AppContext(Paths(tmp_path))
    win = MainWindow(ctx)
    try:
        win.show()
        # 1. 页面切换动画已关闭以实现零卡顿瞬间响应，v2 使用独立 AppUserModelID 避免旧快捷方式图标缓存
        assert win.stackedWidget.view.isAnimationEnabled is False
        assert APP_USER_MODEL_ID == "Xlattice0.TGVideoDownloader.v2"

        # 2. 真实派发 QWheelEvent 验证所有可滚动视图均响应鼠标滚轮，且步幅柔和（约 64~84px/格）
        cp = win.chats_page
        win.switchTo(cp)
        many_dialogs = [DialogInfo(-1000 - i, f"测试频道 {i}", "channel", None) for i in range(30)]
        cp.dialog_model.set_items(many_dialogs)
        cp.current_dialog = many_dialogs[0]
        cp.video_model.set_context(many_dialogs[0].peer_id, many_dialogs[0].title)
        many_vids = [
            M.VideoInfo(-1000, 500 + i, datetime(2026, 6, 1, tzinfo=timezone.utc), "video", f"测试视频 {i}", f"v{i}.mp4",
                        40, 15_000_000, 1920, 1080, [M.Quality("1080p", 1920, 1080, 15_000_000, SimpleNamespace(id=500 + i))])
            for i in range(24)
        ]
        cp.video_model.append_items(many_vids)
        cp._sync_stage_view()

        dp = win.downloads_page
        for i in range(20):
            ctx.task_changed.emit(
                f"w{i}",
                Task(id=f"w{i}", peer_id=-1001, message_id=i, chat_title="测试", title=f"任务 {i}", status=STATUS_DONE, total=1000, done_bytes=1000),
            )
        app.processEvents()

        def _dispatch_wheel(widget, target_page=None) -> int:
            if target_page is not None:
                win.switchTo(target_page)
                app.processEvents()
            bar = widget.verticalScrollBar()
            bar.setValue(0)
            assert bar.maximum() > 0
            ev = QWheelEvent(
                QPointF(40, 40),
                QPointF(40, 40),
                QPoint(0, 0),
                QPoint(0, -120),
                Qt.NoButton,
                Qt.NoModifier,
                Qt.NoScrollPhase,
                False,
            )
            QApplication.sendEvent(widget.viewport(), ev)
            QTest.qWait(180)
            return bar.value()

        for scroll_w, page in (
            (cp.dialog_view, cp),
            (cp.video_view, cp),
            (dp.view, dp),
            (win.settings_page, win.settings_page),
        ):
            moved = _dispatch_wheel(scroll_w, page)
            assert 40 <= moved <= 110, f"Unexpected wheel step {moved} on {scroll_w}"

        # 3. 跨频道同时选择视频：在频道 A 勾选 -> 切频道 B 勾选 -> 两个频道选中状态与徽章持久保留 -> 一起入队
        win.switchTo(cp)
        cp.video_model.clear(clear_basket=True)
        d1 = DialogInfo(-1001, "频道甲", "channel", None)
        d2 = DialogInfo(-1002, "频道乙", "channel", None)
        cp.dialog_model.set_items([d1, d2])

        # 进入频道甲并选中两条视频
        cp.current_dialog = d1
        cp.video_model.set_context(d1.peer_id, d1.title)
        v_a1 = M.VideoInfo(-1001, 101, datetime(2026, 6, 1, tzinfo=timezone.utc), "video", "甲视频1", "a1.mp4",
                           40, 15_000_000, 1920, 1080, [M.Quality("1080p", 1920, 1080, 15_000_000, SimpleNamespace(id=101))])
        v_a2 = M.VideoInfo(-1001, 102, datetime(2026, 6, 2, tzinfo=timezone.utc), "video", "甲视频2", "a2.mp4",
                           50, 25_000_000, 1920, 1080, [M.Quality("1080p", 1920, 1080, 25_000_000, SimpleNamespace(id=102))])
        cp.video_model.append_items([v_a1, v_a2])
        cp.video_model.toggle(101)
        cp.video_model.toggle(102)
        assert cp.dialog_model.index(0).data(SelectedCountRole) == 2

        # 切换到频道乙（会重置视频列表），此时频道甲的勾选必须仍然保留在跨频道篮子里
        cp.current_dialog = d2
        cp.video_model.set_context(d2.peer_id, d2.title)
        cp.video_model.clear(clear_basket=False)
        v_b1 = M.VideoInfo(-1002, 201, datetime(2026, 6, 3, tzinfo=timezone.utc), "video", "乙视频1", "b1.mp4",
                           60, 30_000_000, 1920, 1080, [M.Quality("1080p", 1920, 1080, 30_000_000, SimpleNamespace(id=201))])
        cp.video_model.append_items([v_b1])
        cp.video_model.toggle(201)

        assert len(cp.video_model.basket) == 3
        assert cp.dialog_model.index(0).data(SelectedCountRole) == 2
        assert cp.dialog_model.index(1).data(SelectedCountRole) == 1
        assert "跨 2 个对话已选 3 个视频" in cp.sel_label.text()
        assert cp.basket_btn.isVisible()

        # 切回频道甲，界面上的勾选标记自动还原
        cp.current_dialog = d1
        cp.video_model.set_context(d1.peer_id, d1.title)
        cp.video_model.clear(clear_basket=False)
        cp.video_model.append_items([v_a1, v_a2])
        assert bool(cp.video_model.index(0).data(CheckedRole)) is True
        assert bool(cp.video_model.index(1).data(CheckedRole)) is True

        # 汇总弹窗：删除单条后弹窗保持打开并原地刷新列表，不关闭（Bug #6）
        basket_dlg = SelectedBasketDialog(
            cp.video_model.basket_items,
            "highest",
            on_remove=cp.video_model.remove_from_basket,
            on_clear_peer=cp.video_model.clear_basket,
            on_clear_all=lambda: cp.video_model.clear_basket(None),
            on_download_all=cp._download_selected,
            parent=win,
        )
        basket_dlg.show()
        assert "共 2 个对话 · 3 个视频" in basket_dlg.summary_lbl.text()
        basket_dlg._handle_remove((-1001, 101))
        assert basket_dlg.isVisible()
        assert "共 2 个对话 · 2 个视频" in basket_dlg.summary_lbl.text()
        basket_dlg.close()

        # 补回 101 后测试跨频道全部入队
        cp.video_model.toggle(101)
        cp._download_selected()
        QTest.qWait(120)
        tasks = ctx.tasks()
        assert len(tasks) == 3
        assert {t.chat_title for t in tasks} == {"频道甲", "频道乙"}
        assert len(cp.video_model.basket) == 0
        assert cp.dialog_model.index(0).data(SelectedCountRole) == 0

        # 4. 验证 run_blocking 在独立工作线程执行不阻塞 asyncio 循环 + 窗口状态持久化 + 限速/QR 倒计时
        import threading
        loop_tid = [0]
        ctx.bridge.run(lambda: loop_tid.__setitem__(0, threading.get_ident()))
        QTest.qWait(40)
        block_tid = [0]
        ctx.bridge.run_blocking(threading.get_ident, ok=lambda tid: block_tid.__setitem__(0, tid))
        QTest.qWait(60)
        assert block_tid[0] != 0 and block_tid[0] != loop_tid[0]

        win._save_window_state()
        assert isinstance(ctx.cfg.get("window_geometry"), dict)
        assert "w" in ctx.cfg.get("window_geometry")

        # 批量下载完成信号触发验证（先清空前面测试入队的任务）
        for tid in list(ctx.manager.tasks):
            ctx.bridge.call(ctx.manager.remove, tid)
        QTest.qWait(40)
        dp.model.reset_all([])
        dp._had_active = False
        dp._batch_done_count = 0
        batch_hits: list[int] = []
        dp.batchCompleted.connect(batch_hits.append)
        ctx.task_changed.emit("b1", Task(id="b1", peer_id=-1001, message_id=1, status=STATUS_RUNNING, total=100, done_bytes=10))
        ctx.task_changed.emit("b1", Task(id="b1", peer_id=-1001, message_id=1, status=STATUS_DONE, total=100, done_bytes=100))
        assert batch_hits == [1]

        # 设置页限速配置与登录页 QR 倒计时控件
        win.settings_page.limit_cb.setCurrentIndex(2)
        assert ctx.cfg.get("speed_limit_mbps") == 5
        dlg = LoginDialog(ctx, "acc_qr_test", win)
        assert hasattr(dlg, "qr_refresh_btn")
        assert "30 秒" in dlg.qr_countdown.text()
        dlg.close()

        # 5. 修复项回归验证：
        # 5a. 设置页圆形头像尺寸与生成位图逻辑尺寸完全一致（52x52），避免四边被方形裁切
        sp = win.settings_page
        assert sp.profile_avatar.size() == QSize(52, 52)
        pm_av = sp.profile_avatar.pixmap()
        assert pm_av is not None and not pm_av.isNull()
        dpr = pm_av.devicePixelRatio() or 1.0
        assert round(pm_av.width() / dpr) == 52 and round(pm_av.height() / dpr) == 52

        # 5b. 下载任务数为 0 时左侧导航角标彻底不存在；窗口缩放或侧栏折叠也不会复活 "1"
        for tid in list(ctx.manager.tasks):
            ctx.bridge.call(ctx.manager.remove, tid)
        QTest.qWait(40)
        dp.model.reset_all([])
        win._update_dl_badge(0)
        app.processEvents()
        assert win.dl_badge is None
        win.resize(1050, 720)
        win.navigationInterface.expand(useAni=False)
        win.navigationInterface.panel.collapse()
        app.processEvents()
        assert win.dl_badge is None

        win._update_dl_badge(2)
        app.processEvents()
        assert win.dl_badge is not None and win.dl_badge.text() == "2" and win.dl_badge.isVisible()
        win._update_dl_badge(0)
        app.processEvents()
        win.resize(1120, 740)
        app.processEvents()
        assert win.dl_badge is None

        # 5c. 带操作按钮的 InfoBar（剪贴板嗅探 / 云更新通知）完整落在窗口可视区域内，不溢出右侧
        bar = win._show_action_infobar(
            "嗅探到 1 条 Telegram 视频链接",
            "https://t.me/sgpai520/14584?very_long_query_param=12345678901234567890",
            "立即下载",
            None,
            lambda: None,
            duration=-1,
        )
        QTest.qWait(260)
        assert bar.width() <= 480
        assert bar.x() >= 0
        assert bar.x() + bar.width() <= win.width()
        bar.close()

        # 5d. 云更新弹窗可正常实例化展示发布说明
        rel = ReleaseInfo(
            version="2.1.0",
            tag="v2.1.0",
            name="云更新测试版",
            notes="- 修复若干体验问题\n- 支持本地原地更新",
            html_url="https://github.com/Xlattice0/tg-video-downloader/releases/tag/v2.1.0",
            asset_name="TGVideoDownloader-Setup-2.1.0.exe",
            asset_url="https://example.com/setup.exe",
            asset_size=50 * 1024 * 1024,
            asset_kind="installer",
            has_update=True,
        )
        udlg = UpdateDialog(ctx, rel, win)
        assert "v2.1.0" in udlg.yesButton.text() or "立即下载" in udlg.yesButton.text()
        udlg.close()

        # 6. QA 全修回归验证：
        # 6a. 删除前缀相似链接（https://t.me/ch/12 不得误伤 https://t.me/ch/123）及超过 10 条提示
        lp = win.links_page
        lp.editor.setPlainText("https://t.me/channel_demo/12\nhttps://t.me/channel_demo/123")
        app.processEvents()
        lp._remove_single_link("https://t.me/channel_demo/12")
        assert lp.editor.toPlainText().strip() == "https://t.me/channel_demo/123"

        lp.editor.setPlainText("\n".join(f"https://t.me/channel_demo/{100 + i}" for i in range(12)))
        app.processEvents()
        assert len(lp._chips) == 10
        assert lp._extra_chip is not None and "+2 条更多" in lp._extra_chip.text()

        # 6b. 内部复制链接屏蔽自我剪贴板嗅探
        self_link = "https://t.me/internal_copy/777"
        win.ignore_next_clipboard(self_link)
        QApplication.clipboard().setText(self_link)
        app.processEvents()
        assert win._last_clip == self_link

        # 6c. LoginDialog 关闭时设置 _closed 标志并取消 _qr_future
        ldlg = LoginDialog(ctx, "acc_close_test", win)
        class _DummyFut:
            def __init__(self) -> None:
                self.cancelled = False
            def cancel(self) -> None:
                self.cancelled = True
        dummy_fut = _DummyFut()
        ldlg._qr_future = dummy_fut
        ldlg.reject()
        assert ldlg._closed is True
        assert dummy_fut.cancelled is True

        # 6d. 账号切换清空对话浏览跨频道篮子，且下载角标按当前账号过滤
        cp = win.chats_page
        cp._active_account_id = "acc_A"
        async def _empty_dialogs():
            return []
        async def _noop_disconnect():
            return None
        ctx.service = SimpleNamespace(account_id="acc_B", me=SimpleNamespace(id=2), dialogs=_empty_dialogs, disconnect=_noop_disconnect)
        cp.video_model.set_context(-1001, "频道甲")
        v_tmp = M.VideoInfo(-1001, 901, datetime(2026, 6, 1, tzinfo=timezone.utc), "video", "旧账号视频", "old.mp4",
                            10, 1000, 1280, 720, [M.Quality("720p", 1280, 720, 1000, SimpleNamespace(id=901))])
        cp.video_model.append_items([v_tmp])
        cp.video_model.toggle(901)
        assert len(cp.video_model.basket) == 1
        cp._on_session_changed()
        QTest.qWait(40)
        assert len(cp.video_model.basket) == 0

        ctx.task_changed.emit("other_acc_q", Task(id="other_acc_q", peer_id=-1001, message_id=99, account_id="acc_A", status=STATUS_QUEUED))
        app.processEvents()
        assert win.dl_badge is None
        ctx.task_changed.emit("cur_acc_q", Task(id="cur_acc_q", peer_id=-1001, message_id=100, account_id="acc_B", status=STATUS_QUEUED))
        app.processEvents()
        assert win.dl_badge is not None and win.dl_badge.text() == "1"
        ctx.service = None

        # 7. 120Hz 丝滑导航指示条 & 高清版本徽章回归验证
        ind = win.navigationInterface.panel.indicator
        assert getattr(ind, "_smooth_driver", None) is not None
        assert "font-size:12px" in win.pro_title.ver_badge.styleSheet()
        win.switchTo(win.chats_page)
        QTest.qWait(220)
        win.switchTo(win.downloads_page)
        QTest.qWait(220)
        assert not ind._smooth_driver._running
    finally:
        win._really_quit = True
        win.close()
        ctx.shutdown()
