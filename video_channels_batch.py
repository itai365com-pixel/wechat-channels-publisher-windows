"""Batch desktop publisher using the installed SAU CLI and spreadsheet copy."""
from collections import OrderedDict
from datetime import datetime, timedelta
import asyncio
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from batch_table import description_with_tags
from batch_preview import read_batch_preview
from daily_publish_limit import BANGKOK, SUBMIT_PHASES
from channels_first_comments import FirstCommentQueue, FirstCommentWindow
from channels_account_names import ADD_ACCOUNT_ACTION, saved_account_aliases
from publisher_lock import AccountLock
from publisher_preferences import account_workspace_folder, first_directory, load_batch_paths, remember_batch_paths, write_local_json
from video_channels_gui import Publisher, ROOT, STATISTICS_ACTIONS, TOP_DETAILS_ACTION
from publisher_options import TIME_FORMAT, OptionsPanel, options_summary, planned_times, scrollable_panel, initialize_desktop_app, short_title_issues, normalize_short_title

DEFAULT_FOLDER = Path.home() / "Videos"
BATCH_DIR = ROOT / ".local" / "gui" / "batches"
LOG_DIR = ROOT / ".local" / "gui" / "logs"
PATH_PREFS = ROOT / ".local" / "gui" / "batch-paths.json"
FIRST_COMMENT_DIR = ROOT / ".local" / "gui" / "first-comments"
REVIEW_PUBLICATION_ACTION = "核对待确认"


def failed_before_submit(log_path):
    if not log_path:
        return False
    path = Path(log_path).resolve()
    if not path.is_relative_to(LOG_DIR.resolve()) or not path.is_file():
        return False
    content = path.read_text(encoding="utf-8", errors="replace")
    if "视频发布成功" in content or "视频草稿保存成功" in content:
        return False
    # These errors originate exclusively in the preparation step, before
    # submit_publish is called. Historical evidence remains untouched.
    return any(line.strip() in {"未找到“声明原创”复选框，已停止发布", "封面在等待时间内未生成完成，尚未点击发表"} or line.strip().startswith(("原创声明确认失败，尚未点击发表：", "短标题校验失败，尚未点击发表：", "指定合集未成功选择，尚未点击发表：", "指定合集未成功选择，已停止发布：")) for line in content.splitlines())


FINISHED_ITEMS = frozenset({'completed', 'skipped_completed'})


