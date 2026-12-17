"""Active Task Registry for Managing and Cancelling Asynchronous Chat Tasks."""

import asyncio
from typing import Any, Dict, Optional


def _cancel_task_loop_safe(task: asyncio.Task[Any]) -> None:
    """Cancels an asyncio Task safely across event loops."""
    if task.done():
        return
    try:
        running_loop = asyncio.get_running_loop()
    except RuntimeError:
        running_loop = None
    try:
        task_loop = task.get_loop()
    except Exception:
        task_loop = None

    if task_loop is not None and task_loop is not running_loop and task_loop.is_running():
        try:
            task_loop.call_soon_threadsafe(task.cancel)
        except RuntimeError:
            task.cancel()
    else:
        task.cancel()


class TaskManager:
    """
    In-memory registry tracking running asyncio.Tasks by thread_id.
    Enables layer-2 task cancellation when a user requests an AI generation abort.
    """

    def __init__(self) -> None:
        self._tasks: Dict[str, asyncio.Task[Any]] = {}
        self._task_requests: Dict[str, str] = {}

    def register_task(
        self,
        thread_id: str,
        task: asyncio.Task[Any],
        *,
        request_id: Optional[str] = None,
    ) -> None:
        """Registers a running asyncio Task for a given thread_id, cancelling any prior active task."""
        existing = self._tasks.get(thread_id)
        if existing is not None and existing is not task and not existing.done():
            _cancel_task_loop_safe(existing)
        self._tasks[thread_id] = task
        clean_req = str(request_id or "").strip()
        if clean_req:
            self._task_requests[thread_id] = clean_req
        else:
            self._task_requests.pop(thread_id, None)

    def unregister_task(
        self,
        thread_id: str,
        task: Optional[asyncio.Task[Any]] = None,
    ) -> bool:
        """Removes a task from registry upon completion if task identity matches."""
        existing = self._tasks.get(thread_id)
        if task is not None and existing is not None and existing is not task:
            return False
        self._tasks.pop(thread_id, None)
        self._task_requests.pop(thread_id, None)
        return True

    def remove_task(
        self,
        thread_id: str,
        task: Optional[asyncio.Task[Any]] = None,
    ) -> bool:
        """Alias for unregister_task."""
        return self.unregister_task(thread_id, task=task)

    def abort_task(self, thread_id: str, request_id: Optional[str] = None) -> bool:
        """
        Cancels the active task for thread_id if running and request_id matches.
        Returns True if a task was found and cancelled, False otherwise.
        """
        clean_req = str(request_id or "").strip()
        if clean_req:
            active_req = self._task_requests.get(thread_id)
            if active_req and active_req != clean_req:
                return False
        task = self._tasks.get(thread_id)
        if task and not task.done():
            _cancel_task_loop_safe(task)
            if self._tasks.get(thread_id) is task:
                self._tasks.pop(thread_id, None)
                self._task_requests.pop(thread_id, None)
            return True
        return False

    async def aabort_task(
        self,
        thread_id: str,
        *,
        request_id: Optional[str] = None,
        timeout: float = 0.5,
    ) -> bool:
        """Loop-safe async abort that cancels matching task and briefly awaits same-loop exit."""
        clean_req = str(request_id or "").strip()
        if clean_req:
            active_req = self._task_requests.get(thread_id)
            if active_req and active_req != clean_req:
                return False
        task = self._tasks.get(thread_id)
        if not task or task.done():
            return False

        if self._tasks.get(thread_id) is task:
            self._tasks.pop(thread_id, None)
            self._task_requests.pop(thread_id, None)

        running_loop = asyncio.get_running_loop()
        try:
            task_loop = task.get_loop()
        except Exception:
            task_loop = None

        if task_loop is running_loop:
            task.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=max(0.01, float(timeout)))
            except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                pass
        elif task_loop is not None and task_loop.is_running():
            try:
                task_loop.call_soon_threadsafe(task.cancel)
            except RuntimeError:
                task.cancel()
        else:
            task.cancel()
        return True

    def get_task(self, thread_id: str) -> Optional[asyncio.Task[Any]]:
        """Retrieves active task for thread_id."""
        return self._tasks.get(thread_id)

    def get_request_id(self, thread_id: str) -> Optional[str]:
        """Retrieves active request_id for thread_id."""
        return self._task_requests.get(thread_id)


# Singleton instance
task_manager = TaskManager()
