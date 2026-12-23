"""Configure the test stack: GLPI notifications over SMTP, requesters, the agent's API user and, for the
baseline, GLPI's own mail collector on the service desk mailbox. Cron tasks run on demand via docker exec."""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .glpi import GLPI
from .mailbox import DESK, Mailbox


@dataclass
class Stack:
    prefix: str = os.environ.get("MI_PREFIX", "mi")
    glpi_url: str = f"http://127.0.0.1:{os.environ.get('GLPI_PORT', '18081')}"
    smtp_port: int = int(os.environ.get("SMTP_PORT", "13025"))
    imap_port: int = int(os.environ.get("IMAP_PORT", "13143"))
    host: str = "127.0.0.1"
    agent_login: tuple[str, str] = ("intake-agent", "intake-agent-test-pw")

    def exec(self, *cmd: str, user: str | None = None, timeout: int = 300) -> subprocess.CompletedProcess:
        args = ["docker", "exec"] + (["-u", user] if user else []) + [f"{self.prefix}-glpi", *cmd]
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout)

    def cron(self, task: str) -> None:
        p = self.exec("php", "front/cron.php", "--force", task, user="www-data")
        if p.returncode:
            raise RuntimeError(f"cron {task}: {p.stderr[-400:]}")

    def send_notifications(self) -> None:
        g = self.admin()
        try:
            for _ in range(30):
                if not g.list("QueuedNotification", range="0-9999"):
                    return
                self.cron("queuednotification")
            raise RuntimeError("notification queue does not drain")
        finally:
            g.kill()

    def admin(self) -> GLPI:
        return GLPI(self.glpi_url, login=("glpi", "glpi"))

    def agent(self) -> GLPI:
        return GLPI(self.glpi_url, login=self.agent_login)

    def mailbox(self, user: str = DESK) -> Mailbox:
        return Mailbox(self.host, self.imap_port, user)

    def uuid(self) -> str:
        p = self.exec("php", "-r", "require 'vendor/autoload.php'; $k=new Glpi\\Kernel\\Kernel(); $k->boot(); "
                      "echo Config::getUuid('notification');")
        if p.returncode == 0 and p.stdout.strip():
            return p.stdout.strip()
        q = subprocess.run(["docker", "exec", f"{self.prefix}-db", "mariadb", "-N", "-uglpi", "-pglpi", "glpi", "-e",
                            "SELECT value FROM glpi_configs WHERE name='notification_uuid'"],
                           capture_output=True, text=True, timeout=60)
        return q.stdout.strip()

    def setup(self, users: list[dict], collector: bool) -> dict:
        """Idempotent only on a fresh GLPI. Returns {email: users_id}."""
        for k, v in {"use_notifications": 1, "notifications_mailing": 1, "smtp_mode": 1,
                     "smtp_host": f"{self.prefix}-mail", "smtp_port": 3025, "smtp_check_certificate": 0,
                     "admin_email": DESK, "from_email": DESK, "admin_email_name": "IT Service Desk"}.items():
            p = self.exec("php", "bin/console", "config:set", k, str(v))
            if p.returncode:
                raise RuntimeError(p.stderr)
        g = self.admin()
        # notifications go to the requester only; the admin copy would land in the service desk mailbox
        for t in g.list("NotificationTarget", range="0-9999"):
            if t["type"] == 1 and t["items_id"] == 1:
                g.delete("NotificationTarget", t["id"], purge=True)
        ids = {}
        for u in users:
            first, _, last = u["name"].partition(" ")
            ids[u["email"]] = g.add("User", {"name": u["email"].split("@")[0], "firstname": first, "realname": last,
                                             "_useremails": [u["email"]]})
        aid = g.add("User", {"name": self.agent_login[0], "password": self.agent_login[1],
                             "password2": self.agent_login[1], "realname": "Mail Intake Agent"})
        g.add("Profile_User", {"users_id": aid, "profiles_id": 6, "entities_id": 0, "is_recursive": 1})
        g.update("User", aid, {"profiles_id": 6})
        mb = self.mailbox()
        mb.ensure("Accepted", "Refused", "Processed", "Ignored", "Review")
        mb.close()
        if collector:
            g.add("MailCollector", {"name": DESK, "mail_server": f"{self.prefix}-mail", "server_port": 3143,
                                    "server_type": "/imap", "server_tls": "/notls", "login": DESK, "passwd": "x",
                                    "is_active": 1, "accepted": "Accepted", "refused": "Refused"})
        g.kill()
        return ids


def load_users(path: str | Path) -> list[dict]:
    return json.loads(Path(path).read_text())
