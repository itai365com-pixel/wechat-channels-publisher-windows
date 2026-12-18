"""Read back a submitted Channels post and reconcile its local queue."""
from datetime import datetime
import json
from pathlib import Path

from patchright.async_api import async_playwright

from channels_account_names import _session_identity
from daily_publish_limit import DailyPublishBudget
from publish_verification import SubmissionUnconfirmed, verify_management_record
from publisher_lock import AccountLock
from publisher_preferences import write_local_json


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
        from batch_table import description_with_tags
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
