import os
import unittest

os.environ.setdefault("HOMELAB_API_URL", "http://127.0.0.1:18082")
os.environ.setdefault("HOMELAB_API_KEY", "unit-test-token")

from homelab_manager.app import (
    render_proxmox_maintenance_card,
    render_proxmox_maintenance_page,
)


class ProxmoxMaintenanceUiTests(unittest.TestCase):
    def test_dashboard_hides_maintenance_when_controller_does_not_enable_it(self):
        self.assertEqual(render_proxmox_maintenance_card({"enabled": False}), "")

    def test_dashboard_offers_backup_first_maintenance_action(self):
        html = render_proxmox_maintenance_card({"enabled": True})
        self.assertIn("Zálohovat a aktualizovat Proxmox", html)
        self.assertIn("LXC 103", html)
        self.assertIn("VM 104", html)
        self.assertIn("proxmox-maintenance/start", html)

    def test_dashboard_links_to_an_active_maintenance_job(self):
        html = render_proxmox_maintenance_card({
            "enabled": True,
            "active_job": {
                "job_id": "a" * 32,
                "status": "backup",
                "message": "Zálohuji hosty",
            },
        })
        self.assertIn("proxmox-maintenance-status?job_id=" + ("a" * 32), html)
        self.assertIn("Zobrazit průběh údržby", html)

    def test_status_page_has_separate_reboot_approval_and_reconnect_polling(self):
        html = render_proxmox_maintenance_page("b" * 32)
        self.assertIn("Schválit restart Proxmoxu", html)
        self.assertIn("proxmox-maintenance/reboot", html)
        self.assertIn("Čekám na dostupnost řadiče", html)
        self.assertIn("proxmox-maintenance-job?job_id=", html)
        self.assertIn("LXC 103 a VM 104", html)

    def test_status_page_rejects_invalid_job_id(self):
        with self.assertRaises(ValueError):
            render_proxmox_maintenance_page("../etc/passwd")


if __name__ == "__main__":
    unittest.main()