def video_digest(file):
    with Path(file).open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def fingerprint(record, account, draft, *, digest=None):
    digest = digest or video_digest(record['file'])
    copy = {"short_title": record.get("short_title") or record.get("title", ""), "description": record.get("publish_desc", description_with_tags(record))}
    return hashlib.sha256(json.dumps([account, draft, digest, copy], ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def verified_completion(record, row):
    return (row.get('status') == 'completed' and not record.get('requires_backend_audit') and
            ((row.get('platform_verification') or {}).get('verified') is True or
             row.get('phase') == 'confirmed_on_platform' or bool(record.get('collection_verification'))))


def publication_history(account, draft, *, directories=None, exclude=None):
    result = {}
    for directory in directories if directories is not None else (BATCH_DIR,):
        for path in directory.glob('*.json'):
            if path.resolve() == exclude:
                continue
            record = json.loads(path.read_text(encoding='utf-8'))
            if str(record.get('account', '')).strip().casefold() != account.strip().casefold() or bool(record.get('draft')) != draft:
                continue
            for row in record.get('items', []):
                status = row.get('status')
                if status not in ('completed', 'running', 'unknown') and row.get('phase') not in SUBMIT_PHASES:
                    continue
                if (status == 'unknown' and row.get('returncode') == 1 and row.get('phase') not in SUBMIT_PHASES
                        and not row.get('submit_clicked_at') and failed_before_submit(row.get('log'))):
                    continue
                evidence = {'manifest':str(path), 'confirmed':verified_completion(record, row),
                            'at':(row.get('platform_verification') or {}).get('verified_at') or row.get('finished_at')}
                keys = [('fingerprint', row.get('fingerprint')), ('video', row.get('video_sha256')),
                        ('path', str(Path(row['file']).resolve()).casefold())]
                for key in keys:
                    if key[1] and (key not in result or not evidence['confirmed']):
                        result[key] = evidence
    return result


def previous_completion(history, file, digest, key):
    exact = [history.get(('video', digest)), history.get(('fingerprint', key))]
    path_match = history.get(('path', str(Path(file).resolve()).casefold()))
    if any(match and not match['confirmed'] for match in [*exact, path_match]):
        raise ValueError(f'{Path(file).name} 有发布结果待核对。请点击「{REVIEW_PUBLICATION_ACTION}」查询后台；核验成功后，继续原队列即可跳过该条。')
    confirmed = next((match for match in exact if match), None)
    if not confirmed and path_match:
        raise ValueError(f'{Path(file).name} 的路径已有发布记录，但无法确认是同一文件，请先核对。')
    return confirmed


def filter_previously_completed(items, account, draft):
    history = publication_history(account, draft)
    pending, skipped, seen = [], [], set()
    for item in items:
        digest = video_digest(item['file'])
        key = fingerprint(item, account, draft, digest=digest)
        old = previous_completion(history, item['file'], digest, key)
        if old:
            skipped.append({'file':item['file'], 'fingerprint':key, 'manifest':old['manifest']})
        elif digest in seen:
            raise ValueError(f'{Path(item["file"]).name} 与本批另一视频内容相同，请只选择一份。')
        else:
            seen.add(digest)
            pending.append({**item, 'fingerprint':key, 'video_sha256':digest})
    return pending, skipped


def last_publish_batch(account):
    latest = None
    for path in BATCH_DIR.glob('*.json'):
        record = json.loads(path.read_text(encoding='utf-8'))
        if record.get('draft') or str(record.get('account', '')).strip().casefold() != account.strip().casefold():
            continue
        for row in record.get('items', []):
            if row.get('status') not in ('completed', 'unknown', 'running', 'failed_before_submit'):
                continue
            value = row.get('finished_at') or (row.get('platform_verification') or {}).get('verified_at') or row.get('started_at') or record.get('created_at')
            if not value:
                continue
            stamp = datetime.fromisoformat(value)
            stamp = stamp.astimezone(BANGKOK)
            if latest is None or stamp > latest[0]:
                latest = (stamp, path, record)
    return latest


class BatchPublisher(Publisher):
    def __init__(self, root, *, auto_preview=True, fixed_account=None):
        self.workspace_alias = None
        self.restoring_workspace = False
        self.workspace_processes = {}
        self.path_prefs = {}
        self.folder = tk.StringVar(root, value=str(DEFAULT_FOLDER))
        self.table_path = tk.StringVar(root, value="")
        self.sheet = tk.StringVar(root, value="")
        self.first_comment_window = None
        self.start_number = tk.StringVar(root, value="")
        self.count = tk.StringVar(root, value="")
        self.series = tk.StringVar(root, value="自动识别")
        self.filenames = tk.StringVar(root, value="")
        self.first_match_video = tk.StringVar(root, value="")
        self.summary = tk.StringVar(root, value="请先读取文案表，预览本次要发布的视频。")
        self.stop_requested = threading.Event()
        self.items = []
        self.batch_results = None
        self.preview_config = None
        self.manifest_config = None
        self.preview_generation = 0
        self.preview_loading = False
        self.preview_running = False
        self.preview_request = None
        self.preview_cancel = None
        self.preview_checks = OrderedDict()
        self.last_preview_context = None
        self.last_preview_selection = None
        self.browser_page = None
        self.official_account_page = None
        self.embedded_browser = None
        self.embedded_account = None
        self.task_browser = None
        self.use_embedded_browser = tk.BooleanVar(root, value=False)
        super().__init__(root, fixed_account=fixed_account)
        root.geometry(f"{min(1420, root.winfo_screenwidth() - 100)}x{min(960, root.winfo_screenheight() - 100)}")
        root.minsize(1060, 850)
        if auto_preview:
            root.after(300, self.preview)

    def make_ui(self):
        self.configure_style()
        self.platform = tk.StringVar(self.root, value="wechat")
        switch = ttk.Frame(self.root, padding=(26, 8, 26, 8))
        switch.pack(fill="x")
        style = ttk.Style(self.root)
        style.configure("Platform.Toolbutton", padding=(13, 2), font=("Microsoft YaHei UI", 10))
        style.map("Platform.Toolbutton", background=[("selected", "#d6e9df"), ("active", "#e8f2ed")])
        platforms = (("wechat", "视频号"), ("browser", "浏览器")) if self.fixed_account else (
            ("wechat", "视频号"), ("tiktok", "TikTok"), ("youtube", "YouTube"),
            ("dual", "多平台发布"), ("browser", "浏览器"), ("official", "微信公众号"),
        )
        for value, label in platforms:
            ttk.Radiobutton(switch, text=label, value=value, variable=self.platform,
                            style="Platform.Toolbutton", command=self.switch_platform).pack(side="left", padx=(0, 6))
        self.browser_mode = ttk.Checkbutton(switch, text="使用内嵌浏览器发布（视频号）",
                                            variable=self.use_embedded_browser)
        self.browser_mode.pack(side="left", padx=(12, 0))
        self.platform_pages = ttk.Frame(self.root)
        self.platform_pages.pack(fill="both", expand=True)
        self.wechat_page = ttk.Frame(self.platform_pages)
        self.wechat_page.pack(fill="both", expand=True)
        self.tiktok_page = None
        self.tiktok_panel = None
        self.youtube_panel = None
        self.dual_page = None
        panel = scrollable_panel(self.wechat_page, (26, 12))
        panel.columnconfigure(1, weight=1)
        panel.rowconfigure(14, weight=1)
        heading = ttk.Frame(panel)
        heading.grid(row=0, column=0, columnspan=3, sticky='ew', pady=(0, 10))
        heading.columnconfigure(1, weight=1)
        ttk.Label(heading, text="视频号批量发布", style="Heading.TLabel").grid(row=0, column=0, sticky='w')
        ttk.Label(heading, text="单账号每日最多 120 条 · 单标签顺序发布 · 间隔 5–10 分钟随机", style="Muted.TLabel").grid(row=0, column=1, sticky='w', padx=(14, 8))
        ttk.Button(heading, text='词映官网', command=self.open_wordmotion).grid(row=0, column=2, sticky='e')
        accounts = ttk.Frame(panel)
        accounts.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(0, 5))
        ttk.Label(accounts, text="视频号账号", style="Field.TLabel").pack(side="left", padx=(0, 12))
        self.account_box = ttk.Combobox(accounts, textvariable=self.account_display,
                                        state="disabled" if self.fixed_account else "readonly", width=20)
        self.account_box.pack(side="left")
        self.account_box.bind("<<ComboboxSelected>>", self.select_account)
        account_actions = [("检查登录", self.check_login), ("扫码登录", self.login)]
        if not self.fixed_account:
            account_actions.extend(((ADD_ACCOUNT_ACTION, self.add_account), ("打开独立窗口", self.open_account_workspace)))
        for text, callback in account_actions:
            button = ttk.Button(accounts, text=text, command=callback)
            button.pack(side="left", padx=(10, 0))
            self.controls.append(button)
        stats = ttk.Button(accounts, text='近7天Top50与分析', command=self.show_statistics)
        stats.pack(side='left', padx=(10,0))
        self.controls.append(stats)
        ttk.Label(accounts, textvariable=self.quota_status, style='Muted.TLabel').pack(side='left', padx=(18, 0))
        ttk.Label(panel, textvariable=self.login_status, style="Muted.TLabel").grid(row=3, column=0, columnspan=3, sticky="w", pady=(0, 12))

        paths = ttk.Frame(panel)
        paths.grid(row=4, column=0, columnspan=3, sticky='ew', pady=4)
        for index, (label, variable, callback) in enumerate((("视频文件夹", self.folder, self.choose_folder), ("文案表格", self.table_path, self.choose_table))):
            paths.columnconfigure(index, weight=1, uniform='paths')
            field = ttk.Frame(paths)
            field.grid(row=0, column=index, sticky='ew', padx=(0, 16) if index == 0 else 0)
            field.columnconfigure(1, weight=1)
            ttk.Label(field, text=label, style='Field.TLabel').grid(row=0, column=0, padx=(0, 8))
            entry = ttk.Entry(field, textvariable=variable, width=1)
            entry.grid(row=0, column=1, sticky='ew')
            button = ttk.Button(field, text='选择…', command=callback)
            button.grid(row=0, column=2, padx=(8, 0))
            self.controls.extend([entry, button])
        ttk.Style(self.root).configure('Preview.TButton', padding=(12, 3))
        preview = ttk.Button(paths, text="读取表格 / 更新预览", command=self.preview, style='Preview.TButton')
        preview.grid(row=0, column=2, padx=(10, 0), sticky='e')
        self.controls.append(preview)
        selection = ttk.Frame(panel)
        selection.grid(row=6, column=0, columnspan=3, sticky="ew", pady=(4, 8))
        selection.columnconfigure(2, weight=1)
        options = ttk.Frame(selection)
        options.grid(row=0, column=0, sticky="w")
        ttk.Label(options, text="工作表").pack(side="left")
        self.sheet_box = ttk.Combobox(options, textvariable=self.sheet, state="readonly", width=17)
        self.sheet_box.pack(side="left", padx=(8, 18))
        ttk.Label(options, text="文件系列").pack(side="left")
        self.series_box = ttk.Combobox(options, textvariable=self.series, state="readonly", width=12, values=('自动识别',))
        self.series_box.pack(side="left", padx=(8, 14))
        self.series_box.bind('<<ComboboxSelected>>', self.change_series)
        ttk.Label(options, text="视频编号 从").pack(side="left")
        start = ttk.Spinbox(options, from_=1, to=99999, textvariable=self.start_number, width=5)
        start.pack(side="left", padx=5)
        ttk.Label(options, text="至").pack(side="left")
        count = ttk.Spinbox(options, from_=1, to=99999, textvariable=self.count, width=5)
        count.pack(side="left", padx=5)
        ttk.Label(options, text="（留空=全部）").pack(side="left")
        self.controls.extend([self.sheet_box, self.series_box, start, count])
        ttk.Label(selection, text="指定文件（可选）").grid(row=0, column=1, padx=(14, 8))
        names_entry = ttk.Entry(selection, textvariable=self.filenames, width=1)
        names_entry.grid(row=0, column=2, sticky="ew")
        self.controls.append(names_entry)
        # Keep the hint separate from the variable used for file matching.
        names_hint = ttk.Label(names_entry, text="如 ep001-ep010、1-10 或文件名列表（优先匹配）",
                               foreground='#6b7774', background='white', cursor='xterm',
                               font=('Microsoft YaHei UI', 9), anchor='w')

        def update_names_hint(*_):
            if self.filenames.get():
                names_hint.place_forget()
            else:
                names_hint.place(x=9, rely=0.5, relwidth=1, width=-18, anchor='w')

        names_hint.bind('<Button-1>', lambda _: names_entry.focus_set())
        self.filenames.trace_add('write', update_names_hint)
        update_names_hint()
        first_video_row = ttk.Frame(panel)
        first_video_row.grid(row=7, column=0, columnspan=3, sticky="ew", pady=(0, 4))
        first_video_row.columnconfigure(1, weight=1)
        ttk.Label(first_video_row, text="首个匹配视频（可选）").grid(row=0, column=0, sticky="w", padx=(0, 8))
        first_video_entry = ttk.Entry(first_video_row, textvariable=self.first_match_video, width=1)
        first_video_entry.grid(row=0, column=1, sticky="ew")
        first_video_button = ttk.Button(first_video_row, text="选择…", command=self.choose_first_match_video)
        first_video_button.grid(row=0, column=2, padx=(8, 0))
        self.controls.extend([first_video_entry, first_video_button])
        self.first_match_video.trace_add("write", lambda *_: None if self.restoring_workspace else self.preview())
        ttk.Label(panel, textvariable=self.summary, style="Muted.TLabel").grid(row=8, column=0, columnspan=3, sticky="w", pady=(0, 7))

        columns = ("number", "file", "short_title", "desc", "when", "status")
        table = ttk.Frame(panel)
        table.grid(row=9, column=0, columnspan=3, sticky="ew")
        table.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(table, columns=columns, show="headings", height=10, selectmode="browse")
        for key, label, width in (("number", "序号", 45), ("file", "视频文件", 110), ("short_title", "短标题", 240), ("desc", "简介", 510), ("when", "发表时间（曼谷）", 165), ("status", "状态", 145)):
            self.tree.heading(key, text=label)
            self.tree.column(key, width=width, minwidth=90 if key in {"short_title", "desc"} else 45, stretch=(key in {"short_title", "desc"}))
        self.tree.grid(row=0, column=0, sticky="ew")
        vertical = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal = ttk.Scrollbar(table, orient="horizontal", command=self.tree.xview)
        horizontal.grid(row=1, column=0, sticky="ew")
        self.tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.tree.tag_configure("invalid", foreground="#b42318")
        self.tree.bind("<<TreeviewSelect>>", self.show_detail)
        self.tree.bind("<Double-1>", self.edit_item)
        self.detail = ScrolledText(panel, height=4, wrap="word", font=("Microsoft YaHei UI", 10), padx=8, pady=6, state="disabled")
        self.detail.grid(row=10, column=0, columnspan=3, sticky="ew", pady=(8, 10))

        self.options = OptionsPanel(panel, batch=True)
        self.options.grid(row=11, column=0, columnspan=3, sticky="ew", pady=(0, 12))
        self.controls.extend(self.options.controls)

        actions = ttk.Frame(panel)
        actions.grid(row=12, column=0, columnspan=3, sticky="ew")
        self.stop_button = ttk.Button(actions, text="暂停队列", state="disabled", command=self.request_stop)
        self.stop_button.pack(side="left")
        edit = ttk.Button(actions, text="编辑本条文案", command=self.edit_item)
        edit.pack(side="left", padx=(10, 0))
        self.controls.append(edit)
        resume = ttk.Button(actions, text="继续已有队列", command=self.choose_resume)
        resume.pack(side="left", padx=(10, 0))
        self.controls.append(resume)
        history = ttk.Button(actions, text="上次发布记录", command=self.show_last_publish)
        history.pack(side="left", padx=(10, 0))
        self.controls.append(history)
        review = ttk.Button(actions, text=REVIEW_PUBLICATION_ACTION, command=self.review_latest_publication)
        review.pack(side="left", padx=(10, 0))
        self.controls.append(review)
        publish = ttk.Button(actions, text="开始批量发布", style="Publish.TButton", command=lambda: self.publish_batch(False))
        publish.pack(side="right", padx=(10, 0))
        self.options.scheduled.trace_add("write", lambda *_: publish.configure(text="批量提交定时发表" if self.options.scheduled.get() else "开始批量发布"))
        draft = ttk.Button(actions, text="批量保存草稿", command=lambda: self.publish_batch(True))
        draft.pack(side="right")
        self.controls.extend([draft, publish])
        progress = ttk.Frame(panel)
        progress.grid(row=13, column=0, columnspan=3, sticky="ew", pady=(12, 7))
        ttk.Label(progress, textvariable=self.status).pack(side="left")
        self.progress = ttk.Progressbar(progress, mode="indeterminate", length=110)
        self.progress.pack(side="right")
        self.log = ScrolledText(panel, height=6, wrap="word", font=("Microsoft YaHei UI", 9), bg="#eaf0ed", relief="flat", padx=8, pady=6, state="disabled")
        self.log.grid(row=14, column=0, columnspan=3, sticky="ew")
        self.append_log("就绪。原视频和表格会保留在原位置；选中一条可查看完整文案。\n")

    def ensure_tiktok_page(self):
        if self.tiktok_page is None:
            from tiktok_gui import TikTokPanel

            self.tiktok_page = ttk.Frame(self.platform_pages)
            self.tiktok_panel = TikTokPanel(self.tiktok_page)
        return self.tiktok_page

    def switch_platform(self, *, open_browser=True):
        target = self.platform.get()
        if target == "tiktok":
            page = self.ensure_tiktok_page()
        elif target == "youtube":
            page = self.ensure_youtube_page()
        elif target == "browser":
            page = self.ensure_browser_page()
        elif target == "official":
            if self.official_account_page is None:
                from official_account_gui import OfficialAccountPanel

                self.official_account_page = OfficialAccountPanel(
                    self.platform_pages, ROOT / ".local/gui/official-account/drafts")
            page = self.official_account_page
        elif target == "dual":
            self.ensure_tiktok_page()
            self.ensure_youtube_page()
            if self.dual_page is None:
                from dual_publish_gui import DualPublishPanel

                self.dual_page = DualPublishPanel(self.platform_pages, self)
            self.dual_page.refresh()
            page = self.dual_page
        else:
            page = self.wechat_page
        for current in self.platform_pages.pack_slaves():
            if current is not page:
                current.pack_forget()
        page.pack(fill="both", expand=True)
        if target == "browser" and open_browser and not self.busy:
            try:
                self.browser_for_account()
            except (OSError, RuntimeError) as exc:
                self.status.set(f"无法打开内嵌浏览器：{exc}")

    def ensure_browser_page(self):
        if self.browser_page is None:
            self.browser_page = ttk.Frame(self.platform_pages, padding=(24, 12))
            bar = ttk.Frame(self.browser_page)
            bar.pack(fill="x", pady=(0, 8))
            ttk.Label(bar, text="视频号内嵌浏览器有独立登录状态。首次使用请为当前账号扫码。").pack(side="left")
            ttk.Label(bar, textvariable=self.account_display).pack(side="left", padx=12)
            self.browser_login = ttk.Button(bar, text="打开视频号并扫码", command=self.open_browser_login)
            self.browser_login.pack(side="right")
            if self.busy:
                self.browser_login.state(["disabled"])
            ttk.Label(self.browser_page, textvariable=self.status, style="Muted.TLabel").pack(anchor="w", pady=(0, 8))
            self.browser_host = tk.Frame(self.browser_page, bg="white")
            self.browser_host.pack(fill="both", expand=True)
        return self.browser_page

    def refresh_account_status(self):
        super().refresh_account_status()
        if self.embedded_browser and not self.busy and self.account.get() != self.embedded_account:
            self.embedded_browser.close()
            self.embedded_browser = None
            self.embedded_account = None
        account = self.account.get()
        if account != self.workspace_alias:
            if self.workspace_alias is not None:
                self.remember_workspace()
            self.load_workspace(account)
        name = self.account_display.get()
        title = "视频号批量发布助手 v1.12.34"
        self.root.title(f"{title} · {name}" if self.fixed_account else title)

    def select_account(self, event=None):
        previous = self.account.get()
        super().select_account(event)
        if self.account.get() != previous and self.table_path.get().strip():
            self.preview()

    def load_workspace(self, account):
        self.cancel_preview()
        self.workspace_alias = account
        folder = account_workspace_folder(ROOT, account)
        self.workspace_paths = folder / "paths.json"
        self.workspace_settings = folder / "form.json"
        self.path_prefs = load_batch_paths(self.workspace_paths)
        legacy_options = {}
        if not self.workspace_paths.exists() and account == "creator":
            if len(saved_account_aliases(ROOT)) <= 1:
                self.path_prefs = load_batch_paths(PATH_PREFS)
            else:
                # Before workspaces, the shared paths could combine files from two accounts.
                try:
                    last = last_publish_batch(account)
                except (OSError, ValueError, TypeError, AttributeError) as exc:
                    self.append_log(f"无法恢复旧账号的录入设置：{exc}\n")
                    last = None
                if last:
                    _, _, record = last
                    source = record.get("source", "")
                    self.path_prefs = {
                        "folder": str(Path(record["items"][0]["file"]).parent),
                        "table": source,
                        "sheet": record.get("sheet", ""),
                        "table_dir": str(Path(source).parent) if source else "",
                    }
                    legacy_options = dict(record.get("options") or {})
                    legacy_options["interval"] = str(legacy_options.get("interval", "1"))
        try:
            values = json.loads(self.workspace_settings.read_text(encoding="utf-8"))
        except FileNotFoundError:
            values = legacy_options
        except (OSError, ValueError):
            values = {}
        if not isinstance(values, dict):
            values = {}
        self.preview_config = self.manifest_config = self.manifest_path = self.manifest = None
        self.last_preview_context = self.last_preview_selection = self.batch_results = None
        self.items = []
        self.tree.delete(*self.tree.get_children())
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.configure(state="disabled")
        self.restoring_workspace = True
        try:
            self.folder.set(self.path_prefs.get("folder", str(DEFAULT_FOLDER)))
            self.table_path.set(self.path_prefs.get("table", ""))
            self.sheet.set(self.path_prefs.get("sheet", ""))
            self.sheet_box["values"] = (self.sheet.get(),) if self.sheet.get() else ()
            self.series_box["values"] = ("自动识别",)
            for key, default in (("series", "自动识别"), ("start_number", ""), ("count", ""),
                                 ("filenames", ""), ("first_match_video", "")):
                value = values.get(key)
                getattr(self, key).set(value if isinstance(value, str) else default)
            self.options.collection_history_path = (ROOT / ".local/gui/collection-history.json" if account == "creator"
                                                    else folder / "collection-history.json")
            self.options.collection_history_scope = {"batch_folder": BATCH_DIR, "account": account}
            first_time = (datetime.now(BANGKOK) + timedelta(hours=3)).strftime(TIME_FORMAT)
            for key, field, default in (("collection", self.options.collection, ""),
                                        ("content_label", self.options.label, "不设置"),
                                        ("first_time", self.options.first, first_time),
                                        ("interval", self.options.interval, "1")):
                value = values.get(key)
                value = value if isinstance(value, str) else default
                if key == "collection":
                    self.options.set_collection(value)
                else:
                    field.set(value or default)
            self.options.original.set(values.get("declare_original") is True)
            self.options.scheduled.set(values.get("scheduled") is True)
            self.use_embedded_browser.set(values.get("embedded") is True)
        finally:
            self.restoring_workspace = False
        self.summary.set("请先读取文案表，预览当前账号要发布的视频。")
        self.status.set("当前账号的录入设置已载入")

    def remember_workspace(self):
        self.options.remember_collection()
        self.remember_paths()
        values = {
            key: getattr(self, key).get()
            for key in ("series", "start_number", "count", "filenames", "first_match_video")
        }
        values.update(self.options.snapshot(), embedded=self.use_embedded_browser.get())
        values["interval"] = str(values["interval"])
        try:
            write_local_json(self.workspace_settings, values)
        except OSError as exc:
            self.append_log(f"无法保存当前账号的录入设置：{exc}\n")

    def open_account_workspace(self):
        account = self.account.get()
        if self.busy or account not in saved_account_aliases(ROOT):
            self.status.set("请先登录要打开独立窗口的视频号")
            return
        process = self.workspace_processes.get(account)
        if process is not None and process.poll() is None:
            self.status.set("该账号的独立窗口已经打开，可从任务栏切换")
            return
        self.remember_workspace()
        python = ROOT / "runtime/pythonw.exe"
        command = ([str(python), "-I", "-B", str(ROOT / "desktop_launcher.pyw")] if python.is_file()
                   else [sys.executable, str(ROOT / "video_channels_batch.py")])
        try:
            self.workspace_processes[account] = subprocess.Popen(
                [*command, "--channel-account", account], cwd=ROOT,
            )
        except OSError as exc:
            messagebox.showerror("无法打开独立窗口", str(exc), parent=self.root)

    def open_browser_login(self):
        if not self.busy:
            self.start(["login"], "内嵌扫码登录")

    def browser_for_account(self):
        from embedded_browser import EmbeddedBrowser

        self.platform.set("browser")
        self.switch_platform(open_browser=False)
        self.browser_host.update_idletasks()
        account = self.account.get()
        if self.embedded_browser and (self.embedded_account != account or self.embedded_browser.process.poll() is not None):
            self.embedded_browser.close()
            self.embedded_browser = None
        if self.embedded_browser is None:
            self.embedded_browser = EmbeddedBrowser(ROOT, account, self.browser_host.winfo_id())
            self.embedded_account = account
        return self.embedded_browser

    def start(self, arguments, action):
        if self.busy:
            return False
        self.task_browser = None
        active_embedded = (self.embedded_browser is not None and self.embedded_account == self.account.get()
                           and self.embedded_browser.process.poll() is None)
        use_embedded = (action == "内嵌扫码登录"
                        or (action in STATISTICS_ACTIONS and (active_embedded or self.use_embedded_browser.get()))
                        or (self.use_embedded_browser.get() and action in {
                            "检查登录", "扫码登录", ADD_ACCOUNT_ACTION, "批量发布", "批量保存草稿", "批量定时发表",
                        }))
        if use_embedded:
            try:
                self.task_browser = self.browser_for_account()
            except (OSError, RuntimeError) as exc:
                messagebox.showerror("无法打开内嵌浏览器", str(exc), parent=self.root)
                return False
        started = super().start(arguments, action)
        if started:
            self.browser_mode.state(["disabled"])
            if self.browser_page is not None:
                self.browser_login.state(["disabled"])
        return started

    def ensure_youtube_page(self):
        if self.youtube_panel is None:
            from youtube_batch_gui import YouTubePanel

            self.youtube_panel = YouTubePanel(self.platform_pages, ROOT / ".local/gui/youtube")
        return self.youtube_panel

    def remember_paths(self):
        try:
            self.path_prefs = remember_batch_paths(self.workspace_paths, self.folder.get().strip(), self.table_path.get().strip(), self.sheet.get())
        except OSError as exc:
            self.append_log(f"无法保存上次使用的路径：{exc}\n")

    def choose_folder(self):
        start = first_directory(self.folder.get().strip(), self.path_prefs.get("folder"), DEFAULT_FOLDER)
        selected = filedialog.askdirectory(parent=self.root, title="选择待发布视频文件夹", initialdir=start)
        if selected:
            self.folder.set(selected)
            self.reset_selection()
            self.first_match_video.set("")
            self.series.set('自动识别')
            self.table_path.set('')
            self.sheet.set('')
            self.remember_paths()
            self.preview()

    def choose_table(self):
        current = self.table_path.get().strip()
        start = first_directory(Path(current).parent if current and Path(current).is_absolute() else None,
                                self.path_prefs.get("table_dir"), self.folder.get().strip(), DEFAULT_FOLDER)
        selected = filedialog.askopenfilename(parent=self.root, title="选择发布文案表格", initialdir=start, filetypes=[("文案表格", "*.xlsx *.csv *.tsv"), ("所有文件", "*.*")])
        if selected:
            self.table_path.set(selected)
            self.sheet.set("")
            self.series.set('自动识别')
            self.reset_selection()
            self.remember_paths()
            self.preview()

    def reset_selection(self):
        self.start_number.set('')
        self.count.set('')
        self.filenames.set('')

    def choose_first_match_video(self):
        folder = self.folder.get().strip()
        if not folder or not Path(folder).is_dir():
            self.status.set("请先选择视频文件夹。")
            return
        selected = filedialog.askopenfilename(parent=self.root, title="选择首个匹配视频",
            initialdir=folder, filetypes=[("视频文件", "*.mp4 *.mov *.mkv *.avi *.m4v *.webm")])
        if selected:
            self.first_match_video.set(selected)

    def change_series(self, _event=None):
        self.reset_selection()
        self.preview()

    def cancel_preview(self):
        self.preview_generation += 1
        self.preview_request = None
        self.preview_loading = False
        if self.preview_cancel is not None:
            self.preview_cancel.set()

    def preview(self):
        if self.busy:
            return
        self.cancel_preview()
        self.preview_loading = True
        self.preview_config = None
        self.items = []
        self.tree.delete(*self.tree.get_children())
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.configure(state="disabled")
        self.summary.set("正在读取文案和检查视频…")
        self.status.set("正在更新预览")
        self.preview_request = (self.preview_generation, self.current_config(),
                                self.last_preview_context, self.last_preview_selection)
        self.start_preview_worker()

    def start_preview_worker(self):
        if self.preview_running or self.preview_request is None:
            return
        generation, config, context, selection = self.preview_request
        self.preview_request = None
        self.preview_running = True
        self.preview_cancel = cancelled = threading.Event()

        def load():
            result = read_batch_preview(config, context, selection, self.preview_checks, cancelled)
            self.events.put(("preview_done", (generation, config, result)))

        threading.Thread(target=load, daemon=True).start()

    def finish_preview(self, generation, config, result):
        self.preview_running = False
        self.preview_cancel = None
        if generation == self.preview_generation:
            self.preview_loading = False
            if config == self.current_config():
                self.apply_preview(result)
            else:
                self.summary.set("设置已变化，请重新读取表格 / 更新预览。")
                if not self.busy:
                    self.status.set("等待更新预览")
        self.start_preview_worker()

    def apply_preview(self, result):
        if result.table != self.table_path.get():
            self.table_path.set(result.table)
        if result.sheets:
            self.sheet_box["values"] = result.sheets
            self.sheet.set(result.sheet)
            self.remember_paths()
        if result.series:
            self.series_box["values"] = result.series
        if result.selection != (self.start_number.get(), self.count.get(), self.filenames.get()):
            self.start_number.set(result.selection[0])
            self.count.set(result.selection[1])
            self.filenames.set(result.selection[2])
        if result.error:
            self.summary.set(f"无法准备队列：{result.error}")
            if not self.busy:
                self.status.set("请检查表格和视频文件夹")
            self.append_log(f"读取失败：{result.error}\n")
            return

        self.items = result.items
        for index, item in enumerate(self.items):
            values = (index + 1, Path(item["file"]).name, item["short_title"] or item["title"],
                      item.get("publish_desc", item["desc"]), item["schedule"] or "立即发表", item["status"])
            invalid = item["decode_error"] or item["status"] == "短标题需修改"
            self.tree.insert("", "end", iid=str(index), values=values, tags=("invalid",) if invalid else ())
        if result.renamed_titles:
            self.append_log("短标题已自动规范化或精简：" + "、".join(result.renamed_titles[:10]) + "。\n")
        order = "按指定文件顺序" if result.selection[2].strip() else "按文件名自然排序"
        prefix = result.context[-1] if result.context else None
        if self.first_match_video.get():
            series_label = f"按表格顺序，从 {Path(self.first_match_video.get()).name} 开始匹配"
        else:
            series_label = (prefix or "纯数字") if prefix is not None else "按明确文件名"
        bad = [row for row in self.items if row["decode_error"]]
        extra = f"；{len(bad)} 条视频无法解码，已标红。" if bad else "。"
        self.summary.set(f"识别系列：{series_label}；文件夹 {result.video_count} 个视频，表格匹配 {result.matched_count} 条；本次预览 {len(self.items)} 条（{order}）{extra}")
        if not self.busy:
            self.status.set(f"已读取 {len(self.items)} 条 · {len(bad)} 条视频需检查" if bad else f"已准备 {len(self.items)} 条 · 请核对标题和简介")
        if bad:
            self.append_log("视频检查失败：" + "、".join(Path(row["file"]).name for row in bad[:10]) + "。请替换视频后更新预览，或使用“指定文件”排除这些条目。\n")
        self.tree.selection_set("0")
        self.show_detail()
        self.preview_config = self.current_config()
        self.table_signature = result.table_signature
        self.last_preview_context = result.context
        self.last_preview_selection = result.selection

    def show_detail(self, _event=None):
        selected = self.tree.selection()
        if not selected or not self.items:
            return
        row = self.items[int(selected[0])]
        text = f"视频：{Path(row['file']).name}（表格第 {row['source_row']} 行）\n短标题：{row['short_title'] or row['title']}\n简介：{row.get('publish_desc', row['desc'])}\n发表时间：{row.get('schedule') or '立即发表'}"
        if row.get('decode_error'):
            text += '\n检查结果：' + row['decode_error']
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.insert("end", text)
        self.detail.configure(state="disabled")

    def edit_item(self, _event=None):
        if self.busy:
            return
        selected = self.tree.selection()
        if not selected:
            return
        index = int(selected[0])
        item = self.items[index]
        dialog = tk.Toplevel(self.root)
        dialog.title(f"编辑本条文案 · {Path(item['file']).name}")
        dialog.geometry("760x450")
        dialog.transient(self.root)
        dialog.grab_set()
        panel = ttk.Frame(dialog, padding=18)
        panel.pack(fill="both", expand=True)
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(3, weight=1)
        ttk.Label(panel, text="短标题", style="Field.TLabel").grid(row=0, column=0, sticky="w")
        title = tk.StringVar(dialog, value=item["short_title"] or item["title"])
        entry = ttk.Entry(panel, textvariable=title)
        entry.grid(row=1, column=0, sticky="ew", pady=(6, 12))
        ttk.Label(panel, text="简介（#标签保留在这里）", style="Field.TLabel").grid(row=2, column=0, sticky="w")
        description = ScrolledText(panel, height=8, wrap="word", font=("Microsoft YaHei UI", 10), padx=8, pady=7)
        description.grid(row=3, column=0, sticky="nsew", pady=(6, 10))
        description.insert("1.0", item.get("publish_desc", item["desc"]))
        ttk.Label(panel, text="仅修改本次队列，原表格不变。重新读取表格会恢复表格原文。", style="Muted.TLabel").grid(row=4, column=0, sticky="w")
        def save():
            value = normalize_short_title(title.get())
            issues = short_title_issues(value)
            if not value or issues:
                messagebox.showwarning("短标题需修改", "\n".join(issues) if issues else "短标题不能为空。", parent=dialog)
                return
            item["short_title"] = value
            item["title"] = value
            item["desc"] = description.get("1.0", "end-1c").strip()
            item["publish_desc"] = item["desc"]
            item["tags"] = ""
            item["status"] = "视频无法解码" if item.get('decode_error') else "已编辑，待发布"
            self.tree.set(str(index), "short_title", value)
            self.tree.set(str(index), "desc", item["desc"])
            self.tree.set(str(index), "status", item["status"])
            self.tree.item(str(index), tags=('invalid',) if item.get('decode_error') else ())
            self.show_detail()
            dialog.destroy()
        buttons = ttk.Frame(panel)
        buttons.grid(row=5, column=0, sticky="e", pady=(12, 0))
        ttk.Button(buttons, text="取消", command=dialog.destroy).pack(side="left", padx=(0, 10))
        ttk.Button(buttons, text="保存到队列", command=save).pack(side="left")
        entry.focus_set()

    def publishing_preview(self, *, allow_resume=True):
        if self.busy:
            raise ValueError("视频号正在执行任务。")
        if self.preview_loading:
            raise ValueError("视频号正在读取表格。")
        if not self.items:
            raise ValueError("请在视频号页读取文案表。")
        config = self.current_config()
        queue_loaded = getattr(self, "manifest", None) and self.items is self.manifest["items"]
        if queue_loaded and self.account.get() != self.manifest["account"]:
            raise ValueError("已载入队列属于另一个视频号。请切回原账号，或为当前账号重新读取文案表。")
        loaded = queue_loaded and config == self.manifest_config
        if allow_resume and loaded and not self.manifest.get("draft"):
            return "resume"
        if config != self.preview_config:
            raise ValueError("视频号设置已变化，请在视频号页更新预览。")
        return "new"

    def prepare_batch(self, draft=False, *, continue_loaded=False):
        kind = self.publishing_preview(allow_resume=continue_loaded)
        account = self.account.get()
        if not self.use_embedded_browser.get() and not (ROOT / "cookies" / f"tencent_{account}.json").is_file():
            raise ValueError("请先在视频号页扫码登录。")
        if continue_loaded and kind == "resume":
            from channels_parallel import ParallelPublisher

            path = self.manifest_path
            record = json.loads(path.read_text(encoding="utf-8"))
            checker = ParallelPublisher(path, record=record)
            jobs = checker.preflight()
            action = "批量定时发表" if record["options"]["scheduled"] else "批量发布"
            question = f"账号：{self.account_display.get()}\n继续队列：{len(jobs)} 条待处理\n"
            question += options_summary(record["options"], [row.get("schedule") for row in jobs])
            question += self.browser_confirmation()
            return action, record, path, question, len(jobs)

        issues, bad = [], []
        for row in self.items:
            name = Path(row["file"]).name
            title = row.get("short_title") or row.get("title", "")
            if not title or (invalid := short_title_issues(title)):
                issues.append(f"{name}：{'；'.join(invalid) if title else '短标题不能为空'}")
            if row.get("decode_error"):
                bad.append(name)
        if issues:
            raise ValueError("请先编辑以下短标题：\n" + "\n".join(issues[:5]))
        if bad:
            raise ValueError("以下视频无法解码：" + "、".join(bad[:10]))
        source = Path(self.table_path.get()).stat()
        if (source.st_size, source.st_mtime_ns) != self.table_signature:
            raise ValueError("表格已修改，请在视频号页更新预览。")
        for history in BATCH_DIR.glob("*.json"):
            previous = json.loads(history.read_text(encoding="utf-8"))
            if previous.get("account") == account and any(row.get("status") == "running" for row in previous.get("items", [])):
                raise ValueError("此视频号账号还有运行中或尚未核对结束的批次，请先处理原队列。")
        settings = self.options.snapshot()
        eligible, skipped = filter_previously_completed(self.items, account, draft)
        schedules = planned_times(settings, len(eligible), draft=draft) if eligible else []
        jobs = [{**item, "status": "pending", "schedule": when} for item, when in zip(eligible, schedules)]
        action = "批量保存草稿" if draft else "批量定时发表" if settings["scheduled"] else "批量发布"
        record = {"account": account, "draft": draft, "options": settings, "source": self.table_path.get(),
                  "sheet": self.sheet.get(), "items": jobs, "parallel_tabs": 1, "skipped_completed": skipped}
        names = "、".join(Path(row["file"]).stem for row in jobs)
        question = f"账号：{self.account_display.get()}\n数量：{len(jobs)} 条\n视频：{names}\n文案来源：{Path(record['source']).name} / {record['sheet']}\n\n"
        question += options_summary(settings, schedules)
        question += self.browser_confirmation()
        if skipped:
            question += f"\n已核验的 {len(skipped)} 条会跳过。"
        if not draft and jobs:
            question += "\n单账号每天最多发表 120 条，使用 1 个浏览器标签顺序发布；立即发布的每条视频核验成功后随机等待 5–10 分钟再继续。定时发表按表格时间执行。达到每日额度后自动等到曼谷次日额度恢复。"
            if schedules[0]:
                question += "\n等待后如已来不及提交定时发表，队列会暂停。"
        return action, record, None, question, len(jobs)

    def browser_confirmation(self):
        return "\n浏览器：" + ("内嵌浏览器" if self.use_embedded_browser.get() else "外部浏览器")

    def start_prepared_batch(self, plan):
        action, record, path, _, count = plan
        if self.busy or record["account"] != self.account.get():
            raise ValueError("视频号账号或运行状态已变化，请重新确认。")
        if not count:
            return False
        if path is None:
            BATCH_DIR.mkdir(parents=True, exist_ok=True)
            path = BATCH_DIR / f"{datetime.now():%Y%m%d-%H%M%S-%f}.json"
            record["created_at"] = datetime.now().astimezone().isoformat()
            if record["options"]["declare_original"]:
                record["original_terms_batch_confirmed_at"] = record["created_at"]
        self.manifest_path, self.manifest = path, record
        self.manifest_config = self.current_config()
        self.items = record["items"]
        self.tree.delete(*self.tree.get_children())
        labels = {"completed": "已发布", "skipped_completed": "已发布，已跳过", "failed_before_submit": "待重试"}
        for index, row in enumerate(self.items):
            self.tree.insert("", "end", iid=str(index), values=(index + 1, Path(row["file"]).name,
                row.get("short_title") or row["title"], row.get("publish_desc", row.get("desc", "")),
                row.get("schedule") or "立即发表", labels.get(row["status"], "待发布")))
        self.summary.set(f"本次待处理 {count} 条 · 已自动跳过 {len(record.get('skipped_completed', []))} 条已核验视频")
        self.save_manifest()
        self.stop_requested.clear()
        self.stop_button.configure(state="normal")
        self.batch_results = None
        if self.start([], action):
            return True
        self.stop_button.configure(state="disabled")
        return False

    def publish_batch(self, draft):
        if self.busy or self.preview_loading:
            return
        try:
            plan = self.prepare_batch(draft, continue_loaded=not draft)
            action, _, _, question, count = plan
            if not count:
                messagebox.showinfo("无需重复发布", "所选视频均已有后台核验记录，已跳过。", parent=self.root)
            elif messagebox.askyesno(f"确认{action}", question, parent=self.root):
                self.start_prepared_batch(plan)
        except Exception as exc:
            messagebox.showerror("无法开始批次", str(exc), parent=self.root)

    def save_manifest(self):
        temp = self.manifest_path.with_suffix(".tmp")
        temp.write_text(json.dumps(self.manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(self.manifest_path)

    def review_latest_publication(self):
        if self.busy:
            return
        from channels_publish_review import latest_pending_review

        try:
            target = latest_pending_review(BATCH_DIR, self.account.get())
            if not target:
                messagebox.showinfo(REVIEW_PUBLICATION_ACTION, "当前视频号没有提交后待核对的作品。", parent=self.root)
                return
            self.publication_review_path, file = target
            self.start([str(self.publication_review_path), file], REVIEW_PUBLICATION_ACTION)
        except (OSError, ValueError) as exc:
            messagebox.showerror(REVIEW_PUBLICATION_ACTION, str(exc), parent=self.root)

    def show_first_comments(self):
        try:
            queue = FirstCommentQueue(FIRST_COMMENT_DIR, BATCH_DIR, self.account.get())
            active = self.first_comment_window
            if active and active.window.winfo_exists():
                if active.queue.account == queue.account:
                    active.refresh()
                    active.window.lift()
                    return
                active.window.destroy()
            self.first_comment_window = FirstCommentWindow(self.root, queue, self.path_prefs.get("table_dir"))
        except (OSError, ValueError) as exc:
            messagebox.showerror('无法打开首评队列', str(exc), parent=self.root)

    def show_last_publish(self):
        try:
            latest = last_publish_batch(self.account.get())
        except (OSError, ValueError) as exc:
            messagebox.showerror('无法读取发布记录', str(exc), parent=self.root)
            return
        if latest is None:
            messagebox.showinfo('上次发布记录', '当前账号还没有批量发布记录。', parent=self.root)
            return

        stamp, path, record = latest
        window = tk.Toplevel(self.root)
        window.title('上次发布记录')
        window.transient(self.root)
        window.geometry('920x480')
        panel = ttk.Frame(window, padding=12)
        panel.pack(fill='both', expand=True)
        rows = record['items']
        verified = sum(verified_completion(record, row) for row in rows)
        skipped = sum(row.get('status') == 'skipped_completed' for row in rows)
        ttk.Label(panel, text=f'{self.account_display.get()} · {stamp:%Y-%m-%d %H:%M}（曼谷） · 本批核验 {verified} 条 · 已发布跳过 {skipped} 条 · 共 {len(rows)} 条').pack(anchor='w')
        ttk.Label(panel, text=path.name, style='Muted.TLabel').pack(anchor='w', pady=(3, 8))
        frame = ttk.Frame(panel)
        frame.pack(fill='both', expand=True)
        table = ttk.Treeview(frame, columns=('file', 'title', 'status', 'time'), show='headings')
        for key, label, width in [('file','视频文件',150), ('title','短标题',280), ('status','发布状态',165), ('time','记录时间（曼谷）',170)]:
            table.heading(key, text=label)
            table.column(key, width=width)
        scrollbar = ttk.Scrollbar(frame, orient='vertical', command=table.yview)
        table.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side='right', fill='y')
        table.pack(side='left', fill='both', expand=True)
        labels = {'skipped_completed':'已发布，已跳过', 'completed':'待核对', 'pending':'待发布',
                  'running':'处理中 / 待核对', 'unknown':'结果待核对', 'failed_before_submit':'提交前失败'}
        for row in rows:
            proof = row.get('platform_verification') or {}
            earlier = row.get('previous_completion') or {}
            value = proof.get('verified_at') or row.get('finished_at') or row.get('started_at') or earlier.get('at')
            when = datetime.fromisoformat(value).astimezone(BANGKOK).strftime('%Y-%m-%d %H:%M') if value else ''
            status = ('定时发表已核验' if row.get('schedule') else '发表已核验') if verified_completion(record, row) else labels.get(row.get('status'), '待核对')
            table.insert('', 'end', values=(Path(row['file']).name, row.get('short_title') or row.get('title', ''), status, when))
        ttk.Button(panel, text='关闭', command=window.destroy).pack(anchor='e', pady=(8, 0))

    def choose_resume(self):
        path = filedialog.askopenfilename(parent=self.root, title='选择未完成的发布队列',
                                         initialdir=BATCH_DIR, filetypes=[('发布队列', '*.json')])
        if path:
            self.resume_batch(Path(path), confirm=True)

    def resume_batch(self, path, confirm=False, *, auto_start=True):
        if self.busy:
            return
        try:
            path = Path(path).resolve()
            record = json.loads(path.read_text(encoding='utf-8'))
            if self.fixed_account and record['account'] != self.fixed_account:
                raise ValueError('这份队列属于另一个视频号，请在对应的账号窗口打开。')
            from channels_parallel import ParallelPublisher
            # Read-only checks before opening browsers or rewriting a receipt.
            checker = ParallelPublisher(path, record=record)
            jobs = checker.preflight()
            if not jobs:
                raise ValueError('这份队列没有可继续的条目，视频已完成或已有后台核验记录。')
            if confirm:
                completed = sum(row.get('status') in FINISHED_ITEMS for row in record['items'])
                display_name = self.account_names.get(record["account"], record["account"])
                question = f'账号：{display_name}\n已完成 {completed} 条，将跳过。\n继续未完成 {len(jobs)} 条。\n\n' + options_summary(record['options'])
                question += '\n\n使用 1 个浏览器标签，按额度和队列中保存的时间继续。确认继续？'
                question += self.browser_confirmation()
                if not messagebox.askyesno('继续已有队列', question, parent=self.root):
                    return
            self.cancel_preview()
            self.preview_config = None
            self.account.set(record['account'])
            self.refresh_account_status()
            self.manifest_path, self.manifest = path, record
            record['parallel_tabs'] = 1
            self.folder.set(str(Path(record['items'][0]['file']).parent))
            self.table_path.set(record.get('source', ''))
            self.sheet.set(record.get('sheet', ''))
            self.sheet_box['values'] = (record.get('sheet', ''),)
            settings = record['options']
            self.options.set_collection(settings['collection'])
            self.options.original.set(settings['declare_original'])
            self.options.label.set(settings['content_label'] or '不设置')
            self.options.scheduled.set(settings['scheduled'])
            self.options.first.set(settings.get('first_time', ''))
            self.options.interval.set(str(settings['interval']))
            self.manifest_config = self.current_config()
            self.items = record['items']
            for key in self.tree.get_children():
                self.tree.delete(key)
            for index, row in enumerate(self.items):
                label = {'completed':'已发布', 'skipped_completed':'已发布，已跳过', 'failed_before_submit':'待重试'}.get(row.get('status'), '待发布')
                self.tree.insert('', 'end', iid=str(index), values=(index + 1, Path(row['file']).name,
                    row.get('short_title') or row['title'], row.get('publish_desc', row.get('desc', '')),
                    row.get('schedule') or '立即发表', label))
            self.summary.set(f'继续队列：{path.name} · 待处理 {len(jobs)} 条 · 单标签发布')
            if not auto_start:
                completed = sum(row.get('status') in FINISHED_ITEMS for row in record['items'])
                self.preview_config = None
                self.batch_results = f'本批已核验 {completed}/{len(record["items"])} 条'
                self.summary.set(f'已载入队列：{path.name} · 已完成 {completed} 条 · 待处理 {len(jobs)} 条')
                self.status.set('队列已暂停 · 可通过“继续已有队列”确认后继续')
                self.stop_button.configure(state='disabled')
                return
            self.stop_requested.clear()
            self.stop_button.configure(state='normal')
            self.batch_results = None
            action = '批量保存草稿' if record.get('draft') else '批量定时发表' if settings['scheduled'] else '批量发布'
            if not self.start([], action):
                self.stop_button.configure(state='disabled')
        except Exception as exc:
            messagebox.showerror('无法继续队列', str(exc), parent=self.root)

    async def read_embedded_statistics(self, action):
        from channels_report import generate_analysis

        account = self.embedded_account
        cookie = ROOT / 'cookies' / f'tencent_{account}.json'
        async with self.task_browser.pages() as pages:
            page = pages[1]
            identity = await self.task_browser.verify_channels(page, cookie)
            device = await page.context.new_cdp_session(page)
            try:
                await device.send('Emulation.setDeviceMetricsOverride',
                                  {'width': 1440, 'height': 1000, 'deviceScaleFactor': 1, 'mobile': False})
                refreshing = action == TOP_DETAILS_ACTION
                await generate_analysis(
                    account, self.stats_details_path if refreshing else self.stats_path,
                    snapshot_path=self.stats_path if refreshing else None, page=page, expected_username=identity,
                    acquire_lock=False, progress=lambda text: self.events.put(('log', text+'\\n')),
                )
            finally:
                if not page.is_closed():
                    try:
                        await device.send('Emulation.clearDeviceMetricsOverride')
                    finally:
                        await device.detach()

    def run_cli(self, arguments, action):
        if self.task_browser and action in STATISTICS_ACTIONS:
            code = 1
            try:
                asyncio.run(self.read_embedded_statistics(action))
                code = 0
            except Exception as exc:
                self.events.put(('log', f'视频号数据读取未完成：{exc}\\n'))
            self.events.put(('done', (code, None, action)))
            return
        if action == REVIEW_PUBLICATION_ACTION:
            from channels_publish_review import review_publication

            path, file = arguments
            code = 1
            try:
                asyncio.run(review_publication(ROOT, path, file, self.account.get(), acquire_lock=False))
                code = 0
                self.events.put(("log", f"{Path(file).name} 已在视频号后台核验，原队列已补记。\n"))
            except Exception as exc:
                self.events.put(("log", f"后台核对未完成：{exc}\n"))
            self.events.put(("done", (code, None, action)))
            return
        if self.task_browser and action in {"内嵌扫码登录", "扫码登录", "检查登录", ADD_ACCOUNT_ACTION}:
            async def verify():
                cookie = ROOT / "cookies" / f"tencent_{self.embedded_account}.json"
                async with self.task_browser.pages() as pages:
                    await self.task_browser.verify_channels(
                        pages[0], cookie, login=action != "检查登录",
                        new_alias=self.embedded_account if action == ADD_ACCOUNT_ACTION else None,
                    )
            code = 1
            try:
                asyncio.run(verify())
                code = 0
                self.events.put(("log", "内嵌浏览器登录已核验。\n"))
            except Exception as exc:
                self.events.put(("log", f"内嵌浏览器登录失败：{exc}\n"))
            self.events.put(("done", (code, None, action)))
            return
        if action not in {"批量发布", "批量保存草稿", "批量定时发表"}:
            return super().run_cli(arguments, action)
        return self.run_parallel(action)

    def request_stop(self):
        self.stop_requested.set()
        self.stop_button.configure(state="disabled")
        self.status.set("已请求停止 · 当前视频处理完成后暂停")

    def run_parallel(self, action):
        from channels_parallel import ParallelPublisher
        code = 1
        error = ""
        try:
            runner = ParallelPublisher(self.manifest_path, record=self.manifest,
                                       event=lambda kind, payload: self.events.put((kind, payload)),
                                       stop=self.stop_requested, tabs=self.manifest.get('parallel_tabs', 1),
                                       embedded_browser=self.task_browser)
            code = asyncio.run(runner.run(acquire_lock=False))
        except Exception as exc:
            error = str(exc)
            self.events.put(('log', f'并行批次停止：{exc}\n'))
        finally:
            completed = sum(row.get('status') in FINISHED_ITEMS for row in self.manifest['items'])
            self.batch_results = f'本批完成 {completed}/{len(self.manifest["items"])} 条'
            if self.manifest.get('status') == 'paused':
                self.batch_results += ' · 队列已暂停'
            failed = [row for row in self.manifest['items'] if row.get('status') == 'failed_before_submit']
            uncertain = [row for row in self.manifest['items'] if row.get('status') == 'unknown']
            if error and self.manifest.get('login_recheck_required'):
                self.batch_results += f' · 后台查重未完成：{error}'
            elif uncertain:
                self.batch_results += f' · {len(uncertain)} 条发表结果待核对'
            elif failed:
                cause = next((row for row in failed if '安全停止' not in row.get('error', '')), failed[0])
                self.batch_results += f' · {Path(cause["file"]).name} 提交前失败：{cause.get("error", "请检查日志")}'
            elif error:
                self.batch_results += f' · {error}'
            self.events.put(('done', (code, None, action)))

    def on_event(self, kind, payload):
        if kind == "preview_done":
            self.finish_preview(*payload)
            return
        if kind == 'batch_wait' and not self.stop_requested.is_set():
            self.status.set(payload)
        if kind == 'batch_title':
            index, title = payload
            self.tree.set(str(index), 'short_title', title)
            if self.tree.selection() == (str(index),):
                self.show_detail()
            return
        if kind == "batch_row":
            index, label, status = payload
            self.tree.set(str(index), "status", label)
            self.status.set(status)
            view = self.first_comment_window
            if view and view.window.winfo_exists() and '后台' in label:
                view.refresh()

    def task_finished(self, code, action):
        if self.task_browser and action in STATISTICS_ACTIONS and self.platform.get() == 'browser':
            self.platform.set('wechat')
            self.switch_platform()
        super().task_finished(code, action)
        self.browser_mode.state(["!disabled"])
        if self.browser_page is not None:
            self.browser_login.state(["!disabled"])
        if self.task_browser and action in {"扫码登录", "内嵌扫码登录", "检查登录"} and not code:
            self.status.set("内嵌浏览器登录已核验")
            self.login_status.set("内嵌浏览器登录有效 · 可以发布视频")
        if action in {"扫码登录", "内嵌扫码登录"}:
            recovery = getattr(self, 'resume_after_login', None)
            self.resume_after_login = None
            if recovery:
                path, account = recovery
                if not code and self.account.get() == account:
                    self.root.after_idle(lambda: self.resume_batch(path))
                else:
                    self.status.set('队列保持暂停 · 登录原账号后可继续已有队列')
        if action == ADD_ACCOUNT_ACTION and self.task_browser and not code:
            self.use_embedded_browser.set(True)
            self.remember_workspace()
        if action == ADD_ACCOUNT_ACTION and self.task_browser and self.platform.get() == "browser":
            self.platform.set("wechat")
            self.switch_platform()
        self.sheet_box.configure(state="readonly")
        self.series_box.configure(state='readonly')
        if action == REVIEW_PUBLICATION_ACTION:
            if code:
                self.status.set("后台仍未确认 · 已保留待核对状态，请查看下方日志")
            else:
                path = self.publication_review_path
                if self.manifest_path == path:
                    record = json.loads(path.read_bytes())
                    for index, row in enumerate(record["items"]):
                        if self.tree.exists(str(index)) and row.get("status") == "completed":
                            self.tree.set(str(index), "status", "已发表，后台已核验")
                self.status.set("后台核对完成 · 可用「继续已有队列」处理剩余作品")
        if action in {"批量发布", "批量保存草稿", "批量定时发表"}:
            self.stop_button.configure(state="disabled")
            self.sheet_box.configure(state="readonly")
            self.status.set((self.batch_results or "批次已结束") + (" · 请检查日志" if code else ""))
            if self.manifest.get('status') == 'paused_for_login':
                self.status.set('队列已暂停 · 请扫码登录原账号，登录后先查重')
                if not self.stop_requested.is_set():
                    self.root.after_idle(self.offer_batch_login)

    def offer_batch_login(self):
        if self.busy or self.account.get() != self.manifest['account']:
            return
        message = ('扫码登录原视频号后，助手会先核对后台已有作品，再继续原队列。'
                   '已发表的会跳过，结果仍不明确的会留待核对。\n\n现在打开扫码窗口？')
        if messagebox.askyesno('视频号登录失效 · 队列已暂停', message, parent=self.root):
            account = self.manifest['account']
            self.resume_after_login = self.manifest_path, account
            if not self.start(['login', '--account', account, '--headed', '--force-rescan'], '扫码登录'):
                self.resume_after_login = None

    def close(self):
        if self.official_account_page is not None and self.official_account_page.syncing:
            messagebox.showinfo("正在同步公众号草稿", "请等草稿同步结束后再关闭。", parent=self.root)
            return
        if self.dual_page is not None and self.dual_page.active:
            self.dual_page.pause()
            messagebox.showinfo("正在暂停多平台发布", "请等当前操作结束后再关闭。", parent=self.root)
            return
        if self.tiktok_panel is not None and self.tiktok_panel.busy:
            self.tiktok_panel.pause()
            messagebox.showinfo("TikTok 正在暂停", "请等当前操作返回，再关闭发布助手。", parent=self.root)
            return
        if self.youtube_panel is not None and self.youtube_panel.busy:
            self.youtube_panel.pause()
            messagebox.showinfo("YouTube 正在暂停", "请等当前操作返回，再关闭发布助手。", parent=self.root)
            return
        if not self.busy:
            self.remember_workspace()
            self.cancel_preview()
            if self.embedded_browser:
                self.embedded_browser.close()
        super().close()

    def current_config(self):
        return (self.folder.get(), self.table_path.get(), self.sheet.get(), self.series.get(), self.start_number.get(), self.count.get(), self.filenames.get(), self.first_match_video.get(), self.options.snapshot())


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    entry = parser.add_mutually_exclusive_group()
    entry.add_argument('--resume', type=Path)
    entry.add_argument('--inspect', type=Path)
    entry.add_argument('--channel-account')
    args = parser.parse_args()
    initialize_desktop_app()
    root = tk.Tk()
    workspace_lock = None
    if args.channel_account:
        if args.channel_account not in saved_account_aliases(ROOT):
            messagebox.showerror("无法打开独立窗口", "没有找到这个视频号的本机登录记录。", parent=root)
            root.destroy()
            sys.exit(1)
        try:
            workspace_lock = AccountLock(ROOT / ".local/gui/account-workspaces/locks", args.channel_account).acquire()
        except RuntimeError:
            messagebox.showinfo("独立窗口已打开", "这个视频号已有一个独立窗口，可从任务栏切换。", parent=root)
            root.destroy()
            sys.exit(0)
    try:
        app = BatchPublisher(root, auto_preview=not (args.resume or args.inspect), fixed_account=args.channel_account)
        if args.resume:
            root.after(400, lambda: app.resume_batch(args.resume))
        elif args.inspect:
            root.after(400, lambda: app.resume_batch(args.inspect, auto_start=False))
        root.mainloop()
    finally:
        if workspace_lock:
            workspace_lock.release()
