"""调度器和队列共用的任务所有权判断。不以执行时长判定任务失联。"""


def is_task_live(engine, queue_type: str, row) -> bool:
    """判断数据库里处于执行/下载中状态的记录在当前进程内存中是否确有在途协程。"""
    if engine is None or row is None:
        return False
    row_id = getattr(row, "id", None)
    if queue_type == "collections":
        task = getattr(engine, "_collection_tasks", {}).get(row_id)
        return bool(task is not None and not task.done())
    if queue_type == "publishes":
        return row_id in getattr(engine, "_publishing", set())
    if queue_type == "comments":
        return row_id in getattr(engine, "_commenting", set())
    if queue_type == "actions":
        return row_id in getattr(engine, "_actioning", set())
    if queue_type == "feed_downloads":
        task = getattr(engine, "_feed_download_tasks", {}).get(row_id)
        return bool(task is not None and not task.done())
    if queue_type == "monitor_downloads":
        task = getattr(engine, "_content_download_tasks", {}).get(row_id)
        if task is not None and not task.done():
            return True
        if row_id in getattr(engine, "_manual_dl_inflight", set()):
            return True
        target_id = getattr(row, "target_id", None)
        if target_id in getattr(engine, "_inflight", set()):
            return True
        return False
    if queue_type == "collection_downloads":
        kc = getattr(engine, "keyword_collector", None)
        if kc is not None:
            task = getattr(kc, "_collection_download_tasks", {}).get(row_id)
            if task is not None and not task.done():
                return True
            if row_id in getattr(kc, "_manual_col_dl_inflight", set()):
                return True
        job_id = getattr(row, "job_id", None)
        col_task = getattr(engine, "_collection_tasks", {}).get(job_id)
        return bool(col_task is not None and not col_task.done())
    return False
