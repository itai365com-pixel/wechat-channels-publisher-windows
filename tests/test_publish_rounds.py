import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from channels_parallel import ParallelPublisher, ReadyFirstScheduler
from daily_publish_limit import BANGKOK, DailyPublishBudget, DailyPublishLimitReached
from publish_verification import LoginRequired, SubmissionUnconfirmed, ensure_signed_in
from uploader.tencent_uploader.main import GeneratedCoverTimeout, TencentVideo


class Clock:
    def __init__(self, hour=9, minute=0):
        self.now = datetime(2026, 5, 12, hour, minute, tzinfo=BANGKOK)

    def __call__(self):
        return self.now


class BudgetTests(unittest.TestCase):
    def test_policy_cap_overrides_and_bangkok_day(self):
        with TemporaryDirectory() as folder:
            clock = Clock(23, 50)
            budget = DailyPublishBudget(folder, clock)
            Path(folder, '.local/gui/publish-policy.json').write_text('{"daily_limit":150,"account_limits":{"limited":3,"legacy":20}}')
            for _ in range(6):
                budget.reserve('DEMO')
            self.assertEqual(budget.usage('demo')['limit'], 120)
            self.assertEqual(budget.usage('limited')['limit'], 3)
            self.assertEqual(budget.usage('legacy')['limit'], 20)
            clock.now += timedelta(minutes=10)
            self.assertEqual(budget.usage('demo')['used'], 0)
            budget.reserve('demo')
            self.assertEqual(budget.usage('demo')['used'], 1)

    def test_concurrent_reservations_and_cancelled_slot(self):
        with TemporaryDirectory() as folder:
            budget = DailyPublishBudget(folder, Clock())
            def submit(_):
                try:
                    return budget.reserve('demo')
                except DailyPublishLimitReached:
                    return None
            with ThreadPoolExecutor(max_workers=8) as pool:
                tokens = [token for token in pool.map(submit, range(125)) if token]
            self.assertEqual(len(tokens), 120)
            budget.update(tokens[0], 'cancelled_before_click')
            budget.reserve('demo')
            budget.reserve('other-account')
            self.assertEqual(budget.usage('demo')['used'], 120)

    def test_dispatch_moves_reservation_to_actual_bangkok_day(self):
        with TemporaryDirectory() as folder:
            clock = Clock(23, 59)
            budget = DailyPublishBudget(folder, clock)
            token = budget.reserve('demo')
            clock.now += timedelta(minutes=1)
            token = budget.update(token, 'click_started')
            self.assertEqual(token['day'], '2026-05-13')
            self.assertEqual(budget.usage('demo')['used'], 1)


class SimulatedPublisher(ParallelPublisher):
    def preflight(self, *, reconcile=False):
        return [row for row in self.record['items'] if row['status'] == 'pending']

    async def run_round(self, jobs):
        self.rounds.append((self.clock.now, len(jobs)))
        for row in jobs:
            if not self.record.get('draft'):
                token = self.budget.reserve(self.record['account'])
                self.budget.update(token, 'click_started')
            self.clock.now += timedelta(minutes=1)
            row.update(status='completed', finished_at=self.clock.now.isoformat())
            self.save()


