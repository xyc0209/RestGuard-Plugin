import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone


def now():
    return datetime.now(timezone.utc).isoformat()


def uid():
    return uuid.uuid4().hex


def encode(value):
    return json.dumps(value, ensure_ascii=False)


class Conflict(Exception):
    pass


class NotFound(Exception):
    pass


class Store:
    def __init__(self, path):
        self.path = str(path)
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS models (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, version TEXT NOT NULL,
                    kind TEXT NOT NULL, config TEXT NOT NULL, secret TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL, UNIQUE(name, version)
                );
                CREATE TABLE IF NOT EXISTS deployments (
                    id TEXT PRIMARY KEY, model_id TEXT NOT NULL REFERENCES models(id),
                    config TEXT NOT NULL, state TEXT NOT NULL, endpoint TEXT NOT NULL,
                    secret TEXT NOT NULL DEFAULT '', pid INTEGER, birth REAL,
                    error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS services (
                    name TEXT PRIMARY KEY, deployment_id TEXT NOT NULL REFERENCES deployments(id),
                    target TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, deployment_id TEXT NOT NULL REFERENCES deployments(id),
                    action TEXT NOT NULL, state TEXT NOT NULL, step TEXT NOT NULL DEFAULT '',
                    error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS one_active_job ON jobs(deployment_id)
                    WHERE state IN ('queued', 'running');
                CREATE TABLE IF NOT EXISTS events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL REFERENCES jobs(id),
                    message TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS worker (
                    id INTEGER PRIMARY KEY CHECK (id=1), heartbeat TEXT NOT NULL
                );
                PRAGMA user_version=1;
            """)

    @contextmanager
    def connect(self, write=False):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=15000")
        try:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def get(self, table, key):
        assert table in {"models", "deployments", "jobs"}
        with self.connect() as db:
            row = db.execute(f"SELECT * FROM {table} WHERE id=?", (key,)).fetchone()
        if row is None:
            raise NotFound(f"{table}: {key}")
        return self.unpack(row)

    @staticmethod
    def unpack(row):
        result = dict(row)
        if "config" in result:
            result["config"] = json.loads(result["config"])
        return result

    def list(self, table, limit=200):
        assert table in {"models", "deployments", "jobs", "services"}
        order = "updated_at" if table == "services" else "created_at"
        with self.connect() as db:
            rows = db.execute(f"SELECT * FROM {table} ORDER BY {order} DESC LIMIT ?", (limit,)).fetchall()
        return [self.unpack(row) for row in rows]

    def add_model(self, data, secret):
        key = uid()
        with self.connect(write=True) as db:
            try:
                db.execute(
                    "INSERT INTO models VALUES (?,?,?,?,?,?,?)",
                    (key, data["name"], data["version"], data["kind"], encode(data), secret, now()),
                )
            except sqlite3.IntegrityError as exc:
                raise Conflict("相同名称和版本已登记，请使用新版本") from exc
        return self.get("models", key)

    def create_deployment(self, model, config, secret):
        key, job = uid(), uid()
        endpoint = (
            model["config"]["base_url"]
            if model["kind"] == "external"
            else f"http://127.0.0.1:{config['port']}/v1"
        )
        with self.connect(write=True) as db:
            if model["kind"] == "local":
                rows = db.execute("""SELECT d.config FROM deployments d JOIN models m ON m.id=d.model_id
                    WHERE m.kind='local' AND d.state != 'stopped'""").fetchall()
                for row in rows:
                    other = json.loads(row["config"])
                    if other["port"] == config["port"]:
                        raise Conflict("端口已被部署保留，请先停止旧部署")
                    if set(other["gpu_ids"]) & set(config["gpu_ids"]):
                        raise Conflict(
                            "GPU 已被部署保留，请先停止旧部署；首版不在同一 GPU 上并行加载多个基座"
                        )
            stamp = now()
            db.execute(
                """INSERT INTO deployments
                (id,model_id,config,state,endpoint,secret,created_at,updated_at) VALUES (?,?,?,'queued',?,?,?,?)""",
                (key, model["id"], encode(config), endpoint, secret, stamp, stamp),
            )
            db.execute(
                "INSERT INTO jobs (id,deployment_id,action,state,created_at,updated_at) VALUES (?,?,'deploy','queued',?,?)",
                (job, key, stamp, stamp),
            )
        return self.get("deployments", key), self.get("jobs", job)

    def submit(self, deployment_id, action):
        key = uid()
        with self.connect(write=True) as db:
            d = db.execute("SELECT state FROM deployments WHERE id=?", (deployment_id,)).fetchone()
            if d is None:
                raise NotFound(deployment_id)
            if action == "verify" and d["state"] not in {"ready", "error"}:
                raise Conflict("仅已部署或验证失败的部署可重新验证")
            if action == "stop" and d["state"] == "stopped":
                raise Conflict("部署已经停止")
            try:
                db.execute(
                    "INSERT INTO jobs (id,deployment_id,action,state,created_at,updated_at) VALUES (?,?,?,'queued',?,?)",
                    (key, deployment_id, action, now(), now()),
                )
            except sqlite3.IntegrityError as exc:
                raise Conflict("该部署已有待处理任务，请等待其完成") from exc
        return self.get("jobs", key)

    def claim(self):
        with self.connect(write=True) as db:
            row = db.execute("SELECT * FROM jobs WHERE state='queued' ORDER BY created_at LIMIT 1").fetchone()
            if not row:
                return None
            db.execute("UPDATE jobs SET state='running',updated_at=? WHERE id=?", (now(), row["id"]))
        return self.get("jobs", row["id"])

    def update_deployment(self, key, **values):
        assert set(values) <= {"state", "pid", "birth", "error"}
        values["updated_at"] = now()
        with self.connect(write=True) as db:
            db.execute(
                "UPDATE deployments SET " + ",".join(f"{k}=?" for k in values) + " WHERE id=?",
                (*values.values(), key),
            )

    def log(self, job_id, message):
        with self.connect(write=True) as db:
            db.execute(
                "INSERT INTO events(job_id,message,created_at) VALUES (?,?,?)", (job_id, message, now())
            )
            db.execute("UPDATE jobs SET step=?,updated_at=? WHERE id=?", (message, now(), job_id))

    def finish(self, job_id, error=None):
        with self.connect(write=True) as db:
            db.execute(
                "UPDATE jobs SET state=?,error=?,updated_at=? WHERE id=?",
                ("failed" if error else "succeeded", error, now(), job_id),
            )

    def events(self, job_id, after=0):
        self.get("jobs", job_id)
        with self.connect() as db:
            return [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM events WHERE job_id=? AND seq>? ORDER BY seq LIMIT 500", (job_id, after)
                )
            ]

    def recover(self):
        # Called only while holding an OS-backed exclusive worker lock.
        with self.connect(write=True) as db:
            db.execute(
                "UPDATE jobs SET state='queued',step='worker 重启，等待恢复',updated_at=? WHERE state='running'",
                (now(),),
            )

    def heartbeat(self):
        with self.connect(write=True) as db:
            db.execute(
                "INSERT INTO worker VALUES (1,?) ON CONFLICT(id) DO UPDATE SET heartbeat=excluded.heartbeat",
                (now(),),
            )

    def worker_heartbeat(self):
        with self.connect() as db:
            row = db.execute("SELECT heartbeat FROM worker WHERE id=1").fetchone()
            return row[0] if row else None

    def bind(self, name, deployment_id, target):
        with self.connect(write=True) as db:
            row = db.execute("SELECT * FROM deployments WHERE id=?", (deployment_id,)).fetchone()
            if not row:
                raise NotFound(deployment_id)
            if row["state"] != "ready":
                raise Conflict("只有验证通过的部署可绑定服务名称")
            active = db.execute(
                "SELECT 1 FROM jobs WHERE deployment_id=? AND state IN ('queued','running')", (deployment_id,)
            ).fetchone()
            if active:
                raise Conflict("部署正在执行任务，暂时不能切换服务映射")
            db.execute(
                "INSERT INTO services VALUES (?,?,?,?) ON CONFLICT(name) DO UPDATE SET deployment_id=excluded.deployment_id,target=excluded.target,updated_at=excluded.updated_at",
                (name, deployment_id, target, now()),
            )

    def unbind(self, name):
        with self.connect(write=True) as db:
            db.execute("DELETE FROM services WHERE name=?", (name,))

    def resolve(self, name):
        with self.connect() as db:
            s = db.execute("SELECT * FROM services WHERE name=?", (name,)).fetchone()
        if not s:
            raise NotFound(f"服务 {name} 尚未绑定")
        d = self.get("deployments", s["deployment_id"])
        if d["state"] != "ready":
            raise Conflict("部署当前不可用，请查看部署状态")
        return dict(s), d, self.get("models", d["model_id"])
