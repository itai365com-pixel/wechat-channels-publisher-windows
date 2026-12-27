"""Read back a submitted Channels post and reconcile its local queue."""
from datetime import datetime, timedelta
import json
from pathlib import Path

from patchright.async_api import async_playwright

from batch_table import description_with_tags

from channels_account_names import _session_identity
from daily_publish_limit import BANGKOK, DailyPublishBudget
from publish_verification import SubmissionUnconfirmed, caption_key, ensure_signed_in, verify_management_record
from publisher_lock import AccountLock
from publisher_preferences import write_local_json


def recovery_post_title(post):
    title = (post.get('desc') or {}).get('shortTitle')
    if isinstance(title, list):
        title = next((part.get('shortTitle') for part in title
                      if isinstance(part, dict) and part.get('shortTitle')), '')
    return caption_key(title or '')


def resolve_recovery_match(row, matches):
    if not matches:
        return None
    expected = row.get('publish_desc') or description_with_tags(row)
    exact = [post for post in matches if caption_key((post.get('desc') or {}).get('description') or '') == caption_key(expected)]
    if len(exact) > 1:
        raise SubmissionUnconfirmed('后台存在多条相同简介，需人工核对。')
    if not exact:
        raise SubmissionUnconfirmed('后台找到同名作品，但简介未能匹配，需人工核对。')
    post = exact[0]
    desc = post['desc']
    title = recovery_post_title(post)
    if not title or title != caption_key(row.get('short_title') or row['title']):
        raise SubmissionUnconfirmed('后台找到相同简介，但短标题未能匹配，需人工核对。')
    stamp = post.get('createTime')
    if (post.get('status') != 1 or post.get('handleStatus') not in (None, 0)
            or (post.get('disableInfo') or {}).get('isDisabled')
            or isinstance(stamp, bool) or not isinstance(stamp, (int, float)) or stamp <= 0):
        raise SubmissionUnconfirmed('后台找到已有作品，发表状态或时间仍需核对。')
    published = datetime.fromtimestamp(stamp/1000 if stamp > 10**12 else stamp, BANGKOK)
    if row.get('submit_clicked_at'):
        attempt = datetime.fromisoformat(row['submit_clicked_at']).astimezone(BANGKOK)
        if published < attempt - timedelta(minutes=1):
            raise SubmissionUnconfirmed('同文案作品早于本次提交，需人工核对结果。')
    return {'verified': True, 'verified_at': datetime.now(BANGKOK).isoformat(), 'draft': False,
            'matched_description': desc['description'], 'published_at': published.isoformat(),
            'platform_object_id': str(post.get('objectId') or post['exportId']),
            'manager_path': '/platform/post/list'}


async def read_recovery_matches(page, rows, expected_username):
    from channels_statistics import management_fetcher

    captions = [caption_key(row.get('publish_desc') or description_with_tags(row)) for row in rows]
    if not all(captions) or len(set(captions)) != len(captions):
        raise SubmissionUnconfirmed('待继续队列存在空白或重复简介，无法安全查重。')
    by_caption = {caption: index for index, caption in enumerate(captions)}
    by_title = {}
    for index, row in enumerate(rows):
        title = caption_key(row.get('short_title') or row['title'])
        by_title.setdefault(title, set()).add(index)
    matches = [[] for _ in rows]
    seen = set()
    async with management_fetcher(page) as fetch:
        actual = await page.evaluate("() => localStorage.getItem('finder_username')")
        if not expected_username or expected_username != actual:
            raise SubmissionUnconfirmed('后台账号与原队列账号不一致，已停止继续。')
        total = None
        number = 1
        while total is None or len(seen) < total:
            await ensure_signed_in(page)
            response = await fetch(number, 20)
            data = response.get('data') or {}
            count = data.get('totalCount')
            posts = data.get('list')
            if (response.get('errCode') != 0 or type(count) is not int or count < 0
                    or total not in (None, count) or not isinstance(posts, list)
                    or len(posts) != min(20, count-len(seen))):
                raise SubmissionUnconfirmed('后台返回的作品分页不完整，已停止继续。')
            total = count
            for post in posts:
                identifier = str(post.get('objectId') or post.get('exportId') or '')
                if not identifier or identifier in seen:
                    raise SubmissionUnconfirmed('后台作品标识缺失或重复，已停止继续。')
                seen.add(identifier)
                caption = caption_key((post.get('desc') or {}).get('description') or '')
                indices = set(by_title.get(recovery_post_title(post), ()))
                if caption in by_caption:
                    indices.add(by_caption[caption])
                for index in indices:
                    matches[index].append(post)
            number += 1
        await ensure_signed_in(page)
        if await page.evaluate("() => localStorage.getItem('finder_username')") != expected_username:
            raise SubmissionUnconfirmed('查重期间后台账号发生变化，已停止继续。')
    return matches


