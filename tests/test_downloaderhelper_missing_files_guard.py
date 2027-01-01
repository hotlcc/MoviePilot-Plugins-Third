import importlib.util
import sys
import types
import unittest
from pathlib import Path
from threading import Event as ThreadEvent


def _install_stubs(repo_root: Path):
    def _mod(name, **attrs):
        m = types.ModuleType(name)
        for k, v in attrs.items():
            setattr(m, k, v)
        sys.modules[name] = m
        return m

    class _DummyCache(dict):
        def __init__(self, *args, **kwargs):
            super().__init__()

    def _cached(cache=None):
        def deco(fn):
            return fn
        return deco

    _mod("pytz")
    _mod("apscheduler")
    _mod("apscheduler.schedulers")
    _mod("apscheduler.schedulers.background", BackgroundScheduler=object)
    _mod("apscheduler.triggers")
    _mod("apscheduler.triggers.cron", CronTrigger=object)
    _mod("cachetools", TTLCache=_DummyCache, cached=_cached)
    _mod("qbittorrentapi", TorrentDictionary=dict, TorrentState=object)
    _mod("transmission_rpc")
    _mod("transmission_rpc.torrent", Torrent=dict, Status=object)
    _mod("ruamel")
    _mod("ruamel.yaml")
    _mod("ruamel.yaml.comments", CommentedMap=dict)

    class _Logger:
        def info(self, *a, **kw): pass
        def warn(self, *a, **kw): pass
        def warning(self, *a, **kw): pass
        def error(self, *a, **kw): pass
        def debug(self, *a, **kw): pass

    class _EventMgr:
        def register(self, *a, **kw):
            def deco(fn):
                return fn
            return deco

    class _PluginBase:
        def __init__(self):
            self.messages = []
        def post_message(self, **kwargs):
            self.messages.append(kwargs)

    class _NotificationType:
        Plugin = "Plugin"

    class _EventTypeMeta(type):
        def __getattr__(cls, name):
            return name

    class _EventType(metaclass=_EventTypeMeta):
        pass

    _mod("app")
    _mod("app.core")
    _mod("app.core.config", settings=types.SimpleNamespace(TZ="Asia/Shanghai"))
    _mod("app.core.event", eventmanager=_EventMgr(), Event=object)
    _mod("app.core.module", ModuleManager=object)
    _mod("app.helper")
    _mod("app.helper.sites", SitesHelper=object)
    _mod("app.log", logger=_Logger())
    _mod("app.modules")
    _mod("app.modules.qbittorrent")
    _mod("app.modules.qbittorrent.qbittorrent", Qbittorrent=object)
    _mod("app.modules.transmission")
    _mod("app.modules.transmission.transmission", Transmission=object)
    _mod("app.plugins", _PluginBase=_PluginBase)
    _mod("app.schemas", NotificationType=_NotificationType)
    _mod("app.schemas.types", EventType=_EventType)
    _mod("app.utils", __path__=[])
    _mod("app.utils.string", StringUtils=object)
    _mod("app.utils.singleton", Singleton=type)

    # Load real convertor.py, module.py, and __init__.py under app.plugins.downloaderhelper
    pkg_dir = repo_root / "plugins" / "downloaderhelper"
    pkg = _mod("app.plugins.downloaderhelper")
    pkg.__path__ = [str(pkg_dir)]

    for sub in ("convertor", "module"):
        spec = importlib.util.spec_from_file_location(f"app.plugins.downloaderhelper.{sub}", pkg_dir / f"{sub}.py")
        m = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = m
        spec.loader.exec_module(m)

    spec = importlib.util.spec_from_file_location("app.plugins.downloaderhelper", pkg_dir / "__init__.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = m
    spec.loader.exec_module(m)
    return m


_REPO_ROOT = Path(__file__).resolve().parents[1]
_dh_mod = _install_stubs(_REPO_ROOT)
DownloaderHelper = _dh_mod.DownloaderHelper
TaskContext = sys.modules["app.plugins.downloaderhelper.module"].TaskContext
TaskResult = sys.modules["app.plugins.downloaderhelper.module"].TaskResult


class _FakeQBTorrent(dict):
    def __init__(self, h, state="missingFiles", name="t", tags="", total_size=100):
        super().__init__(hash=h, state=state, name=name, tags=tags, total_size=total_size)
        self.state_enum = types.SimpleNamespace(is_downloading=False)


class _FakeQBClient:
    def __init__(self):
        self.deleted = []
    def delete_torrents(self, delete_file=False, ids=None):
        self.deleted.append((ids, delete_file))


class _FakeTRTorrent(dict):
    def __init__(self, h, error=3, error_string="No data found! Ensure your drives are connected", name="t", labels=None, total_size=100):
        super().__init__(labels=labels or [], name=name, totalSize=total_size)
        self.hashString = h
        self.progress = 100
        self.error = error
        self.error_string = error_string
        self.name = name
        self.total_size = total_size


class _FakeTRClient:
    def __init__(self):
        self.deleted = []
    def delete_torrents(self, delete_file=False, ids=None):
        self.deleted.append((ids, delete_file))


class TestMissingFilesDeleteGuard(unittest.TestCase):
    def _make_plugin(self, config):
        plugin = DownloaderHelper()
        plugin._DownloaderHelper__config = dict(config)
        plugin._DownloaderHelper__exclude_tags = set()
        plugin._DownloaderHelper__exit_event = ThreadEvent()
        return plugin

    def test_qb_skips_delete_and_notifies_when_missing_files_exceed_limit(self):
        plugin = self._make_plugin({"missing_files_delete_limit": 2, "enable_notify": False})
        qb = _FakeQBClient()
        torrents = [_FakeQBTorrent(f"h{i}", name=f"movie-{i}") for i in range(3)]
        ctx = TaskContext()
        res = TaskResult("qBittorrent").set_total(len(torrents))

        deleted_count = plugin._DownloaderHelper__delete_batch_for_qbittorrent(
            qbittorrent=qb, torrents=torrents, context=ctx, result=res
        )
        self.assertEqual(deleted_count, 0)
        self.assertEqual(qb.deleted, [])
        self.assertEqual(len(torrents), 3)
        self.assertEqual(res.get_missing_files_skipped(), 3)

        ctx.save_result(res)
        plugin._DownloaderHelper__send_notify(ctx)
        self.assertEqual(len(plugin.messages), 1)
        self.assertIn("3", plugin.messages[0]["text"])
        self.assertIn("丢失", plugin.messages[0]["text"])

    def test_qb_deletes_normally_when_within_limit(self):
        plugin = self._make_plugin({"missing_files_delete_limit": 3, "enable_notify": True})
        qb = _FakeQBClient()
        torrents = [_FakeQBTorrent(f"h{i}", name=f"movie-{i}") for i in range(2)]
        ctx = TaskContext()
        res = TaskResult("qBittorrent").set_total(len(torrents))

        deleted_count = plugin._DownloaderHelper__delete_batch_for_qbittorrent(
            qbittorrent=qb, torrents=torrents, context=ctx, result=res
        )
        self.assertEqual(deleted_count, 2)
        self.assertEqual(len(qb.deleted), 2)
        self.assertEqual(res.get_missing_files_skipped(), 0)

    def test_tr_skips_delete_when_missing_files_exceed_limit(self):
        plugin = self._make_plugin({"missing_files_delete_limit": 1, "enable_notify": True})
        tr = _FakeTRClient()
        torrents = [_FakeTRTorrent(f"tr{i}", name=f"show-{i}") for i in range(2)]
        ctx = TaskContext()
        res = TaskResult("Transmission").set_total(len(torrents))

        deleted_count = plugin._DownloaderHelper__delete_batch_for_transmission(
            transmission=tr, torrents=torrents, context=ctx, result=res
        )
        self.assertEqual(deleted_count, 0)
        self.assertEqual(tr.deleted, [])
        self.assertEqual(res.get_missing_files_skipped(), 2)


if __name__ == "__main__":
    unittest.main()
