"""agent 的呼叫（REST、MCP）在執行緒中執行，並限制同時執行的數量。"""

from __future__ import annotations

from functools import partial
from weakref import WeakValueDictionary

import anyio

from fileatlas.services.atlas import AtlasService

# 網頁、/metrics 與 REST 的其他部分共用 AnyIO 預設的 40 個執行緒：agent 另外計算，忙碌時網頁仍能使用
MAX_THREADS = 24
PER_KEY = 8  # 同一把 key 同時執行幾個，其餘排隊；一把 key 不能占滿所有執行緒

_threads = anyio.CapacityLimiter(MAX_THREADS)
_keys: WeakValueDictionary[str, anyio.CapacityLimiter] = WeakValueDictionary()


async def invoke(svc: AtlasService, tool: str, key: str | None, interface: str, **params) -> dict:  # noqa: ANN003
    own = _keys.get(key or "")
    if own is None:
        own = _keys[key or ""] = anyio.CapacityLimiter(PER_KEY)
    async with own:
        # 呼叫端中斷連線時，執行緒仍會做完才釋出名額（to_thread 預設不放棄執行緒）
        return await anyio.to_thread.run_sync(partial(svc.invoke, tool, key, interface, **params), limiter=_threads)