def reviewable_item(row):
    return (row.get("status") == "unknown" and row.get("phase") == "submit_started"
            and bool(row.get("submit_clicked_at")))


def latest_pending_review(batch_folder, account):
    latest = None
    for path in batch_folder.glob("*.json"):
        record = json.loads(path.read_bytes())
        if record.get("account") != account or record.get("draft"):
            continue
        for row in record.get("items", []):
            if not reviewable_item(row):
                continue
            submitted = datetime.fromisoformat(row["submit_clicked_at"])
            if latest is None or submitted > latest[0]:
                latest = submitted, path, row["file"]
    return (latest[1], latest[2]) if latest else None


def save_review(root, manifest, raw, record, row, proof):
    if proof.get("verified") is not True:
        raise ValueError("缺少已核验的后台凭据。")
    if manifest.read_bytes() != raw:
        raise RuntimeError("核对期间队列已变化，请重新核对。")
    backup_dir = root / ".local/gui/history-backups/publication-review"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / f"{manifest.stem}-{datetime.now():%Y%m%d-%H%M%S-%f}.json"
    with backup.open("xb") as stream:
        stream.write(raw)
    if row.get("quota_reservation"):
        token = DailyPublishBudget(root).update(row["quota_reservation"], "backend_verified")
        row["quota_reservation"] = proof["quota_reservation"] = token
    row["prior_verification_error"] = row.pop("error", None)
    row.update(status="completed", phase="backend_verified", returncode=0,
               finished_at=proof["verified_at"], platform_verification=proof)
    if all(i.get("status") in ("completed", "skipped_completed") for i in record["items"]):
        record["status"] = "completed"
    write_local_json(manifest, record)


async def review_publication(root, manifest, file, account, *, acquire_lock=True):
    root = Path(root).resolve()
    folder = root / ".local/gui/batches"
    manifest = Path(manifest).resolve()
    if manifest.parent != folder.resolve() or manifest.suffix.lower() != ".json":
        raise ValueError("请选择发布助手保存的批次。")
    lock = AccountLock(root / ".local/gui/account-locks", account).acquire() if acquire_lock else None
    try:
        raw = manifest.read_bytes()
        record = json.loads(raw)
        if record.get("account") != account or record.get("draft"):
            raise ValueError("待核对作品不属于当前视频号的发表队列。")
        if record.get("status") == "running" or any(i.get("status") == "running" for i in record["items"]):
            raise ValueError("请等队列暂停后再核对。")
        items = [row for row in record["items"] if row["file"] == file and reviewable_item(row)]
        if len(items) != 1:
            raise ValueError("这条作品当前没有唯一的待核对记录。")
        row = items[0]
        cookie = root / "cookies" / f"tencent_{account}.json"
        if not cookie.is_file():
            raise ValueError("请先为当前视频号完成外部浏览器扫码登录。")
        expected, _ = _session_identity(cookie)
        if not expected:
            raise ValueError("无法识别保存的视频号，请先重新扫码。")
        from utils.base_social_media import set_init_script

        chrome = root / ".local/browsers/chromium-1208/chrome-win64/chrome.exe"
        launch = {"headless": True}
        if chrome.is_file():
            launch["executable_path"] = str(chrome)
        async with async_playwright() as driver:
            browser = await driver.chromium.launch(**launch)
            try:
                context = await browser.new_context(storage_state=str(cookie))
                await set_init_script(context)
                page = await context.new_page()
                submitted = datetime.fromisoformat(row["submit_clicked_at"]).astimezone()
                proof = await verify_management_record(
                    page, row.get("publish_desc") or description_with_tags(row), submitted,
                    timeout_seconds=60, short_title=row.get("short_title") or row["title"],
                )
                username = await page.evaluate("""() => location.origin === 'https://channels.weixin.qq.com'
                    ? localStorage.getItem('finder_username') : null""")
                if username != expected or proof.get("verified") is not True:
                    raise SubmissionUnconfirmed("无法确认后台作品属于当前视频号，请保留待核对状态。")
            finally:
                await browser.close()
        save_review(root, manifest, raw, record, row, proof)
        return proof
    finally:
        if lock:
            lock.release()
