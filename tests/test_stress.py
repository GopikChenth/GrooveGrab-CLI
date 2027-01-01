"""Offline playlist benchmark. Run with pytest -s tests/test_stress.py."""
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter

from grovegrab.tasks import TaskManager


def test_parallel_playlists(tmp_path):
    manager = TaskManager(tmp_path)

    def simulate(index):
        key = f"playlist-{index}"
        manager.queue_task(key, "offline", str(tmp_path))
        manager.create_task(key, "offline", str(tmp_path))
        for number in range(250):
            for status, progress in (("downloading", 70), ("completed", 100)):
                event = {"title": str(number), "status": status, "progress": progress}
                manager.update_from_event(key, {"track_update": event})
        manager.mark_completed(key)

    start = perf_counter()
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(simulate, range(4)))
    elapsed = perf_counter() - start
    print(f"2,000 progress events in {elapsed:.3f}s ({2000 / elapsed:.0f} events/s)")
    persisted = TaskManager(tmp_path).get_all()
    assert len(persisted) == 4
    for task in persisted:
        assert task["status"] == "completed"
        assert task["total_tracks"] == task["completed_tracks"] == 250
        assert task["progress"] == 100
