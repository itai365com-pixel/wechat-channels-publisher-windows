
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from patchright.async_api import Error as BrowserError

from channels_analytics import MAX_ANALYSIS_VIDEOS, load_selection
from channels_report import generate_analysis
from channels_statistics import StatisticsReadError, management_fetcher
from video_channels_gui import Publisher, TOP_RANK_ACTION


def ranking(count):
    return {
        'account': 'sample', 'complete': True,
        'window_start': '2026-12-25T00:00:00+07:00',
        'window_end': '2026-12-31T09:00:00+07:00',
        'top': [
            {'id': f'video-{i}', 'rank': i, 'title': f'示例短标题{i}', 'description': f'完整简介{i}',
             'published_at': '2026-12-30T09:00:00+07:00', 'views': 1000-i}
            for i in range(1, count+1)
        ],
    }


class TopAnalysisTests(unittest.IsolatedAsyncioTestCase):
    async def test_navigation_context_change_does_not_abort_ranking(self):
        handlers = {}
        payload = {'errCode': 0, 'data': {'list': [], 'totalCount': 0}}
        response = SimpleNamespace(
            url='https://channels.weixin.qq.com/cgi-bin/mmfinderassistant-bin/post/post_list',
            request=SimpleNamespace(post_data_json={'pageSize':20, 'currentPage':1},
                                    all_headers=AsyncMock(return_value={})),
            json=AsyncMock(return_value=payload),
        )
        async def visible():
            handlers['response'](response)
            await asyncio.sleep(0)
            return False
        link = SimpleNamespace(is_visible=visible)
        page = SimpleNamespace(
            goto=AsyncMock(), on=lambda kind, callback: handlers.update({kind:callback}),
            remove_listener=lambda kind, _callback: handlers.pop(kind),
            get_by_text=lambda *_args, **_kwargs: SimpleNamespace(first=link),
        )
        with patch('channels_statistics.ensure_signed_in', AsyncMock(side_effect=[
            BrowserError('Execution context was destroyed, most likely because of a navigation.'), None,
        ])):
            async with management_fetcher(page) as fetch:
                self.assertEqual(await fetch(1,20),payload)
        self.assertEqual(handlers,{})

    async def test_one_call_saves_all_fifty_and_reuses_account_page(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)/'ranking.json'
            frozen = ranking(MAX_ANALYSIS_VIDEOS)
            details = {
                'complete':True,'requested_count':MAX_ANALYSIS_VIDEOS,
                'fetched_at':frozen['window_end'], 'window_start':frozen['window_start'],
                'window_end':frozen['window_end'],
                'videos':[{**row, 'trend_window_start':frozen['window_start'],
                           'trend_window_end_inclusive_date':'2026-12-31'} for row in frozen['top']],
            }
            async def read_rank(_account, *, output, **_kwargs):
                output.write_text(json.dumps(frozen,ensure_ascii=False), encoding='utf-8')
                return frozen
            browser_page = object()
            fetch_ranking = AsyncMock(side_effect=read_rank)
            fetch_details = AsyncMock(return_value=details)
            with patch('channels_report.read_statistics', fetch_ranking), patch('channels_report.read_details',fetch_details):
                result = await generate_analysis(
                    'sample', path, page=browser_page, expected_username='sample-account', acquire_lock=False,
                    progress=lambda _message:None,
                )
            html = result.read_text(encoding='utf-8')
            self.assertEqual(html.count('<details>'),50)
            self.assertIn('示例短标题50',html)
            self.assertEqual(fetch_ranking.await_args.kwargs['top'],50)
            for fetch in [fetch_ranking,fetch_details]:
                self.assertIs(fetch.await_args.kwargs['page'],browser_page)
                self.assertEqual(fetch.await_args.kwargs['expected_username'],'sample-account')
            self.assertEqual(json.loads(path.read_bytes())['report_path'],str(result.resolve()))

    def test_fixed_ranking_limit_retains_older_shorter_reports(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)/'ranking.json'
            for count in (10,50,51):
                path.write_text(json.dumps(ranking(count),ensure_ascii=False),encoding='utf-8')
                if count > MAX_ANALYSIS_VIDEOS:
                    with self.assertRaises(StatisticsReadError):
                        load_selection(path,'sample')
                else:
                    self.assertEqual(len(load_selection(path,'sample')['top']),count)

    def test_gui_button_requests_fifty_with_details(self):
        calls = []
        publisher = SimpleNamespace(busy=False, account=SimpleNamespace(get=lambda:'sample'),
                                    start=lambda arguments,action:calls.append((arguments,action)))
        Publisher.show_statistics(publisher)
        args, action = calls[0]
        self.assertEqual(action,TOP_RANK_ACTION)
        self.assertEqual(args[args.index('--top')+1],'50')
        self.assertIn('--details',args)
