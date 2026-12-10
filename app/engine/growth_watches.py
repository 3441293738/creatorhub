"""作品增长监控周期调度、风控闸门执行与预警推送 Mixin。"""
from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

from sqlmodel import select

from app.account_lifecycle import AccountUnavailableError
from app.db import get_session
from app.engine.growth_eval import (
    evaluate_and_persist_samples,
    format_growth_alert_messages,
    prune_old_growth_data,
    record_growth_scan_failure,
    update_alert_log_delivery,
)
from app.engine.growth_fetch import fetch_growth_samples
from app.engine.monitor_helpers import _round_robin_by_account, log
from app.models import DouyinAccount, WorkGrowthWatch
from app.notifier import broadcast_notification
from app.risk import OperationKind
from app.services import thumb_cache


class GrowthWatchMixin:
    async def _scan_growth_watches(self) -> None:
        from app.services.login_sessions import has_active_open_browser

        due: list[tuple[int, int | None]] = []
        with get_session() as s:
            watches = s.exec(
                select(WorkGrowthWatch).where(WorkGrowthWatch.enabled == True)  # noqa: E712
            ).all()
            for w in watches:
                if w.id is not None and self._periodic_due(w, "growth_watch"):
                    due.append((int(w.id), w.account_id))
        if not due:
            return
        ordered = _round_robin_by_account(due)
        runnable: list[int] = []
        for wid, aid in ordered:
            if aid and (
                await has_active_open_browser(aid)
                or self.browser.lock_for(f"acc:{aid}").locked()
            ):
                continue
            runnable.append(wid)
        if runnable:
            await asyncio.gather(*(self.scan_growth_watch(wid) for wid in runnable))

    def _prune_growth_data_if_due(self, now: datetime | None = None) -> int:
        now = now or datetime.utcnow()
        prune_day = now.date()
        last_day = getattr(self, "_last_growth_prune_day", None)
        if last_day is not None and prune_day <= last_day:
            return 0
        self._last_growth_prune_day = prune_day
        try:
            removed = prune_old_growth_data(now=now)
            if removed:
                log.info("作品增长监控自动清理过期历史记录 %d 条", removed)
            return removed
        except Exception:
            log.exception("growth data pruning failed for %s", prune_day.isoformat())
            return 0

    async def scan_growth_watch(self, watch_id: int) -> dict[str, Any]:
        key = f"gw:{watch_id}"
        if key in self._inflight:
            return {"ok": True, "saved": 0, "skipped": "正在采集中"}
        self._inflight.add(key)
        try:
            with get_session() as s:
                w0 = s.get(WorkGrowthWatch, watch_id)
                if not w0:
                    return {"ok": False, "error": "增长监控任务不存在"}
                account_id = w0.account_id
                op_kind = (
                    OperationKind.READ_HEAVY
                    if w0.scope_kind in {"account", "creator"}
                    else OperationKind.READ_LIGHT
                )

            if account_id:
                decision = self.risk.preflight(account_id, op_kind)
                if not decision.allowed:
                    return {
                        "ok": True,
                        "saved": 0,
                        "skipped": True,
                        "reason": decision.reason,
                        "next_allowed_at": (
                            decision.next_allowed_at.isoformat()
                            if decision.next_allowed_at else None
                        ),
                    }

            try:
                async with self._operation_guard(
                    account_id, op_kind, fallback_key=key
                ):
                    if account_id:
                        decision = self.risk.preflight(account_id, op_kind)
                        if not decision.allowed:
                            return {
                                "ok": True,
                                "saved": 0,
                                "skipped": True,
                                "reason": decision.reason,
                                "next_allowed_at": (
                                    decision.next_allowed_at.isoformat()
                                    if decision.next_allowed_at else None
                                ),
                            }
                    res = await self._scan_growth_watch_locked(watch_id)
                    error = res.get("error")
                    if account_id and res.get("ok") and not res.get("skipped"):
                        self.risk.record_success(account_id, op_kind)
                        self._stamp_active(account_id)
                    elif account_id and error and not res.get("skipped"):
                        self.risk.record_failure(account_id, op_kind, error)
                    return res
            except AccountUnavailableError as exc:
                record_growth_scan_failure(watch_id, str(exc))
                return {"ok": False, "saved": 0, "error": str(exc)}
        finally:
            self._inflight.discard(key)

    async def _scan_growth_watch_locked(self, watch_id: int) -> dict[str, Any]:
        with get_session() as s:
            watch = s.get(WorkGrowthWatch, watch_id)
            if not watch:
                return {"ok": False, "error": "增长监控任务不存在"}
            account = s.get(DouyinAccount, watch.account_id) if watch.account_id else None
            if watch.account_id:
                if account is None or account.platform != watch.platform:
                    msg = "所选账号不存在或与任务平台不匹配"
                    record_growth_scan_failure(watch_id, msg)
                    return {"ok": False, "error": msg}
                if account.status == "invalid":
                    msg = "所选账号登录态已失效，请重新登录"
                    record_growth_scan_failure(watch_id, msg)
                    return {"ok": False, "error": msg}
                if self._proxy_bad(account):
                    msg = "所选账号代理不可用，已跳过本次采集"
                    record_growth_scan_failure(watch_id, msg)
                    return {"ok": False, "error": msg}
            # 脱离 Session 复制所需快照，避免跨 await 访问 ORM 属性报错
            watch_copy = WorkGrowthWatch.model_validate(watch)
            acc_copy = DouyinAccount.model_validate(account) if account is not None else None
            acc_proxy = (account.proxy or "") if account is not None else ""

        try:
            samples, source, error = await fetch_growth_samples(self, watch_copy, acc_copy)
        except Exception as exc:
            err_msg = f"采集异常: {exc}"
            record_growth_scan_failure(watch_id, err_msg)
            log.warning("作品增长监控 #%s 采集异常: %s", watch_id, exc)
            return {"ok": False, "saved": 0, "error": err_msg}

        if not samples:
            err_msg = error or "本次采集未获取到有效作品数据"
            # 若明确返回 empty_confirmed 且上次也没有作品，不视作严重异常，但仍绝不写虚假 0 点
            record_growth_scan_failure(watch_id, err_msg)
            return {"ok": False, "saved": 0, "source": source, "error": err_msg}

        # 预热缩略图缓存（后台非阻塞）
        thumb_cache.schedule_thumb_prewarm(
            [s.cover_url for s in samples if s.cover_url],
            platform=watch_copy.platform,
            proxy=acc_proxy,
        )

        eval_res = evaluate_and_persist_samples(watch_id, samples, source=source)
        alerts = eval_res.get("alerts") or []
        watch_snap = eval_res.get("watch_snapshot") or {}

        sent_notifications = 0
        if alerts and watch_snap.get("notify_enabled"):
            messages = format_growth_alert_messages(watch_snap, alerts)
            channel_ids = watch_snap.get("notify_channel_ids") or None
            for title, body, url, log_ids in messages:
                try:
                    results = await broadcast_notification(
                        "work_growth",
                        title,
                        body,
                        level="warn",
                        url=url,
                        channel_ids=channel_ids,
                        webhook_payload={
                            "watch_id": watch_id,
                            "watch_title": watch_snap.get("title", ""),
                            "platform": watch_snap.get("platform", ""),
                            "alerts": [
                                {
                                    "item_id": a["item_id"],
                                    "work_title": a["work_title"],
                                    "rule_label": a["rule_label"],
                                    "metric": a["metric"],
                                    "condition_type": a["condition_type"],
                                    "threshold": a["threshold"],
                                    "current_value": a["current_value"],
                                    "delta_value": a["delta_value"],
                                    "rate_per_hour": a["rate_per_hour"],
                                }
                                for a in alerts
                                if a.get("alert_log_id") in log_ids
                            ],
                        },
                    )
                    if not results:
                        detail = "已触发（未匹配到启用的通知渠道）"
                        update_alert_log_delivery(log_ids, sent=False, detail=detail)
                    else:
                        ok_names = [str(r.get("channel_name") or r.get("channel_type")) for r in results if r.get("ok")]
                        fail_names = [
                            f"{r.get('channel_name') or r.get('channel_type')}: {r.get('detail')}"
                            for r in results if not r.get("ok")
                        ]
                        if ok_names:
                            sent_notifications += 1
                        detail_parts = []
                        if ok_names:
                            detail_parts.append("成功: " + ", ".join(ok_names))
                        if fail_names:
                            detail_parts.append("失败: " + "; ".join(fail_names))
                        update_alert_log_delivery(
                            log_ids,
                            sent=bool(ok_names),
                            detail=" | ".join(detail_parts) or "已发送",
                        )
                except Exception as exc:
                    log.warning("作品增长预警推送异常(watch=%s): %s", watch_id, exc)
                    update_alert_log_delivery(log_ids, sent=False, detail=f"推送异常: {exc}")

        return {
            "ok": True,
            "saved": int(eval_res.get("saved") or 0),
            "tracked": int(eval_res.get("tracked") or 0),
            "baseline_items": int(eval_res.get("baseline_items") or 0),
            "alerts_triggered": len(alerts),
            "notifications_sent": sent_notifications,
            "source": source,
        }