class RoundTests(unittest.IsolatedAsyncioTestCase):
    async def test_editor_return_to_management_requires_backend_check_before_retry(self):
        with TemporaryDirectory() as folder:
            runner = self.publisher(folder, Clock(), 1)
            row = runner.record['items'][0]
            row.update(slot=1, phase='finalizing')
            page = SimpleNamespace(url='https://channels.weixin.qq.com/platform/post/list',
                                   is_closed=lambda: False, locator=lambda _: SimpleNamespace(
                                       count=AsyncMock(return_value=0)))
            runner.pages = [page]
            self.assertTrue(await runner.failure(row, RuntimeError('提交按钮消失')))
            self.assertTrue(runner.record['editor_recheck_required'])
            self.assertEqual(row['editor_return_count'], 1)
            self.assertNotIn('submit_clicked_at', row)

            with patch.object(runner,'preflight',return_value=[row]), \
                 patch('channels_publish_review.read_recovery_matches',AsyncMock(return_value=[[]])):
                await runner.recheck_after_login(page,'correct')
                self.assertFalse(runner.needs_backend_recheck())
                self.assertEqual(row['status'],'failed_before_submit')

                self.assertTrue(await runner.failure(row, RuntimeError('提交按钮再次消失')))
                self.assertEqual(row['editor_return_count'],2)
                with self.assertRaisesRegex(SubmissionUnconfirmed,'连续返回后台'):
                    await runner.recheck_after_login(page,'correct')
                self.assertTrue(runner.needs_backend_recheck())

    async def test_submit_does_not_reserve_on_management_page(self):
        from uploader.tencent_uploader.main import TencentBaseUploader

        page = SimpleNamespace(url='https://channels.weixin.qq.com/platform/post/list',
                               is_closed=lambda: False, locator=lambda _: SimpleNamespace(
                                   count=AsyncMock(return_value=0)))
        with TemporaryDirectory() as folder, \
             patch('uploader.tencent_uploader.main.BASE_DIR',folder), \
             patch('uploader.tencent_uploader.main.DailyPublishBudget') as budget:
            with self.assertRaisesRegex(SubmissionUnconfirmed,'发表页已回到后台'):
                await TencentBaseUploader.submit_publish(SimpleNamespace(),page)
            budget.return_value.reserve.assert_not_called()

    async def test_cover_fallback_only_for_platform_cover_timeout(self):
        video = SimpleNamespace(thumbnail_landscape_path=None, thumbnail_portrait_path=None,
                                wait_for_generated_cover=AsyncMock(), apply_first_frame_cover=AsyncMock())
        await TencentVideo.wait_for_video_cover(video, 'editor')
        video.apply_first_frame_cover.assert_not_awaited()
        video.wait_for_generated_cover.side_effect = GeneratedCoverTimeout()
        await TencentVideo.wait_for_video_cover(video, 'editor')
        video.apply_first_frame_cover.assert_awaited_once_with('editor')
        video.wait_for_generated_cover.side_effect = LoginRequired('扫码')
        with self.assertRaises(LoginRequired):
            await TencentVideo.wait_for_video_cover(video, 'editor')
        video.apply_first_frame_cover.assert_awaited_once()

    async def test_popup_pauses_account_before_or_after_click(self):
        page = SimpleNamespace(is_closed=lambda: False, url='https://channels.weixin.qq.com/platform/post/create',
                               locator=lambda _: SimpleNamespace(count=AsyncMock(return_value=1), all_inner_texts=AsyncMock(return_value=[])))
        with self.assertRaises(LoginRequired):
            await ensure_signed_in(page)
        with TemporaryDirectory() as folder:
            runner = self.publisher(folder, Clock(), 1)
            row = runner.record['items'][0]
            runner.pages = [page]
            row.update(slot=1, phase='finalizing')
            self.assertTrue(await runner.failure(row, RuntimeError('合集控件无法点击')))
            self.assertEqual(row['status'], 'failed_before_submit')
            self.assertTrue(runner.record['login_recheck_required'])
            row.update(phase='submit_started', submit_clicked_at='2026-05-12T09:00:00+07:00')
            self.assertTrue(await runner.failure(row, LoginRequired('扫码')))
            self.assertEqual(row['status'], 'unknown')
            self.assertIn('submit_clicked_at', row)

    async def test_login_failure_persists_pause_across_restart(self):
        with TemporaryDirectory() as folder:
            runner = self.publisher(folder, Clock(), 1)
            with patch.object(runner, 'run_round', AsyncMock(side_effect=LoginRequired('扫码'))):
                self.assertEqual(await runner.run(), 1)
            saved = json.loads(runner.path.read_bytes())
            self.assertEqual(saved['status'], 'paused_for_login')
            self.assertTrue(saved['login_recheck_required'])
            self.assertEqual(saved['items'][0]['status'], 'pending')

    async def test_recovery_marks_exact_match_and_holds_unconfirmed_submit(self):
        with TemporaryDirectory() as folder:
            runner = self.publisher(folder, Clock(), 3)
            runner.record['login_recheck_required'] = True
            first, missing, unknown = runner.record['items']
            first.update(title='示例短标题一', publish_desc='完整简介一 #话题')
            missing.update(title='示例短标题二', publish_desc='完整版简介二')
            unknown.update(title='示例短标题三', publish_desc='完整版简介三',
                           status='unknown', phase='submit_started',
                           submit_clicked_at='2026-05-12T09:00:00+07:00')
            post = {'objectId':'sample-1', 'status':1,
                    'desc':{'description':'完整简介一\n#话题', 'shortTitle':'示例短标题一'},
                    'createTime':int(runner.clock.now.timestamp())}
            with patch.object(runner, 'preflight', return_value=[first, missing, unknown]), \
                 patch('channels_publish_review.read_recovery_matches', AsyncMock(return_value=[[post],[],[]])):
                with self.assertRaisesRegex(SubmissionUnconfirmed, '已有提交记录'):
                    await runner.recheck_after_login('管理页', '原账号')
            saved = json.loads(runner.path.read_bytes())
            self.assertEqual([row['status'] for row in saved['items']], ['completed','pending','unknown'])
            self.assertEqual(saved['items'][0]['platform_verification']['platform_object_id'], 'sample-1')
            self.assertTrue(saved['login_recheck_required'])

    async def test_resume_checks_backend_before_opening_new_upload(self):
        with TemporaryDirectory() as folder:
            runner = self.publisher(folder, Clock(), 1)
            runner.record['login_recheck_required'] = True
            publish = runner.run_round
            calls = []

            async def run_round(rows):
                calls.append(len(rows))
                if not rows:
                    runner.record.pop('login_recheck_required')
                else:
                    await publish(rows)

            with patch.object(runner,'run_round',run_round):
                self.assertEqual(await runner.run(), 0)
            self.assertEqual(calls, [0,1])

    def publisher(self, folder, clock, count=127, *, path=None, stop=None, draft=False):
        path = path or Path(folder, 'demo.json')
        record = None if path.exists() else {'account':'demo','draft':draft,'items':[
            {'file':f'demo{i:03}.mp4','status':'pending'} for i in range(count)]}
        async def wait(_):
            if stop:
                stop.set()
            else:
                clock.now = datetime.fromisoformat(runner.record['next_run_at'])
        with patch('channels_parallel.BASE_DIR', folder):
            runner = SimulatedPublisher(path, record=record, tabs=5, stop=stop,
                                        budget=DailyPublishBudget(folder, clock), sleep=wait, event=lambda *_:None)
        runner.clock, runner.rounds = clock, []
        return runner

    async def test_daily_limit_then_bangkok_rollover(self):
        with TemporaryDirectory() as folder:
            clock = Clock()
            runner = self.publisher(folder, clock)
            self.assertEqual(await runner.run(), 0)
            self.assertEqual(runner.tabs, 1)
            self.assertEqual([count for _, count in runner.rounds], [120,7])
            self.assertEqual(runner.rounds[-1][0], datetime(2026,5,13,0,0,tzinfo=BANGKOK))
            self.assertEqual(runner.record['status'], 'completed')

    async def test_pause_and_resume_keep_round_deadline(self):
        with TemporaryDirectory() as folder:
            clock = Clock()
            runner = self.publisher(folder, clock, 121, stop=threading.Event())
            self.assertEqual(await runner.run(), 0)
            self.assertEqual(runner.record['status'], 'paused')
            saved = json.loads(runner.path.read_text(encoding='utf-8'))
            self.assertNotIn('next_run_at', saved)
            deadline = datetime(2026,5,13,0,0,tzinfo=BANGKOK)
            again = self.publisher(folder, clock, path=runner.path)
            self.assertEqual(await again.run(), 0)
            self.assertEqual(again.rounds, [(deadline, 1)])

    async def test_drafts_are_not_delayed_or_counted(self):
        with TemporaryDirectory() as folder:
            runner = self.publisher(folder, Clock(), 8, draft=True)
            self.assertEqual(await runner.run(), 0)
            self.assertEqual([count for _, count in runner.rounds], [8])
            self.assertEqual(runner.budget.usage('demo')['used'], 0)

    async def test_uploads_use_one_tab_and_serial_submission(self):
        active_uploads = active_submits = 0
        order = []
        async def prepare(row, _slot):
            nonlocal active_uploads
            active_uploads += 1
            self.assertLessEqual(active_uploads, 1)
            await asyncio.sleep(0)
            active_uploads -= 1
        async def publish(row, _prepared, _slot):
            nonlocal active_submits
            active_submits += 1
            self.assertEqual(active_submits, 1)
            order.append(row['file'])
            await asyncio.sleep(0)
            active_submits -= 1
        async def failure(_row, exc):
            raise exc
        async def cancelled(_row):
            self.fail('Unexpected cancellation')
        scheduler = ReadyFirstScheduler()
        self.assertEqual(scheduler.width, 1)
        await asyncio.wait_for(scheduler.run([{'file':'first'},{'file':'second'}],prepare,publish,failure,cancelled), 3)
        self.assertEqual(order, ['first','second'])
